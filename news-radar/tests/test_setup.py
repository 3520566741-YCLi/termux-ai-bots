"""12-07 安装好用：扫码登录票、默认推送渠道、睡醒合并补推、搬家导出导入（离线）。"""
import asyncio
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ['RADAR_DATA'] = TMP
os.environ['AI_COUNCIL_HOME'] = TMP
os.environ['RADAR_WEB_TOKEN_FILE'] = str(Path(TMP) / 'web_token')

from radar import config, engine, main, notify, store, web  # noqa: E402


def use_dir(d: Path):
    config.DATA = d
    config.DB_PATH = d / 'radar.db'
    os.environ['RADAR_WEB_TOKEN_FILE'] = str(d / 'web_token')


class TicketTests(unittest.TestCase):
    def setUp(self):
        use_dir(Path(tempfile.mkdtemp(dir=TMP)))

    def test_ticket_once(self):
        tk = web.new_ticket()
        self.assertEqual(web.check_login(tk), 'ok')
        self.assertEqual(web.check_login(tk), 'bad')   # 只能用一次

    def test_ticket_expired_and_replaced(self):
        old = web.new_ticket()
        new = web.new_ticket()
        self.assertEqual(web.check_login(old), 'bad')   # 新票作废旧票
        rec = json.loads(web.ticket_path().read_text())
        rec['exp'] = time.time() - 1
        web.ticket_path().write_text(json.dumps(rec))
        self.assertEqual(web.check_login(new), 'bad')

    def test_wrong_ticket_not_locking(self):
        web.new_ticket()
        for _ in range(15):
            self.assertEqual(web.check_login('x' * 43), 'bad')
        tk = web.new_ticket()
        self.assertEqual(web.check_login(tk), 'ok')     # 长票不计失败次数，乱试锁不住主人

    def test_login_qr_json(self):
        with mock.patch.object(notify, 'web_base', return_value='https://box.example.ts.net:8443'):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main.login_qr(True)
        out = json.loads(buf.getvalue())
        self.assertEqual(rc, 0)
        self.assertTrue(out['url'].startswith('https://box.example.ts.net:8443/login?t='))
        tk = out['url'].split('t=')[1]
        self.assertEqual(web.check_login(tk), 'ok')

    def test_login_qr_without_https(self):
        with mock.patch.object(notify, 'web_base', return_value=''):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main.login_qr(True)
        self.assertEqual(rc, 3)
        self.assertEqual(json.loads(buf.getvalue())['reason'], 'no_https')


class MemLoginQrTests(unittest.TestCase):
    def setUp(self):
        use_dir(Path(tempfile.mkdtemp(dir=TMP)))
        store.init()

    def test_paired_mac_gets_ticket(self):
        from radar import memory
        with store.opened() as db:
            dev = memory.request_pair(db, 'Mac', memory.token_hash('tok-abc'))
        headers = {'Authorization': 'Bearer tok-abc'}
        with self.assertRaises(web.ApiError):   # 没批准不给
            web.mem_post('/api/mem/loginqr', headers, {})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main.main(['radar', 'mem-approve', dev]), 0)
        with mock.patch.object(notify, 'web_base', return_value='https://box.example:8443'):
            res = web.mem_post('/api/mem/loginqr', headers, {})
        self.assertEqual(web.check_login(res['url'].split('t=')[1]), 'ok')


class ChannelTests(unittest.TestCase):
    def setUp(self):
        use_dir(Path(tempfile.mkdtemp(dir=TMP)))

    def test_old_ntfy_user_keeps_ntfy(self):
        (config.DATA / 'ntfy_topic').write_text('abc')
        store.init()
        with store.opened() as db:
            self.assertEqual(store.get_settings(db)['channels'], ['ntfy', 'webpush'])

    def test_new_install(self):
        store.init()
        with store.opened() as db:
            ch = store.get_settings(db)['channels']
        try:
            import pywebpush  # noqa: F401
            self.assertEqual(ch, ['webpush'])
        except ImportError:
            self.assertEqual(ch, ['ntfy'])   # 装不上网页推送就退回 ntfy，不能一条都推不出去

    def test_saved_choice_not_changed(self):
        store.init()
        with store.opened() as db:
            store.set_setting(db, 'channels', ['ntfy'])
        (config.DATA / 'ntfy_topic').write_text('abc')
        store.init()
        with store.opened() as db:
            self.assertEqual(store.get_settings(db)['channels'], ['ntfy'])


class CatchupTests(unittest.TestCase):
    def setUp(self):
        use_dir(Path(tempfile.mkdtemp(dir=TMP)))
        store.init()

    def _item(self, db, uid, title, score=5):
        now = time.time()
        iid = store.insert_item(db, dict(source='wallstcn', uid=uid, fp=uid, title=title, body='', url='https://e.com/' + uid,
                                         market='stock', tier='B', published=now - 60, fetched=now, matched='英伟达',
                                         dup_of=None, baseline=0))
        db.execute('UPDATE items SET score=? WHERE id=?', (score, iid))
        return dict(id=iid, title=title, score=score, published=now - 60, source='wallstcn', matched='英伟达')

    def test_merge_after_wake(self):
        eng = engine.Engine({'RADAR_DRY_RUN': '0'}, client=None, sources=[])
        with store.opened() as db:
            titles = ['英伟达发布新一代芯片', '特斯拉宣布召回十万辆车', '美联储意外降息五十个基点', '比特币跌破八万美元']
            items = [self._item(db, f'u{i}', t) for i, t in enumerate(titles)]
        sent = []

        async def fake_text(client, env, title, body, path, channels, priority=3, tag=''):
            sent.append((title, body, tag))
            return {'webpush': True}

        async def fake_push(*a, **k):
            raise AssertionError('睡醒窗口里不该一条条推')

        async def ok_check(it, now):
            return True

        eng.passes_check = ok_check
        eng.catchup_until = time.time() + 60
        with mock.patch.object(notify, 'push_text', fake_text), mock.patch.object(notify, 'push', fake_push), \
                mock.patch.object(engine.digest, 'push_moment', return_value='open'):
            asyncio.run(eng.maybe_push(items, {it['id']: {} for it in items}))
            self.assertEqual(len(eng.catchup), 4)
            asyncio.run(eng.flush_catchup())
        self.assertEqual(len(sent), 1)
        self.assertIn('4 条', sent[0][0])
        self.assertIn('还有 1 条', sent[0][1])
        with store.opened() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM items WHERE pushed IS NOT NULL').fetchone()[0], 4)


class MoveTests(unittest.TestCase):
    def test_export_import_roundtrip(self):
        src = Path(tempfile.mkdtemp(dir=TMP))
        use_dir(src)
        store.init()
        (src / 'ntfy_topic').write_text('topic123')
        (src / 'web_token').write_text('secret-token')
        with store.opened() as db:
            db.execute('INSERT INTO push_subs VALUES(?,?,?)', ('https://push/1', '{}', time.time()))
            store.set_setting(db, 'push_threshold', 5)
        pack = str(Path(TMP) / 'move.tar.gz')
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main.export_data(pack), 0)
        self.assertEqual(os.stat(pack).st_mode & 0o777, 0o600)

        dst = Path(tempfile.mkdtemp(dir=TMP))
        use_dir(dst)
        store.init()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main.import_data(pack), 0)
        self.assertEqual((dst / 'ntfy_topic').read_text(), 'topic123')
        self.assertFalse((dst / 'web_token').exists())   # 口令不跟着走
        with store.opened() as db:
            self.assertEqual(store.get_settings(db)['push_threshold'], 5)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM push_subs').fetchone()[0], 0)
        self.assertTrue(any((dst / 'backups').iterdir()))   # 原库挪进备份，没删

    def test_import_rejects_bad_paths(self):
        import tarfile
        bad = Path(TMP) / 'bad.tar.gz'
        with tarfile.open(bad, 'w:gz') as tar:
            data = b'x'
            info = tarfile.TarInfo('../evil')
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        use_dir(Path(tempfile.mkdtemp(dir=TMP)))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main.import_data(str(bad)), 2)


if __name__ == '__main__':
    unittest.main()
