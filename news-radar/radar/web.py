"""Tidings 手机网页的后端（Python 标准库，不需要额外依赖）。接口见 news-radar/web/API.md。

- 默认只监听 127.0.0.1:8790，由 tailscale serve 转成 HTTPS（外网访问不到，只有同一 Tailscale 账号的设备能打开）；
- 口令 Cookie 登录（口令存 data/radar/web_token，权限 600），连续输错 10 次锁 10 分钟；
- POST 必须是 JSON 且带 X-Radar: 1（防跨站请求）；静态文件只从 news-radar/web/ 取，不列目录；
- 不记录请求 URL（登录链接里有口令），日志里不写消息内容和密钥。
"""
import hmac
import hashlib
import json
import logging
import mimetypes
import os
import re
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import assistant, config, digest, draft, hits, images, less, llm, macbridge, memory, notify, notion, store
from .sources import build_sources

log = logging.getLogger('radar')
WEB_DIR = Path(__file__).resolve().parents[1] / 'web'
COOKIE = 'radar'
MAX_BODY = 64 * 1024
AUDIO_BODY = 9 * 1024 * 1024
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
# 元 / 百万 token（DeepSeek 非高峰价，粗估；高峰 ×2）
# deepseek-flash 每百万 token 的人民币价（高峰/半价取中间，估算用）：缓存未命中、命中、输出
PRICE_IN, PRICE_HIT, PRICE_OUT = 1.5, 0.03, 6.0

_fails: list = []
_fail_lock = threading.Lock()
_heavy = threading.Semaphore(3)   # DeepSeek / Notion 这类慢请求最多同时 3 个


def token_path() -> Path:
    return Path(os.environ.get('RADAR_WEB_TOKEN_FILE') or config.DATA / 'web_token')


def token(create: bool = True) -> str:
    path = token_path()
    if not path.exists():
        if not create:
            raise FileNotFoundError(str(path))
        path.parent.mkdir(parents=True, exist_ok=True)
        old = os.umask(0o077)
        try:
            path.write_text(secrets.token_urlsafe(18))
        finally:
            os.umask(old)
    return path.read_text().strip()


def locked() -> bool:
    with _fail_lock:
        now = time.time()
        _fails[:] = [t for t in _fails if now - t < 600]
        return len(_fails) >= 10


def take_attempt() -> bool:
    """检查锁定和记一次尝试在同一把锁里做完：并发一大批请求也最多只有 10 次能试登录码。"""
    with _fail_lock:
        now = time.time()
        _fails[:] = [t for t in _fails if now - t < 600]
        if len(_fails) >= 10:
            return False
        _fails.append(now)
        return True


def note_fail() -> None:   # 测试和旧代码用
    with _fail_lock:
        _fails.append(time.time())


# ---------- 一次性登录码（6 位数字，10 分钟有效，用一次就失效；手机上手打比长口令方便） ----------
CODE_TTL = 600


def code_path() -> Path:
    return token_path().with_name('login_code')


def new_code() -> str:
    code = f'{secrets.randbelow(10 ** 6):06d}'
    path = code_path()
    old = os.umask(0o077)
    try:
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps({'h': hashlib.sha256(code.encode()).hexdigest(), 'exp': time.time() + CODE_TTL}))
        os.replace(tmp, path)
    finally:
        os.umask(old)
    return code


_code_lock = threading.Lock()


def use_code(given: str) -> bool:
    if not re.fullmatch(r'\d{6}', given or ''):
        return False
    with _code_lock:
        path = code_path()
        try:
            rec = json.loads(path.read_text())
        except (OSError, ValueError):
            return False
        if time.time() > float(rec.get('exp', 0)):
            path.unlink(missing_ok=True)
            return False
        if not hmac.compare_digest(hashlib.sha256(given.encode()).hexdigest(), str(rec.get('h', ''))):
            rec['bad'] = int(rec.get('bad', 0)) + 1
            if rec['bad'] >= 5:
                path.unlink(missing_ok=True)   # 猜错 5 次这个码就作废，要重新拿
            else:
                path.write_text(json.dumps(rec))
            return False
        path.unlink(missing_ok=True)   # 用一次就失效
        return True


# ---------- 扫码登录票（12-07）：二维码里放一张 10 分钟有效、只能用一次的长随机票，扫完就登录 ----------
TICKET_TTL = 600


def ticket_path() -> Path:
    return token_path().with_name('login_ticket')


def new_ticket() -> str:
    """生成一张新的扫码登录票（旧票作废）。票有 256 位随机，猜不中，所以不计入登录码的失败次数。"""
    tk = secrets.token_urlsafe(32)
    path = ticket_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    old = os.umask(0o077)
    try:
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps({'h': hashlib.sha256(tk.encode()).hexdigest(), 'exp': time.time() + TICKET_TTL}))
        os.replace(tmp, path)
    finally:
        os.umask(old)
    return tk


def use_ticket(given: str) -> bool:
    if not re.fullmatch(r'[A-Za-z0-9_-]{40,60}', given or ''):
        return False
    with _code_lock:
        path = ticket_path()
        try:
            rec = json.loads(path.read_text())
        except (OSError, ValueError):
            return False
        if time.time() > float(rec.get('exp', 0)):
            path.unlink(missing_ok=True)
            return False
        if not hmac.compare_digest(hashlib.sha256(given.encode()).hexdigest(), str(rec.get('h', ''))):
            return False
        path.unlink(missing_ok=True)   # 用一次就失效（截图被别人看到也只能晚一步）
        return True


def check_login(given: str) -> str:
    """'ok' / 'bad' / 'locked'。长口令（144 位随机）猜不中，不受锁定影响，这样别人乱试也锁不住主人；
    6 位登录码才计次数：10 分钟最多 10 次，一个码错 5 次作废。"""
    given = (given or '').strip()[:200]
    if not given:
        return 'bad'
    if hmac.compare_digest(given.encode(), token().encode()):
        return 'ok'
    if use_ticket(given):
        return 'ok'
    if not re.fullmatch(r'\d{6}', given):
        return 'bad'
    if not take_attempt():
        return 'locked'
    return 'ok' if use_code(given) else 'bad'


class ApiError(Exception):
    def __init__(self, msg: str, code: int = 400):
        super().__init__(msg)
        self.code = code


# ---------- 数据整理 ----------
_labels: dict = {}


def labels() -> dict:
    if not _labels:
        _labels.update({s.name: s.label for s in build_sources({})})
    return _labels


def split(v: str) -> list:
    return [x for x in (v or '').split(',') if x]


def item_out(r: dict, notion_links: dict = None) -> dict:
    late = int((r['pushed'] - r['published']) / 60) if r.get('pushed') and r['pushed'] - r['published'] > 45 * 60 else 0
    return {'id': r['id'], 'title': r['title'], 'summary': r['summary'], 'url': r['url'], 'source': r['source'],
            'source_label': labels().get(r['source'], r['source']), 'tier': r['tier'], 'market': r['market'],
            'score': r['score'], 'rumor': r['rumor'], 'tickers': split(r['tickers']), 'matched': split(r['matched']),
            'published': r['published'], 'fetched': r['fetched'], 'pushed': r['pushed'], 'confirms': r['confirms'],
            'reason': r['reason'], 'late_minutes': late, 'notion_url': (notion_links or {}).get(str(r['id']), ''),
            'image': f'/img/{r["image"]}' if r.get('image') else '', 'image_w': r.get('image_w') or 0,
            'image_h': r.get('image_h') or 0, 'saved': r.get('saved'), 'note': r.get('save_note') or '',
            'slim': bool(r.get('trimmed')), 'less': int(r.get('less') or 0)}


def feed(q: dict) -> dict:
    def arg(name, default=''):
        return (q.get(name) or [default])[0]
    try:
        min_score = max(0, min(5, int(arg('min', '0') or 0)))
        before = int(arg('before', '0') or 0) or None
        after = int(arg('after', '0') or 0) or None
        limit = max(1, min(100, int(arg('limit', '50') or 50)))
    except ValueError:
        raise ApiError('参数不对')
    market = arg('market') if arg('market') in ('stock', 'crypto', 'mixed') else ''
    text = arg('q').strip()[:40]
    sql = 'SELECT * FROM items WHERE dup_of IS NULL AND COALESCE(score, 0) >= ?'
    args: list = [min_score]
    if before:
        sql += ' AND id < ?'
        args.append(before)
    if after:   # 只要比 after 新的（实时刷新时补新条目）
        sql += ' AND id > ?'
        args.append(after)
    if market:
        sql += ' AND market = ?'
        args.append(market)
    if not text and not after:
        sql += ' AND less != -1'   # 「只是这一条不感兴趣」的从信息流里藏起来（搜索还能搜到）
    if arg('watched') == '1':
        sql += ' AND matched != ""'
    if arg('pushed') == '1':
        sql += ' AND pushed IS NOT NULL'
    if text:
        like = '%' + text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        sql += " AND (title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\' OR matched LIKE ? ESCAPE '\\' OR tickers LIKE ? ESCAPE '\\')"
        args += [like] * 4
    sql += ' ORDER BY id DESC LIMIT ?'
    args.append(limit + 1)
    with store.opened() as db:
        rows = [dict(r) for r in db.execute(sql, args)]
        more = len(rows) > limit
        rows = rows[:limit]
        links = store.saved_refs(db, 'notion', 'item', [r['id'] for r in rows])
    return {'items': [item_out(r, links) for r in rows], 'next_before': rows[-1]['id'] if more and rows else None}


# 网页推送只接受浏览器厂商的推送服务器（防止被拿来往内网地址发请求）
PUSH_HOST_RE = re.compile(r'^(web\.push\.apple\.com|fcm\.googleapis\.com|updates\.push\.services\.mozilla\.com|'
                          r'[a-z0-9.-]+\.notify\.windows\.com|android\.googleapis\.com)$')
PULSE_WINDOW = 300   # 只看最近 300 条的打分/推送/配图变化（走主键范围，很便宜）


def pulse() -> dict:
    """实时刷新用的“有没有变化”：前端可见时每几秒问一次，没变化就 304，不用拉整页。
    每块一个短版本号，哪块变了前端就只刷哪块。"""
    with store.opened() as db:
        top = db.execute('SELECT COALESCE(MAX(id), 0) FROM items').fetchone()[0]
        r = db.execute('SELECT COUNT(score), COUNT(pushed), COUNT(image), COUNT(saved), COALESCE(SUM(trimmed), 0) '
                       'FROM items WHERE id > ?', (top - PULSE_WINDOW,)).fetchone()
        saved_n = db.execute('SELECT COUNT(*), COALESCE(MAX(saved), 0) FROM items WHERE saved IS NOT NULL').fetchone()
        dig = db.execute('SELECT COALESCE(MAX(id), 0) FROM digests').fetchone()[0]
        chat = db.execute('SELECT COALESCE(MAX(id), 0) FROM chat').fetchone()[0]
        mac = db.execute('SELECT COALESCE(MAX(id), 0) FROM mac_events').fetchone()[0]
        aud = db.execute("SELECT COUNT(*) FROM digests WHERE audio != ''").fetchone()[0]
        lr = db.execute('SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(SUM(hits), 0) FROM less_rules').fetchone()
        hv = hits.version(db)
        # 设置/关注/静音/记忆/待批准设备：只在用户或 Mac 同步改动时变，心跳不算
        st = [db.execute('SELECT group_concat(k || "=" || v, ";") FROM (SELECT k, v FROM settings ORDER BY k)').fetchone()[0],
              db.execute('SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(SUM(length(symbols) + length(keywords)), 0) FROM watch').fetchone(),
              db.execute('SELECT COUNT(*), COALESCE(MAX(updated), 0) FROM memories WHERE deleted = 0').fetchone(),
              db.execute('SELECT COUNT(*), COALESCE(SUM(approved), 0) FROM devices').fetchone()]
    try:
        env_m = config.ENV_FILE.stat().st_mtime_ns   # Notion/Telegram 连接配置改了
    except OSError:
        env_m = 0
    status_v = hashlib.sha1(json.dumps([[tuple(x) if x is not None and not isinstance(x, str) else x for x in st], env_m, saved_n[0]]).encode()).hexdigest()[:12]
    feed_v = '%d.%d.%d.%d.%d.%d' % (top, r[0], r[1], r[2], r[3], r[4])
    return {'feed': feed_v, 'top': top, 'saved': '%d.%d' % (saved_n[0], int(saved_n[1])), 'digest': '%d.%d' % (dig, aud),
            'chat': chat, 'status': status_v, 'mac': mac, 'less': '%d.%d.%d' % tuple(lr), 'hits': hv}


def pulse_etag(p: dict) -> str:
    return '"' + hashlib.sha1(json.dumps(p, sort_keys=True).encode()).hexdigest()[:16] + '"'


def saved_list(q: dict) -> dict:
    def arg(name, default=''):
        return (q.get(name) or [default])[0]
    try:
        before = float(arg('before', '0') or 0)
        limit = max(1, min(100, int(arg('limit', '50') or 50)))
    except ValueError:
        raise ApiError('参数不对')
    sql, args = 'SELECT * FROM items WHERE saved IS NOT NULL', []
    if before:
        sql += ' AND saved < ?'
        args.append(before)
    text = arg('q').strip()[:40]
    if text:
        like = '%' + text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        sql += " AND (title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\' OR save_note LIKE ? ESCAPE '\\' OR tickers LIKE ? ESCAPE '\\')"
        args += [like] * 4
    sql += ' ORDER BY saved DESC LIMIT ?'
    args.append(limit + 1)
    with store.opened() as db:
        rows = [dict(r) for r in db.execute(sql, args)]
        more = len(rows) > limit
        rows = rows[:limit]
        links = store.saved_refs(db, 'notion', 'item', [r['id'] for r in rows])
    return {'items': [item_out(r, links) for r in rows], 'next_before': rows[-1]['saved'] if more and rows else None}


def item_detail(item_id: int) -> dict:
    with store.opened() as db:
        row = db.execute('SELECT * FROM items WHERE id=?', (item_id,)).fetchone()
        if not row:
            raise ApiError('找不到这条资讯', 404)
        dups = [{'title': r['title'], 'source_label': labels().get(r['source'], r['source']), 'url': r['url'],
                 'tier': r['tier'], 'published': r['published']}
                for r in db.execute('SELECT * FROM items WHERE dup_of=? ORDER BY id LIMIT 20', (item_id,))]
        links = store.saved_refs(db, 'notion', 'item', [item_id])
    return {'item': item_out(dict(row), links), 'dups': dups}


def digest_out(d: dict) -> dict:
    if not d:
        return {}
    with store.opened() as db:
        links = store.saved_refs(db, 'notion', 'digest', [d['id']])
    refs = {str(k): dict(v, source_label=labels().get(v['source'], v['source'])) for k, v in d['refs'].items()}
    return {'id': d['id'], 'title': d['title'], 'created': d['created'], 'n_items': d['n_items'], 'data': d['data'],
            'refs': refs, 'notion_url': links.get(str(d['id']), ''),
            'audio': f'/audio/{d["audio"]}' if d.get('audio') else '', 'audio_by': d.get('audio_by') or ''}


def today() -> dict:
    """「今天」页：今天的几期（早上三件事、午报、晚报）、节奏、Mac 消息。"""
    from datetime import datetime
    now_bj = datetime.now(llm.BJ)
    day = now_bj.strftime('%Y-%m-%d')
    with store.opened() as db:
        settings = store.get_settings(db)
        rows = [dict(r) for r in db.execute('SELECT id, slot, title, created FROM digests WHERE day=? ORDER BY id', (day,))]
        mac = macbridge.recent_events(db)
    slots = []
    for sl in settings.get('digest_slots') or []:
        got = next((r for r in reversed(rows) if r['slot'] == sl), None)
        slots.append({'slot': sl, 'name': '三件事' if digest.is_morning(sl) else digest.slot_name(sl),
                      'digest_id': got['id'] if got else None})
    latest = digest.get(rows[-1]['id']) if rows else digest.get()
    morning = next((r for r in rows if r['slot'] and digest.is_morning(r['slot'])), None)
    three = digest.get(morning['id']) if morning and (not latest or morning['id'] != latest['id']) else None
    return {'now': time.time(), 'day': day, 'moment': digest.push_moment(settings, now_bj),
            'quiet': settings.get('quiet') or [], 'calm': bool(settings.get('calm')),
            'slots': slots, 'digest': digest_out(latest) if latest else {},
            'three': digest_out(three) if three else None, 'mac': mac}


def status(env: dict) -> dict:
    now = time.time()
    try:
        heartbeat = float((config.DATA / 'heartbeat').read_text().strip())
    except (OSError, ValueError):
        heartbeat = 0
    srcs = build_sources(env)
    with store.opened() as db:
        state = {r['name']: dict(r) for r in db.execute('SELECT * FROM source_state')}
        usage = store.usage_today(db)
        settings = store.get_settings(db)
        watch = store.watchlist(db)
        day0 = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
        saved = {'count': db.execute('SELECT COUNT(*) FROM items WHERE saved IS NOT NULL').fetchone()[0]}
        mem = {'count': db.execute('SELECT COUNT(*) FROM memories WHERE deleted=0').fetchone()[0],
               'pending_devices': db.execute('SELECT COUNT(*) FROM devices WHERE approved=0').fetchone()[0],
               'devices': db.execute('SELECT COUNT(*) FROM devices WHERE approved=1').fetchone()[0]}
        today = {'items': db.execute('SELECT COUNT(*) FROM items WHERE fetched > ?', (day0,)).fetchone()[0],
                 'pushed': db.execute('SELECT COUNT(*) FROM items WHERE pushed > ?', (day0,)).fetchone()[0]}
    tin = sum(u['in'] for u in usage.values())
    tout = sum(u['out'] for u in usage.values())
    thit = sum(u.get('hit', 0) for u in usage.values())
    _pem, pub = notify.vapid_keys()
    server, topic = notify.ntfy_target(env)
    return {
        'now': now, 'dry_run': env.get('RADAR_DRY_RUN') == '1',
        'engine': {'ok': bool(heartbeat) and now - heartbeat < 180, 'heartbeat_age': int(now - heartbeat) if heartbeat else None},
        'sources': [{'name': s.name, 'label': s.label, 'tier': s.tier, 'enabled': s.enabled,
                     'ok_ago': int(now - state[s.name]['ok']) if state.get(s.name, {}).get('ok') else None,
                     'error': state.get(s.name, {}).get('err', ''), 'fails': state.get(s.name, {}).get('fails', 0),
                     'count': state.get(s.name, {}).get('count', 0)} for s in srcs],
        'usage': {'today_tokens': tin + tout, 'calls': sum(u['n'] for u in usage.values()), 'cache_hit_tokens': thit,
                  'cost_cny': round(((tin - thit) * PRICE_IN + thit * PRICE_HIT + tout * PRICE_OUT) / 1e6, 2),
                  'by_kind': usage},
        'settings': settings, 'watch': watch,
        'ntfy': {'subscribe_url': f'{server}/{topic}'},
        'webpush': {'available': bool(pub), 'public_key': pub},
        'notion': {'configured': notion.configured(env), 'title': env.get('RADAR_NOTION_TITLE', '')},
        'tg': {'configured': draft.tg_configured(env), 'bot': env.get('RADAR_DRAFT_TG_BOT', ''),
               'chat_title': env.get('RADAR_DRAFT_TG_CHAT_TITLE', '')},
        'today': today, 'memory': mem, 'saved': saved,
    }


# ---------- POST 处理 ----------
def heavy(fn):
    """慢请求限流：同时最多 3 个，排不上就提示稍后。"""
    def wrap(*a, **kw):
        if not _heavy.acquire(timeout=5):
            raise ApiError('正在处理别的请求，稍等再试', 429)
        try:
            return fn(*a, **kw)
        except llm.LLMError as e:
            raise ApiError(str(e), 502)
        except notion.NotionError as e:
            raise ApiError(str(e), 502)
        except draft.TGError as e:
            raise ApiError(str(e), 502)
        finally:
            _heavy.release()
    return wrap


def _int(v, name='id') -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ApiError(f'{name} 不对')


def _str(v, n: int) -> str:
    return str(v or '').strip()[:n]


def get_item_full(item_id: int) -> tuple:
    with store.opened() as db:
        row = db.execute('SELECT * FROM items WHERE id=?', (item_id,)).fetchone()
        if not row:
            raise ApiError('找不到这条资讯', 404)
        dups = [r['title'] for r in db.execute('SELECT title FROM items WHERE dup_of=? ORDER BY id LIMIT 8', (item_id,))]
    it = dict(row)
    return it, dups, labels().get(it['source'], it['source'])


@heavy
def do_draft(env: dict, body: dict) -> dict:
    style, extra = _str(body.get('style'), 10) or 'full', _str(body.get('extra'), 300)
    if body.get('digest_id'):
        d = digest.get(_int(body['digest_id']))
        if not d:
            raise ApiError('找不到这期日报', 404)
        return {'text': draft.make_from_digest(env, d, extra)}
    it, dups, label = get_item_full(_int(body.get('item_id')))
    return {'text': draft.make(env, it, dups, label, style, extra)}


@heavy
def do_tg_send(env: dict, body: dict) -> dict:
    mid = draft.tg_send(env, _str(body.get('text'), 4000))
    with store.opened() as db:
        store.mark_saved(db, 'telegram', 'item' if body.get('item_id') else 'text', _str(body.get('item_id'), 20), str(mid))
    log.info('tg_draft_sent message=%s', mid)
    return {'ok': True}


@heavy
def do_notion_save(env: dict, body: dict) -> dict:
    if body.get('item_id'):
        item_id = _int(body['item_id'])
        it, dups, label = get_item_full(item_id)
        url = notion.save(env, notion.from_item(it, dups, label))
        kind, ref = 'item', str(item_id)
    elif body.get('digest_id'):
        d = digest.get(_int(body['digest_id']))
        if not d:
            raise ApiError('找不到这期日报', 404)
        url = notion.save(env, notion.from_digest(d))
        kind, ref = 'digest', str(d['id'])
    else:
        title, text, link = _str(body.get('title'), 200), _str(body.get('text'), 8000), _str(body.get('url'), 1000)
        if not (title or text or link):
            raise ApiError('写点内容再存')
        if link and not link.startswith(('http://', 'https://')):
            raise ApiError('链接要以 http:// 或 https:// 开头')
        tickers = [_str(t, 20) for t in (body.get('tickers') or [])[:10] if isinstance(t, str)]
        url = notion.save(env, notion.from_note(title, text, link, tickers))
        kind, ref = 'note', ''
    with store.opened() as db:
        store.mark_saved(db, 'notion', kind, ref, url)
    return {'url': url}


@heavy
def do_config_notion(env: dict, body: dict) -> dict:
    tok = _str(body.get('token'), 200) or env.get('RADAR_NOTION_TOKEN', '')
    db_id = notion.parse_db_id(_str(body.get('db'), 500))
    if not tok:
        raise ApiError('请填 Notion 集成 Token')
    if not db_id:
        raise ApiError('数据库链接不对：在 Notion 里打开数据库，复制链接粘贴进来')
    test = dict(env, RADAR_NOTION_TOKEN=tok, RADAR_NOTION_DB=db_id)
    info = notion.check(test)
    config.save_env({'RADAR_NOTION_TOKEN': tok, 'RADAR_NOTION_DB': db_id, 'RADAR_NOTION_TITLE': re.sub(r'[\r\n\x00]', ' ', info['title'])[:80]})
    return {'ok': True, 'title': info['title'], 'columns': info['columns']}


@heavy
def do_config_tg(env: dict, body: dict) -> dict:
    tok = _str(body.get('token'), 100)
    me = draft.tg_me(tok)
    config.save_env({'RADAR_DRAFT_TG_TOKEN': tok, 'RADAR_DRAFT_TG_BOT': '@' + me['username'],
                     'RADAR_DRAFT_TG_CHAT': '', 'RADAR_DRAFT_TG_CHAT_TITLE': ''})
    return {'bot': '@' + me['username']}


@heavy
def do_tg_groups(env: dict) -> dict:
    if not env.get('RADAR_DRAFT_TG_TOKEN'):
        raise ApiError('先填机器人 Token')
    return {'groups': draft.tg_find_groups(env['RADAR_DRAFT_TG_TOKEN'])}


@heavy
def do_chat(env: dict, body: dict) -> dict:
    text = _str(body.get('text'), 1000)
    if not text:
        raise ApiError('说点什么吧')
    item_id, hit_id = body.get('item_id'), body.get('hit_id')
    return assistant.reply(env, text, _int(item_id) if item_id else 0, _int(hit_id) if hit_id else 0)


@heavy
def do_generate(env: dict) -> dict:
    return digest_out(digest.generate(env, manual=True))


def do_less_options(env: dict, body: dict) -> dict:
    try:
        with store.opened() as db:
            return less.options(db, env, _int(body.get('item_id')))
    except ValueError as e:
        raise ApiError(str(e), 404)


@heavy
def do_push_test(env: dict) -> dict:
    import asyncio

    import httpx

    async def go():
        it = notify.preview_item()
        with store.opened() as db:
            channels = store.get_settings(db)['channels']
        async with httpx.AsyncClient() as client:
            return await notify.push(client, dict(env, RADAR_DRY_RUN='0'), it, channels)
    return {'result': asyncio.run(go())}


@heavy
def do_hits_run(env: dict) -> dict:
    return {'run': hits.analyze(env, manual=True)}


def hits_post(env: dict, path: str, body: dict) -> dict:
    """爆款页的改动：机会卡反馈、客户群增删改、设置、手动分析。"""
    if path == '/api/hits/run':
        return do_hits_run(env)
    with store.opened() as db:
        try:
            if path == '/api/hits/card':
                return {'card': hits.card_action(db, _int(body.get('id')), _str(body.get('action'), 12),
                                                 _str(body.get('note'), 200))}
            if path == '/api/hits/segment':
                seg = body.get('segment')
                if not isinstance(seg, dict):
                    raise ApiError('缺客户群')
                return {'segment': hits.upsert_segment(db, seg), 'segments': hits.segments(db)}
            if path == '/api/hits/segment/remove':
                if len(hits.segments(db)) <= 1:
                    raise ApiError('至少留一个客户群')
                hits.remove_segment(db, _str(body.get('key'), 24))
                return {'segments': hits.segments(db)}
            if path == '/api/hits/settings':
                return {'changes': hits.set_settings(db, body), 'settings': hits.settings(db)}
        except KeyError as e:
            raise ApiError(str(e).strip("'"), 404)
        except ValueError as e:
            raise ApiError(str(e))
    raise ApiError('没有这个接口', 404)


def handle_post(path: str, body: dict) -> dict:
    env = config.settings()
    if path.startswith('/api/hits/'):
        return hits_post(env, path, body)
    if path == '/api/settings':
        with store.opened() as db:
            assistant.apply_settings(db, body)
            return {'settings': store.get_settings(db)}
    if path == '/api/watch':
        name = _str(body.get('name'), 30)
        if not name:
            raise ApiError('缺名字')
        kind = body.get('kind') if body.get('kind') in ('stock', 'crypto', 'other') else 'other'
        with store.opened() as db:
            store.add_watch(db, name, kind, [_str(s, 16) for s in body.get('symbols') or [] if isinstance(s, str)],
                            [_str(k, 40) for k in body.get('keywords') or [] if isinstance(k, str)])
            return {'watch': store.watchlist(db)}
    if path == '/api/watch/remove':
        with store.opened() as db:
            store.remove_watch(db, _str(body.get('name'), 30))
            return {'watch': store.watchlist(db)}
    if path == '/api/chat':
        return do_chat(env, body)
    if path == '/api/chat/clear':
        with store.opened() as db:
            db.execute('DELETE FROM chat')
        return {'ok': True}
    if path == '/api/digest/generate':
        return do_generate(env)
    if path == '/api/draft':
        return do_draft(env, body)
    if path == '/api/tg/send':
        return do_tg_send(env, body)
    if path == '/api/notion/save':
        return do_notion_save(env, body)
    if path == '/api/push/subscribe':
        sub = body.get('subscription') or {}
        endpoint = _str(sub.get('endpoint'), 1000)
        if not PUSH_HOST_RE.match(urlparse(endpoint).hostname or '') or not endpoint.startswith('https://') \
                or not isinstance(sub.get('keys'), dict):
            raise ApiError('订阅信息不对')
        with store.opened() as db:
            db.execute('INSERT OR REPLACE INTO push_subs VALUES(?,?,?)', (endpoint, json.dumps(sub), time.time()))
        return {'ok': True}
    if path == '/api/push/unsubscribe':
        with store.opened() as db:
            db.execute('DELETE FROM push_subs WHERE endpoint=?', (_str(body.get('endpoint'), 1000),))
        return {'ok': True}
    if path == '/api/push/test':
        return do_push_test(env)
    if path == '/api/config/notion':
        return do_config_notion(env, body)
    if path == '/api/config/tg':
        return do_config_tg(env, body)
    if path == '/api/config/tg/chat':
        chat_id = _str(body.get('id'), 30)
        if not re.fullmatch(r'-?\d{3,20}', chat_id):
            raise ApiError('群 ID 不对')
        config.save_env({'RADAR_DRAFT_TG_CHAT': chat_id, 'RADAR_DRAFT_TG_CHAT_TITLE': _str(body.get('title'), 60).replace('\n', ' ')})
        return {'ok': True}
    if path == '/api/save':
        item_id = _int(body.get('item_id'))
        with store.opened() as db:
            row = db.execute('SELECT trimmed FROM items WHERE id=?', (item_id,)).fetchone()
            if not row:
                raise ApiError('找不到这条资讯', 404)
            db.execute('UPDATE items SET saved=COALESCE(saved, ?), save_note=?, img_state=CASE WHEN image="" THEN 0 ELSE img_state END '
                       'WHERE id=?', (time.time(), _str(body.get('note'), 500), item_id))
        return {'item': item_detail(item_id)['item']}
    if path == '/api/unsave':
        with store.opened() as db:
            db.execute('UPDATE items SET saved=NULL WHERE id=?', (_int(body.get('item_id')),))
        return {'ok': True}
    if path == '/api/memories/save':
        with store.opened() as db:
            try:
                return {'memory': memory.save(db, _str(body.get('text'), 300), _str(body.get('kind'), 20))}
            except ValueError as e:
                raise ApiError(str(e))
    if path in ('/api/memories/update', '/api/memories/delete'):
        with store.opened() as db:
            try:
                if path.endswith('update'):
                    memory.update(db, _str(body.get('uid'), 32), _str(body.get('text'), 300))
                else:
                    memory.delete(db, _str(body.get('uid'), 32))
            except ValueError as e:
                raise ApiError(str(e), 404)
        return {'ok': True}
    if path in ('/api/devices/approve', '/api/devices/remove'):
        dev = _str(body.get('id'), 16)
        with store.opened() as db:
            if path.endswith('approve'):
                n = db.execute('UPDATE devices SET approved=1 WHERE id=?', (dev,)).rowcount
            else:
                n = db.execute('DELETE FROM devices WHERE id=?', (dev,)).rowcount
        if not n:
            raise ApiError('找不到这台设备', 404)
        return {'ok': True}
    if path == '/api/less/options':
        return do_less_options(env, body)
    if path == '/api/less/add':
        kind = body.get('kind')
        try:
            with store.opened() as db:
                r = less.add(db, kind, _str(body.get('value'), 400), _str(body.get('label'), 40),
                             _int(body.get('item_id')) if body.get('item_id') else 0)
        except ValueError as e:
            raise ApiError(str(e))
        return {'rule': {k: r.get(k) for k in ('id', 'kind', 'label', 'hits')}}
    if path == '/api/less/remove':
        try:
            with store.opened() as db:
                less.remove(db, _int(body.get('id')))
        except ValueError as e:
            raise ApiError(str(e), 404)
        return {'ok': True}
    if path == '/api/less/undo_item':
        with store.opened() as db:
            less.undo_item(db, _int(body.get('item_id')))
        return {'ok': True}
    if path == '/api/config/clear':
        what = body.get('what')
        if what == 'notion':
            config.save_env({'RADAR_NOTION_TOKEN': '', 'RADAR_NOTION_DB': '', 'RADAR_NOTION_TITLE': ''})
        elif what == 'tg':
            config.save_env({'RADAR_DRAFT_TG_TOKEN': '', 'RADAR_DRAFT_TG_BOT': '', 'RADAR_DRAFT_TG_CHAT': '',
                             'RADAR_DRAFT_TG_CHAT_TITLE': ''})
        else:
            raise ApiError('what 不对')
        return {'ok': True}
    raise ApiError('没有这个接口', 404)


def handle_get(path: str, q: dict) -> dict:
    env = config.settings()
    if path == '/api/status':
        return status(env)
    if path == '/api/feed':
        return feed(q)
    m = re.fullmatch(r'/api/item/(\d+)', path)
    if m:
        return item_detail(int(m.group(1)))
    if path == '/api/digest/latest':
        return digest_out(digest.get())
    m = re.fullmatch(r'/api/digest/(\d+)', path)
    if m:
        d = digest.get(int(m.group(1)))
        if not d:
            raise ApiError('找不到这期日报', 404)
        return digest_out(d)
    if path == '/api/saved':
        return saved_list(q)
    if path == '/api/today':
        return today()
    if path == '/api/less':
        with store.opened() as db:
            return {'rules': [{k: r[k] for k in ('id', 'kind', 'label', 'hits', 'created', 'last_hit')}
                              for r in less.rules(db)]}
    if path == '/api/digests':
        return {'items': digest.history()}
    if path == '/api/hits':
        view = (q.get('view') or [''])[0]
        with store.opened() as db:
            return hits.overview(db, _str((q.get('seg') or [''])[0], 24), view if view in ('saved', 'follow') else '')
    if path == '/api/chat':
        return {'messages': assistant.history()}
    if path == '/api/config/tg/groups':
        return do_tg_groups(env)
    if path == '/api/memories':
        with store.opened() as db:
            return {'memories': memory.active(db), 'devices': memory.devices(db)}
    raise ApiError('没有这个接口', 404)


# ---------- 记忆同步（Mac 上的同步小程序用，令牌认证，不用 Cookie） ----------
def sync_device(headers):
    auth = headers.get('Authorization', '')
    tok = auth[7:].strip() if auth.startswith('Bearer ') else ''
    with store.opened() as db:
        dev = memory.device_for(db, tok)
    if not dev:
        raise ApiError('设备没配对', 401)
    if not dev['approved']:
        raise ApiError('等待在手机上批准', 403)
    return dev


def mem_get(headers, q: dict) -> dict:
    sync_device(headers)
    return _mem_changes(q)


def bridge_get(path: str, headers, q: dict) -> dict:
    """Mac（Deck）拉手机收藏和口播任务。"""
    sync_device(headers)
    with store.opened() as db:
        if path == '/api/mem/saved':
            try:
                since = float((q.get('since') or ['0'])[0] or 0)
            except ValueError:
                raise ApiError('since 不对')
            return {'now': time.time(), 'items': macbridge.saved_since(db, since), 'ids': macbridge.saved_ids(db)}
        if path == '/api/mem/tasks':
            return {'audio': macbridge.audio_tasks(db)}
    raise ApiError('没有这个接口', 404)


def _push_mac_event(ev: dict, channels: list) -> None:
    import asyncio

    import httpx

    async def go():
        async with httpx.AsyncClient() as client:
            await notify.push_text(client, config.settings(), ('✅ ' if ev['kind'] == 'agent_done' else '⚠️ ') + ev['title'],
                                   ev['body'] or '详情在 Deck 上看', '/#today', channels,
                                   priority=4 if ev['kind'] == 'disk_low' else 3, tag='mac_' + ev['kind'])
    try:
        asyncio.run(go())
    except Exception as e:
        log.warning('mac_push_error error=%s', type(e).__name__)


def _mem_changes(q: dict) -> dict:
    try:
        since = float((q.get('since') or ['0'])[0] or 0)
    except ValueError:
        raise ApiError('since 不对')
    with store.opened() as db:
        return {'now': time.time(), 'items': memory.changes(db, since)}


def mem_post(path: str, headers, body: dict) -> dict:
    if path == '/api/mem/pair':
        with store.opened() as db:
            try:
                dev = memory.request_pair(db, _str(body.get('name'), 40), _str(body.get('token_hash'), 64))
            except ValueError as e:
                raise ApiError(str(e), 429)
        log.info('mem_pair_request device=%s', dev)
        return {'device': dev, 'note': '请在手机网页“我的 → 记忆同步”里点允许'}
    dev = sync_device(headers)
    if path == '/api/mem/loginqr':
        # 12-07：已配对的 Mac（Deck 设置 → Tidings）要一张扫码登录票，给新手机/换手机用。只有手机上点过「允许」的设备才能要
        base = notify.web_base(config.settings())
        if not base:
            raise ApiError('这台 Tidings 还没有手机能打开的 HTTPS 地址（先开 tailscale serve）', 409)
        log.info('mem_loginqr device=%s', dev['id'])
        return {'url': f'{base}/login?t={new_ticket()}', 'expires': int(time.time()) + TICKET_TTL}
    if path == '/api/mem/event':
        try:
            with store.opened() as db:
                res = macbridge.record_event(db, dev['id'], body)
        except ValueError as e:
            raise ApiError(str(e))
        if res['push']:   # 推送放后台，不拖慢 Mac 的同步小程序
            threading.Thread(target=_push_mac_event, args=(res['event'], res['channels']), daemon=True).start()
        return {'ok': True, 'pushed': res['push'], 'note': res.get('note', '')}
    if path == '/api/mem/audio':
        try:
            with store.opened() as db:
                name = macbridge.save_audio(db, body)
        except ValueError as e:
            raise ApiError(str(e))
        return {'ok': True, 'audio': name}
    items = body.get('items') or []
    if not isinstance(items, list):
        raise ApiError('items 不对')
    with store.opened() as db:
        n = memory.apply(db, items, 'mac:' + dev['id'])
    return {'applied': n, 'now': time.time()}


# ---------- HTTP ----------
class Handler(BaseHTTPRequestHandler):
    timeout = 20   # 慢吞吞不发完请求的连接 20 秒后断开（防 slowloris 占满线程）
    server_version = 'news-radar'
    sys_version = ''
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):   # 不记录 URL（登录链接里有口令）
        pass

    def authed(self) -> bool:
        cookie = SimpleCookie(self.headers.get('Cookie', ''))
        value = cookie[COOKIE].value if COOKIE in cookie else ''
        return bool(value) and hmac.compare_digest(value, token())

    def secure(self) -> bool:
        # tailscale serve 转发时带 X-Forwarded-Proto；直接 http 访问（本机调试）不能加 Secure，否则 Cookie 存不住
        return self.headers.get('X-Forwarded-Proto', '') == 'https' or os.environ.get('RADAR_WEB_SECURE') == '1'

    def cookie_header(self) -> str:
        return (f'{COOKIE}={token()}; Max-Age={180 * 86400}; Path=/; HttpOnly; SameSite=Strict'
                + ('; Secure' if self.secure() else ''))

    def send(self, code: int, data: bytes, ctype: str, headers: dict = None, cache: str = 'no-store') -> None:
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', CSP)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def json(self, code: int, obj, headers: dict = None) -> None:
        self.send(code, json.dumps(obj, ensure_ascii=False, default=str).encode(), 'application/json; charset=utf-8', headers)

    def static(self, path: str) -> None:
        rel = 'index.html' if path in ('/', '') else path.lstrip('/')
        target = (WEB_DIR / rel).resolve()
        if WEB_DIR.resolve() not in target.parents or not target.is_file() or target.name.startswith('.') \
                or target.suffix == '.md':
            if '.' not in rel.rsplit('/', 1)[-1]:   # 前端路由（如 /digest）回到首页
                target = WEB_DIR / 'index.html'
                if not target.is_file():
                    return self.send(404, '网页文件还没装好'.encode(), 'text/plain; charset=utf-8')
            else:
                return self.send(404, b'not found', 'text/plain')
        ctype = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
        if target.suffix == '.webmanifest':
            ctype = 'application/manifest+json'
        if ctype.startswith('text/') or ctype in ('application/javascript', 'application/json', 'application/manifest+json'):
            ctype += '; charset=utf-8'
        extra = {'Service-Worker-Allowed': '/'} if target.name == 'sw.js' else {}
        # HTML 和 sw.js 不缓存（改了马上生效），其他静态文件短缓存，由 sw.js 管版本
        cache = 'no-cache' if target.suffix in ('.html', '.webmanifest') or target.name == 'sw.js' else 'max-age=300'
        self.send(200, target.read_bytes(), ctype, extra, cache)

    def image(self, name: str) -> None:
        if not self.authed():
            return self.send(401, b'', 'text/plain')
        if not images.NAME_RE.match(name):
            return self.send(404, b'', 'text/plain')
        path = images.img_dir() / name
        if not path.is_file():
            return self.send(404, b'', 'text/plain')
        ctype = {'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp', 'gif': 'image/gif'}[name.rsplit('.', 1)[1]]
        self.send(200, path.read_bytes(), ctype, cache='private, max-age=604800, immutable')

    def audio(self, name: str) -> None:
        """日报口播 m4a。iPhone 播放媒体一定会发 Range 请求，必须回 206，否则锁屏播放、拖动进度都不行。"""
        if not self.authed():
            return self.send(401, b'', 'text/plain')
        if not macbridge.AUDIO_NAME_RE.match(name):
            return self.send(404, b'', 'text/plain')
        path = macbridge.audio_dir() / name
        if not path.is_file():
            return self.send(404, b'', 'text/plain')
        data = path.read_bytes()
        size = len(data)
        rng = re.fullmatch(r'bytes=(\d*)-(\d*)', self.headers.get('Range', '').strip())
        headers = {'Accept-Ranges': 'bytes'}
        cache = 'private, max-age=86400'
        if rng and (rng.group(1) or rng.group(2)):
            if rng.group(1):
                start = int(rng.group(1))
                end = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
            else:   # bytes=-500：最后 500 字节
                start, end = max(0, size - int(rng.group(2))), size - 1
            if start >= size or start > end:
                return self.send(416, b'', 'text/plain', {'Content-Range': f'bytes */{size}'})
            headers['Content-Range'] = f'bytes {start}-{end}/{size}'
            return self.send(206, data[start:end + 1], 'audio/mp4', headers, cache)
        return self.send(200, data, 'audio/mp4', headers, cache)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlparse(self.path)
        try:
            if url.path == '/login':
                # 失败时回到首页的玻璃登录页，并说清是锁定还是口令不对（不再给白底纯文字）
                given = parse_qs(url.query).get('t', [''])[0]
                res = check_login(given)
                if res == 'ok':
                    return self.send(303, b'', 'text/plain', {'Location': '/', 'Set-Cookie': self.cookie_header()})
                log.info('login_fail via=link len=%d res=%s', len(given), res)
                return self.send(303, b'', 'text/plain', {'Location': '/?auth=' + res})
            if url.path == '/api/mem/sync':
                return self.json(200, mem_get(self.headers, parse_qs(url.query)))
            if url.path in ('/api/mem/saved', '/api/mem/tasks'):
                return self.json(200, bridge_get(url.path, self.headers, parse_qs(url.query)))
            if url.path.startswith('/audio/'):
                return self.audio(url.path[7:])
            if url.path == '/api/pulse':
                if not self.authed():
                    return self.json(401, {'error': '请先登录'})
                p = pulse()
                tag = pulse_etag(p)
                if self.headers.get('If-None-Match') == tag:
                    return self.send(304, b'', 'application/json', {'ETag': tag})
                return self.json(200, p, {'ETag': tag})
            if url.path.startswith('/img/'):
                return self.image(url.path[5:])
            if url.path.startswith('/api/'):
                if not self.authed():
                    return self.json(401, {'error': '请先登录'})
                return self.json(200, handle_get(url.path, parse_qs(url.query)))
            return self.static(url.path)
        except ApiError as e:
            return self.json(e.code, {'error': str(e)})
        except Exception as e:
            log.exception('web_error path=%s', url.path.split('?')[0][:40])
            return self.json(500, {'error': f'服务出错：{type(e).__name__}'})

    def do_POST(self):
        url = urlparse(self.path)
        try:
            if self.headers.get('X-Radar') != '1' or 'application/json' not in self.headers.get('Content-Type', ''):
                return self.json(403, {'error': 'forbidden'})
            try:
                length = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                return self.json(400, {'error': '请求不对'})
            cap = AUDIO_BODY if url.path == '/api/mem/audio' else MAX_BODY   # 口播音频（base64）单独放宽
            if length < 0 or length > cap:   # 负数会让 read() 一直读到断开
                return self.json(413, {'error': '内容太长'})
            try:
                body = json.loads(self.rfile.read(length) or b'{}')
            except ValueError:
                return self.json(400, {'error': 'JSON 不对'})
            if not isinstance(body, dict):
                return self.json(400, {'error': 'JSON 不对'})
            if url.path == '/api/login':
                given = str(body.get('token') or '')
                res = check_login(given)
                if res == 'ok':
                    return self.json(200, {'ok': True}, {'Set-Cookie': self.cookie_header()})
                if res == 'locked':
                    return self.json(429, {'error': '登录码输错太多次，10 分钟后再试（用长口令链接不受影响）'})
                log.info('login_fail via=form len=%d', len(given.strip()))
                return self.json(403, {'error': '口令或登录码不对（登录码 10 分钟内有效、只能用一次）'})
            if url.path in ('/api/mem/pair', '/api/mem/sync', '/api/mem/event', '/api/mem/audio', '/api/mem/loginqr'):
                return self.json(200, mem_post(url.path, self.headers, body))
            if not self.authed():
                return self.json(401, {'error': '请先登录'})
            return self.json(200, handle_post(url.path, body))
        except ApiError as e:
            return self.json(e.code, {'error': str(e)})
        except Exception as e:
            log.exception('web_error path=%s', url.path[:40])
            return self.json(500, {'error': f'服务出错：{type(e).__name__}'})


def listen_addr() -> tuple:
    host = os.environ.get('RADAR_WEB_HOST', '127.0.0.1')
    port = int(os.environ.get('RADAR_WEB_PORT', '8790'))
    return host, port


class Server(ThreadingHTTPServer):
    """最多同时 32 个连接，多出来的直接关掉，线程和文件句柄不会被耗尽。"""
    daemon_threads = True
    request_queue_size = 64
    _slots = threading.BoundedSemaphore(32)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def serve() -> None:
    store.init()
    token()
    host, port = listen_addr()
    srv = Server((host, port), Handler)
    srv.daemon_threads = True
    log.info('web_listen host=%s port=%s', host, port)
    srv.serve_forever()
