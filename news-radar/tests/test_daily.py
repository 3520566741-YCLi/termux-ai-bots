"""12-07「融入日常」：少推规则、固定时刻/勿扰、本机初筛、今天页、Mac 分工通道、口播音频（离线）。"""
import base64
import hashlib
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime

from tests.test_web import ServerBase, add_item  # noqa: F401  (同一个临时目录和配置)
from radar import digest, engine, less, llm, macbridge, scorer, store


class LessTests(ServerBase):
    DB = 'less-test.db'

    def test_options_add_apply_remove(self):
        with store.opened() as db:
            a = add_item(db, 'l1', '特斯拉上海工厂 11 月交付环比 +3%', score=3, matched='特斯拉', tickers='TSLA')
            b = add_item(db, 'l2', '特斯拉 12 月周销量出炉', score=4, matched='特斯拉', tickers='TSLA')
            big = add_item(db, 'l3', '特斯拉 CEO 宣布辞职', score=5, matched='特斯拉', tickers='TSLA')
        code, body, _ = self.req('/api/less/options', {'item_id': a})
        self.assertEqual(code, 200)
        kinds = [o['kind'] for o in body['options']]
        self.assertEqual(kinds[0], 'ticker')
        self.assertIn('topic', kinds)   # 本机认出「销量和交付数据」，不调 DeepSeek
        self.assertEqual(kinds[-1], 'item')
        topic = next(o for o in body['options'] if o['kind'] == 'topic')
        code, body, _ = self.req('/api/less/add', {'kind': 'topic', 'value': topic['value'], 'label': topic['label'],
                                                   'item_id': a})
        self.assertEqual(code, 200)
        rid = body['rule']['id']
        with store.opened() as db:
            sc = {r['id']: (r['score'], r['less']) for r in db.execute('SELECT id, score, less FROM items')}
        self.assertEqual(sc[a], (2, rid))
        self.assertEqual(sc[b], (3, rid))        # 最近 24 小时的同类也降了
        self.assertEqual(sc[big], (5, 0))        # 5 分大事永不降
        # 新消息打分时也生效，并且不推送
        with store.opened() as db:
            c = add_item(db, 'l4', '蔚来 11 月交付 2 万辆', score=None, matched='')
            items = [dict(r) for r in db.execute('SELECT * FROM items WHERE id=?', (c,))]
            res = {c: {'score': 4, 'rumor': 0, 'tickers': '', 'summary': '', 'scored_by': 'llm'}}
            less.apply(db, items, res)
        self.assertEqual((res[c]['score'], res[c]['less'], res[c]['score0']), (3, rid, 4))
        e = engine.Engine.__new__(engine.Engine)
        it = dict(items[0], **res[c], matched='蔚来')
        self.assertFalse(e.should_push(it, dict(store.DEFAULT_SETTINGS, calm=False, quiet=[]), [], time.time()))
        rules = self.req('/api/less')[1]['rules']
        self.assertGreaterEqual(rules[0]['hits'], 2)
        # 撤回：恢复原分
        self.assertEqual(self.req('/api/less/remove', {'id': rid})[0], 200)
        with store.opened() as db:
            self.assertEqual(db.execute('SELECT score, less FROM items WHERE id=?', (b,)).fetchone()[:], (4, 0))

    def test_item_only_hides_from_feed(self):
        with store.opened() as db:
            x = add_item(db, 'h1', '某某公司无聊新闻', score=3, matched='')
        self.assertEqual(self.req('/api/less/add', {'kind': 'item', 'value': str(x), 'label': 'x', 'item_id': x})[0], 200)
        ids = [i['id'] for i in self.req('/api/feed')[1]['items']]
        self.assertNotIn(x, ids)
        self.assertIn(x, [i['id'] for i in self.req('/api/feed?q=' + urllib.request.quote('无聊'))[1]['items']])
        self.req('/api/less/undo_item', {'item_id': x})
        self.assertIn(x, [i['id'] for i in self.req('/api/feed')[1]['items']])

    def test_bad_input(self):
        self.assertEqual(self.req('/api/less/add', {'kind': 'evil', 'value': 'x', 'label': 'x'})[0], 400)
        self.assertEqual(self.req('/api/less/add', {'kind': 'topic', 'value': 'not json', 'label': 'x'})[0], 400)
        self.assertEqual(self.req('/api/less/remove', {'id': 99999})[0], 404)


class MomentTests(unittest.TestCase):
    def test_quiet_and_calm(self):
        s = dict(store.DEFAULT_SETTINGS)
        at = lambda h, m=0: datetime(2026, 12, 7, h, m, tzinfo=llm.BJ)  # noqa: E731
        self.assertEqual(digest.push_moment(s, at(23)), 'quiet')
        self.assertEqual(digest.push_moment(s, at(6, 59)), 'quiet')
        self.assertEqual(digest.push_moment(s, at(7)), 'calm')
        self.assertEqual(digest.push_moment(dict(s, calm=False), at(15)), 'open')
        self.assertEqual(digest.push_moment(dict(s, quiet=['01:00', '05:00']), at(23)), 'calm')
        self.assertTrue(digest.is_morning('07:30'))
        self.assertFalse(digest.is_morning('12:30'))

    def test_should_push_respects_calm(self):
        e = engine.Engine.__new__(engine.Engine)
        now = time.time()
        it = {'score': 4, 'matched': '英伟达', 'published': now - 60, 'title': 't', 'summary': '', 'event': ''}
        s = dict(store.DEFAULT_SETTINGS, quiet=[])
        self.assertFalse(e.should_push(it, s, [], now))                # 固定时刻：时刻外 4 分攒进日报
        self.assertTrue(e.should_push(dict(it, score=5), s, [], now))
        self.assertTrue(e.should_push(it, dict(s, calm=False), [], now))
        allday = dict(s, quiet=['00:00', '23:59'])
        self.assertTrue(e.should_push(dict(it, score=5), allday, [], now))   # 勿扰：关注的 5 分照推
        self.assertFalse(e.should_push(dict(it, score=5, matched=''), allday, [], now))
        self.assertFalse(e.should_push(dict(it, score=5), dict(allday, quiet_major=False), [], now))


class PrefilterTests(unittest.TestCase):
    def test_local_scores(self):
        items = [{'id': 1, 'title': '某交易所空投领取活动开启', 'tier': 'C'},
                 {'id': 2, 'title': '比特币站上 98000 美元', 'tier': 'B'},
                 {'id': 3, 'title': '比特币日内涨 12%', 'tier': 'B'},
                 {'id': 4, 'title': '英伟达站上 150 美元', 'tier': 'B', 'matched': '英伟达'},
                 {'id': 5, 'title': '某交易所被盗 2 亿美元', 'tier': 'B'},
                 {'id': 6, 'title': '苹果发布新款芯片', 'tier': 'B'}]
        local, rest = scorer.prefilter(items)
        self.assertEqual(local[1]['score'], 1)
        self.assertEqual(local[2]['score'], 2)
        self.assertEqual(sorted(i['id'] for i in rest), [3, 4, 5, 6])   # 大涨幅、关注、紧急词、普通新闻都送模型

    def test_batch_wait(self):
        e = engine.Engine.__new__(engine.Engine)
        now = time.time()
        base = {'baseline': 0, 'published': now - 30, 'fetched': now - 10, 'body': '', 'tier': 'B', 'matched': ''}
        self.assertTrue(e.worth_waiting([dict(base, title='苹果发布新款芯片')], now))
        self.assertFalse(e.worth_waiting([dict(base, title='苹果发布新款芯片', matched='苹果')], now))
        self.assertFalse(e.worth_waiting([dict(base, title='苹果 CEO 辞职')], now))
        self.assertFalse(e.worth_waiting([dict(base, title='x', fetched=now - 60)], now))
        self.assertFalse(e.worth_waiting([dict(base, title=f'x{i}') for i in range(20)], now))


class BridgeTests(ServerBase):
    DB = 'bridge-test.db'

    def pair(self):
        tok = 'bridge-token'
        code, body, _ = self.req('/api/mem/pair', {'name': 'Mac', 'token_hash': hashlib.sha256(tok.encode()).hexdigest()},
                                 cookie=False)
        self.req('/api/devices/approve', {'id': body['device']})
        return {'Authorization': 'Bearer ' + tok}

    def test_events_saved_audio_today(self):
        bearer = self.pair()
        self.assertEqual(self.req('/api/mem/event', {'kind': 'agent_done', 'title': 'x'}, cookie=False)[0], 401)
        self.assertEqual(self.req('/api/mem/event', {'kind': 'shell', 'title': 'x'}, cookie=False, headers=bearer)[0], 400)
        with store.opened() as db:
            store.set_setting(db, 'channels', [])   # 测试里不真推
        code, body, _ = self.req('/api/mem/event', {'kind': 'agent_done', 'key': 'codex:1', 'title': 'Codex 做完了：重构'},
                                 cookie=False, headers=bearer)
        self.assertEqual(code, 200)
        again = self.req('/api/mem/event', {'kind': 'agent_done', 'key': 'codex:1', 'title': 'Codex 做完了：重构'},
                         cookie=False, headers=bearer)[1]
        self.assertEqual(again['note'], '冷却中')
        # 收藏给 Mac
        with store.opened() as db:
            x = add_item(db, 's1', '收藏的新闻', score=4)
        self.req('/api/save', {'item_id': x})
        body = self.req('/api/mem/saved?since=0', cookie=False, headers=bearer)[1]
        self.assertEqual([i['id'] for i in body['items']], [x])
        self.assertIn(x, body['ids'])
        # 口播任务 → 传回音频 → 带 Range 播放
        with store.opened() as db:
            did = db.execute('INSERT INTO digests(day, slot, created, title, data) VALUES(?,?,?,?,?)',
                             (store.bj_day(), '07:30', time.time(), '12月07日 今日三件事',
                              '{"headline":"h","three":[],"watch":[],"top":[],"rumors":[],"next":[],"script":["早上好"]}')).lastrowid
        tasks = self.req('/api/mem/tasks', cookie=False, headers=bearer)[1]['audio']
        self.assertEqual(tasks[0]['digest_id'], did)
        bad = base64.b64encode(b'x' * 2000).decode()
        self.assertEqual(self.req('/api/mem/audio', {'digest_id': did, 'data': bad}, cookie=False, headers=bearer)[0], 400)
        m4a = b'\x00\x00\x00\x18ftypM4A ' + b'\x01' * 4000
        code, _, _ = self.req('/api/mem/audio', {'digest_id': did, 'data': base64.b64encode(m4a).decode()},
                              cookie=False, headers=bearer)
        self.assertEqual(code, 200)
        self.assertEqual(self.req('/api/mem/tasks', cookie=False, headers=bearer)[1]['audio'], [])
        r = urllib.request.Request(self.base + f'/audio/d{did}.m4a', headers={'Cookie': self.cookie, 'Range': 'bytes=0-99'})
        with urllib.request.urlopen(r) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(resp.headers['Content-Range'], f'bytes 0-99/{len(m4a)}')
            self.assertEqual(len(resp.read()), 100)
        with self.assertRaises(urllib.error.HTTPError):   # 没登录不给听
            urllib.request.urlopen(self.base + f'/audio/d{did}.m4a')
        t = self.req('/api/today')[1]
        self.assertEqual(t['digest']['id'], did)
        self.assertEqual(t['digest']['audio'], f'/audio/d{did}.m4a')
        self.assertEqual(t['mac'][0]['title'], 'Codex 做完了：重构')
        self.assertEqual(t['slots'][0]['name'], '三件事')


if __name__ == '__main__':
    unittest.main()
