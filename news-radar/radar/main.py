"""Tidings 入口。

  python -m radar run            常驻运行：抓取 + 打分 + 推送
  python -m radar probe          每个源抓一次，打印条数和前 3 条标题（不入库、不推送），用来检查哪些源能用
  python -m radar test-push      发一条测试推送到所有渠道
  python -m radar ntfy-topic     显示 ntfy 订阅地址（手机 ntfy App 里订阅它）
  python -m radar web            手机网页后端（默认 127.0.0.1:8790，由 tailscale serve 转成 HTTPS）
  python -m radar web-url        显示手机网页的登录链接（带口令，别外传）
  python -m radar login-code     给一个 6 位一次性登录码（10 分钟有效，用一次就失效），在手机登录页手打
  python -m radar login-qr       显示扫码登录二维码（10 分钟有效，用一次就失效）；--json 给 Deck 用
  python -m radar mem-approve ID 在本机直接批准 Mac 的记忆同步配对（同一台 Mac 装 Deck 和 Tidings 时，Deck 自动调用；不用去手机点）
  python -m radar export 文件    把收藏、关注、少推规则、设置、记忆打包，搬到另一台机器（不含登录口令）
  python -m radar import 文件    在新机器上导入（先停服务；原数据先备份到 backups/，不删除）
  python -m radar demo           用假数据起一个本地网页（只用于前端调试；RADAR_DATA 必须是空目录）
"""
import asyncio
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

import httpx

from . import config, notify, store
from .engine import Engine
from .sources import build_sources, run_source


def web_url(tok: str) -> str:
    """https://<MagicDNS 名>:8443/login?t=口令（tailscale serve 的地址）；取不到时给本机地址。"""
    import json
    import subprocess
    port = os.environ.get('RADAR_WEB_PUBLIC_PORT', '8443')
    try:
        out = subprocess.run(['tailscale', 'status', '--json'], capture_output=True, text=True, timeout=10).stdout
        name = (json.loads(out).get('Self') or {}).get('DNSName', '').rstrip('.')
        if name:
            return f'https://{name}:{port}/login?t={tok}'
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return f'http://127.0.0.1:{os.environ.get("RADAR_WEB_PORT", "8790")}/login?t={tok}'


def login_qr(as_json: bool) -> int:
    """扫码登录：二维码里是 https://<地址>/login?t=<一次性票>。没装 segno 时只给链接。"""
    import json
    from . import web
    base = notify.web_base(config.settings())
    tk = web.new_ticket()
    url = f'{base}/login?t={tk}' if base else ''
    svg = ''
    try:
        import segno
        qr = segno.make(url or 'about:blank', error='m')
    except ImportError:
        qr = None
    if as_json:
        if qr is not None and url:
            import io
            buf = io.BytesIO()
            qr.save(buf, kind='svg', scale=6, border=2, dark='#111', light=None, xmldecl=False, svgns=True)
            svg = buf.getvalue().decode()
        print(json.dumps({'ok': bool(url), 'url': url, 'expires': int(time.time()) + web.TICKET_TTL, 'svg': svg,
                          'reason': '' if url else 'no_https'}, ensure_ascii=False))
        return 0 if url else 3
    if not url:
        print('还没有手机能打开的 HTTPS 地址：先装好 Tailscale 并运行 tailscale serve（见 README），'
              '或在 runtime/radar/.env 里设 RADAR_WEB_PUBLIC_URL。')
        return 3
    if qr is not None:
        qr.terminal(compact=True)
    print('用 iPhone 相机扫上面的二维码，Safari 打开就已登录（10 分钟内有效，只能用一次）。')
    print('扫不了时手机打开这个链接：', url)
    return 0


# 搬家只带这些：数据库（收藏/关注/少推/设置/记忆/聊天）+ ntfy 主题（手机 ntfy 订阅不用改）+ 收藏配图。
# 不带登录口令、登录码、网页推送密钥：换了机器网址就变了，手机要重新扫码、重新开通知。
EXPORT_FILES = ('ntfy_topic',)


def export_data(dest: str) -> int:
    import tarfile
    import tempfile
    store.init()
    out = os.path.abspath(dest)
    with tempfile.TemporaryDirectory() as tmp:
        snap = os.path.join(tmp, 'radar.db')
        with store.opened() as db:
            db.execute('VACUUM INTO ?', (snap,))   # 运行中也是一致的副本
        old = os.umask(0o077)
        try:
            with tarfile.open(out, 'w:gz') as tar:
                tar.add(snap, arcname='tidings/radar.db')
                for name in EXPORT_FILES:
                    f = config.DATA / name
                    if f.is_file():
                        tar.add(f, arcname=f'tidings/{name}')
                img = config.DATA / 'img'
                if img.is_dir():
                    tar.add(img, arcname='tidings/img')
        finally:
            os.umask(old)
    os.chmod(out, 0o600)
    print(f'已导出到 {out}（里面有你的收藏和聊天，别外传）。在新机器上：python -m radar import {os.path.basename(out)}')
    return 0


def import_data(src: str) -> int:
    import shutil
    import tarfile
    if (config.DATA / 'heartbeat').exists() and time.time() - (config.DATA / 'heartbeat').stat().st_mtime < 180:
        print('Tidings 服务好像还在跑，先停掉它再导入。Linux：systemctl --user stop tidings tidings-web；'
              'Mac：launchctl bootout gui/$(id -u)/com.deckfamily.tidings 和 com.deckfamily.tidings-web（或在 Deck 设置 → Tidings 里点「停用」）。')
        return 2
    with tarfile.open(src, 'r:gz') as tar:
        members = []
        for m in tar.getmembers():
            name = m.name
            ok = (m.isfile() or m.isdir()) and name.startswith('tidings/') and '..' not in name.split('/') \
                and not os.path.isabs(name)
            if not ok:
                print(f'压缩包里有不认识的内容（{name[:60]}），停止导入。')
                return 2
            members.append(m)
        if not any(m.name == 'tidings/radar.db' for m in members):
            print('这不是 Tidings 的导出文件（缺 radar.db）。')
            return 2
        config.DATA.mkdir(parents=True, exist_ok=True)
        bk = config.DATA / 'backups' / f'before-import-{time.strftime("%Y%m%d-%H%M%S")}'
        bk.mkdir(parents=True, exist_ok=True)
        os.chmod(bk.parent, 0o700)
        for name in ('radar.db', 'radar.db-wal', 'radar.db-shm') + EXPORT_FILES:
            f = config.DATA / name
            if f.exists():
                shutil.move(str(f), str(bk / name))   # 原数据只挪进备份，不删
        for m in members:
            rel = m.name[len('tidings/'):]
            if not rel:
                continue
            target = config.DATA / rel
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as fsrc, open(target, 'wb') as fdst:
                shutil.copyfileobj(fsrc, fdst)
            os.chmod(target, 0o600)
    store.init()
    with store.opened() as db:
        db.execute('DELETE FROM push_subs')   # 旧网址的网页推送订阅在新机器上用不了，手机重新开一次通知
    print(f'导入好了（原来的数据在 {bk}）。启动服务后用 python -m radar login-qr 让手机重新扫码，再在手机上点一次「开启通知」。')
    return 0


def setup_logging(name: str = 'app') -> None:
    config.LOGS.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter('%(asctime)s %(levelname)s %(message)s')
    log = logging.getLogger('radar')
    log.setLevel(logging.INFO)
    err = 'error.log' if name == 'app' else f'{name}-error.log'
    for path, level in ((config.LOGS / f'{name}.log', logging.INFO), (config.LOGS / err, logging.WARNING)):
        h = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8')
        h.setLevel(level)
        h.setFormatter(fmt)
        log.addHandler(h)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    log.addHandler(console)
    logging.getLogger('httpx').setLevel(logging.WARNING)   # httpx 会把带 Token 的 URL 写进日志


async def probe() -> int:
    env = config.settings()
    store.init()
    with store.opened() as db:
        watch = store.watchlist(db)
    async with httpx.AsyncClient() as client:
        for src in build_sources(env):
            t = time.time()
            try:
                items = await run_source(client, src, watch)
                print(f'✅ {src.name:14} {len(items):3} 条  {time.time() - t:4.1f}s')
                for it in items[:3]:
                    age = (time.time() - it['published']) / 60
                    print(f'     - [{age:5.0f} 分钟前] {it["title"][:70]}')
            except Exception as e:
                print(f'❌ {src.name:14} {type(e).__name__}: {str(e)[:80]}')
    return 0


async def test_push() -> int:
    env = config.settings()
    store.init()
    it = notify.preview_item()
    async with httpx.AsyncClient() as client:
        res = await notify.push(client, env, it, ['ntfy', 'webpush'])
    print(res)
    return 0


async def run() -> int:
    env = config.settings()
    store.init()
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=20)) as client:
        await Engine(env, client).run()
    return 0


def main(argv: list) -> int:
    cmd = argv[1] if len(argv) > 1 else 'run'
    setup_logging('app') if cmd == 'run' else None
    if cmd == 'run':
        return asyncio.run(run())
    if cmd == 'probe':
        return asyncio.run(probe())
    if cmd == 'test-push':
        return asyncio.run(test_push())
    if cmd == 'web':
        setup_logging('web')
        from . import web
        web.serve()
        return 0
    if cmd in ('web-url', 'login-code'):
        from . import web
        try:
            tok = web.token(create=False)   # 只读服务在用的口令，绝不另造一个
        except FileNotFoundError as e:
            print(f'找不到网页口令文件 {e}：先确认 news-radar-web 服务在跑（systemctl --user status news-radar-web）。')
            return 2
        if cmd == 'web-url':
            print(web_url(tok))
            print('数据目录：', config.DATA, file=sys.stderr)
        else:
            base = web_url(tok).split('/login')[0]
            print(f'登录码：{web.new_code()}（10 分钟内有效，只能用一次）')
            print(f'手机打开 {base}/ ，在登录页输入这 6 位数字。')
        return 0
    if cmd == 'login-qr':
        return login_qr('--json' in argv[2:])
    if cmd == 'mem-approve':
        dev = argv[2] if len(argv) > 2 else ''
        store.init()
        with store.opened() as db:
            n = db.execute('UPDATE devices SET approved=1 WHERE id=? AND approved=0', (dev,)).rowcount
        print('已批准' if n else '没有这个待批准的设备（10 分钟没批准会作废，重新配对一次）')
        return 0 if n else 2
    if cmd in ('export', 'import'):
        if len(argv) < 3:
            print(f'用法：python -m radar {cmd} 文件名.tar.gz')
            return 2
        return export_data(argv[2]) if cmd == 'export' else import_data(argv[2])
    if cmd == 'demo':
        from . import demo
        return demo.main()
    if cmd == 'ntfy-topic':
        server, topic = notify.ntfy_target(config.settings())
        print(f'{server}/{topic}')
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
