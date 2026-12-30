/* Tidings · 爆款页演示数据（?demo=1）。信号标题取自 2026-12-30 实测抓到的公开资讯；机会卡是示例写法。
   &mock=empty 看空状态。由 mock.js 的 handle 转过来，不发网络请求。 */
'use strict';
(function (R) {
  const now = () => Date.now() / 1000;
  const T = now();
  const clone = x => JSON.parse(JSON.stringify(x));
  const segments = [
    { key: 'film-photo', name: '影像玩家', brief: '胶片/相机爱好者和内容创作者', needs: '胶片分装/冲洗/扫描工具、测光表、老相机电池适配、3D 打印相机配件', keywords: ['film camera', 'light meter', 'film scanning', 'half-frame', 'Instax', 'Ricoh GR', '胶片'], queries: ['film camera Singapore', '3D printed camera'], quota: 10, enabled: true, origin: 'analysis' },
    { key: 'desk-maker', name: '桌面创客小硬件', brief: 'ESP32 / M5Stack 玩家和想要「大众化 M5Stack」的人', needs: '信息屏、智能家居、键盘配件、cyberdeck', keywords: ['ESP32', 'M5Stack', 'Cardputer', 'ESPHome', 'Home Assistant', 'desk setup', 'cyberdeck'], queries: ['Cardputer OR M5Stack', 'site:crowdsupply.com'], quota: 10, enabled: true, origin: 'analysis' },
    { key: 'hdb-home', name: 'HDB 家居适配', brief: '组屋住户：新屋装修、养猫家庭、家里有老人', needs: '免钻收纳、养猫防坠楼网、乐龄小件、传感器', keywords: ['HDB', 'BTO', 'cat window', 'EASE', 'no-drill'], queries: ['HDB renovation', 'site:hdb.gov.sg'], quota: 4, enabled: true, origin: 'analysis' },
    { key: 'biz-watch', name: '变现与合规', brief: '开源硬件怎么赚钱、新加坡合规、本地同行价格', needs: '众筹成败、分级定价、IMDA、CPSR、Carousell', keywords: ['crowdfunding', 'Crowd Supply', 'MakerWorld', 'IMDA', 'Carousell'], queries: ['IMDA registration equipment'], quota: 4, enabled: true, origin: 'analysis' },
  ];
  const signals = [
    [101, 'VIEWE DeskNob – A $50 ESP32-S31 smart rotary knob with a 2.1-inch touchscreen, Wi-Fi 6 and BLE', 'hits_cnx', 3, ['desk-maker'], 6, 1, true],
    [102, 'M5Stack’s latest Cardputer packs Linux, a camera, and 46 tiny keys', 'hits_gnews_sg', 5, ['desk-maker'], 5, 2, true],
    [103, 'Telesin Launches Camera Grip for iPhone 18 Pro With Optional 400mm Telephoto Lens', 'hits_petapixel', 9, ['film-photo'], 5, 0, true],
    [104, 'Metal keycaps “LDK” set to expand overseas; Singapore’s QWERTYQOP lists a kit', 'hits_gnews_sg', 14, ['desk-maker', 'biz-watch'], 5, 0, true],
    [105, 'LILYGO T-Deck Max – A BlackBerry-like handheld with ESP32-S3, LoRa, e-paper touchscreen', 'hits_cnx', 20, ['desk-maker'], 4, 0, false],
    [106, 'Not playing it safe: A uniquely bold $120k renovation inspired by Kinokuniya bookstore', 'hits_gnews_sg', 26, ['hdb-home'], 4, 0, true],
    [107, 'Open-source ESP32 cube enables local voice control', 'hits_adafruit', 30, ['desk-maker'], 5, 0, false],
    [108, 'This DIY E Ink Typewriter Looks Like a Tiny Laptop Made Just for Writing', 'hits_yanko', 41, ['desk-maker'], 4, 0, false],
    [109, 'GameTank - Production Status Update - Crowd Supply', 'hits_gnews_sg', 50, ['biz-watch'], 3, 0, false],
  ].map(r => ({ id: r[0], title: r[1], url: 'https://example.com/s/' + r[0], source: r[2], published: T - r[3] * 3600, segs: r[4], lscore: r[5], confirms: r[6], sent: r[7] }));
  const src = id => { const s = signals.find(x => x.id === id); return { id, title: s.title, url: s.url, source: s.source, published: s.published, confirms: s.confirms }; };
  let cards = [
    { gate: { fresh: '50 美元的 ESP32 旋钮触屏 12 月才上市', gap: '本地只有散件，没有开箱即用的桌面控制器（推断：Shopee/Carousell 搜不到成品）', doable: '现成模组 + 打印底座，单台成本约 80 新币' }, id: 1, kind: 'card', seg: 'desk-maker', title: '旋钮小屏：桌面控制台的入门款', potential: 5, urgency: 4, window: '4~8 周',
      signal: 'VIEWE 推出 50 美元的 ESP32 旋钮触屏，M5Stack 新 Cardputer 也在推 Linux 小屏，桌面小控制器连着两周被多家报道。',
      why: '桌搭人群想要「拧一下就能调音量、看天气、控智能家居」的东西，但现成品要自己刷固件，普通人用不了。',
      ideas: [{ kind: '硬件', text: '基于现成旋钮屏模组做开箱即用版：预装 Home Assistant 面板和媒体控制' }, { kind: '3D打印', text: '可换的桌面底座和面罩：木纹、金属感、键帽同色系' }, { kind: '定制', text: '按用户的桌搭配色和常用 App 出一套界面主题' }],
      edge: '自己写配置网页，每月出新表盘和底座，别人抄外壳抄不到软件和社区。', risk: '模组供货和 IMDA 无线设备注册要先问清楚。', next: '买两块 DeskNob 模组，打印三种底座，发小红书和 HardwareZone 看反应。',
      refs: [101, 102], sources: [src(101), src(102)], created: T - 3600 * 2, run_id: 3, state: '', saved: null, note: '', pushed: T - 3600 * 2 },
    { gate: { fresh: '带长焦的相机握把这个月刚发布', gap: '新加坡只有大牌通用握把，没有胶片风可换前脸（推断）', doable: '打印前脸 + 磁吸件，BLE 快门用现成小板' }, id: 2, kind: 'card', seg: 'film-photo', title: '手机「相机化」握把，配胶片味', potential: 4, urgency: 3, window: '2~3 个月',
      signal: 'Telesin 给新 iPhone 出了带长焦的相机握把，PetaPixel 报道后讨论很多。',
      why: '用手机拍街景的人想要实体快门和握持感，新加坡通勤党在地铁、组屋走廊拍照很多，又不想背相机。',
      ideas: [{ kind: '3D打印', text: 'MagSafe 握把 + 可换前脸（徕卡风、胶片机风）' }, { kind: '硬件', text: '握把里放 BLE 快门键和小拨轮，调曝光' }],
      edge: '前脸做成可换系列，每季出联名小批量，靠款式更新领先。', risk: '大牌握把价格已经下探，要验证愿意为「好看」多付多少。', next: '打印两款前脸样品，拍对比图问 r/AnalogCommunity。',
      refs: [103], sources: [src(103)], created: T - 3600 * 2, run_id: 3, state: 'follow', saved: T - 3000, note: '', pushed: null },
  ];
  let fruits = [
    { gate: { fresh: '金属质感小批量桌面件今年在欧美起势', gap: '本地有键帽，没有配 HDB 小书桌的整套', doable: '打印件 + 金属漆，不用开模' }, id: 11, kind: 'fruit', seg: 'desk-maker', from: 'LDK 金属键帽（日本）', point: '金属做出的「重量感」和小批量限定', sg: 'QWERTYQOP 已在本地上架，说明有人愿意为桌面质感买单；本地湿热要注意防锈涂层',
      mine: '3D 打印 + 金属漆的键帽和腕托套装，按 HDB 小书桌尺寸配', refs: [104], sources: [src(104)], created: T - 7200, run_id: 3, state: '', saved: null, note: '' },
    { gate: { fresh: '书店风家居最近在小红书和 Pinterest 走红', gap: '组屋免钻展示格本地几乎没有', doable: '打印卡扣 + 现成木板' }, id: 12, kind: 'fruit', seg: 'hdb-home', from: '书店风装修（Kinokuniya 灵感）', point: '把书架当成家里的主角', sg: '组屋墙不好钻、租屋不能钻：要免钻、能拆走',
      mine: '免钻可拼接的书立和展示格，用打印件做卡扣，尺寸按组屋常见墙面', refs: [106], sources: [src(106)], created: T - 7200, run_id: 3, state: '', saved: null, note: '' },
  ];
  const week = { created: T - 86400 * 2, title: '桌面小屏和「可玩」相机配件同时升温', trends: [
    { name: 'ESP32 小屏一体机变便宜', evidence: 'DeskNob、T-Deck Max、Cardputer 新款一周内接连出来', so: '硬件门槛在降，差异化要靠外观和开箱体验' },
    { name: '手机摄影配件「相机化」', evidence: 'Telesin 握把、多家 MagSafe 配件', so: '你的胶片配件经验可以迁移到手机上' }],
    focus: '盯 M5Stack 新品发售节奏和本地 Carousell 上二手小屏的价格。' };

  R.mockHits = function (method, p, q, body, empty) {
    if (method === 'GET' && p === '/api/hits') {
      const seg = q.get('seg') || '', view = q.get('view') || '';
      let cs = cards.filter(c => c.state !== 'dismiss'), fs = fruits.filter(c => c.state !== 'dismiss');
      if (view === 'saved') { cs = cards.filter(c => c.saved); fs = fruits.filter(c => c.saved); }
      if (view === 'follow') { cs = cards.filter(c => c.state === 'follow'); fs = fruits.filter(c => c.state === 'follow'); }
      if (seg) { cs = cs.filter(c => c.seg === seg); fs = fs.filter(c => c.seg === seg); }
      const all = cards.concat(fruits);
      return clone({ segments, cards: empty ? [] : cs, fruits: empty ? [] : fs,
        signals: empty ? [] : signals.filter(s => !seg || s.segs.includes(seg)),
        last_run: empty ? null : { created: T - 3600 * 2, n_items: 28, n_cards: 2, n_fruits: 2, note: '今天桌面小硬件信号最多，影像类有一条值得跟。', manual: false },
        week: empty ? null : week,
        settings: { hits_enabled: true, hits_slot: '20:30', hits_push: true, hits_push_min: 4, hits_profile: '他有不少 3D 打印件和产品开发经验……', profile_default: true },
        counts: { saved: all.filter(c => c.saved).length, follow: all.filter(c => c.state === 'follow').length },
        signals_today: empty ? 0 : 37 });
    }
    if (method === 'POST' && p === '/api/hits/card') {
      const c = cards.concat(fruits).find(x => x.id === body.id);
      if (!c) throw new R.api.ApiError('找不到这张机会卡', 404);
      const a = body.action;
      if (a === 'save') c.saved = now(); else if (a === 'unsave') c.saved = null;
      else if (a === 'follow') c.state = 'follow'; else if (a === 'unfollow' || a === 'undismiss') c.state = '';
      else if (a === 'dismiss') { c.state = 'dismiss'; c.note = body.note || ''; }
      return { card: clone(c) };
    }
    if (method === 'POST' && p === '/api/hits/segment') {
      const s = body.segment || {};
      if (!String(s.name || '').trim()) throw new R.api.ApiError('客户群要有名字', 400);
      const old = segments.find(x => x.key && x.key === s.key);
      if (old) Object.assign(old, s); else segments.push(Object.assign({ key: 'seg-' + Date.now().toString(36), origin: 'user' }, s));
      return { segments: clone(segments) };
    }
    if (method === 'POST' && p === '/api/hits/segment/remove') {
      const i = segments.findIndex(x => x.key === body.key); if (i >= 0) segments.splice(i, 1);
      return { segments: clone(segments) };
    }
    if (method === 'POST' && p === '/api/hits/settings') return { changes: ['改好了'], settings: Object.assign({ hits_enabled: true, hits_slot: '20:30', hits_push: true }, body) };
    if (method === 'POST' && p === '/api/hits/run') return new Promise(r => setTimeout(() => r({ run: {} }), 1500));
    return undefined;
  };
})(window.R);
