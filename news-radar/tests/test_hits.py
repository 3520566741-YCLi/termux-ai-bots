"""12-30 爆款雷达：本机初筛、去重、配额、分析结果清洗（防编造）、推送挑选、网页接口、Vesper 工具（离线）。"""
import json
import time
from datetime import datetime
from unittest import mock

from tests.test_web import ServerBase  # noqa: F401  (同一个临时目录和配置)
from radar import assistant, hits, llm, sources, store


def raw_item(uid, title, body='', source='hits_cnx', tier='B', **kw):
    return dict(source=source, uid=uid, title=title, body=body, url='https://e.com/' + uid, published=time.time() - 600,
                image_url='', tier=tier, **kw)


FAKE = {
    'cards': [
        {'seg': 'desk-maker', 'title': '桌面旋钮信息屏', 'signal': 'ESP32 旋钮屏 50 美元上市', 'why': '桌搭人群愿意买',
         'ideas': [{'kind': '3D打印', 'text': '可换面板外壳'}, {'kind': '乱写', 'text': '套件'}], 'edge': '每月出新面板',
         'risk': '屏幕供货', 'next': '打印三种外壳', 'potential': 5, 'urgency': 4, 'window': '4~8 周', 'gate': {'fresh': '50 美元旋钮屏刚上市', 'gap': '新加坡买不到现成的', 'doable': '现成模组 + 打印外壳'}, 'refs': [None]},
        {'seg': 'desk-maker', 'title': '新加坡不缺的卡', 'refs': [None], 'gate': {'fresh': 'x', 'gap': '', 'doable': 'y'}},
        {'seg': 'nope', 'title': '没依据的卡', 'refs': [999999], 'potential': 5, 'urgency': 5},
    ],
    'fruits': [{'seg': 'film-photo', 'from': 'Telesin 手机握把', 'point': '一个握把配长焦', 'sg': '新加坡地铁通勤拍街景',
                'mine': '可定制胶片风手机握把', 'gate': {'fresh': '50 美元旋钮屏刚上市', 'gap': '新加坡买不到现成的', 'doable': '现成模组 + 打印外壳'}, 'refs': [None]},
               {'from': '没门槛', 'mine': 'y', 'refs': [None]},
               {'from': '没引用', 'mine': 'x', 'refs': []}],
    'note': '今天桌面硬件信号多',
}


class HitsTests(ServerBase):
    DB = 'hits-test.db'

    def setUp(self):
        with store.opened() as db:
            for t in ('hit_items', 'hit_cards', 'hit_runs'):
                db.execute(f'DELETE FROM {t}')
            db.execute("DELETE FROM settings WHERE k LIKE 'hits_%' AND k != 'hits_seeded'")
            hits.replace_segments(db, hits.DEFAULT_SEGMENTS)

    def test_default_segments_seeded(self):
        with store.opened() as db:
            keys = [s['key'] for s in hits.segments(db)]
        self.assertEqual(keys, ['film-photo', 'desk-maker', 'hdb-home', 'biz-watch'])

    def test_local_score_and_dedupe(self):
        with store.opened() as db:
            segs = hits.segments(db, True)
        sc, k = hits.local_score(raw_item('a', 'VIEWE DeskNob – A $50 ESP32-S3 smart knob launches on Kickstarter'), segs)
        self.assertIn('desk-maker', k)
        self.assertGreaterEqual(sc, 4)
        # 缩写区分大小写：release 里的 ease、Avs 不算
        self.assertEqual(hits.local_score(raw_item('b', 'New release eases pain for avs fans'), segs), (0, []))
        # 搜索词搜出来但没命中关键词的（film 搜出电影）不要
        it = raw_item('c', 'Star Wars film screens at Shaw Theatres', source='hits_gnews_sg', query='film camera Singapore')
        self.assertEqual(hits.local_score(it, segs)[0], 0)
        # 屏蔽：众筹进度更新帖、促销
        self.assertEqual(hits.local_score(raw_item('d', '更新 88: ESP32 Kickstarter news'), segs)[0], 0)
        self.assertEqual(hits.local_score(raw_item('e', 'ESP32 board coupon code inside'), segs)[0], 0)
        n = hits.ingest([raw_item('f', 'LILYGO T-Deck Max – ESP32-S3 handheld with e-paper'),
                         raw_item('g', 'LILYGO T-Deck Max - ESP32-S3 handheld with e-paper - CNX', source='hits_gnews_sg'),
                         raw_item('h', 'Celebrity wedding photos', source='hits_tsl')])
        self.assertEqual(n, 2)
        with store.opened() as db:
            rows = [dict(r) for r in db.execute('SELECT * FROM hit_items ORDER BY id')]
        self.assertEqual(rows[0]['confirms'], 1)
        self.assertEqual(rows[1]['dup_of'], rows[0]['id'])

    def test_quota(self):
        items = [raw_item(f'q{i}', f'ESP32 Cardputer board number {i} launches', source='hits_cnx') for i in range(15)]
        items += [raw_item(f'h{i}', f'HDB BTO renovation idea {i} for cat window mesh') for i in range(9)]
        with mock.patch.object(hits, 'similar', return_value=False):
            hits.ingest(items)
        with store.opened() as db:
            rows = hits.candidates(db, 0, hits.segments(db, True))
        per = {}
        for r in rows:
            per[r['seg']] = per.get(r['seg'], 0) + 1
        self.assertEqual(per.get('desk-maker'), 10)
        self.assertEqual(per.get('hdb-home'), 4)

    def _seed_and_analyze(self, manual=False):
        hits.ingest([raw_item('k1', 'VIEWE DeskNob – $50 ESP32-S3 smart rotary knob with touchscreen'),
                     raw_item('k2', 'Telesin launches camera grip for iPhone with telephoto lens', source='hits_petapixel')])
        with store.opened() as db:
            ids = [r['id'] for r in db.execute('SELECT id FROM hit_items ORDER BY id')]
        fake = json.loads(json.dumps(FAKE))
        fake['cards'][0]['refs'] = [ids[0], 424242]
        fake['cards'][1]['refs'] = [ids[0]]                           # 有依据但「新加坡缺」是空的
        fake['fruits'][0]['refs'] = [ids[1]]
        fake['fruits'][1]['refs'] = [ids[1]]                          # 有依据但没写三条门槛
        with mock.patch.object(llm, 'chat_json', return_value=fake) as m:
            run = hits.analyze({'DEEPSEEK_API_KEY': 'x'}, manual=manual)
        return run, ids, m

    def test_analyze_cleans_output(self):
        run, ids, m = self._seed_and_analyze()
        self.assertEqual(m.call_args.args[3], 'hits')                 # 按来源记账
        self.assertIn('<data>', m.call_args.args[2])                   # 资讯当数据
        self.assertEqual(len(run['cards']), 1)                         # 没依据的卡丢掉
        c = run['cards'][0]
        self.assertEqual(c['refs'], [ids[0]])                          # 不存在的编号去掉
        self.assertEqual(set(c['gate']), {'fresh', 'gap', 'doable'})   # 三条门槛都留着给页面显示
        self.assertIn('三条必须同时满足', m.call_args.args[1])
        self.assertEqual([i['kind'] for i in c['ideas']], ['3D打印', '定制'])
        self.assertEqual(len(run['fruits']), 1)
        self.assertEqual(run['fruits'][0]['kind'], 'fruit')
        with store.opened() as db:
            self.assertTrue(all(r['sent'] for r in db.execute('SELECT sent FROM hit_items')))

    def test_manual_limit(self):
        for _ in range(3):
            self._seed_and_analyze(manual=True)
        with self.assertRaises(llm.LLMError):
            self._seed_and_analyze(manual=True)

    def test_pick_push_and_due(self):
        run, _, _ = self._seed_and_analyze()
        evening = datetime(2026, 12, 30, 20, 31, tzinfo=llm.BJ)
        with store.opened() as db:
            card = hits.pick_push(db, run, evening)
            self.assertEqual(card['title'], '桌面旋钮信息屏')
            db.execute('UPDATE hit_cards SET pushed=?', (time.time(),))
            self.assertIsNone(hits.pick_push(db, run, datetime.now(llm.BJ)))    # 一天最多一条
            db.execute('UPDATE hit_cards SET pushed=NULL')
            night = datetime(2026, 12, 30, 23, 30, tzinfo=llm.BJ)
            self.assertIsNone(hits.pick_push(db, run, night))                    # 勿扰
            db.execute('DELETE FROM hit_runs')
            self.assertTrue(hits.due(db, evening))
            self.assertFalse(hits.due(db, datetime(2026, 12, 30, 19, 0, tzinfo=llm.BJ)))

    def test_api(self):
        run, ids, _ = self._seed_and_analyze()
        code, body, _ = self.req('/api/hits')
        self.assertEqual(code, 200)
        self.assertEqual(len(body['cards']), 1)
        self.assertEqual(len(body['fruits']), 1)
        self.assertEqual(body['cards'][0]['sources'][0]['id'], ids[0])
        cid = body['cards'][0]['id']
        self.assertEqual(self.req('/api/hits/card', {'id': cid, 'action': 'save'})[0], 200)
        self.assertEqual(len(self.req('/api/hits?view=saved')[1]['cards']), 1)
        self.assertEqual(self.req('/api/hits/card', {'id': cid, 'action': 'dismiss', 'note': '太卷'})[0], 200)
        self.assertEqual(self.req('/api/hits')[1]['cards'], [])
        with store.opened() as db:
            self.assertIn('太卷', hits.feedback_hint(db))
        self.assertEqual(self.req('/api/hits/card', {'id': cid, 'action': 'hack'})[0], 400)
        code, body, _ = self.req('/api/hits/segment', {'segment': {'name': '露营', 'keywords': ['camping', 'tent']}})
        self.assertEqual(code, 200)
        self.assertEqual(body['segment']['key'], 'seg-' + hits.fingerprint('露营')[:8])
        code, body, _ = self.req('/api/hits/settings', {'hits_slot': '25:00'})
        self.assertEqual(code, 400)
        self.assertEqual(self.req('/api/hits/settings', {'hits_slot': '21:15'})[0], 200)
        self.assertIn('hits', self.req('/api/pulse')[1])

    def test_vesper_tools(self):
        ch = []
        out = assistant.run_tool({}, 'hits_segment', {'key': 'film-photo', 'add_keywords': ['Pentax 110']}, ch)
        self.assertIn('Pentax 110', out['segment']['keywords'])
        self.assertIn('ESP32', assistant.run_tool({}, 'hits_overview', {}, [])['segments'][1]['keywords'])
        self.assertEqual(assistant.run_tool({}, 'hits_settings', {'hits_push': False}, ch)['ok'], True)
        self.assertTrue(ch)

    def test_sources_registered(self):
        names = [s.name for s in sources.build_sources({}) if s.meta.get('hit')]
        self.assertIn('hits_gnews_sg', names)
        urls = hits.gnews_sg()
        self.assertTrue(urls and 'gl=SG' in urls[0][0])
        it = sources.parse_gnews_sg('<rss><channel><item><title>x</title><link>https://e.com</link></item></channel></rss>',
                                    urls[0][0])[0]
        self.assertEqual(it['query'], hits.DEFAULT_SEGMENTS[0]['queries'][0])
