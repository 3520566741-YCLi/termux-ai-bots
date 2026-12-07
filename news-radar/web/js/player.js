/* Tidings · 日报口播播放器（全局，切页签也继续播）
   - 有音频（Mac 用 Vesper 的声音合成好传上来的 m4a）：用 <audio> 播，锁屏、耳机线控、控制中心都能用（Media Session）；
   - 没有音频（Mac 关机时）：退回手机自带朗读 speechSynthesis，锁屏会停，界面上说清楚；
   - Tab 栏上方的迷你播放条：今天页的大播放卡在屏幕里时不显示，免得重复。
   用法：R.player.play({ id, title, src, lines })  R.player.toggle()  R.player.stop()
   状态变化：R.emit('player', R.player.state) */
'use strict';
(function (R) {
  const el = R.el;
  const st = { on: false, paused: false, id: null, title: '', mode: '', cur: 0, dur: 0, idx: 0, total: 0, line: '' };
  let audio = null, tts = { token: 0, lines: [] }, cardInView = false, bar = null;

  const ttsOk = typeof window.speechSynthesis !== 'undefined' && typeof window.SpeechSynthesisUtterance !== 'undefined';
  if (ttsOk) { try { speechSynthesis.getVoices(); } catch (_) { /* ignore */ } }
  function pickVoice() {
    try {
      const vs = speechSynthesis.getVoices() || [];
      return vs.find(v => /^zh[-_]CN/i.test(v.lang) && v.localService) || vs.find(v => /^zh[-_]CN/i.test(v.lang)) || vs.find(v => /^zh/i.test(v.lang)) || null;
    } catch (_) { return null; }
  }
  const mmss = s => { s = Math.max(0, Math.round(s || 0)); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };

  function emit() { renderBar(); R.emit('player', Object.assign({}, st)); }

  // ---------- 音频 ----------
  function ensureAudio() {
    if (audio) return audio;
    audio = new Audio();
    audio.preload = 'none';
    audio.setAttribute('playsinline', '');
    audio.addEventListener('timeupdate', () => { st.cur = audio.currentTime; st.dur = audio.duration || st.dur; throttled(); });
    audio.addEventListener('loadedmetadata', () => { st.dur = audio.duration || 0; emit(); });
    audio.addEventListener('play', () => { st.paused = false; ms('playing'); emit(); });
    audio.addEventListener('pause', () => { if (!audio.ended) { st.paused = true; ms('paused'); emit(); } });
    audio.addEventListener('ended', () => stop());
    audio.addEventListener('error', () => {
      if (!st.on || st.mode !== 'audio') return;
      const lines = st._lines || [];
      stop();
      if (lines.length && ttsOk) { R.toast('音频没加载出来，改用手机朗读'); speak(lines); }
      else R.toast('音频没加载出来，请稍后再试', 'err');
    });
    return audio;
  }
  let lastEmit = 0;
  function throttled() { const n = Date.now(); if (n - lastEmit > 400) { lastEmit = n; emit(); } }

  function ms(state) {
    if (!('mediaSession' in navigator)) return;
    try { navigator.mediaSession.playbackState = state; } catch (_) { /* ignore */ }
  }
  function mediaSession() {
    if (!('mediaSession' in navigator) || typeof window.MediaMetadata === 'undefined') return;
    try {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: st.title || 'Tidings 日报', artist: 'Vesper · Tidings', album: '今天',
        artwork: [{ src: 'icons/icon-512.png', sizes: '512x512', type: 'image/png' }, { src: 'icons/icon-192.png', sizes: '192x192', type: 'image/png' }],
      });
      const set = (a, fn) => { try { navigator.mediaSession.setActionHandler(a, fn); } catch (_) { /* 不支持的动作忽略 */ } };
      set('play', () => audio && audio.play());
      set('pause', () => audio && audio.pause());
      set('stop', () => stop());
      set('seekbackward', d => seek(-((d && d.seekOffset) || 15)));
      set('seekforward', d => seek((d && d.seekOffset) || 15));
      set('previoustrack', null); set('nexttrack', null);
    } catch (_) { /* ignore */ }
  }
  function seek(delta) {
    if (!audio || st.mode !== 'audio') return;
    try { audio.currentTime = Math.max(0, Math.min((audio.duration || 0) - 0.5, audio.currentTime + delta)); } catch (_) { /* ignore */ }
  }

  // ---------- 手机朗读（兜底） ----------
  // 必须在点击回调里同步调用（iOS 只认用户手势里的 speak）
  function speak(lines) {
    if (!ttsOk || !lines.length) return false;
    try { speechSynthesis.cancel(); } catch (_) { /* ignore */ }
    const token = ++tts.token;
    const voice = pickVoice();
    tts.lines = lines;
    Object.assign(st, { on: true, paused: false, mode: 'tts', idx: 0, total: lines.length, line: lines[0] || '' });
    lines.forEach((line, i) => {
      const u = new SpeechSynthesisUtterance(line);
      u.lang = 'zh-CN'; u.rate = 1;
      if (voice) u.voice = voice;
      u.onstart = () => { if (token === tts.token) { st.idx = i; st.line = line; emit(); } };
      u.onend = () => { if (token === tts.token && i === lines.length - 1) stop(); };
      u.onerror = e => {
        if (token !== tts.token || (e && (e.error === 'interrupted' || e.error === 'canceled'))) return;
        stop(); R.toast('朗读出错了，请再试一次', 'err');
      };
      speechSynthesis.speak(u);
    });
    try { speechSynthesis.resume(); } catch (_) { /* ignore */ }
    emit();
    return true;
  }

  // ---------- 对外 ----------
  function play(o) {
    o = o || {};
    if (st.on && st.id === o.id) { toggle(); return; }
    stop(true);
    st.id = o.id; st.title = o.title || '日报'; st._lines = (o.lines || []).filter(Boolean);
    const src = o.src && R.safeUrl(o.src);
    if (src && (!R.api.demo || /^\/?demo\//.test(o.src))) {   // 演示模式只放 demo/ 下的示例音频
      const a = ensureAudio();
      Object.assign(st, { on: true, paused: false, mode: 'audio', cur: 0, dur: o.duration || 0 });
      a.src = src;
      mediaSession();
      const p = a.play();
      if (p && p.catch) p.catch(e => { if (e && e.name === 'NotAllowedError') { st.paused = true; emit(); } });
      emit();
      return;
    }
    if (!speak(st._lines)) R.toast('这台设备不支持朗读', 'err');
  }
  function toggle() {
    if (!st.on) return;
    if (st.mode === 'audio' && audio) { if (audio.paused) audio.play(); else audio.pause(); return; }
    if (st.mode === 'tts') {   // 手机朗读的暂停在 iOS 上不可靠：直接停
      stop();
    }
  }
  function stop(quiet) {
    if (audio) { try { audio.pause(); audio.removeAttribute('src'); audio.load(); } catch (_) { /* ignore */ } }
    if (st.mode === 'tts') { tts.token++; try { speechSynthesis.cancel(); } catch (_) { /* ignore */ } }
    Object.assign(st, { on: false, paused: false, id: null, mode: '', cur: 0, dur: 0, idx: 0, total: 0, line: '' });
    ms('none');
    if (!quiet) emit();
  }

  // ---------- 迷你播放条（Tab 栏上方） ----------
  function buildBar() {
    bar = el('div.pl-bar.glass.strong', { role: 'region', 'aria-label': '正在播放', 'aria-hidden': 'true' },
      el('button.pl-btn.press', { type: 'button', 'aria-label': '暂停', onclick: () => { R.haptic(); toggle(); } }),
      el('button.pl-text', { type: 'button', 'aria-label': '回到今天', onclick: () => R.go && R.go('digest') },
        el('span.pl-t'), el('span.pl-s')),
      el('button.icon-btn.press.pl-fwd', { type: 'button', 'aria-label': '快进 15 秒', onclick: () => seek(15) }, R.icon('skip', 'sm')),
      el('button.icon-btn.press.pl-x', { type: 'button', 'aria-label': '停止播放', onclick: () => { R.haptic(); stop(); } }, R.icon('close', 'sm')),
      el('span.pl-prog', { 'aria-hidden': 'true' }));
    document.body.appendChild(bar);
  }
  function renderBar() {
    if (!bar) buildBar();
    const show = st.on && !cardInView && !document.documentElement.classList.contains('sheet-open');
    bar.classList.toggle('show', show);
    bar.setAttribute('aria-hidden', show ? 'false' : 'true');
    bar.querySelectorAll('button').forEach(b => { b.tabIndex = show ? 0 : -1; });
    document.documentElement.classList.toggle('pl-on', show);
    if (!st.on) return;
    const playing = st.mode === 'tts' || !st.paused;
    const btn = R.$('.pl-btn', bar);
    R.clear(btn, R.icon(st.mode === 'tts' ? 'close' : (playing ? 'pause' : 'play'), 'sm'));
    btn.setAttribute('aria-label', st.mode === 'tts' ? '停止朗读' : (playing ? '暂停' : '继续播放'));
    R.$('.pl-t', bar).textContent = (st.mode === 'tts' ? '手机朗读 · ' : (playing ? '正在听 · ' : '已暂停 · ')) + st.title;
    R.$('.pl-s', bar).textContent = st.mode === 'audio'
      ? mmss(st.cur) + ' / ' + (st.dur ? mmss(st.dur) : '--:--')
      : `第 ${st.idx + 1}/${st.total} 句 · 锁屏会停`;
    R.$('.pl-fwd', bar).hidden = st.mode !== 'audio';
    R.$('.pl-x', bar).hidden = st.mode === 'tts';
    const pct = st.mode === 'audio' ? (st.dur ? st.cur / st.dur : 0) : (st.total ? (st.idx + 1) / st.total : 0);
    R.$('.pl-prog', bar).style.transform = `scaleX(${Math.max(0, Math.min(1, pct))})`;
  }
  // 弹层开关时重算（弹层盖着时不显示）
  new MutationObserver(renderBar).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
  window.addEventListener('pagehide', () => { if (st.mode === 'tts') stop(); });

  R.player = {
    get state() { return Object.assign({}, st); },
    ttsOk,
    play, toggle, stop, seek, mmss,
    setCardInView(v) { if (cardInView !== v) { cardInView = v; renderBar(); } },
  };
})(window.R);
