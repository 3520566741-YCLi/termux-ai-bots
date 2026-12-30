/* Tidings · 爆款页（12-30）
   给「做产品」用的雷达：按客户群收集前沿资讯，每天一次 DeepSeek 深度分析成
   - 机会卡：信号 → 为什么是机会 → 可以做什么（3D 打印 / 硬件 / 定制 / 服务）→ 怎么领先 → 风险 → 这周先做的一件小事
   - 灵感果实：欧美/海外的新品和卖点 → 放到新加坡怎么改 → 你的版本
   - 本周趋势（周日那次顺带写）+ 最新信号（本机初筛，不花 DeepSeek）
   客户群可在右上角「调整」里改；每张卡可以收藏 / 跟进 / 问 Vesper / 不感兴趣（下次分析会避开类似的）。
   接口：GET /api/hits、POST /api/hits/card|segment|segment/remove|settings|run（见 API.md「爆款」）。
   后端字段一律走 R.el 的文本节点，链接经 R.safeUrl。 */
'use strict';
(function (R) {
  const el = R.el;
  const arr = x => (Array.isArray(x) ? x : []);
  const str = x => (x == null ? '' : String(x));
  const safe = u => (u && String(u).trim() ? R.safeUrl(String(u).trim()) : '');
  const IDEA = { '3D打印': 'print', '硬件': 'hw', '定制': 'custom', '服务': 'service' };
  const SRC = {
    hits_hackaday: 'Hackaday', hits_hackster: 'Hackster', hits_cnx: 'CNX Software', hits_adafruit: 'Adafruit',
    hits_3dpi: '3D Printing Industry', hits_prusa: 'Prusa', hits_yanko: 'Yanko Design', hits_petapixel: 'PetaPixel',
    hits_producthunt: 'Product Hunt', hits_hn: 'Hacker News', hits_reddit: 'Reddit', hits_trends_sg: '新加坡热搜',
    hits_tsl: 'TheSmartLocal', hits_vulcan: 'Vulcan Post', hits_gnews_sg: 'Google 新闻',
  };

  let root, body, sub, chipsBox;
  let data = null, seg = '', view = '', loadSeq = 0, loadedAt = 0, visible = false, dirty = false;
  const run = { running: false, error: null };
  const openSrc = new Set();   // 展开了依据的卡

  // ---------- 加载 ----------
  async function load(opt) {
    const seq = ++loadSeq;
    if (!data) R.clear(body, R.skeletonCards(3));
    try {
      const q = new URLSearchParams();
      if (seg) q.set('seg', seg);
      if (view) q.set('view', view);
      const d = await R.api.get('/api/hits' + (q.toString() ? '?' + q : ''));
      if (seq !== loadSeq) return;
      data = d; loadedAt = Date.now(); dirty = false;
      render();
    } catch (e) {
      if (seq !== loadSeq) return;
      if (data && opt && opt.quiet) return;   // 后台刷新失败：保留现有页面
      R.clear(body, R.errorBlock(e, () => load()));
    }
  }

  // ---------- 小部件 ----------
  function meter(label, n, kind) {
    n = Math.max(1, Math.min(5, +n || 0));
    return el('span.ht-meter', { dataset: { k: kind }, 'aria-label': `${label} ${n} 分（满分 5）` },
      el('span.ht-meter-l', label),
      el('span.ht-dots', { 'aria-hidden': 'true' }, ...[1, 2, 3, 4, 5].map(i => el('i' + (i <= n ? '.on' : '')))));
  }
  function segName(k) {
    const s = data && arr(data.segments).find(x => x.key === k);
    return s ? s.name : '';
  }
  function ago(ts) { return ts ? R.ago(ts) : ''; }

  function sourcesBlock(c) {
    const list = arr(c.sources);
    if (!list.length) return null;
    const open = openSrc.has(c.id);
    const btn = el('button.ht-src-btn.press', { type: 'button', 'aria-expanded': open ? 'true' : 'false',
      onclick: () => { R.haptic(); open ? openSrc.delete(c.id) : openSrc.add(c.id); rerenderCard(c); } },
      R.icon('sources', 'xs'), `依据 ${list.length} 条`, R.icon('chev', 'xs ht-src-chev'));
    return el('div.ht-src', btn, open ? el('div.ht-src-list', ...list.map(s => {
      const u = safe(s.url);
      return el(u ? 'a.ht-src-row.press-row' : 'div.ht-src-row', u ? { href: u, target: '_blank', rel: 'noopener noreferrer' } : {},
        el('div.grow', el('div.ht-src-t', str(s.title)),
          el('div.ht-src-m', [SRC[s.source] || str(s.source), ago(s.published), s.confirms ? `另有 ${s.confirms} 个来源` : ''].filter(Boolean).join(' · '))),
        u ? R.icon('link', 'xs') : null);
    })) : null);
  }

  function actions(c) {
    const saved = !!c.saved, follow = c.state === 'follow';
    const act = (action, okText, undo) => async (e) => {
      const btn = e.currentTarget;
      R.haptic();
      try {
        const r = await R.busy(btn, R.api.post('/api/hits/card', { id: c.id, action }));
        Object.assign(c, r.card || {});
        if (action === 'dismiss') {
          data.cards = arr(data.cards).filter(x => x.id !== c.id);
          data.fruits = arr(data.fruits).filter(x => x.id !== c.id);
          render();
          R.toast('好，下次分析会避开类似的', 'ok', { action: '撤销', onAction: async () => {
            try { await R.api.post('/api/hits/card', { id: c.id, action: 'undismiss' }); load({ quiet: true }); } catch (er) { R.toast(er.message, 'err'); }
          } });
          return;
        }
        rerenderCard(c);
        if (okText) R.toast(okText, 'ok', undo ? { action: '撤销', onAction: () => R.api.post('/api/hits/card', { id: c.id, action: undo }).then(r2 => { Object.assign(c, r2.card || {}); rerenderCard(c); }).catch(er => R.toast(er.message, 'err')) } : undefined);
      } catch (er) { R.toast(er.message || '没成功，请再试一次', 'err'); }
    };
    return el('div.ht-acts',
      el('button.ht-act.press' + (saved ? '.on' : ''), { type: 'button', 'aria-pressed': saved ? 'true' : 'false',
        onclick: act(saved ? 'unsave' : 'save', saved ? '' : '已收藏，永久保留', saved ? '' : 'unsave') },
        R.icon('bookmark', 'sm'), el('span', saved ? '已收藏' : '收藏')),
      el('button.ht-act.press' + (follow ? '.on' : ''), { type: 'button', 'aria-pressed': follow ? 'true' : 'false',
        onclick: act(follow ? 'unfollow' : 'follow', follow ? '' : '加入跟进，以后分析会参考', follow ? '' : 'unfollow') },
        R.icon('flag', 'sm'), el('span', follow ? '跟进中' : '跟进')),
      el('button.ht-act.press', { type: 'button', onclick: () => { R.haptic(); R.askVesperHit && R.askVesperHit(c); } },
        R.icon('chat', 'sm'), el('span', '问 Vesper')),
      el('button.ht-act.press.ht-act-less', { type: 'button', 'aria-label': '不感兴趣', onclick: act('dismiss') },
        R.icon('less', 'sm'), el('span', '不感兴趣')));
  }

  function line(icon, label, text, cls) {
    if (!str(text).trim()) return null;
    return el('div.ht-line' + (cls ? '.' + cls : ''), el('span.ht-line-k', R.icon(icon, 'xs'), label), el('div.ht-line-v', str(text)));
  }

  // 他定的三条硬门槛：前沿 / 新加坡缺 / 做得出（旧卡没有就不显示）
  const GATE = [['fresh', '前沿'], ['gap', '新加坡缺'], ['doable', '做得出']];
  function gate(x) {
    const g = x && x.gate;
    if (!g || !GATE.some(([k]) => str(g[k]).trim())) return null;
    return el('div.ht-gate', { 'aria-label': '三条都满足' },
      ...GATE.map(([k, label]) => str(g[k]).trim() ? el('div.ht-gate-row',
        el('span.ht-gate-k', R.icon('check', 'xs'), label), el('span.ht-gate-v', str(g[k]))) : null));
  }

  function card(c) {
    const head = el('div.ht-head',
      c.seg_name || segName(c.seg) ? el('span.chip.tint', c.seg_name || segName(c.seg)) : null,
      c.window ? el('span.chip', R.icon('clock', 'xs'), '窗口 ' + str(c.window)) : null,
      el('span.grow'),
      c.pushed ? el('span.ht-pushed', { title: '推送过' }, R.icon('bell', 'xs')) : null);
    const ideas = arr(c.ideas).length ? el('div.ht-ideas', el('div.ht-sec', '可以做'),
      ...arr(c.ideas).map(i => el('div.ht-idea', el('span.ht-kind', { dataset: { k: IDEA[i.kind] || 'custom' } }, str(i.kind) || '定制'),
        el('span.ht-idea-t', str(i.text))))) : null;
    return el('article.card.ht-card', { dataset: { id: c.id } },
      head,
      el('h3.ht-title', str(c.title)),
      el('div.ht-meters', meter('潜力', c.potential, 'p'), meter('紧迫', c.urgency, 'u')),
      c.signal ? el('p.ht-signal', str(c.signal)) : null,
      c.why ? el('p.ht-why', el('b', '为什么是机会 '), str(c.why)) : null,
      gate(c),
      ideas,
      el('div.ht-lines',
        line('shield', '怎么领先', c.edge),
        line('warn', '要验证', c.risk),
        line('check', '这周先做', c.next, 'next')),
      sourcesBlock(c),
      actions(c));
  }

  function fruit(f) {
    return el('article.card.ht-fruit', { dataset: { id: f.id } },
      el('div.ht-head',
        el('span.ht-fruit-k', R.icon('bulb', 'xs'), '灵感果实'),
        f.seg_name || segName(f.seg) ? el('span.chip', f.seg_name || segName(f.seg)) : null),
      el('div.ht-fr-step', el('span.ht-fr-k', R.icon('globe', 'xs'), '借鉴'), el('div.ht-fr-v', el('b', str(f.from)),
        f.point ? el('span.ht-fr-p', str(f.point)) : null)),
      f.sg ? el('div.ht-fr-step', el('span.ht-fr-k', R.icon('pin', 'xs'), '新加坡化'), el('div.ht-fr-v', str(f.sg))) : null,
      gate(f),
      el('div.ht-fr-mine', el('span.ht-fr-k', R.icon('spark', 'xs'), '你的版本'), el('div.ht-fr-v', str(f.mine))),
      sourcesBlock(f),
      actions(f));
  }

  function rerenderCard(c) {
    const node = R.$(`[data-id="${c.id}"]`, body);
    if (node) node.replaceWith(c.kind === 'fruit' ? fruit(c) : card(c));
  }

  function weekBlock(w) {
    if (!w || !w.title) return null;
    return el('section.card.ht-week',
      el('div.ht-week-k', R.icon('trend', 'xs'), '本周趋势', el('span.ht-week-d', w.created ? R.md(w.created) : '')),
      el('h3.ht-week-h', str(w.title)),
      ...arr(w.trends).map(t => el('div.ht-trend', el('div.ht-trend-n', str(t.name)),
        t.evidence ? el('div.ht-trend-e', str(t.evidence)) : null,
        t.so ? el('div.ht-trend-s', '→ ' + str(t.so)) : null)),
      w.focus ? el('div.ht-focus', el('b', '下周重点 '), str(w.focus)) : null);
  }

  function signalRow(s) {
    const u = safe(s.url);
    const names = arr(s.segs).map(segName).filter(Boolean);
    return el(u ? 'a.row.press-row.ht-sig' : 'div.row.ht-sig', u ? { href: u, target: '_blank', rel: 'noopener noreferrer' } : {},
      el('div.grow',
        el('div.ht-sig-t', str(s.title)),
        el('div.sub', [SRC[s.source] || str(s.source), ago(s.published), names.join('、'),
          s.confirms ? `${s.confirms + 1} 个来源` : '', s.sent ? '已送分析' : ''].filter(Boolean).join(' · '))),
      el('span.ht-lscore', { 'aria-label': '本机初筛分 ' + s.lscore }, String(s.lscore)));
  }

  function runBanner() {
    if (run.running) return el('div.card.ht-banner', { role: 'status' }, el('span.spinner.show'),
      el('div.grow', el('b', '正在深度分析，大约 1 分钟'), el('div.sub', '可以先离开本页，好了会提示你。')));
    if (run.error) return el('div.card.ht-banner.is-err', { role: 'alert' }, R.icon('warn', 'sm'),
      el('div.grow', el('b', '这次没分析出来'), el('div.sub.break', run.error)),
      el('button.icon-btn.press', { 'aria-label': '关闭提示', onclick: () => { run.error = null; render(); } }, R.icon('close', 'xs')));
    return null;
  }

  // ---------- 渲染 ----------
  function setSub() {
    if (!sub || !data) return;
    const st = data.settings || {};
    const parts = [];
    if (st.hits_enabled === false) parts.push('已暂停');
    else parts.push('每天 ' + (st.hits_slot || '20:30') + ' 分析');
    const lr = data.last_run;
    if (lr) parts.push('上次 ' + R.md(lr.created) + ' ' + R.hm(lr.created));
    parts.push('今天新信号 ' + (data.signals_today || 0) + ' 条');
    R.clear(sub, el('span', parts.join(' · ')));
  }

  function renderChips() {
    const segs = arr(data && data.segments).filter(s => s.enabled);
    const counts = (data && data.counts) || {};
    const chip = (label, on, fn, extra) => el('button.ht-chip.press' + (on ? '.is-on' : ''), { type: 'button', 'aria-pressed': on ? 'true' : 'false', onclick: () => { R.haptic(); fn(); } }, label, extra || null);
    R.clear(chipsBox,
      chip('全部', !seg && !view, () => { seg = ''; view = ''; load(); }),
      ...segs.map(s => chip(s.name, seg === s.key && !view, () => { seg = s.key; view = ''; load(); })),
      el('span.ht-chip-sep', { 'aria-hidden': 'true' }),
      chip('收藏', view === 'saved', () => { view = 'saved'; seg = ''; load(); }, counts.saved ? el('span.ht-chip-n', String(counts.saved)) : null),
      chip('跟进', view === 'follow', () => { view = 'follow'; seg = ''; load(); }, counts.follow ? el('span.ht-chip-n', String(counts.follow)) : null));
  }

  function render() {
    if (!data) return;
    setSub(); renderChips();
    const cards = arr(data.cards), fruits = arr(data.fruits), signals = arr(data.signals);
    const kids = [el('div.ht-banner-slot', runBanner())];
    if (!view && !seg) kids.push(weekBlock(data.week));
    if (data.last_run && data.last_run.note && !view) kids.push(el('p.ht-note', R.icon('spark', 'xs'), str(data.last_run.note)));
    if (cards.length) {
      kids.push(el('h2.section-h', view === 'saved' ? '收藏的机会' : view === 'follow' ? '在跟进的' : '机会卡'));
      kids.push(el('div.stack', ...cards.map(card)));
    }
    if (fruits.length) {
      kids.push(el('h2.section-h', '灵感果实 · 借鉴海外，放到新加坡'));
      kids.push(el('div.stack', ...fruits.map(fruit)));
    }
    if (!cards.length && !fruits.length) {
      const st = data.settings || {};
      kids.push(R.stateBlock(view ? { icon: view === 'saved' ? 'bookmark' : 'flag', title: view === 'saved' ? '还没有收藏的机会' : '还没有在跟进的',
        text: '在机会卡上点「收藏」或「跟进」就会出现在这里。' }
        : { icon: 'bulb', title: data.last_run ? '这段时间没有够分量的机会' : '还没开始分析',
          text: data.last_run ? '宁缺毋滥，信号攒够了会出机会卡。下面是本机初筛到的最新信号。'
            : `每天 ${st.hits_slot || '20:30'} 自动分析一次。信号已经在攒了，也可以现在先分析一次。`,
          action: data.last_run ? null : { label: '现在分析一次', primary: true, onClick: runNow } }));
    }
    if (!view) {
      kids.push(el('h2.section-h', '最新信号 · 本机初筛，没花 DeepSeek'));
      kids.push(signals.length ? el('div.list', ...signals.slice(0, 15).map(signalRow))
        : el('p.section-f', '还没抓到信号。来源每 1~2 小时抓一次，刚装好要等一会。'));
    }
    kids.push(el('p.section-f.ht-foot', '机会卡由 DeepSeek 根据公开资讯分析，只是参考，数字和销量要自己去核实。'));
    R.clear(body, ...kids.filter(Boolean));
  }

  // ---------- 手动分析 ----------
  async function runNow() {
    if (run.running) return;
    if (!await R.confirm({ title: '现在分析一次？', text: '会调用一次 DeepSeek（约几分钱），每天最多手动 3 次。', ok: '分析' })) return;
    run.running = true; run.error = null; render();
    try {
      await R.api.post('/api/hits/run', {}, { timeout: 160000 });
      run.running = false;
      R.toast('分析好了', 'ok');
      if (!visible) R.toast('爆款分析好了', 'ok', { action: '去看', onAction: () => R.go('hits') });
      load({ quiet: true });
    } catch (e) {
      run.running = false; run.error = e.message || '没分析出来';
      render();
    }
  }

  // ---------- 调整：客户群 + 设置 ----------
  function openTune() {
    const st = (data && data.settings) || {};
    const segs = arr(data && data.segments);
    const segList = el('div.list');
    function drawSegs(list) {
      R.clear(segList, ...list.map(s => el('button.row.press-row', { type: 'button', onclick: () => editSeg(s) },
        el('div.grow', el('div.label', s.name + (s.enabled ? '' : '（停用）')),
          el('div.sub', [s.brief, `${arr(s.keywords).length} 个关键词 · ${arr(s.queries).length} 个搜索 · 每次最多 ${s.quota} 条`].filter(Boolean).join(' · '))),
        R.icon('chev', 'chev'))),
      el('button.row.press-row', { type: 'button', onclick: () => editSeg(null) },
        el('div.grow', el('div.label.ht-add', R.icon('plus', 'xs'), '加一个客户群'))));
    }
    drawSegs(segs);
    const toggle = (key, label, sub2) => {
      const sw = el('input.switch', { type: 'checkbox', checked: st[key] !== false, 'aria-label': label });
      sw.addEventListener('change', async () => {
        try { const r = await R.api.post('/api/hits/settings', { [key]: sw.checked }); Object.assign(st, r.settings || {}); R.toast((r.changes || [])[0] || '好了', 'ok'); setSub(); }
        catch (e) { sw.checked = !sw.checked; R.toast(e.message, 'err'); }
      });
      return el('label.row', el('div.grow', el('div.label', label), sub2 ? el('div.sub', sub2) : null), sw);
    };
    const slot = el('input.ht-time', { type: 'time', value: st.hits_slot || '20:30', 'aria-label': '每天分析时间' });
    slot.addEventListener('change', async () => {
      try { const r = await R.api.post('/api/hits/settings', { hits_slot: slot.value }); Object.assign(st, r.settings || {}); R.toast((r.changes || [])[0] || '好了', 'ok'); setSub(); }
      catch (e) { R.toast(e.message, 'err'); slot.value = st.hits_slot || '20:30'; }
    });
    const prof = el('textarea.ht-prof', { rows: 5, maxlength: 800, 'aria-label': '我的情况' }, str(st.hits_profile));
    const profSave = el('button.btn.sm.press', { type: 'button', onclick: async () => {
      try { await R.busy(profSave, R.api.post('/api/hits/settings', { hits_profile: prof.value })); R.toast('分析师记住了', 'ok'); st.hits_profile = prof.value; }
      catch (e) { R.toast(e.message, 'err'); }
    } }, '保存');
    const sh = R.sheet({ title: '调整爆款雷达', body: el('div',
      el('h3.section-h', '客户群（按这些人去找机会）'), segList,
      el('p.section-f', '关键词决定本机初筛留下什么；搜索词会去新加坡 Google 新闻里搜（可以用 site:网站）。'),
      el('h3.section-h', '分析和推送'),
      el('div.list',
        toggle('hits_enabled', '爆款雷达', '关掉就不抓也不分析'),
        el('label.row', el('div.grow', el('div.label', '每天分析时间'), el('div.sub', '新加坡时间；避开工作日 9–12、14–18 点 DeepSeek 半价')), slot),
        toggle('hits_push', '好机会推一条', '潜力和紧迫度都高才推，一天最多一条，勿扰时段不推'),
        el('button.row.press-row', { type: 'button', onclick: () => { sh.close(); runNow(); } },
          el('div.grow', el('div.label', '现在分析一次'), el('div.sub', '每天最多手动 3 次')), R.icon('chev', 'chev'))),
      el('h3.section-h', '我的情况（分析师按这个判断）'),
      el('div.card.ht-prof-card', prof, el('div.ht-prof-foot', el('span.sub', st.profile_default ? '现在用的是默认说明' : ''), profSave))) });
  }

  function editSeg(s) {
    const isNew = !s;
    s = s || { key: '', name: '', brief: '', needs: '', keywords: [], queries: [], quota: 6, enabled: true };
    const f = {
      name: el('input', { type: 'text', value: s.name, maxlength: 20, placeholder: '比如：露营玩家' }),
      brief: el('input', { type: 'text', value: s.brief, maxlength: 120, placeholder: '这群人是谁' }),
      needs: el('textarea', { rows: 2, maxlength: 160, placeholder: '他们要什么、要盯的方向' }, s.needs),
      keywords: el('textarea', { rows: 4, placeholder: '一行一个或用逗号隔开，中英都行' }, arr(s.keywords).join(', ')),
      queries: el('textarea', { rows: 3, placeholder: '一行一个，比如：camping gear Singapore' }, arr(s.queries).join('\n')),
      quota: el('input', { type: 'number', min: 1, max: 16, value: s.quota || 6, inputmode: 'numeric' }),
      enabled: el('input.switch', { type: 'checkbox', checked: s.enabled !== false }),
    };
    const field = (label, node, hint) => el('label.ht-field', el('span.ht-field-l', label), node, hint ? el('span.ht-field-h', hint) : null);
    const split = (v, re) => str(v).split(re).map(x => x.trim()).filter(Boolean);
    const save = el('button.btn.primary.block.press', { type: 'button', onclick: async () => {
      if (!f.name.value.trim()) { R.toast('客户群要有名字', 'err'); f.name.focus(); return; }
      try {
        const r = await R.busy(save, R.api.post('/api/hits/segment', { segment: {
          key: s.key, name: f.name.value, brief: f.brief.value, needs: f.needs.value,
          keywords: split(f.keywords.value, /[,，\n]/), queries: split(f.queries.value, /\n/),
          quota: +f.quota.value || 6, enabled: f.enabled.checked } }));
        data.segments = r.segments || data.segments;
        sh.close(); R.closeAllSheets(); R.toast(isNew ? '加好了，下次分析开始用' : '改好了', 'ok'); renderChips(); load({ quiet: true });
      } catch (e) { R.toast(e.message, 'err'); }
    } }, isNew ? '加上' : '保存');
    const del = isNew ? null : el('button.btn.danger.block.press', { type: 'button', onclick: async () => {
      if (!await R.confirm({ title: `删除「${s.name}」？`, text: '已经出的机会卡会留着。', ok: '删除', danger: true })) return;
      try {
        const r = await R.busy(del, R.api.post('/api/hits/segment/remove', { key: s.key }));
        data.segments = r.segments || data.segments;
        if (seg === s.key) seg = '';
        sh.close(); R.closeAllSheets(); R.toast('删掉了', 'ok'); load({ quiet: true });
      } catch (e) { R.toast(e.message, 'err'); }
    } }, '删除这个客户群');
    const sh = R.sheet({ title: isNew ? '加一个客户群' : s.name, body: el('div.ht-form',
      field('名字', f.name), field('是谁', f.brief), field('要什么', f.needs),
      field('关键词', f.keywords, '命中越多，本机初筛分越高'),
      field('新加坡搜索词', f.queries, '最多 6 个；可以用 site:hdb.gov.sg 这种'),
      el('div.ht-field-row', field('每次最多送几条', f.quota), el('label.ht-field.ht-sw', el('span.ht-field-l', '启用'), f.enabled)),
      del),
    foot: save });
  }

  // ---------- 问 Vesper ----------
  R.askVesperHit = function (c) {
    if (!c || c.id == null || !R.askVesper) return;
    R.askVesper({ id: c.id, title: c.kind === 'fruit' ? str(c.mine) : str(c.title), hit: true });
  };

  // ---------- 实时刷新 ----------
  R.on('pulse', ev => {
    if (!ev.changed.hits) return;
    if (visible && !R.isTyping()) load({ quiet: true }); else dirty = true;
  });

  // ---------- 页面 ----------
  R.pages = R.pages || {};
  R.pages.hits = {
    title: '爆款',
    mount(r) {
      root = r;
      sub = el('p.subline.ht-sub');
      chipsBox = el('div.ht-chips', { role: 'toolbar', 'aria-label': '按客户群筛选' });
      body = el('div.ht-body');
      const tune = el('button.icon-btn.glass.press', { type: 'button', 'aria-label': '调整客户群和分析', onclick: () => { if (data) openTune(); } }, R.icon('sliders'));
      R.clear(root, el('div.large-title', el('h1', '爆款'), tune), sub, chipsBox, body);
    },
    show() { visible = true; if (!data || dirty || Date.now() - loadedAt > 5 * 60000) load({ quiet: !!data }); },
    hide() { visible = false; },
    onTabReselect() { load({ quiet: true }); },
  };
})(window.R);
