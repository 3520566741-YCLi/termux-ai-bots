"""「这类以后少推」：用户在手机上点了之后，真的影响之后的打分、推送和日报。

规则只降级不删除：命中的消息分数降一档（最低 1 分），不推送，日报里排到后面；5 分的大事永远不降（财报暴雷、CEO 变动照推）。
规则种类：
- ticker：某只股票/币的例行消息（value = 代码，如 TSLA；也认关注名，如 特斯拉）
- topic：某个话题（value = 关键词 JSON 列表，任一出现在标题/摘要里就算）
- source：某个来源的消息（value = 来源名，如 wallstcn）
- item：只是这一条不感兴趣（不改以后的筛选，信息流里藏起来）
撤回规则时，被它降过分的消息恢复原分。
"""
import json
import logging
import re
import time

from . import store

log = logging.getLogger('radar')
KINDS = ('ticker', 'topic', 'source', 'item')
MAX_RULES = 80
PROTECT_SCORE = 5        # 这个分数及以上永不降级
RETRO_WINDOW = 24 * 3600  # 新规则对最近 24 小时已经打过分的消息也生效

# 本机话题表（不调 DeepSeek，省钱）：点「少推」时用它认出这条属于哪类，认不出就不给话题选项。
TOPICS = [
    ('销量和交付数据', ['交付量', '交付', '销量', '周销量', '月销量', 'deliveries', 'registrations']),
    ('分析师评级和目标价', ['评级', '目标价', '上调至', '下调至', 'price target', 'upgrade', 'downgrade', 'reiterate']),
    ('高管和机构增减持', ['增持', '减持', '13F', '持仓', '抛售', 'stake', 'insider']),
    ('回购和分红', ['回购', '分红', '派息', 'buyback', 'dividend']),
    ('融资和发债', ['融资', '发债', '可转债', '定增', '配股', 'offering']),
    ('上币和下币', ['上线', '上币', '下架', '下币', 'listing', 'delist']),
    ('代币解锁', ['解锁', 'unlock']),
    ('ETF 资金流', ['资金流', '净流入', '净流出', 'inflow', 'outflow']),
    ('期权和异动', ['期权', '异动', '大单', 'options', 'unusual']),
    ('宏观数据', ['CPI', 'PPI', '非农', 'PMI', 'GDP', '初请', '零售销售', '失业率']),
    ('央行官员讲话', ['美联储', '官员', '讲话', '理事', 'Fed', 'Powell', '鲍威尔']),
    ('合作和订单', ['合作', '签约', '订单', '中标', 'partnership', 'contract']),
    ('新品和发布会', ['发布会', '新品', '推出', '发布', 'launch', 'unveil']),
    ('诉讼和监管调查', ['诉讼', '起诉', '调查', '罚款', 'lawsuit', 'probe', 'fine']),
    ('盘前盘后股价异动', ['盘前', '盘后', '收涨', '收跌', '涨超', '跌超', 'premarket', 'after hours']),
]


def _norm(s: str) -> str:
    return re.sub(r'\s+', ' ', str(s or '')).strip()


def rules(db) -> list:
    out = []
    for r in db.execute('SELECT * FROM less_rules ORDER BY id DESC'):
        d = dict(r)
        if d['kind'] == 'topic':
            try:
                d['keywords'] = json.loads(d['value'])
            except ValueError:
                d['keywords'] = []
        out.append(d)
    return out


def _match(rule: dict, it: dict) -> bool:
    kind, value = rule['kind'], rule['value']
    if kind == 'source':
        return it.get('source') == value
    if kind == 'ticker':
        ticks = [t.strip().upper() for t in (it.get('tickers') or '').split(',') if t.strip()]
        names = [m.strip() for m in (it.get('matched') or '').split(',') if m.strip()]
        return value.upper() in ticks or value in names
    if kind == 'topic':
        kws = rule.get('keywords')
        if kws is None:
            try:
                kws = json.loads(value)
            except ValueError:
                kws = []
        text = ((it.get('title') or '') + ' ' + (it.get('summary') or '')).lower()
        return any(k and k.lower() in text for k in kws)
    return False


def apply(db, items: list, results: dict) -> None:
    """打完分、写库前调用：命中规则的降一档并记下是哪条规则。results 是 {id: 打分结果}，原地改。"""
    rs = [r for r in rules(db) if r['kind'] != 'item']
    if not rs:
        return
    hits: dict = {}
    for it in items:
        res = results.get(it['id'])
        if not res or res.get('score') is None or res['score'] >= PROTECT_SCORE:
            continue
        probe = dict(it, **res)
        for r in rs:
            if _match(r, probe):
                res['score0'] = res['score']
                res['score'] = max(1, res['score'] - 1)
                res['less'] = r['id']
                hits[r['id']] = hits.get(r['id'], 0) + 1
                break
    now = time.time()
    for rid, n in hits.items():
        db.execute('UPDATE less_rules SET hits = hits + ?, last_hit = ? WHERE id = ?', (n, now, rid))


def _retro(db, rule: dict) -> int:
    """新规则对最近 24 小时已打分、没推送的消息也生效。"""
    rows = [dict(r) for r in db.execute(
        'SELECT id, source, tickers, matched, title, summary, score FROM items WHERE fetched > ? AND score IS NOT NULL '
        'AND score < ? AND less = 0 AND pushed IS NULL AND dup_of IS NULL', (time.time() - RETRO_WINDOW, PROTECT_SCORE))]
    n = 0
    for it in rows:
        if _match(rule, it):
            db.execute('UPDATE items SET score0 = score, score = MAX(1, score - 1), less = ? WHERE id = ?',
                       (rule['id'], it['id']))
            n += 1
    if n:
        db.execute('UPDATE less_rules SET hits = hits + ?, last_hit = ? WHERE id = ?', (n, time.time(), rule['id']))
    return n


def add(db, kind: str, value: str, label: str, item_id: int = 0) -> dict:
    if kind not in KINDS:
        raise ValueError('少推的种类不对')
    if kind == 'item':
        n = db.execute('UPDATE items SET less = -1 WHERE id = ?', (int(item_id),)).rowcount
        if not n:
            raise ValueError('找不到这条资讯')
        return {'id': 0, 'kind': 'item', 'label': '只是这一条', 'hits': 0}
    value = _norm(value)[:400]
    label = _norm(label)[:40]
    if not value or not label:
        raise ValueError('少推的内容是空的')
    if kind == 'topic':
        try:
            kws = [str(k).strip()[:20] for k in json.loads(value) if str(k).strip()][:8]
        except (ValueError, TypeError):
            raise ValueError('话题关键词不对')
        if not kws:
            raise ValueError('话题关键词是空的')
        value = json.dumps(kws, ensure_ascii=False)
    old = db.execute('SELECT id FROM less_rules WHERE kind = ? AND value = ?', (kind, value)).fetchone()
    if old:
        rid = old['id']
    else:
        if db.execute('SELECT COUNT(*) FROM less_rules').fetchone()[0] >= MAX_RULES:
            raise ValueError(f'少推清单最多 {MAX_RULES} 条，先撤回几条旧的')
        rid = db.execute('INSERT INTO less_rules(kind, value, label, created, hits, last_hit, item_id) '
                         'VALUES(?,?,?,?,0,0,?)', (kind, value, label, time.time(), int(item_id or 0))).lastrowid
    rule = next(r for r in rules(db) if r['id'] == rid)
    if item_id:   # 点的那一条本身也降级（5 分除外）
        db.execute('UPDATE items SET score0 = COALESCE(score0, score), score = MAX(1, score - 1), less = ? '
                   'WHERE id = ? AND less = 0 AND score IS NOT NULL AND score < ?', (rid, int(item_id), PROTECT_SCORE))
    _retro(db, rule)
    log.info('less_add kind=%s rule=%s', kind, rid)
    return next(r for r in rules(db) if r['id'] == rid)


def remove(db, rid: int) -> int:
    """撤回规则：被它降过分的消息恢复原分。"""
    n = db.execute('DELETE FROM less_rules WHERE id = ?', (int(rid),)).rowcount
    if not n:
        raise ValueError('找不到这条规则')
    db.execute('UPDATE items SET score = COALESCE(score0, score), score0 = NULL, less = 0 WHERE less = ?', (int(rid),))
    log.info('less_remove rule=%s', rid)
    return n


def undo_item(db, item_id: int) -> None:
    db.execute('UPDATE items SET less = 0 WHERE id = ? AND less = -1', (int(item_id),))


def options(db, env: dict, item_id: int) -> dict:
    """「以后少推哪种？」的选项：标的的例行消息、话题（DeepSeek 起名，失败就不给）、来源、只这一条。"""
    row = db.execute('SELECT * FROM items WHERE id = ?', (int(item_id),)).fetchone()
    if not row:
        raise ValueError('找不到这条资讯')
    it = dict(row)
    opts = []
    names = [m for m in (it['matched'] or '').split(',') if m]
    ticks = [t.strip().upper() for t in (it['tickers'] or '').split(',') if t.strip()]
    watch = {s: w['name'] for w in store.watchlist(db) for s in w['symbols']}
    seen = set()
    for t in ticks[:2]:
        name = watch.get(t, t)
        seen.add(name)
        opts.append({'kind': 'ticker', 'value': t, 'label': f'{name}的例行消息',
                     'hint': '小消息、例行数据少推；5 分的大事照推'})
    for n in names[:2]:
        if n not in seen:
            opts.append({'kind': 'ticker', 'value': n, 'label': f'{n}的例行消息',
                         'hint': '小消息、例行数据少推；5 分的大事照推'})
    topic = _topic(env, it)
    if topic:
        opts.append({'kind': 'topic', 'value': json.dumps(topic['keywords'], ensure_ascii=False),
                     'label': f'「{topic["name"]}」这类消息', 'hint': '不管哪家公司，比如 ' + '、'.join(topic['keywords'][:3])})
    from .web import labels   # 避免循环导入
    src = labels().get(it['source'], it['source'])
    opts.append({'kind': 'source', 'value': it['source'], 'label': f'来自「{src}」的消息', 'hint': '这个来源整体降一档'})
    opts.append({'kind': 'item', 'value': str(it['id']), 'label': '只是这一条不感兴趣', 'hint': '不改以后的筛选'})
    return {'options': opts, 'score': it['score'], 'protected': (it['score'] or 0) >= PROTECT_SCORE}


def _topic(env: dict, it: dict):
    """本机认话题：标题和摘要里命中话题表关键词最多的那一类。"""
    text = ((it.get('title') or '') + ' ' + (it.get('summary') or '')).lower()
    best, hits = None, []
    for name, kws in TOPICS:
        got = [k for k in kws if k.lower() in text]
        if len(got) > len(hits):
            best, hits = name, got
    return {'name': best, 'keywords': [k for k in dict(TOPICS)[best]]} if best else None


def digest_hint(db) -> str:
    """给日报编辑的一句提示：用户说过少推的。"""
    labels = [r['label'] for r in rules(db) if r['kind'] != 'item'][:12]
    return ('用户说过这些以后少推：' + '；'.join(labels) + '。标了“少推”的候选除非很重要，不要放进 top。') if labels else ''
