/* =========================================================
   鼠标点击次数记录 · 新版界面 Demo（Apple / Codex 风格）
   ------------------------------------------------------------
   本文件是「界面 Demo」：数据为本地生成的模拟数据，
   口径与真实程序（mouse_counter.py）保持一致：
     · 点击口径 = 左/右/中/侧键1/侧键2 共 5 键；滚轮单独记「格数」，不计入点击
     · 今日 / 近 7 天日均 / 总计 三个口径
     · 寿命 = 档案起始日以来该键用量 ÷ 额定寿命；合计按用量加权（0.6/0.2/0.2）
     · 热力日历 = 近 28 天，向两侧补齐到整周（周一起始）成 5×7
   查询参数：
     ?theme=light|dark   初始主题
     ?page=home|settings|profiles|about  初始页面
     ?still=1            定格：关闭实时跳动（截图用）
     ?nodal=1            不自动弹出免责声明
   ========================================================= */
(function () {
  'use strict';

  /* =======================================================
     1. 常量（与 mouse_counter.py 对齐）
     ======================================================= */

  var CLICK_KEYS = [
    { id: 'left',   label: '左键',  en: 'LMB', life: 20000000, ratio: 0.845, fixed: true },
    { id: 'right',  label: '右键',  en: 'RMB', life: 20000000, ratio: 0.104, fixed: true },
    { id: 'middle', label: '中键',  en: 'MMB', life: 10000000, ratio: 0.016, fixed: true },
    { id: 'x1',     label: '侧键1', en: 'M4',  life: 5000000,  ratio: 0.024, fixed: false },
    { id: 'x2',     label: '侧键2', en: 'M5',  life: 5000000,  ratio: 0.011, fixed: false }
  ];
  var WHEEL_KEY = { id: 'wheel', label: '滚轮', en: 'WHL', life: 10000000, ratio: 0, wheel: true, fixed: true };
  var ALL_KEYS = CLICK_KEYS.concat([WHEEL_KEY]);
  var KEY_BY_ID = {};
  ALL_KEYS.forEach(function (k) { KEY_BY_ID[k.id] = k; });

  var HEAT_RED_CLICKS = 8000;
  /* 热力圆点直径（px）。最小→最大涨幅 40%，大小差异要看得清又不夸张 */
  var DOT_MIN = 18;
  var DOT_MAX = 25.2;
  var WEEK_LABELS = ['一', '二', '三', '四', '五', '六', '日'];
  var APP_VERSION = '3.2.1';    // 与 exe / version_info.txt 一致

  /* =======================================================
     2. 小工具
     ======================================================= */

  var ABOUT_FALLBACK = {
    version: '3.0.1',
    byline: 'by 黎修源',
    github: 'https://github.com/lixiuyuanan',
    disclaimer: '本软件为个人免费工具，与任何鼠标厂商均无关联。统计数据基于 Windows 系统消息按本地口径记录，'
      + '可能因权限、驱动或使用环境产生偏差，仅供参考，不构成产品质量判定依据；请勿将统计结果用于与厂商的售后、'
      + '索赔等争议场景。截至目前，作者未在本机环境发现本软件被反作弊系统检测，但不排除存在影响账号安全（含封号）'
      + '的风险，请自行评估使用场景。因使用本软件导致的数据丢失或其他后果，作者不承担责任。',
    disclaimer_agree: '继续使用本软件，即表示您已阅读并认可上述声明。',
    help: '· 启动：双击 exe，首次会弹一次 UAC（同意才能统计游戏内点击）和免责声明；确认后右下角出现托盘图标，开始记录。\n'
      + '· 托盘图标：左键单击=打开/唤回窗口；右键=控制面板 / 切换鼠标档案 / 退出程序；悬停显示今日与总计。'
      + '点窗口右上角叉号只是隐藏到后台，继续记录。\n'
      + '· 首页：今日/近7天日均/总点击 + 按键明细（含寿命列）+ 近28天热力日历（小圆点颜色表示用量，绿→黄→橙→红，'
      + '接近 8000 次变红；「空」=当天无记录，非本月的补位日期自动淡化）。\n'
      + '· 设置：按键显隐与重命名、开机自启动、界面模式（跟随系统/浅色/深色）、备份与恢复、数据文件位置。\n'
      + '· 鼠标档案：换鼠标时新建一条并填写各键额定寿命（万次），寿命用量按档案独立统计；托盘右键可快速切换。\n'
      + '· 数据保存在「文档\\鼠标点击次数记录」文件夹内，删除或更换程序文件夹不会丢记录；每天自动备份，保留最近 7 份。\n'
      + '· 卸载：设置里取消开机自启动 → 托盘右键退出程序 → 删除程序文件夹即可。'
  };

  /* =======================================================
     2. 小工具
     ======================================================= */

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function fmtFull(n) {
    return Number(n || 0).toLocaleString('en-US');
  }

  /** 与 mouse_counter.py 的 fmt() 一致：≥1亿 → x.xx 亿；≥1000万 → x.x 万；其余千分位 */
  function fmtShort(n) {
    n = Math.round(Number(n) || 0);
    if (n >= 100000000) return (n / 1e8).toFixed(2) + ' 亿';
    if (n >= 10000000) return (n / 1e4).toFixed(1) + ' 万';
    return fmtFull(n);
  }

  function fmtAvg(n) {
    return (Number(n) || 0).toLocaleString('en-US', {
      minimumFractionDigits: 1, maximumFractionDigits: 1
    });
  }

  function pctOf(used, limit) {
    if (!limit || limit <= 0) return null;
    return used / limit * 100;
  }

  function pad2(n) { return n < 10 ? '0' + n : '' + n; }

  function dateKey(d) {
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }

  function parseISO(s) {
    var p = String(s || '').split('-');
    return new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
  }

  function addDays(d, n) {
    var t = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    t.setDate(t.getDate() + n);
    return t;
  }

  function cnDate(d) {
    return (d.getMonth() + 1) + '月' + d.getDate() + '日';
  }

  function weekdayCN(d) { return '星期' + WEEK_LABELS[(d.getDay() + 6) % 7]; }

  /** 确定性伪随机（LCG），保证每次打开 Demo 数据一致 */
  function lcg(seed) {
    var s = seed >>> 0;
    return function () {
      s = (s * 1664525 + 1013904223) >>> 0;
      return s / 4294967296;
    };
  }

  /* ---- 颜色：与真实程序 life_color / heat_color 同一套渐变 ---- */

  /** 单日点击 → 热力色。口径与真实程序一致：sqrt 拉伸、单日 8000 次封顶。
      配色：低饱和绿 → 低饱和红（克制版），由浅到深，末端不刺眼。 */
  var HEAT_STOPS = [
    [0,    [126, 200, 146]],
    [0.32, [170, 210, 140]],
    [0.55, [214, 206, 132]],
    [0.76, [226, 176, 116]],
    [0.9,  [220, 142, 106]],
    [1,    [204, 104, 96]]
  ];
  function heatColor(n, peak, low) {
    if (n <= 0) return null;
    // 双锚点：低端锚窗口内最小值，高端锚峰值（且不超过单日 8000 次封顶）。
    // sqrt 拉伸保留，但作用于「最小值→峰值」这段实际区间，色阶才铺得满。
    var hi = (peak && peak > 0) ? Math.min(peak, HEAT_RED_CLICKS) : HEAT_RED_CLICKS;
    var lo = (low != null && low >= 0) ? Math.min(low, hi) : 0;
    var span = hi - lo;
    var x = span > 0 ? Math.min(1, Math.max(0, (n - lo) / span)) : 0;
    var rgb = HEAT_STOPS[0][1];
    for (var i = 0; i < HEAT_STOPS.length - 1; i++) {
      var a = HEAT_STOPS[i], b = HEAT_STOPS[i + 1];
      if (x >= a[0] && x <= b[0]) {
        var f = (x - a[0]) / (b[0] - a[0]);
        rgb = [
          Math.round(a[1][0] + (b[1][0] - a[1][0]) * f),
          Math.round(a[1][1] + (b[1][1] - a[1][1]) * f),
          Math.round(a[1][2] + (b[1][2] - a[1][2]) * f)
        ];
        break;
      }
    }
    if (x > HEAT_STOPS[HEAT_STOPS.length - 1][0]) rgb = HEAT_STOPS[HEAT_STOPS.length - 1][1];
    return 'rgb(' + rgb.join(',') + ')';
  }

  function lifeColor(pct) {
    var stops = [
      [0, [34, 197, 94]], [40, [34, 197, 94]], [70, [234, 179, 8]],
      [90, [234, 88, 12]], [100, [220, 38, 38]]
    ];
    var rgb;
    if (pct <= 0) rgb = stops[0][1];
    else if (pct >= 100) rgb = stops[stops.length - 1][1];
    else {
      rgb = stops[0][1];
      for (var i = 0; i < stops.length - 1; i++) {
        var a = stops[i], b = stops[i + 1];
        if (pct >= a[0] && pct <= b[0]) {
          var f = (pct - a[0]) / (b[0] - a[0]);
          rgb = [
            Math.round(a[1][0] + (b[1][0] - a[1][0]) * f),
            Math.round(a[1][1] + (b[1][1] - a[1][1]) * f),
            Math.round(a[1][2] + (b[1][2] - a[1][2]) * f)
          ];
          break;
        }
      }
    }
    return '#' + rgb.map(function (v) { return ('0' + v.toString(16)).slice(-2); }).join('');
  }

  function desaturate(hex, f) {
    var a = [parseInt(hex.substr(1, 2), 16), parseInt(hex.substr(3, 2), 16), parseInt(hex.substr(5, 2), 16)];
    var lum = Math.round((a[0] + a[1] + a[2]) / 3);
    return '#' + a.map(function (v) {
      return ('0' + Math.round(v * (1 - f) + lum * f).toString(16)).slice(-2);
    }).join('');
  }

  function lifeDotClass(pct) {
    if (pct == null) return '';
    if (pct >= 90) return ' life__dot--bad';
    if (pct >= 60) return ' life__dot--warn';
    return '';
  }
  function lifeCellClass(pct) {
    if (pct == null) return '';
    if (pct >= 90) return 'bad';
    if (pct >= 60) return 'warn';
    return '';
  }

  /* =======================================================
     3. 演示数据
     ======================================================= */

  var HISTORY_DAYS = 120;     // 生成 120 天日数据，保证上月月视图有完整数据
  var WINDOW_DAYS = 28;       // 热力窗口：近 28 天

  function buildData() {
    var today = new Date();
    today = new Date(today.getFullYear(), today.getMonth(), today.getDate());
    var rnd = lcg(20261205);

    // --- 每日总点击 ---
    var days = [];                       // days[i] = {date, total, missing}
    for (var i = HISTORY_DAYS - 1; i >= 0; i--) {
      var d = addDays(today, -i);
      var dow = d.getDay();
      var weekend = (dow === 0 || dow === 6);
      var base = weekend ? 620 : 2340;
      var noise = 0.82 + rnd() * 0.42;
      var total = Math.round(base * noise);
      // 偶尔的「无记录日」：程序当天没运行（避开近 14 天，免得把环比口径拉偏）
      var missing = (i === 25 || i === 48 || i === 67 || i === 93);
      if (missing) total = 0;
      // 昨天到今天之间某一天特别忙
      if (i === 1) total = Math.round(total * 1.26);
      days.push({ date: d, total: total, missing: missing });
    }
    // 今天只过了一部分，比昨天略高
    days[days.length - 1].total = Math.round(days[days.length - 2].total * 1.06 + 180);
    days[days.length - 1].missing = false;

    // --- 每日按键拆分 ---
    days.forEach(function (row) {
      row.keys = {};
      if (row.missing) { ALL_KEYS.forEach(function (k) { row.keys[k.id] = 0; }); return; }
      var wheel = Math.max(0, Math.round(row.total * 0.013 + rnd() * 3));
      row.keys.wheel = wheel;
      var rest = row.total - wheel;
      var weights = CLICK_KEYS.map(function (k) {
        return Math.max(0.0001, k.ratio * (0.82 + rnd() * 0.36));
      });
      var wsum = weights.reduce(function (a, b) { return a + b; }, 0);
      var acc = 0;
      CLICK_KEYS.forEach(function (k, idx) {
        var v = idx === CLICK_KEYS.length - 1 ? rest - acc : Math.round(rest * weights[idx] / wsum);
        acc += v;
        row.keys[k.id] = Math.max(0, v);
      });
    });

    // --- 历史累计（60 天之外）---
    var BASE = { left: 176400, right: 21800, middle: 3180, x1: 3820, x2: 1880, wheel: 6720 };

    // --- 档案 ---
    var profiles = [
      {
        id: 'p1', name: '主力鼠标', device: '罗技 G Pro X Superlight 2',
        since: '2026-03-14', active: true,
        used: { left: 312400, right: 41800, middle: 6120, x1: 9460, x2: 4820, wheel: 7180 }
      },
      {
        id: 'p2', name: '备用鼠标', device: '双飞燕 G3 300 · 老古董',
        since: '2024-06-10', active: false,
        used: { left: 6980000, right: 1240000, middle: 168000, x1: 0, x2: 0, wheel: 240000 },
        life: { left: 10000000, right: 10000000, middle: 3000000, x1: 5000000, x2: 5000000, wheel: 3000000 }
      },
      {
        id: 'p3', name: '笔记本触控板', device: 'Surface Laptop 触控板',
        since: '2025-11-20', active: false,
        used: { left: 2860000, right: 412000, middle: 61000, x1: 0, x2: 0, wheel: 88000 },
        life: { left: 3000000, right: 3000000, middle: 1000000, x1: 5000000, x2: 5000000, wheel: 1000000 }
      }
    ];

    return { today: today, days: days, base: BASE, profiles: profiles };
  }

  /* =======================================================
     4. 状态
     ======================================================= */

  var params = new URLSearchParams(location.search);
  var LIVE = false;

  function apiGet(path) {
    return fetch(path, {
      headers: { 'X-MouseCounter': '1' },
      cache: 'no-store'
    }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    });
  }

  function apiPost(action, args) {
    return fetch('/api/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-MouseCounter': '1' },
      body: JSON.stringify({ action: action, args: args || {} })
    }).then(function (r) { return r.json(); });
  }

  var data = buildData();

  var state = {
    calMonth: null,                 // 月视图当前月（Date，1 号）；null = 当月
    page: 'home',
    themeMode: 'light',
    activeProfileId: 'p1',
    hidden: { x1: false, x2: false },
    names: {},                       // 用户自定义显示名
    autostart: false
  };

  function activeProfile() {
    for (var i = 0; i < data.profiles.length; i++) {
      if (data.profiles[i].id === state.activeProfileId) return data.profiles[i];
    }
    return data.profiles[0];
  }

  function lifeLimit(profile, keyId) {
    var custom = profile.life && profile.life[keyId];
    return custom || KEY_BY_ID[keyId].life;
  }

  function keyName(keyId) {
    return state.names[keyId] || KEY_BY_ID[keyId].label;
  }

  function visibleKeys() {
    return ALL_KEYS.filter(function (k) {
      return k.wheel || !state.hidden[k.id];
    });
  }

  /* ---- 口径计算 ---- */

  function clickSum(keys) {
    var s = 0;
    CLICK_KEYS.forEach(function (k) { s += keys[k.id] || 0; });
    return s;
  }

  function rowAt(offset) {          // offset: 0 = 今天，-1 = 昨天
    return data.days[data.days.length - 1 + offset];
  }

  function windowRows() {           // 近 28 天（含今天）
    return data.days.slice(data.days.length - WINDOW_DAYS);
  }

  function lifetimeTotals() {
    var t = {};
    ALL_KEYS.forEach(function (k) { t[k.id] = data.base[k.id] || 0; });
    data.days.forEach(function (row) {
      ALL_KEYS.forEach(function (k) { t[k.id] += row.keys[k.id] || 0; });
    });
    return t;
  }

  function avg7For(keyId) {
    var rows = data.days.slice(-7);
    var s = rows.reduce(function (a, r) { return a + (r.keys[keyId] || 0); }, 0);
    return s / 7;
  }

  function avg7All() {
    var rows = data.days.slice(-7);
    return rows.reduce(function (a, r) { return a + clickSum(r.keys); }, 0) / 7;
  }

  function prev7All() {
    var rows = data.days.slice(-14, -7);
    return rows.reduce(function (a, r) { return a + clickSum(r.keys); }, 0) / 7;
  }

  function recordedDays() {
    if (data.recordedDays != null) return data.recordedDays;
    return data.days.filter(function (r) { return !r.missing; }).length + 230;
  }

  /** 档案寿命合计：按用量加权 0.6 / 0.2 / 0.2（与真实程序一致，只看用量最大的三键） */
  function weightedLifePct(items) {
    if (!items.length) return null;
    items.sort(function (a, b) { return b.used - a.used; });
    var top = items.slice(0, 3);
    var w = [0.6, 0.2, 0.2].slice(0, top.length);
    var tw = w.reduce(function (a, b) { return a + b; }, 0);
    var sum = 0;
    top.forEach(function (it, i) { sum += it.pct * w[i]; });
    return sum / tw;
  }

  function lifeItems(profile, keys) {
    var items = [];
    (keys || ALL_KEYS).forEach(function (k) {
      var used = (profile.used[k.id] || 0);
      if (!used) return;
      var p = pctOf(used, lifeLimit(profile, k.id));
      if (p != null) items.push({ used: used, pct: p });
    });
    return items;
  }

  function weightedLife(profile) {
    return weightedLifePct(lifeItems(profile));
  }

  /* =======================================================
     5. 渲染 · 侧栏
     ======================================================= */

  /* 图标：统一 16x16 网格、1.5px 描边、圆角端点，视觉重量一致 */
  var NAV_ITEMS = [
    { id: 'home', label: '今日',
      icon: '<circle cx="8" cy="8" r="5.6"/><path d="M8 5v3.4l2.2 1.4"/>' },
    { id: 'calendar', label: '日历',
      icon: '<rect x="2.6" y="3.4" width="10.8" height="10" rx="1.6"/><path d="M2.6 6.4h10.8M5.4 2.2v2.2M10.6 2.2v2.2"/>' },
    { id: 'profiles', label: '档案',
      icon: '<rect x="4.5" y="1.9" width="7" height="12.2" rx="3.5"/><path d="M8 1.9v4.3"/>' },
    { id: 'settings', label: '设置',
      icon: '<path d="M2.8 4.6h10.4M2.8 11.4h10.4"/><circle cx="6" cy="4.6" r="1.5" fill="var(--color-base-100)"/><circle cx="10.2" cy="11.4" r="1.5" fill="var(--color-base-100)"/>' },
    { id: 'about', label: '关于',
      icon: '<circle cx="8" cy="8" r="5.9"/><path d="M8 7.5v3.4"/><circle cx="8" cy="5.2" r=".75" fill="currentColor" stroke="none"/>' }
  ];

  function renderNav() {
    var nav = document.getElementById('nav');
    nav.textContent = '';
    NAV_ITEMS.forEach(function (item) {
      var active = state.page === item.id;
      var b = el('button', active ? 'dock-active' : '');
      b.type = 'button';
      b.setAttribute('data-page-target', item.id);
      if (active) b.setAttribute('aria-current', 'page');
      var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('viewBox', '0 0 16 16');
      svg.setAttribute('class', 'nav__ico');
      svg.setAttribute('fill', 'none');
      svg.setAttribute('stroke', 'currentColor');
      svg.setAttribute('stroke-width', '1.5');
      svg.setAttribute('stroke-linecap', 'round');
      svg.setAttribute('stroke-linejoin', 'round');
      svg.innerHTML = item.icon;
      b.appendChild(svg);
      b.appendChild(el('span', 'dock-label', item.label));
      b.addEventListener('click', function () { goPage(item.id); });
      nav.appendChild(b);
    });
  }

  function renderChip() {
    var p = activeProfile();
    var lp = weightedLife(p);
    document.getElementById('chipName').textContent = p.name;
    document.getElementById('chipSub').textContent = lp == null ? '未统计寿命' : '已用 ' + lp.toFixed(2) + '%';
  }

  /* =======================================================
     6. 渲染 · 首页
     ======================================================= */

  function renderHome() {
    var p = activeProfile();
    var todayRow = rowAt(0);
    var ydayRow = rowAt(-1);
    var todayAll = clickSum(todayRow.keys);
    var ydayAll = ydayRow && !ydayRow.missing ? clickSum(ydayRow.keys) : 0;

    document.getElementById('dateLine').textContent =
      '今天 ' + dateKey(data.today) + ' ' + weekdayCN(data.today);

    document.getElementById('todayNum').textContent = fmtShort(todayAll);

    var delta = document.getElementById('todayDelta');
    if (ydayAll > 0) {
      var d = (todayAll - ydayAll) / ydayAll * 100;
      delta.textContent = (d >= 0 ? '▲ +' : '▼ ') + d.toFixed(1) + '%';
      delta.className = d >= 0 ? 'up' : 'down';
    } else {
      delta.textContent = '—';
      delta.className = '';
    }

    // 统计条
    var totals = lifetimeTotals();
    var totalAll = clickSum(totals);
    document.getElementById('statAvg').textContent = fmtAvg(avg7All());
    document.getElementById('statTotal').textContent = fmtShort(totalAll);
    document.getElementById('statWheel').textContent = fmtFull(totals.wheel);
    document.getElementById('statDays').textContent = fmtFull(recordedDays());

    // 近 7 天日均环比
    var avgDelta = document.getElementById('avgDelta');
    var pa = prev7All();
    if (pa > 0) {
      var ad = (avg7All() - pa) / pa * 100;
      avgDelta.textContent = (ad >= 0 ? '▲ +' : '▼ ') + ad.toFixed(1) + '%';
      avgDelta.className = ad >= 0 ? 'up' : 'down';
    } else {
      avgDelta.textContent = '—';
      avgDelta.className = '';
    }

    renderChart();
    renderTable();
    renderCal();
    renderStatus();
    renderLife();
    renderHeatStats();
    renderHeatLegend();
  }

  /* ---------- 今日右侧：当前鼠标寿命 ---------- */
  function renderLife() {
    var p = activeProfile();
    var lp = weightedLife(p);
    var nameEl = document.getElementById('lifeName');
    if (!nameEl) return;
    nameEl.textContent = p.name + ' 寿命已用';
    document.getElementById('lifePct').textContent = lp == null ? '—' : lp.toFixed(2) + '%';
    var bar = document.getElementById('lifeBar');
    bar.style.width = Math.max(2, Math.min(100, lp == null ? 0 : lp)) + '%';
    bar.style.background = lp == null ? 'var(--ink-4)' : 'var(--ac)';

    var kv = document.getElementById('lifeKv');
    kv.textContent = '';
    ALL_KEYS.forEach(function (k) {
      var used = p.used[k.id] || 0;
      if (!used) return;
      var pp = pctOf(used, lifeLimit(p, k.id));
      var d = el('div');
      d.appendChild(el('span', null, keyName(k.id)));
      d.appendChild(el('b', null, pp == null ? '—' : pp.toFixed(2) + '%'));
      kv.appendChild(d);
    });
  }

  /* ---------- 近 28 天图例（与格子同一套渐变） ---------- */
  function renderHeatLegend() {
    var sw = document.querySelector('.cal__scale');
    if (!sw) return;
    sw.textContent = '';
    // 图例 5 档：等距覆盖色阶两端（t 为归一化后的 x）
    [0, 0.25, 0.5, 0.75, 1].forEach(function (t) {
      var i = el('i');
      i.style.background = heatColor(t * HEAT_RED_CLICKS, HEAT_RED_CLICKS, 0);
      sw.appendChild(i);
    });
  }

  /* ---------- 近 28 天三读数 ---------- */
  function renderHeatStats() {
    var maxEl = document.getElementById('heatMax');
    if (!maxEl) return;
    var cur = state.calMonth || monthStart(data.today);
    var first = monthStart(cur);
    var last = new Date(first.getFullYear(), first.getMonth() + 1, 0);
    var rows = data.days.filter(function (r) {
      return !r.missing && r.date >= first && r.date <= last;
    });
    var vals = rows.map(function (r) { return clickSum(r.keys); });
    var sum = vals.reduce(function (a, b) { return a + b; }, 0);
    maxEl.textContent = vals.length ? fmtShort(Math.max.apply(null, vals)) : '—';
    document.getElementById('heatDays').textContent = String(vals.length);
    document.getElementById('heatAvg').textContent = vals.length ? fmtShort(Math.round(sum / vals.length)) : '—';
  }

  /* ---------- 近 7 天面积图 ---------- */

  function renderChart() {
    var svg = document.getElementById('chart');
    if (!svg) return;
    var host = svg.parentElement;
    var W = Math.round(svg.getBoundingClientRect().width) || 240;
    var H = Math.round(svg.getBoundingClientRect().height) || 68;
    var PAD_L = 20, PAD_R = 20, PAD_T = 12, PAD_B = 18;
    var rows = data.days.slice(-7);
    var vals = rows.map(function (r) { return clickSum(r.keys); });
    var max = Math.max.apply(null, vals) || 1;
    var niceMax = Math.ceil(max / 500) * 500;
    var innerW = W - PAD_L - PAD_R;
    var innerH = H - PAD_T - PAD_B;
    var stepX = vals.length > 1 ? innerW / (vals.length - 1) : innerW;

    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
    svg.textContent = '';

    var NS = 'http://www.w3.org/2000/svg';
    function node(tag, attrs) {
      var n = document.createElementNS(NS, tag);
      for (var k in attrs) if (attrs.hasOwnProperty(k)) n.setAttribute(k, attrs[k]);
      return n;
    }
    // 注意：CSS 变量在 SVG 呈现属性里不生效，颜色一律走内联 style
    function styled(tag, styles, attrs) {
      var n = node(tag, attrs || {});
      for (var k in styles) if (styles.hasOwnProperty(k)) n.style[k] = styles[k];
      return n;
    }

    // 网格线
    [0, 0.5, 1].forEach(function (t) {
      var y = PAD_T + innerH * (1 - t);
      svg.appendChild(styled('line', { stroke: 'var(--line-2)' }, {
        x1: PAD_L, x2: W - PAD_R, y1: y, y2: y, 'stroke-width': 1
      }));
    });

    function pt(i) {
      return {
        x: PAD_L + stepX * i,
        y: PAD_T + innerH * (1 - vals[i] / niceMax)
      };
    }

    // 面积
    var area = 'M' + pt(0).x + ',' + (PAD_T + innerH);
    var line = '';
    vals.forEach(function (v, i) {
      var p = pt(i);
      area += ' L' + p.x + ',' + p.y;
      line += (i ? ' L' : 'M') + p.x + ',' + p.y;
    });
    area += ' L' + pt(vals.length - 1).x + ',' + (PAD_T + innerH) + ' Z';

    var gid = 'grad_' + Math.random().toString(36).slice(2, 8);
    var defs = node('defs', {});
    var grad = node('linearGradient', { id: gid, x1: '0', y1: '0', x2: '0', y2: '1' });
    var s1 = node('stop', { offset: '0%' });
    s1.style.stopColor = 'var(--ac)';
    s1.style.stopOpacity = '.14';
    var s2 = node('stop', { offset: '100%' });
    s2.style.stopColor = 'var(--ac)';
    s2.style.stopOpacity = '0';
    grad.appendChild(s1);
    grad.appendChild(s2);
    defs.appendChild(grad);
    svg.appendChild(defs);

    svg.appendChild(node('path', { d: area, fill: 'url(#' + gid + ')' }));
    svg.appendChild(styled('path', {
      fill: 'none', stroke: 'var(--ac)', strokeWidth: '2',
      strokeLinecap: 'round', strokeLinejoin: 'round'
    }, { d: line }));

    // 数据点
    var pts = [];
    vals.forEach(function (v, i) {
      var p = pt(i);
      pts.push(p);
      var isLast = i === vals.length - 1;
      svg.appendChild(styled('circle', {
        fill: isLast ? 'var(--ac)' : 'var(--bg)',
        stroke: 'var(--ac)',
        strokeWidth: '2'
      }, { cx: p.x, cy: p.y, r: isLast ? 4 : 2.6 }));
      // X 轴标签
      var lab = styled('text', { fill: isLast ? 'var(--ink-2)' : 'var(--ink-3)' }, {
        x: p.x, y: H - 7, 'text-anchor': 'middle', 'font-size': '10'
      });
      lab.textContent = (rows[i].date.getMonth() + 1) + '/' + rows[i].date.getDate();
      svg.appendChild(lab);
    });

    // 悬停高亮：实心放大圆 + 圆点上方数字
    var hoverDot = styled('circle', {
      fill: 'var(--ac)', stroke: 'var(--ac)', strokeWidth: '1.5', display: 'none'
    }, { cx: 0, cy: 0, r: 5.2 });
    var hoverNum = styled('text', {
      fill: 'var(--ink)', fontWeight: '650', display: 'none'
    }, { x: 0, y: 0, 'text-anchor': 'middle', 'font-size': '9.5' });
    hoverNum.style.fontVariantNumeric = 'tabular-nums';
    svg.appendChild(hoverDot);
    svg.appendChild(hoverNum);

    svg.onmousemove = function (ev) {
      var box = svg.getBoundingClientRect();
      var x = (ev.clientX - box.left) * (W / (box.width || W));
      var idx = Math.round((x - PAD_L) / (stepX || 1));
      idx = Math.max(0, Math.min(vals.length - 1, idx));
      var p = pts[idx];
      hoverDot.setAttribute('cx', p.x);
      hoverDot.setAttribute('cy', p.y);
      hoverDot.style.display = '';
      hoverNum.textContent = fmtFull(vals[idx]);
      hoverNum.setAttribute('x', Math.max(12, Math.min(W - 12, p.x)));
      hoverNum.setAttribute('y', p.y < 14 ? p.y + 15 : p.y - 9);
      hoverNum.style.display = '';
    };
    svg.onmouseleave = function () {
      hoverDot.style.display = 'none';
      hoverNum.style.display = 'none';
    };

    // 日期范围
    var a = rows[0].date, b = rows[rows.length - 1].date;
    document.getElementById('chartRange').textContent =
      (a.getMonth() + 1) + '/' + a.getDate() + ' – ' + (b.getMonth() + 1) + '/' + b.getDate();
    document.getElementById('avg7').textContent = fmtAvg(avg7All());

  }

  /* ---------- 按键明细表 ---------- */

  function renderTable() {
    var body = document.getElementById('keyBody');
    body.textContent = '';
    var profile = activeProfile();
    var vis = visibleKeys();
    var totals = lifetimeTotals();
    var todayRow = rowAt(0);

    var visClickToday = 0;
    vis.forEach(function (k) { if (!k.wheel) visClickToday += todayRow.keys[k.id] || 0; });

    function numCell(text, strong) {
      var td = el('td', 'td-num' + (strong ? ' td-strong' : ''), text);
      return td;
    }

    vis.forEach(function (k) {
      var tr = el('tr');
      var today = todayRow.keys[k.id] || 0;

      var nameTd = el('td', 'td-name');
      nameTd.appendChild(el('span', null, keyName(k.id)));
      if (kNameCustom(k.id)) nameTd.appendChild(el('span', 'keytag', k.en));
      tr.appendChild(nameTd);

      // 占比（只对点击键，滚轮不参与）
      var barTd = el('td');
      var share = el('span', 'share');
      var track = el('span', 'share__track');
      var fill = el('span', 'share__fill');
      var ratio = (k.wheel || !visClickToday) ? 0 : today / visClickToday;
      fill.style.width = Math.max(0, Math.min(100, ratio * 100)) + '%';
      if (k.wheel) fill.style.background = 'var(--ink-4)';
      track.appendChild(fill);
      share.appendChild(track);
      share.appendChild(el('span', 'share__val', k.wheel ? '—' : (ratio * 100).toFixed(1) + '%'));
      barTd.appendChild(share);
      tr.appendChild(barTd);

      tr.appendChild(numCell(fmtShort(today), true));
      tr.appendChild(numCell(fmtAvg(avg7For(k.id))));

      if (k.wheel) {
        var wt = numCell(fmtFull(totals.wheel));
        wt.title = '滚轮累计格数，不计入点击总数';
        tr.appendChild(wt);
      } else {
        tr.appendChild(numCell(fmtShort(totals[k.id])));
      }

      // 寿命
      var lifeTd = el('td', 'td-num');
      var used = profile.used[k.id] || 0;
      var lp = pctOf(used, lifeLimit(profile, k.id));
      var life = el('span', 'life-cell');
      life.appendChild(el('i', lifeCellClass(lp)));
      life.appendChild(el('span', null, lp == null ? '—' : lp.toFixed(2) + '%'));
      if (lp != null) life.title = fmtFull(used) + ' / ' + fmtFull(lifeLimit(profile, k.id)) + ' 次';
      lifeTd.appendChild(life);
      tr.appendChild(lifeTd);

      body.appendChild(tr);
    });

    // 合计行：表中显示各点击键相加（不含滚轮、隐藏键不计入）
    var trTotal = el('tr', 'is-total');
    trTotal.appendChild(el('td', 'td-name', '合计'));
    trTotal.appendChild(el('td'));
    var visClickAvg7 = 0;
    vis.forEach(function (k) { if (!k.wheel) visClickAvg7 += avg7For(k.id); });
    var visClickTotal = 0;
    vis.forEach(function (k) { if (!k.wheel) visClickTotal += totals[k.id]; });
    trTotal.appendChild(numCell(fmtShort(visClickToday), true));
    trTotal.appendChild(numCell(fmtAvg(visClickAvg7)));
    trTotal.appendChild(numCell(fmtShort(visClickTotal)));
    var wavg = weightedLifePct(lifeItems(profile, vis));
    var lifeTd = el('td', 'td-num');
    var life = el('span', 'life-cell');
    life.appendChild(el('i', lifeCellClass(wavg)));
    life.appendChild(el('span', null, wavg == null ? '—' : wavg.toFixed(2) + '%'));
    lifeTd.appendChild(life);
    trTotal.appendChild(lifeTd);
    body.appendChild(trTotal);
  }

  function kNameCustom(id) {
    return !!state.names[id] && state.names[id] !== KEY_BY_ID[id].label;
  }

  /* ---------- 热力日历 ---------- */

  /* 月视图：固定 5 行 × 7 列 = 35 格。
     本月 1 号所在周为第一行，前后不足的用上月/下月补齐。 */
  function monthStart(d) { return new Date(d.getFullYear(), d.getMonth(), 1); }
  function addMonths(d, n) { return new Date(d.getFullYear(), d.getMonth() + n, 1); }

  function renderCal() {
    var grid = document.getElementById('calGrid');
    if (!grid) return;
    grid.textContent = '';
    var today = data.today;
    var cur = state.calMonth || monthStart(today);
    var first = monthStart(cur);
    var last = new Date(first.getFullYear(), first.getMonth() + 1, 0);
    var gridStart = addDays(first, -((first.getDay() + 6) % 7));

    var byDate = {};
    data.days.forEach(function (r) { byDate[dateKey(r.date)] = r; });

    // 标题与翻页按钮状态
    var title = document.getElementById('calTitle');
    if (title) title.textContent = first.getFullYear() + ' 年 ' + (first.getMonth() + 1) + ' 月';
    var prevBtn = document.getElementById('calPrev');
    var nextBtn = document.getElementById('calNext');
    var isCurMonth = (first.getFullYear() === today.getFullYear() && first.getMonth() === today.getMonth());
    if (nextBtn) nextBtn.disabled = isCurMonth;
    if (prevBtn) prevBtn.disabled = false;

    // 第一遍：取 35 格数值。本月内的格子参与峰值/最小值计算
    var cells = [];
    var peak = 0;
    var peakKey = '';
    var low = -1;
    for (var i = 0; i < 35; i++) {
      var day = addDays(gridStart, i);
      var row = byDate[dateKey(day)];
      var has = !!row && !row.missing;
      var cnt = has ? clickSum(row.keys) : 0;
      var inMonth = (day.getMonth() === first.getMonth() && day.getFullYear() === first.getFullYear());
      cells.push({ day: day, has: has, cnt: cnt, inMonth: inMonth });
      if (inMonth && cnt > peak) { peak = cnt; peakKey = dateKey(day); }
      if (inMonth && cnt > 0 && (low < 0 || cnt < low)) low = cnt;
    }

    // 第二遍：画圆点。直径线性映射；本月外的补齐日标上月/下月
    cells.forEach(function (c) {
      var cell = el('div', 'cal__cell');
      var isToday = dateKey(c.day) === dateKey(today);
      var isFuture = c.day > today;
      var isPeak = peak > 0 && dateKey(c.day) === peakKey;

      var dot = el('div', 'cal__dot');
      var val = el('span', 'cal__val');

      if (!c.inMonth) {
        // 上月 / 下月补齐日：只标月份，不画点
        cell.classList.add('cal__cell--out');
        var side = c.day < first ? '上月' : '下月';
        val.textContent = side;
        cell.title = cnDate(c.day) + ' ' + weekdayCN(c.day) + ' · ' + side;
      } else if (isFuture) {
        cell.classList.add('cal__cell--future');
        val.textContent = '—';
        cell.title = '还没到这一天';
      } else if (!c.has) {
        dot.classList.add('cal__dot--none');
        val.textContent = '空';
        cell.title = cnDate(c.day) + ' ' + weekdayCN(c.day) + ' · 无记录';
      } else {
        // 直径线性映射：最小值 -> DOT_MIN，峰值 -> DOT_MAX（涨幅 40%）
        var ratio = (peak > low) ? (c.cnt - low) / (peak - low) : 1;
        var d = DOT_MIN + (DOT_MAX - DOT_MIN) * Math.min(1, Math.max(0, ratio));
        dot.style.width = d.toFixed(1) + 'px';
        dot.style.height = d.toFixed(1) + 'px';
        if (c.cnt === 0) dot.classList.add('cal__dot--zero');
        else dot.style.background = heatColor(c.cnt, peak, low);
        if (isToday) dot.classList.add('cal__dot--today');
        if (isPeak && !isToday) cell.classList.add('cal__cell--peak');
        val.textContent = fmtFull(c.cnt);
        cell.title = cnDate(c.day) + ' ' + weekdayCN(c.day) + ' · ' + fmtFull(c.cnt) + ' 次';
      }

      cell.appendChild(dot);
      cell.appendChild(val);
      if (isToday) cell.classList.add('cal__cell--today');

      cell.addEventListener('mouseenter', function () {
        document.getElementById('heatNote').textContent = cell.title;
      });
      cell.addEventListener('mouseleave', function () {
        document.getElementById('heatNote').textContent = '';
      });

      grid.appendChild(cell);
    });

  }

  /* ---------- 顶栏状态行 + 权限提示 ---------- */

  function renderStatus() {
    var line = document.getElementById('statusLine');
    var elevated = !!(data.settings && data.settings.elevated);
    if (line) {
      line.textContent = data.status || (
        'v' + APP_VERSION + ' · 运行中 · ' + (elevated ? '管理员权限' : '普通权限') +
        ' · 自启动：' + (data.settings && data.settings.autostart ? '已开启' : '未开启'));
    }
    // 非管理员权限才提示：黄色 ⚠ 胶囊紧挨着「以管理员身份重启」
    var warn = document.getElementById('adminWarn');
    if (warn) warn.hidden = elevated;
  }

  /* =======================================================
     7. 渲染 · 设置页
     ======================================================= */

  function renderSettings() {
    var rows = document.getElementById('keyRows');
    rows.textContent = '';

    ALL_KEYS.forEach(function (k) {
      var row = el('div', 'row');

      var nameInput = el('input', 'input');
      nameInput.type = 'text';
      nameInput.value = keyName(k.id);
      nameInput.setAttribute('aria-label', k.label + ' 显示名');
      nameInput.addEventListener('input', function () {
        state.names[k.id] = nameInput.value.trim() || KEY_BY_ID[k.id].label;
        renderHome();
        renderSettingsLabels();
      });
      nameInput.addEventListener('change', function () {
        act('set_key_label', { key: k.id, value: nameInput.value });
      });

      row.appendChild(el('label', 'row__label', k.label));
      row.appendChild(nameInput);

      if (k.fixed) {
        row.appendChild(el('span', 'muted small', '固定显示'));
      } else {
        var lab = el('label', 'switch');
        var cb = el('input');
        cb.type = 'checkbox';
        cb.checked = !state.hidden[k.id];
        cb.addEventListener('change', function () {
          state.hidden[k.id] = !cb.checked;
          act('set_key_hidden', { key: k.id, hidden: !cb.checked });
          renderHome();
        });
        lab.appendChild(cb);
        lab.appendChild(el('span', 'switch__ui'));
        lab.appendChild(el('span', 'small', '在首页显示'));
        row.appendChild(lab);
      }
      rows.appendChild(row);
    });

    var auto = document.getElementById('autoStart');
    var warn = document.getElementById('autoStartWarn');
    auto.checked = !!(data.settings && data.settings.autostart);
    function syncAuto() {
      warn.hidden = auto.checked;
    }
    auto.onchange = function () {
      state.autostart = auto.checked;
      syncAuto();
      act('set_autostart', { value: auto.checked });
    };
    syncAuto();
    var bp = document.getElementById('backupPath');
    if (bp) bp.textContent = (data.settings && data.settings.backup_dir) || '';
    var dp = document.getElementById('dataPath');
    if (dp) dp.textContent = (data.settings && data.settings.data_file) || '';
  }

  function renderSettingsLabels() { /* 名称改动后刷新表格即可，标签由 input 自身承载 */ }

  /* =======================================================
     8. 渲染 · 鼠标档案页
     ======================================================= */

  function renderProfiles() {
    var list = document.getElementById('profileList');
    list.textContent = '';

    data.profiles.forEach(function (p) {
      var isActive = p.id === state.activeProfileId;
      var card = el('div', 'profile' + (isActive ? ' is-active' : ''));

      var top = el('div', 'profile__top');
      top.appendChild(el('span', 'profile__name', p.name));
      top.appendChild(el('span', 'profile__meta',
        [p.device, '自 ' + p.since, isActive ? '使用中' : '', p.hwid ? '已绑定设备' : '']
          .filter(function (s) { return !!s; }).join(' · ')));

      var acts = el('div', 'profile__actions');
      if (!isActive) {
        var use = el('button', 'btn btn--sm btn--primary', '设为当前');
        use.addEventListener('click', function () {
          state.activeProfileId = p.id;
          act('switch_profile', { id: p.id });
          renderAll();
          toast('已切换到档案「' + p.name + '」');
        });
        acts.appendChild(use);
      }
      var edit = el('button', 'btn btn--sm', '编辑');
      edit.addEventListener('click', function () { openProfileForm(p); });
      acts.appendChild(edit);
      var del = el('button', 'btn btn--sm btn--quiet-danger', '删除');
      del.addEventListener('click', function () { confirmDeleteProfile(p); });
      acts.appendChild(del);
      top.appendChild(acts);
      card.appendChild(top);

      var life = el('div', 'profile__life');
      var lp = weightedLife(p);
      var lab = el('span', 'life-cell');
      lab.appendChild(el('i', lifeCellClass(lp)));
      lab.appendChild(el('span', null, lp == null ? '未统计' : lp.toFixed(2) + '%'));
      life.appendChild(lab);

      var bar = el('span', 'profile__bar');
      var fill = el('i');
      fill.style.width = Math.max(2, Math.min(100, lp == null ? 0 : lp)) + '%';
      fill.style.background = lp == null ? 'var(--ink-4)' : 'var(--ac)';
      bar.appendChild(fill);
      life.appendChild(bar);

      var usedTotal = 0;
      ALL_KEYS.forEach(function (k) { usedTotal += p.used[k.id] || 0; });
      life.appendChild(el('span', null, '累计 ' + fmtFull(usedTotal) + ' 次'));

      // 逐键寿命
      var detail = el('div', 'profile__keys');
      ALL_KEYS.filter(function (k) { return p.used[k.id]; }).forEach(function (k) {
        var cellK = el('div', 'pk');
        cellK.appendChild(el('span', null, keyName(k.id)));
        var pp2 = pctOf(p.used[k.id], lifeLimit(p, k.id));
        var b2 = el('b', 'tnum', pp2 == null ? '—' : pp2.toFixed(2) + '%');
        cellK.appendChild(b2);
        detail.appendChild(cellK);
      });
      life.appendChild(detail);

      card.appendChild(life);
      list.appendChild(card);
    });
  }

  /* =======================================================
     9. 对话框
     ======================================================= */

  var scrim = document.getElementById('scrim');
  var modal = document.getElementById('modal');
  var modalTitle = document.getElementById('modalTitle');
  var modalBody = document.getElementById('modalBody');
  var modalFoot = document.getElementById('modalFoot');
  var modalOnClose = null;

  function openModal(title, buildBody, buttons, onClose) {
    modalTitle.textContent = title;
    modalBody.textContent = '';
    modalFoot.textContent = '';
    buildBody(modalBody);
    (buttons || []).forEach(function (b) {
      var btn = el('button', 'btn' + (b.primary ? ' btn--primary' : '') + (b.danger ? ' btn--quiet-danger' : ''), b.label);
      btn.type = 'button';
      btn.addEventListener('click', function () {
        if (b.action) b.action();
        if (b.keepOpen !== true) closeModal();
      });
      modalFoot.appendChild(btn);
    });
    modalOnClose = onClose || null;
    scrim.hidden = false;
  }

  function closeModal() {
    scrim.hidden = true;
    if (modalOnClose) { var f = modalOnClose; modalOnClose = null; f(); }
  }

  scrim.addEventListener('click', function (ev) {
    if (ev.target === scrim) closeModal();
  });

  document.addEventListener('keydown', function (ev) {
    if (ev.key === 'Escape' && !scrim.hidden) closeModal();
  });

  /* ---- 免责声明 ---- */
  function openDisclaimer() {
    openModal('使用前说明', function (body) {
      body.appendChild(el('p', null,
        '本工具通过系统级鼠标钩子统计按键点击次数，纯本地运行：' +
        '不联网、不上传、无遥测、无云服务，所有记录只保存在你电脑的文档目录里。'));
      var ul = el('ul', 'modal__list');
      [
        '统计范围：左键 / 右键 / 中键 / 侧键1 / 侧键2 五类点击，滚轮单独按「格」记录，不计入点击总数。',
        '权限：非管理员权限时，游戏内（独占输入 / UIPI）的点击不会被统计到。',
        '统计口径：今日、近 7 天日均、累计总计三套口径互不相同，热力日历显示近 28 天。',
        '寿命：按档案起始日以来各键用量 ÷ 额定寿命估算，只是参考值，受环境影响很大。'
      ].forEach(function (t) {
        var li = el('li', 'modal__opt');
        li.appendChild(el('span', null, t));
        ul.appendChild(li);
      });
      body.appendChild(ul);
    }, [
      { label: '我知道了', primary: true, action: function () {
        act('set_disclaimer_ok', {});
      } }
    ]);
  }

  /* ---- 备份恢复 ---- */
  function renderAbout() {
    var a = data.about || ABOUT_FALLBACK;
    var body = document.getElementById('aboutBody');
    body.textContent = '';
    document.getElementById('aboutVer').textContent =
      '鼠标点击次数记录 v' + a.version + '　' + a.byline;

    body.appendChild(el('h2', null, '免责声明'));
    body.appendChild(el('p', null, a.disclaimer));
    var agree = el('p', null, a.disclaimer_agree);
    agree.style.color = 'var(--accent)';
    agree.style.fontWeight = '600';
    body.appendChild(agree);

    body.appendChild(el('h2', null, '使用说明'));
    var help = el('p', null, '');
    help.style.whiteSpace = 'pre-line';
    help.textContent = a.help;
    body.appendChild(help);

    var link = el('p');
    var anchor = el('a', null, 'GitHub 主页：' + a.github);
    anchor.href = a.github;
    anchor.style.color = 'var(--accent)';
    link.appendChild(anchor);
    body.appendChild(link);
  }

  function openRestore() {
    act('list_backups', {}, { silent: true }).then(function (r) {
      if (!r || !r.ok) {
        toast((r && (r.error || r.message)) || '备份目录读取失败');
        return;
      }
      openModal('从备份恢复', function (body) {
        body.appendChild(el('p', null, '备份位置：' + (r.dir || '')));
        var list = el('div', 'modal__list');
        (r.names || []).forEach(function (name) {
          var opt = el('div', 'modal__opt');
          opt.appendChild(el('b', null, name));
          opt.addEventListener('click', function () {
            closeModal();
            act('restore_backup', { name: name });
          });
          list.appendChild(opt);
        });
        if (!(r.names || []).length) {
          list.appendChild(el('p', 'muted small', '备份目录里暂时没有备份文件。'));
        }
        body.appendChild(list);
      }, [{ label: '取消' }]);
    });
  }

  function confirmDeleteProfile(p) {
    openModal('删除鼠标档案', function (body) {
      body.appendChild(el('p', null,
        '「' + p.name + '」将从档案列表中删除（名称、微动、寿命上限、按键显隐）。\n'
        + '历史点击数据不会被删除；若删除的是当前档案，会自动切换到其它档案。'));
    }, [
      { label: '取消' },
      {
        label: '确认删除', danger: true, action: function () {
          act('delete_profile', { id: p.id });
        }
      }
    ]);
  }

  function openProfileForm(existing) {
    var p = existing || {
      id: '', name: '', device: '', since: dateKey(data.today),
      life: {}, labels: {}, hidden: []
    };
    var inputs = {};
    var boundHwid = p.hwid || '';
    var alive = true;
    var binding = false;

    openModal(existing ? '编辑鼠标档案' : '新建鼠标档案', function (body) {
      var form = el('div', 'form');

      function field(label, value, placeholder) {
        var row = el('div', 'form__row');
        row.appendChild(el('label', null, label));
        var input = el('input', 'input');
        input.type = 'text';
        input.value = value || '';
        if (placeholder) input.placeholder = placeholder;
        row.appendChild(input);
        form.appendChild(row);
        return input;
      }

      inputs.name = field('鼠标名称 *', p.name, '必填');
      inputs.device = field('微动型号', p.device, '例如：罗技 G Pro X');
      inputs.since = field('起始日期', p.since, 'YYYY-MM-DD');
      body.appendChild(form);

      var hwRow = el('div', 'form__row form__row--hw');
      hwRow.appendChild(el('label', null, '绑定鼠标'));
      var hwLine = el('div', 'hwbind');
      var hwBtn = el('button', 'btn btn-sm btn-outline hwbind__btn', '点击绑定鼠标到此档案');
      hwBtn.type = 'button';
      var hwText = el('span', 'hwbind__txt', '');
      var hwClear = el('button', 'btn btn-xs btn-ghost hwbind__clear', '解绑');
      hwClear.type = 'button';
      hwLine.appendChild(hwBtn);
      hwLine.appendChild(hwText);
      hwLine.appendChild(hwClear);
      hwRow.appendChild(hwLine);
      body.appendChild(hwRow);

      function syncHwUi() {
        hwText.textContent = boundHwid ? ('已绑定 ' + boundHwid) : '未绑定';
        hwClear.hidden = !boundHwid || binding;
        hwBtn.disabled = binding;
      }

      hwClear.addEventListener('click', function () {
        if (binding) return;
        boundHwid = '';
        syncHwUi();
      });

      hwBtn.addEventListener('click', function () {
        if (binding) return;
        binding = true;
        hwBtn.textContent = '请用目标鼠标点一下…';
        hwBtn.classList.add('is-listening');
        syncHwUi();
        act('bind_mouse_click', {}, { silent: true }).then(function (r) {
          binding = false;
          if (!alive || !hwBtn.isConnected) return;
          hwBtn.textContent = '点击绑定鼠标到此档案';
          hwBtn.classList.remove('is-listening');
          if (r && r.ok && r.hwid) {
            boundHwid = r.hwid;
            toast('已识别鼠标 ' + r.hwid + '，保存档案后生效');
          } else {
            toast((r && r.error) || '未检测到点击，请重试');
          }
          syncHwUi();
        });
      });
      syncHwUi();

      body.appendChild(el('p', 'muted small', '额定寿命（万次，选填；留空＝不统计该键）'));
      var grid = el('div', 'form__grid');
      ALL_KEYS.forEach(function (k) {
        var row = el('div', 'form__row');
        row.appendChild(el('label', null, k.label));
        var input = el('input', 'input');
        input.type = 'text';
        input.placeholder = '—';
        var limit = lifeLimit(p, k.id);
        input.value = limit ? String(Math.round(limit / 10000)) : '';
        row.appendChild(input);
        grid.appendChild(row);
        inputs['life_' + k.id] = input;
      });
      body.appendChild(grid);
    }, [
      { label: '取消' },
      {
        label: existing ? '保存' : '创建', primary: true, keepOpen: true,
        action: function () {
          if (binding) { toast('正在等待鼠标点击，请先点一下鼠标或取消重开'); return; }
          var name = (inputs.name.value || '').trim();
          if (!name) { toast('请填写鼠标名称'); return; }
          var life = {};
          ALL_KEYS.forEach(function (k) {
            var v = (inputs['life_' + k.id].value || '').trim();
            if (v === '') return;
            var n = parseFloat(v);
            if (!isNaN(n) && n > 0) life[k.id] = Math.round(n * 10000);
          });
          closeModal();
          act('save_profile', {
            id: existing ? p.id : null, name: name,
            switch: inputs.device.value, since: inputs.since.value, life: life,
            hwid: boundHwid
          });
        }
      }
    ], function () { alive = false; });
  }

  function openBackupDirDialog() {
    var input;
    openModal('更改备份位置', function (body) {
      body.appendChild(el('p', 'muted small', '新备份文件夹绝对路径（留空＝默认 数据目录\\backups）'));
      var form = el('div', 'form');
      var row = el('div', 'form__row');
      row.appendChild(el('label', null, '路径'));
      input = el('input', 'input');
      input.type = 'text';
      input.value = data.settings.backup_dir || '';
      row.appendChild(input);
      form.appendChild(row);
      body.appendChild(form);
    }, [
      { label: '取消' },
      {
        label: '保存', primary: true, action: function () {
          act('set_backup_dir', { path: input.value });
        }
      }
    ]);
  }

  /* =======================================================
     10. 提示条
     ======================================================= */

  var toastNode = null, toastTimer = null;

  function toast(msg) {
    if (!toastNode) {
      toastNode = el('div', 'app-toast');
      document.body.appendChild(toastNode);
    }
    toastNode.textContent = msg;
    toastNode.classList.add('is-on');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      toastNode.classList.remove('is-on');
    }, 2600);
  }

  /* =======================================================
     11. 主题 / 导航 / 实时
     ======================================================= */

  var root = document.documentElement;
  var darkMQ = window.matchMedia('(prefers-color-scheme: dark)');

  function applyTheme(mode) {
    mode = 'light';                 // 只保留浅色模式
    state.themeMode = mode;
    root.setAttribute('data-theme-mode', mode);
    root.setAttribute('data-theme', mode === 'auto' ? (darkMQ.matches ? 'dark' : 'light') : mode);
    document.querySelectorAll('[data-theme-set]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.getAttribute('data-theme-set') === mode));
    });
    renderCal();
    renderHeatLegend();
  }

  if (darkMQ.addEventListener) {
    darkMQ.addEventListener('change', function () {
      if (state.themeMode === 'auto') applyTheme('auto');
    });
  }

  document.querySelectorAll('[data-theme-set]').forEach(function (b) {
    b.addEventListener('click', function () {
      var m = b.getAttribute('data-theme-set');
      applyTheme(m);
      act('set_theme', { mode: m });
    });
  });

  function goPage(id) {
    state.page = id;
    document.querySelectorAll('.page').forEach(function (p) {
      p.classList.toggle('is-active', p.getAttribute('data-page') === id);
    });
    renderNav();
    if (id === 'home') requestAnimationFrame(renderChart);
    if (id === 'calendar') { renderCal(); renderHeatStats(); renderHeatLegend(); }
    if (id === 'profiles') renderProfiles();
    if (id === 'settings') renderSettings();
    if (id === 'about') renderAbout();
  }

  function renderAll() {
    renderNav();
    renderChip();
    renderHome();
    renderSettings();
    renderProfiles();
    renderAbout();
  }

  /* ---- 按钮 ---- */

  document.getElementById('btnAdmin').addEventListener('click', function () {
    act('restart_as_admin', {});
  });
  document.getElementById('btnHide').addEventListener('click', function () {
    act('hide_window', {});
  });
  document.getElementById('btnQuit').addEventListener('click', function () {
    openModal('退出程序', function (body) {
      body.appendChild(el('p', null, '退出后不再统计点击，需要重新启动程序。'));
    }, [
      { label: '取消' },
      { label: '退出', danger: true, action: function () { act('quit', {}); } }
    ]);
  });
  document.getElementById('profileChip').addEventListener('click', function () { goPage('profiles'); });
  document.getElementById('btnBackup').addEventListener('click', function () {
    act('manual_backup', {});
  });
  document.getElementById('btnRestore').addEventListener('click', openRestore);
  document.getElementById('btnChangeDir').addEventListener('click', function () {
    openBackupDirDialog();
  });
  document.getElementById('btnOpenFolder').addEventListener('click', function () {
    act('open_data_folder', {});
  });
  document.getElementById('btnNewProfile').addEventListener('click', function () { openProfileForm(null); });
  document.querySelectorAll('[data-atab]').forEach(function (b) {
    b.addEventListener('click', function () {
      var k = b.getAttribute('data-atab');
      document.getElementById('aboutBody').setAttribute('data-atab', k);
      document.querySelectorAll('[data-atab]').forEach(function (x) {
        var on = x === b;
        x.classList.toggle('tab-active', on);
        x.setAttribute('aria-selected', on ? 'true' : 'false');
      });
    });
  });
  var calPrev = document.getElementById('calPrev');
  var calNext = document.getElementById('calNext');
  if (calPrev) calPrev.addEventListener('click', function () {
    state.calMonth = addMonths(state.calMonth || monthStart(data.today), -1);
    renderCal(); renderHeatStats();
  });
  if (calNext) calNext.addEventListener('click', function () {
    var cur = state.calMonth || monthStart(data.today);
    var nxt = addMonths(cur, 1);
    if (nxt > monthStart(data.today)) return;
    state.calMonth = nxt;
    renderCal(); renderHeatStats();
  });


  /* ---- 尺寸变化 ---- */

  var resizeTimer = null;
  window.addEventListener('resize', function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () {
      if (state.page === 'home') renderChart();
    }, 120);
  });

  function act(action, args, opt) {
    opt = opt || {};
    if (!LIVE) {
      if (opt.mock) toast(opt.mock);
      return Promise.resolve({ ok: true });
    }
    return apiPost(action, args).then(function (r) {
      if (!r) return r;
      if (r.ok === false) {
        toast(r.error || r.message || '操作失败');
      } else if (r.message && !opt.silent) {
        toast(r.message);
      }
      return r;
    }).catch(function (e) {
      toast('操作失败：' + e.message);
    });
  }

  var titlebarReady = false;

  // 窗口拉伸：四边 8px 拖拽带。无边框窗口的客户区被网页盖满，
  // 系统命中测试到不了外壳，所以由网页把「按住边缘」报给 start_resize。
  function setupResizeZones() {
    var E = 8, C = 14;
    var zones = [
      ['n',  'left:0;right:0;top:0;height:' + E + 'px;cursor:ns-resize'],
      ['s',  'left:0;right:0;bottom:0;height:' + E + 'px;cursor:ns-resize'],
      ['w',  'top:0;bottom:0;left:0;width:' + E + 'px;cursor:ew-resize'],
      ['e',  'top:0;bottom:0;right:0;width:' + E + 'px;cursor:ew-resize'],
      ['nw', 'left:0;top:0;width:' + C + 'px;height:' + C + 'px;cursor:nwse-resize'],
      ['ne', 'right:0;top:0;width:' + C + 'px;height:' + C + 'px;cursor:nesw-resize'],
      ['sw', 'left:0;bottom:0;width:' + C + 'px;height:' + C + 'px;cursor:nesw-resize'],
      ['se', 'right:0;bottom:0;width:' + C + 'px;height:' + C + 'px;cursor:nwse-resize']
    ];
    zones.forEach(function (z) {
      var d = document.createElement('div');
      d.className = 'rz rz--' + z[0];
      d.style.cssText = 'position:fixed;z-index:9000;' + z[1];
      d.addEventListener('mousedown', function (e) {
        if (e.button !== 0) return;
        e.preventDefault();
        act('start_resize', { edge: z[0] });
      });
      document.body.appendChild(d);
    });
  }

  function setupTitleBar() {
    if (titlebarReady) return;
    titlebarReady = true;
    var bar = document.getElementById('titlebar');
    if (!bar) return;
    setupResizeZones();

    var min = document.getElementById('wMin');
    var max = document.getElementById('wMax');
    var close = document.getElementById('wClose');
    if (min) min.addEventListener('click', function () { act('minimize_window', {}); });
    if (max) max.addEventListener('click', function () {
      act('maximize_window', {});
      document.documentElement.classList.toggle('is-max');
    });
    // × 与原程序一致：只是隐藏到后台，程序继续在托盘记录
    if (close) close.addEventListener('click', function () { act('hide_window', {}); });

    function isButton(e) {
      return !!(e.target.closest && e.target.closest('button'));
    }
    bar.addEventListener('mousedown', function (e) {
      if (e.button !== 0 || isButton(e)) return;
      e.preventDefault();          // 别让网页自己开始选中/拖拽，按住顶栏才干净
      act('start_drag', {});       // 偏移由外壳按真实光标算，网页只负责说「开始拖」
    });
    bar.addEventListener('dragstart', function (e) { e.preventDefault(); });
    bar.addEventListener('dblclick', function (e) {
      if (isButton(e)) return;
      act('maximize_window', {});
      document.documentElement.classList.toggle('is-max');
    });
  }

  function applyState(s) {
    LIVE = true;
    data.today = parseISO(s.today);
    data.days = (s.days || []).map(function (d) {
      return { date: parseISO(d.date), missing: !d.present, present: !!d.present, keys: d.keys || {} };
    });
    data.totals = s.totals || {};
    data.recordedDays = s.recorded_days || 0;
    data.profiles = (s.profiles || []).map(function (p) {
      return {
        id: p.id, name: p.name, device: p.device, since: p.since, added: p.added,
        active: p.active, used: p.used || {}, life: p.life || {},
        labels: p.labels || {}, hidden: p.hidden || [], hwid: p.hwid || ''
      };
    });
    var prof = data.profiles.filter(function (p) { return p.active; })[0] || data.profiles[0];
    state.activeProfileId = prof ? prof.id : null;
    state.hidden = {};
    (prof ? prof.hidden : []).forEach(function (k) { state.hidden[k] = true; });
    state.names = (prof ? prof.labels : {}) || {};
    data.settings = s.settings || data.settings;
    data.status = s.status || '';
    data.about = s.about || data.about;
    data.app = !!s.app;
    data.silent = !!s.silent;              // 开机静默启动
    data.windowShown = !!s.window_shown;   // 窗口是否已经显示过一次
    document.body.classList.toggle('is-app', data.app);
  }

  var disclaimerOpened = false;

  function maybeOpenDisclaimer() {
    if (disclaimerOpened) return;
    if (!data.settings || data.settings.disclaimer_ok) return;
    // 开机静默启动：窗口先藏着，等用户第一次把它叫出来（托盘双击）再弹，
    // 别在登录的时候对着用户弹免责声明。
    if (data.silent && !data.windowShown) return;
    disclaimerOpened = true;
    setTimeout(openDisclaimer, 200);
  }

  // 外壳在窗口第一次显示出来时会调它（开机静默启动：先藏后显）
  window.__mcShow = function () {
    data.windowShown = true;
    maybeOpenDisclaimer();
  };

  function renderLive(first) {
    renderChip();
    renderHome();
    if (state.page === 'profiles') renderProfiles();
    if (data.app) setupTitleBar();
    if (first) {
      var tp = params.get('theme');
      applyTheme(tp === 'dark' || tp === 'light' ? tp : (data.settings.theme || 'light'));
      renderSettings();
      renderAbout();
    }
    maybeOpenDisclaimer();
  }

  function poll() {
    if (!LIVE) return;
    apiGet('/api/state').then(function (s) {
      var first = !LIVE;
      applyState(s);
      renderLive(first);
    }).catch(function () { /* 服务断了就保持最后一次数据 */ });
  }

  /* =======================================================
     12. 初始化
     ======================================================= */

  var tp = params.get('theme');
  applyTheme(tp === 'dark' || tp === 'light' ? tp : 'light');

  var startPage = params.get('page');
  if (startPage && NAV_ITEMS.some(function (i) { return i.id === startPage; })) {
    state.page = startPage;
  }

  renderAll();
  goPage(state.page);

  // 先试本地服务；连不上就当离线示例
  apiGet('/api/state').then(function (s) {
    applyState(s);
    renderLive(true);
    setInterval(poll, 1000);
  }).catch(function () {
    // 离线：保留示例数据
  });

  window.__demo = { state: state, data: data, goPage: goPage, render: renderAll };

})();
