/* Tidings · 第一次打开的引导（12-07）
   扫码登录后自动出现，只做两件事：① iPhone 上没加主屏幕 → 教加主屏幕；② 从主屏幕打开、还没开通知 → 一个大按钮开启通知并发一条测试推送。
   - 完成或点「以后再说」都记在本机（localStorage），不再弹；设置 → 网页推送 里随时能再开。
   - 安卓 / 电脑浏览器不需要加主屏幕，直接到第 ② 步；不支持网页推送的设备提示改用 ntfy。
   - 演示模式不弹。 */
'use strict';
(function (R) {
  const KEY = 'tidings.welcome';            // 'done'：引导走完或用户说以后再说
  const SNOOZE = 'tidings.welcome.later';    // 本次打开先别再弹（sessionStorage）
  const SVGNS = 'http://www.w3.org/2000/svg';
  const EXTRA = {
    share: 'M12 3v12M8 7l4-4 4 4M7 10H5v11h14V10h-2',
    addSq: 'M4 4h16v16H4zM12 8v8M8 12h8',
    home: 'M4 11l8-7 8 7v9h-5v-6H9v6H4z',
  };
  function icon(name, cls) {
    if (!EXTRA[name]) return R.icon(name, cls);
    const s = document.createElementNS(SVGNS, 'svg');
    s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('class', 'i' + (cls ? ' ' + cls : '')); s.setAttribute('aria-hidden', 'true');
    const p = document.createElementNS(SVGNS, 'path'); p.setAttribute('d', EXTRA[name]); s.appendChild(p);
    return s;
  }
  const el = R.el;
  const store = {
    get: (s, k) => { try { return s.getItem(k); } catch (_) { return null; } },
    set: (s, k, v) => { try { s.setItem(k, v); } catch (_) { /* 无痕模式存不了就算了 */ } },
  };
  const isIOS = () => /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const canPush = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;

  function b64urlToBytes(s) {
    const pad = '='.repeat((4 - s.length % 4) % 4);
    const raw = atob((s + pad).replace(/-/g, '+').replace(/_/g, '/'));
    return Uint8Array.from(raw, c => c.charCodeAt(0));
  }
  function step(ic, text) { return el('li', el('span.wl-step-ic', icon(ic, 'sm')), el('span', text)); }

  let shown = false;
  function done() { store.set(localStorage, KEY, 'done'); }
  function later() { store.set(sessionStorage, SNOOZE, '1'); }

  // ① 先加到主屏幕（只有 iPhone / iPad 的 Safari 需要）
  function a2hs() {
    const sh = R.sheet({
      title: '装到主屏幕',
      className: 'wl-sheet',
      body: el('div.wl',
        el('div.wl-hero', el('img', { src: 'icons/icon-192.png', alt: '', width: 72, height: 72 })),
        el('p.wl-lead', '已经登录好了。再花 10 秒把 Tidings 加到主屏幕，就能像 App 一样打开，并在锁屏收到推送。'),
        el('ol.wl-steps',
          step('share', '点 Safari 底部的「分享」'),
          step('addSq', '往下找「添加到主屏幕」，点「添加」'),
          step('home', '从主屏幕的 Tidings 图标打开，按提示开启通知'))),
      foot: el('div.btn-row',
        el('button.btn.press', { type: 'button', onclick: () => { later(); sh.close(); } }, '以后再说')),
      onClose: later,
    });
  }

  // ② 开启通知 + 测试推送
  function notify(st) {
    const pub = st.webpush && st.webpush.available && st.webpush.public_key;
    const status = el('p.wl-note', '');
    const btn = el('button.btn.primary.press.wl-big', { type: 'button' }, R.icon('bell', 'sm'), el('span', '开启通知'));
    const skip = el('button.btn.press', { type: 'button' }, '以后再说');
    const sh = R.sheet({
      title: '开启通知',
      className: 'wl-sheet',
      body: el('div.wl',
        el('div.wl-hero.wl-bell', R.icon('bell')),
        el('p.wl-lead', '重要的消息和每天三期简报（07:30 / 12:30 / 21:00）会推到这台' + (isIOS() ? ' iPhone' : '设备') + '。只推大事，夜里 22:30 到早上 7:00 勿扰。'),
        btn, status),
      foot: el('div.btn-row', skip),
      onClose: later,
    });
    skip.addEventListener('click', () => { done(); sh.close(); });
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      status.classList.remove('wl-err');
      status.textContent = '正在开启…';
      try {
        const perm = await Notification.requestPermission();
        if (perm !== 'granted') {
          throw new Error(perm === 'denied'
            ? (isIOS() ? '通知被关掉了：去 iPhone「设置 → 通知 → Tidings」打开「允许通知」，再回来点一次。' : '通知被浏览器拦住了：在浏览器的网站设置里允许通知，再点一次。')
            : '没有允许通知，再点一次试试。');
        }
        const reg = await navigator.serviceWorker.ready;
        const sub = (await reg.pushManager.getSubscription()) ||
          await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64urlToBytes(pub) });
        await R.api.pushSubscribe(sub.toJSON());
        const ch = (st.settings && Array.isArray(st.settings.channels)) ? st.settings.channels : [];
        if (!ch.includes('webpush')) await R.api.settings({ channels: ch.concat('webpush') });
        status.textContent = '开好了，正在发一条测试推送…';
        let ok = false;
        try { const r = await R.api.pushTest(); ok = !!(r && r.result && r.result.webpush); } catch (_) { ok = false; }
        done();
        R.clear(sh.body, el('div.wl',
          el('div.wl-hero.wl-ok', R.icon('check')),
          el('p.wl-lead', ok ? '装好了。几秒内应该会收到一条测试推送。' : '通知已经开好。测试推送这次没发出去，可以稍后在「设置 → 推送」里再测一次。'),
          el('p.wl-note', '以后在「设置 → 网页推送」里可以关掉或重新开启。')));
        R.clear(sh.el.querySelector('.sheet-foot'), el('div.btn-row', el('button.btn.primary.press', { type: 'button', onclick: () => sh.close() }, '开始使用')));
        R.refreshStatus().catch(() => {});
      } catch (e) {
        status.textContent = e.message || '没开成，再试一次';
        status.classList.add('wl-err');
        btn.disabled = false;
      }
    });
  }

  // 不支持网页推送（旧系统 / 部分安卓浏览器）：告诉用户用 ntfy
  function noPush(st) {
    const url = st.ntfy && st.ntfy.subscribe_url;
    const sh = R.sheet({
      title: '收推送',
      className: 'wl-sheet',
      body: el('div.wl',
        el('p.wl-lead', isIOS() ? '这台 iPhone 的系统太旧，收不到网页推送（需要 iOS 16.4 或更新）。可以装免费的 ntfy App 收推送。'
          : '这个浏览器收不到网页推送。可以装免费的 ntfy App 收推送（安卓推荐）。'),
        url ? el('p.wl-note', '在 ntfy App 里点「＋」，订阅「设置 → 推送 → ntfy」里显示的主题。') : null),
      foot: el('div.btn-row', el('button.btn.primary.press', { type: 'button', onclick: () => { done(); sh.close(); } }, '知道了')),
    });
  }

  async function check(st) {
    // 自查用：演示模式下 ?demo=1&welcome=a2hs|notify|nopush 直接看某一步
    const force = R.api.demo && (new URLSearchParams(location.search).get('welcome') || '');
    if (force && !shown && st) { shown = true; return force === 'a2hs' ? a2hs() : force === 'nopush' ? noPush(st) : notify(st); }
    if (shown || R.api.demo || !st) return;
    if (store.get(localStorage, KEY) === 'done' || store.get(sessionStorage, SNOOZE)) return;
    if (document.documentElement.classList.contains('sheet-open')) return;   // 别的弹层开着时不打扰
    if (isIOS() && !R.standalone) { shown = true; return a2hs(); }
    if (!canPush()) { shown = true; return noPush(st); }
    if (!(st.webpush && st.webpush.available)) return;   // 后端没装网页推送：用 ntfy（在设置里），不弹
    if (Notification.permission === 'granted') {
      try {
        const reg = await navigator.serviceWorker.getRegistration();
        if (reg && await reg.pushManager.getSubscription()) { done(); return; }
      } catch (_) { /* 查不到就当没开 */ }
    }
    shown = true;
    notify(st);
  }

  R.on('status', st => { setTimeout(() => check(st), 600); });   // 等首屏内容出来再弹
})(window.R);
