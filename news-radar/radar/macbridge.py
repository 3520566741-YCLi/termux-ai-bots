"""Mac（Deck）⇄ Mini PC（Tidings）的分工通道，复用 Vesper 记忆同步的设备令牌（memsync 配对过的 Mac 才能用）。

三端分工（12-07）：
- 手机（Tidings 网页）：看和判断；
- Mini PC：24 小时抓取、打分、日报、推送，Mac 关机也独立撑住；
- Mac（Deck）：在 Mac 上做事；Mac 在线时顺手用本机算力（Vesper 的声音合成日报口播），不花 API。

这里管四件事：
1. Mac 上的重要事件（Agent 做完、磁盘快满）→ 推到手机。只收这两类，同一件事有冷却，每小时总数有上限，勿扰时段不推只记下；
2. 手机收藏 → Mac 拉去 Deck 的资讯页接着看；
3. 日报口播：Mac 拉还没有音频的日报稿，用 Vesper 的声音合成后传回来（m4a），手机锁屏也能听；
4. 网页「今天」页的 Mac 消息条。
"""
import base64
import logging
import re
import time
from datetime import datetime

from . import config, digest, llm, store

log = logging.getLogger('radar')

KINDS = {'agent_done': 'Agent 做完了', 'disk_low': '磁盘快满了'}
COOLDOWN = {'agent_done': 10 * 60, 'disk_low': 6 * 3600}   # 同一个 key 多久内只记一次
MAX_PER_HOUR = 6
KEEP_DAYS = 7
AUDIO_MAX = 6 * 1024 * 1024          # 一期口播 m4a 最多 6MB（3 分钟 64kbps 约 1.5MB）
AUDIO_WINDOW = 6 * 3600              # 只给 Mac 派最近 6 小时、还没有音频的日报
AUDIO_NAME_RE = re.compile(r'^d(\d{1,9})\.m4a$')


def audio_dir():
    d = config.DATA / 'audio'
    d.mkdir(parents=True, exist_ok=True)
    return d


def _s(v, n: int) -> str:
    return ' '.join(str(v or '').split())[:n]


def record_event(db, device: str, body: dict) -> dict:
    """存一条 Mac 事件，返回 {'event': ..., 'push': bool}。不认识的种类拒绝。"""
    kind = body.get('kind')
    if kind not in KINDS:
        raise ValueError('只收 agent_done / disk_low 两类事件')
    key = _s(body.get('key'), 80) or kind
    title = _s(body.get('title'), 60) or KINDS[kind]
    text = _s(body.get('body'), 160)
    now = time.time()
    last = db.execute('SELECT ts FROM mac_events WHERE kind=? AND key=? ORDER BY id DESC LIMIT 1', (kind, key)).fetchone()
    if last and now - last['ts'] < COOLDOWN[kind]:
        return {'event': None, 'push': False, 'note': '冷却中'}
    rid = db.execute('INSERT INTO mac_events(device, kind, key, title, body, ts) VALUES(?,?,?,?,?,?)',
                     (device, kind, key, title, text, now)).lastrowid
    db.execute('DELETE FROM mac_events WHERE ts < ?', (now - KEEP_DAYS * 86400,))
    settings = store.get_settings(db)
    recent = db.execute('SELECT COUNT(*) FROM mac_events WHERE pushed > ?', (now - 3600,)).fetchone()[0]
    push = (bool(settings.get('mac_push')) and recent < MAX_PER_HOUR
            and not digest.in_quiet(settings, datetime.now(llm.BJ))
            and now >= float(settings.get('mute_until') or 0))
    if push:
        db.execute('UPDATE mac_events SET pushed=? WHERE id=?', (now, rid))
    ev = dict(db.execute('SELECT * FROM mac_events WHERE id=?', (rid,)).fetchone())
    return {'event': ev, 'push': push, 'channels': list(settings['channels'])}


def recent_events(db, hours: int = 24, limit: int = 8) -> list:
    return [{'id': r['id'], 'kind': r['kind'], 'title': r['title'], 'body': r['body'], 'ts': r['ts'],
             'pushed': bool(r['pushed'])}
            for r in db.execute('SELECT * FROM mac_events WHERE ts > ? ORDER BY id DESC LIMIT ?',
                                (time.time() - hours * 3600, limit))]


def saved_since(db, since: float, limit: int = 100) -> list:
    """手机收藏（含取消收藏的标记由 Mac 端整体对比）：按收藏时间正序。"""
    from .web import labels
    lab = labels()
    rows = db.execute('SELECT id, title, summary, url, source, tickers, saved, save_note, published FROM items '
                      'WHERE saved IS NOT NULL AND saved > ? ORDER BY saved LIMIT ?', (since, limit))
    return [{'id': r['id'], 'title': r['title'], 'summary': r['summary'], 'url': r['url'],
             'source_label': lab.get(r['source'], r['source']), 'tickers': [t for t in r['tickers'].split(',') if t],
             'saved': r['saved'], 'note': r['save_note'], 'published': r['published']} for r in rows]


def saved_ids(db) -> list:
    return [r[0] for r in db.execute('SELECT id FROM items WHERE saved IS NOT NULL ORDER BY saved DESC LIMIT 500')]


def audio_tasks(db) -> list:
    rows = db.execute("SELECT id, title, data FROM digests WHERE audio='' AND created > ? ORDER BY id DESC LIMIT 2",
                      (time.time() - AUDIO_WINDOW,))
    out = []
    import json
    for r in rows:
        try:
            script = [str(x)[:120] for x in (json.loads(r['data']).get('script') or [])][:24]
        except ValueError:
            script = []
        if script:
            out.append({'digest_id': r['id'], 'title': r['title'], 'script': script})
    return out


def save_audio(db, body: dict, by: str = 'mac') -> str:
    try:
        did = int(body.get('digest_id'))
    except (TypeError, ValueError):
        raise ValueError('digest_id 不对')
    if not db.execute('SELECT 1 FROM digests WHERE id=?', (did,)).fetchone():
        raise ValueError('找不到这期日报')
    try:
        raw = base64.b64decode(str(body.get('data') or ''), validate=True)
    except ValueError:
        raise ValueError('音频不对')
    # m4a / mp4 容器：第 4~8 字节是 ftyp
    if not (1024 < len(raw) <= AUDIO_MAX) or raw[4:8] != b'ftyp':
        raise ValueError('音频不对（只收 m4a，最多 6MB）')
    name = f'd{did}.m4a'
    tmp = audio_dir() / (name + '.part')
    tmp.write_bytes(raw)
    tmp.replace(audio_dir() / name)
    db.execute('UPDATE digests SET audio=?, audio_by=? WHERE id=?', (name, by, did))
    log.info('digest_audio id=%s bytes=%s by=%s', did, len(raw), by)
    return name


def sweep_audio(db) -> int:
    """只留最近 20 期的音频。"""
    keep = {r[0] for r in db.execute("SELECT audio FROM digests WHERE audio != '' ORDER BY id DESC LIMIT 20")}
    n = 0
    for f in audio_dir().glob('d*.m4a'):
        if f.name not in keep:
            f.unlink(missing_ok=True)
            n += 1
    db.execute("UPDATE digests SET audio='' WHERE audio != '' AND audio NOT IN (%s)" % ','.join('?' * len(keep) or ['""']),
               list(keep)) if keep else None
    return n
