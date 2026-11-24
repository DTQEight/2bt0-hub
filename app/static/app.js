// 2bt0 资源库前端：电影 / 电视剧 / 本地磁力库 / 同步 / 日志

const state = {
  tab: "movie", // movie | tv | local | sync | logs | cloud115（后三个需登录后台）
  admin: false, // 是否已登录后台管理（由 /api/admin/session 决定）
  adminUser: "",
  page: 1,
  q: "",
  person: "", // 非空＝只看该演职人员（演员/导演/编剧）参与的影片，点详情卡里的名字设置
  // 电影 / 电视剧 Tab 就是本地库分板块的片名海报墙，只有「本地磁力库」看全部版本列表
  localCategory: "电影", // 本地库当前板块（local Tab 下可切 电影/电视剧/全部）
  localView: "groups", // groups=按片名海报墙 | items=全部版本列表
  localSort: "last", // 排序：last=最新发布 | score=评分最高 | votes=评分人数 | years=上映时间 | versions=版本数
  // 筛选条（分类参考主站影片库筛选）：前五项是标签，其余是高级筛选
  localFilters: {
    ftype: "", farea: "", fyears: "", fquality: "", ftag: "",
    votesMin: 0, scoreMin: 0, scoreMax: 10, imdbOnly: false,
  },
  movieId: "", // 非空＝正在看某部影片的全部版本
  movieTitle: "", // 该影片片名（分组接口带回，用于详情未拉取时兜底显示）
  quality: "", // 画质桶筛选：空=全部；非空时只看该画质的磁力版本（只用于某部影片的版本列表）
  qualityCounts: null, // 该影片各画质桶的版本数（[{name,count}]），详情页筛选条用
  prevRunning: false,
};

// ---- 全站鉴权：网页自己也带 API 密钥 ----
// 后端对所有 /api/* 校验 X-API-Key（健康检查与查看密钥除外）。网页不豁免，
// 所以在最前面包一层 fetch：凡是同源 /api/ 请求自动补上密钥。
// 密钥从 /api/apikey 取（仅局域网/本机可读），只取一次并缓存；取不到时原样发请求，
// 由各调用方按 401 处理（页面会显示"加载失败：缺少 API 密钥…"）。
let apiKeyPromise = null;
function apiKey() {
  if (!apiKeyPromise) {
    apiKeyPromise = fetch("/api/apikey")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => (d && d.api_key) || "")
      .catch(() => "");
  }
  return apiKeyPromise;
}

const nativeFetch = window.fetch.bind(window);

// 后台管理接口前缀：这些路径只认登录 Cookie（后端 admin_auth.ADMIN_PREFIXES）
const ADMIN_PREFIXES = ["/api/admin", "/api/sync", "/api/movies", "/api/logs",
  "/api/schedule", "/api/bt0cookie", "/api/bt0token", "/api/bt0gate",
  "/api/wecom", "/api/115"];

function isAdminUrl(url) {
  const path = String(url || "").split("?")[0];
  return ADMIN_PREFIXES.some((p) => path.startsWith(p));
}

window.fetch = async (input, init = {}) => {
  const url = typeof input === "string" ? input : (input && input.url) || "";
  // /api/apikey 自身不能再走这段，否则递归
  if (!url.startsWith("/api/") || url.startsWith("/api/apikey")) {
    return nativeFetch(input, init);
  }
  const key = await apiKey();
  let res;
  if (!key) {
    res = await nativeFetch(input, init);
  } else {
    const headers = new Headers(init.headers || {});
    headers.set("X-API-Key", key);
    res = await nativeFetch(input, { ...init, headers });
  }
  // 后台接口 401＝登录态失效（容器重启或超过 12 小时）：退回登录卡片
  if (res.status === 401 && state.admin && isAdminUrl(url)
      && !url.startsWith("/api/admin/login")) {
    state.admin = false;
    state.adminUser = "";
    el["admin-user-name"].textContent = "";
    if (isAdminTab(state.tab)) activateTab();
    showToast("登录已失效，请重新登录");
  }
  return res;
};

// 三个列表 Tab 都读本地库：电影/电视剧按板块看片名海报墙，本地磁力库看全部版本
const TABS = {
  movie: { category: "电影", view: "groups", hint: "搜片名/原名/别名/演员/导演/hash…" },
  tv: { category: "电视剧", view: "groups", hint: "搜片名/原名/别名/演员/导演/hash…" },
  local: { category: "", view: "items", hint: "搜片名/hash/种子名…" },
  sync: {},
  logs: {},
  cloud115: {},
};

const SECTIONS = { 1: "电影", 2: "电视剧" };

const VOTES_MAX = 500000; // 评分人数滑块上限（与主站一致）

const el = {};
for (const id of ["tabs", "q", "search-form", "status", "list", "pager",
  "list-view", "cat-filter",
  "filter-panel", "filter-body", "filter-toggle", "filter-active", "filter-reset",
  "quality-bar",
  "sort-select", "sort-by",
  "movie-head", "sync-view", "sync-grid",
  "schedule-card", "logs-view", "log-box", "log-scroll", "log-refresh",
  "api-card", "waf-card", "token-card", "gate-card", "wecom-card",
  "sync-badge", "sync-badge-text", "sync-stop", "toast",
  "admin-open", "admin-bar", "admin-user-name", "admin-logout",
  "admin-pwd-toggle", "admin-pwd-form", "admin-pwd-old", "admin-pwd-new",
  "admin-user-toggle", "admin-user-form", "admin-new-user", "admin-user-pwd",
  "admin-login-view", "admin-login-form", "admin-user-input", "admin-pass-input",
  "admin-login-btn", "admin-login-msg",
  "cloud115-view",
  "c115-cookie", "c115-save-cookie", "c115-verify", "c115-cookie-status",
  "c115-save-path", "c115-pick-dir", "c115-back-dir", "c115-dir-breadcrumb", "c115-dir-list",
  "c115-stats", "c115-history", "c115-refresh-tasks", "c115-tasks"]) {
  el[id] = document.getElementById(id);
}

let syncTimer = null;
let logTimer = null;

// ---- 通用 ----

function showToast(message) {
  el.toast.textContent = message;
  el.toast.classList.add("show");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.toast.classList.remove("show"), 3200);
}

function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// 海报地址可用性判断：接口给的是本地缓存 /posters/xxx.webp，没缓存才是图床 http(s) 外链。
// 其它值（空、异常协议）一律当没有海报，交给占位块。
function isPosterUrl(u) {
  return /^https?:\/\//i.test(u || "") || /^\/posters\/[\w.-]+$/i.test(u || "");
}

// 站点「上映日期」是一整串多地区原文（逗号分隔，括号里是地区或电影节，顺序不固定），
// 例：2008-10-09(中国大陆),2008-06-27(美国) / 2006-12-09(日本),2007-02-02(美国)
// 详情卡只显示一段：优先含「中国大陆」的那段（可能是"中国大陆点映/网络"），
// 没有就显示首段并把标签改成「首映」，避免把别国首映标成中国内地上映。
function releaseText(raw) {
  // 只在「逗号后面跟着新日期」处切分：段内可能自带逗号（如 2025-07-11(美国,中国大陆)），
  // 直接按逗号切会把这种段截断
  const segs = String(raw || "").split(/[,，](?=\s*\d{4}[-年])/)
    .map((s) => s.trim()).filter(Boolean);
  if (!segs.length) return null;
  const cn = segs.find((s) => s.includes("中国大陆"));
  if (cn) {
    // 括号里只有"中国大陆"时去掉，标签已说明；带"点映/网络/多地区"的保留，那是有用信息
    return { label: "中国大陆上映", value: cn.replace(/[（(]中国大陆[)）]$/, "") };
  }
  return { label: "首映", value: segs[0] };
}

function copyText(text) {
  const done = () => showToast("已复制到剪贴板");
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(done, () => fallbackCopy(text, done));
  } else {
    fallbackCopy(text, done);
  }
}

function fallbackCopy(text, done) {
  const ta = document.createElement("textarea");
  ta.value = text;
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); done(); } catch { showToast("复制失败，请手动复制"); }
  ta.remove();
}

// ---- Tab 切换 ----

function switchTab(tab, push = true) {
  state.tab = tab;
  state.page = 1;
  state.q = "";
  state.movieId = "";
  state.movieTitle = "";
  state.quality = "";
  state.qualityCounts = null;
  // 切 Tab 时按该 Tab 的定位复位视图与板块：电影/电视剧看各自板块的片名海报墙，
  // 本地磁力库看全部板块的全部版本列表
  const cfg = TABS[tab];
  if (cfg.view) {
    state.localView = cfg.view;
    state.localCategory = cfg.category;
  }
  activateTab();
  if (push) pushHistory();
}

function isAdminTab(tab) {
  return tab === "sync" || tab === "logs" || tab === "cloud115";
}

// 按 state.tab 渲染骨架（Tab 高亮、区块显隐、搜索框回填）并加载对应内容。
// 切 Tab 与浏览器后退/前进恢复视图共用这一段
function activateTab() {
  const tab = state.tab;
  for (const btn of el.tabs.querySelectorAll("button")) {
    btn.classList.toggle("active", btn.dataset.tab === tab);
  }
  const isList = ["movie", "tv", "local"].includes(tab);
  // 后台管理：未登录时三个后台 Tab 隐藏，只显示登录卡片
  const needLogin = isAdminTab(tab) && !state.admin;
  for (const btn of el.tabs.querySelectorAll(".admin-tab")) {
    btn.hidden = !state.admin;
  }
  el["search-form"].hidden = !isList; // 搜索栏嵌在顶栏，列表页才显示
  el["list-view"].hidden = !isList;
  el["admin-login-view"].hidden = !needLogin;
  el["admin-bar"].hidden = !(isAdminTab(tab) && state.admin);
  el["sync-view"].hidden = needLogin || tab !== "sync";
  el["logs-view"].hidden = needLogin || tab !== "logs";
  el["cloud115-view"].hidden = needLogin || tab !== "cloud115";
  el.q.value = state.q; // 搜索框内容跟随视图状态（后退恢复时也要回填）
  applyCatFilter();
  if (needLogin) {
    stopSyncPolling();
    stopLogPolling();
    el["sync-badge"].hidden = true;
    renderAdminLogin("");
    return;
  }
  if (tab === "logs") {
    stopSyncPolling();
    startLogPolling();
    loadLogs();
  } else if (tab === "cloud115") {
    stopLogPolling();
    stopSyncPolling();
    loadCloud115();
  } else {
    stopLogPolling();
    if (tab === "sync") {      refreshSyncUI(false); // 立即渲染 + 启动轮询
      loadSchedule();
      loadApiKey();
      loadWafCookie();
      loadLoginToken();
      loadGateCard();
      loadWecomCard();
    } else {
      applySearchbar();
      load();
      refreshSyncUI(false); // 驱动顶栏同步徽标
    }
  }
}

// ---- 浏览器后退 / 前进 ----
// 所有视图变化都把完整状态压入 history：点进影片详情后按「返回」是回海报墙，
// 而不是离开本站（此前没有 pushState，第一次按返回就退出应用了）
function snapshotState() {
  return {
    tab: state.tab, page: state.page, q: state.q, person: state.person,
    localCategory: state.localCategory, localView: state.localView,
    localSort: state.localSort, localFilters: { ...state.localFilters },
    movieId: state.movieId, movieTitle: state.movieTitle,
    quality: state.quality,
  };
}

function pushHistory() {
  history.pushState({ rh: snapshotState() }, "");
}

function restoreState(s) {
  state.tab = s.tab;
  state.page = s.page;
  state.q = s.q;
  state.person = s.person;
  state.localCategory = s.localCategory;
  state.localView = s.localView;
  state.localSort = s.localSort;
  state.movieId = s.movieId;
  state.movieTitle = s.movieTitle;
  state.quality = s.quality || "";
  state.localFilters = { ...s.localFilters };
  activateTab();
}

// 退到进入本站之前的历史条目时没有我们的状态，不拦截，让浏览器正常离开
window.addEventListener("popstate", (e) => {
  if (e.state && e.state.rh) restoreState(e.state.rh);
});

function applySearchbar() {
  const t = TABS[state.tab];
  el.q.placeholder = t.hint || "搜索…";
}

// 板块切换按钮只在「本地磁力库」（全部版本列表）出现；海报墙只存在于电影/电视剧 Tab
function applyCatFilter() {
  const isLocal = state.tab === "local";
  el["cat-filter"].hidden = !isLocal;
  // 筛选条筛的是影片维度数据（类型/地区/年份/画质/标签/评分），只有片名海报墙才有
  const showFilter = state.localView === "groups" && !state.movieId;
  el["filter-panel"].hidden = !showFilter;
  if (!state.movieId) el["movie-head"].replaceChildren();
  if (isLocal) {
    for (const btn of el["cat-filter"].querySelectorAll("button")) {
      btn.classList.toggle("active", btn.dataset.cat === state.localCategory);
    }
  }
  if (showFilter) {
    el["sort-by"].value = state.localSort;
    ensureFilters(state.localCategory);
  }
}

// ---- 筛选条（分类参考主站 2bt0.com 影片库筛选，去掉「仅显示网盘资源」） ----

const filterCache = {}; // category → 各筛选组的可选项
const filterPending = {}; // category → 是否正在请求（避免重复发）

function filtersActive() {
  const f = state.localFilters;
  return !!(state.person || f.ftype || f.farea || f.fyears || f.fquality || f.ftag
    || f.votesMin > 0 || f.scoreMin > 0 || f.scoreMax < 10 || f.imdbOnly);
}

// 评分人数下限：50000 → "5万"（与主站的格式化一致）
function fmtVotesMin(n) {
  return n >= 10000 ? `${(n / 10000).toFixed(n % 10000 ? 1 : 0)}万` : String(n);
}

// 可选项由后端按当前分类的库内实际数据聚合，没拉过的分类按需请求一次
function ensureFilters(category) {
  if (filterCache[category]) {
    renderFilterPanel(filterCache[category]);
    return;
  }
  if (filterPending[category]) return;
  filterPending[category] = true;
  fetch(`/api/filters?category=${encodeURIComponent(category)}`)
    .then((r) => r.json())
    .then((data) => {
      filterCache[category] = data.groups || [];
      // 期间可能已切走，只渲染当前仍需要的那份
      if (state.localCategory === category) {
        renderFilterPanel(filterCache[category]);
      }
    })
    .catch(() => { /* 拉不到就先不显示筛选条 */ })
    .finally(() => { filterPending[category] = false; });
}

function filterTagHtml(key, value, label, active) {
  return `<button type="button" class="filter-tag${active ? " active" : ""}"`
    + ` data-fkey="${key}" data-fval="${escapeHtml(value)}">${escapeHtml(label)}</button>`;
}

function filterRowHtml(label, options) {
  return `<div class="filter-row">
      <span class="filter-label">${escapeHtml(label)}:</span>
      <div class="filter-options">${options}</div>
    </div>`;
}

// 高级筛选：标签触发器 + 滑出弹层（样式与交互对齐主站的 noUiSlider 弹层）
function advTagHtml(kind, label, open) {
  return `<button type="button" class="filter-tag interactive${open ? " popup-open" : ""}"`
    + ` data-adv-toggle="${kind}" aria-expanded="${open}" title="${escapeHtml(label)}"`
    + `>${escapeHtml(label)}<span class="dropdown-arrow">${open ? "▲" : "▼"}</span></button>`;
}

function advSliderHtml(kind) {
  const f = state.localFilters;
  if (kind === "votes") {
    return `<div class="range-slider">
        <div class="rs-track"></div>
        <div class="rs-fill" id="adv-votes-fill"></div>
        <input type="range" class="rs-input" id="f-votes" min="0" max="${VOTES_MAX}"
               step="10000" value="${f.votesMin}" aria-label="评分人数下限">
      </div>
      <div class="rs-pips">${["0", "10万", "20万", "30万", "40万", "50万"]
        .map((t, i) => `<span style="left:${i * 20}%">${t}</span>`).join("")}</div>`;
  }
  return `<div class="range-slider dual">
      <div class="rs-track"></div>
      <div class="rs-fill" id="adv-score-fill"></div>
      <input type="range" class="rs-input rs-min" id="f-score-min" min="0" max="10"
             step="0.1" value="${f.scoreMin}" aria-label="豆瓣评分下限">
      <input type="range" class="rs-input rs-max" id="f-score-max" min="0" max="10"
             step="0.1" value="${f.scoreMax}" aria-label="豆瓣评分上限">
    </div>`;
}

function advFilterHtml() {
  const f = state.localFilters;
  // 标签文案与主站一致：未选显示名称，选了显示「> 10万」「8.3-10.0分」
  const votesLabel = f.votesMin ? `> ${fmtVotesMin(f.votesMin)}` : "评分人数";
  const scoreLabel = (!f.scoreMin && f.scoreMax >= 10)
    ? "评分区间" : `${f.scoreMin.toFixed(1)}-${f.scoreMax.toFixed(1)}分`;
  const modalHtml = (kind, extraCls) => `
    <div class="filter-modal${extraCls}" id="adv-${kind}-modal" hidden>
      <div class="slider-box">
        ${advSliderHtml(kind)}
        <div class="rs-readout" id="adv-${kind}-readout"></div>
      </div>
      <div class="modal-actions">
        <button type="button" data-adv-reset="${kind}">重置</button>
        <button type="button" class="primary" data-adv-ok="${kind}">确定</button>
      </div>
    </div>`;
  return `<div class="filter-row">
      <span class="filter-label">高级筛选:</span>
      <div class="filter-options">
        <div class="adv-item">
          ${advTagHtml("votes", votesLabel, false)}
          ${modalHtml("votes", "")}
        </div>
        <div class="adv-item">
          ${advTagHtml("score", scoreLabel, false)}
          ${modalHtml("score", " range-modal")}
        </div>
        <label class="adv-check">
          <input type="checkbox" id="f-imdb"${f.imdbOnly ? " checked" : ""}> 仅看 IMDb
        </label>
      </div>
    </div>`;
}

// 同步滑块外观：轨道已选段、读数、双手柄重叠时的层级
function syncAdvSliders() {
  const votes = document.getElementById("f-votes");
  if (votes) {
    const v = Number(votes.value);
    document.getElementById("adv-votes-fill").style.width = `${v / VOTES_MAX * 100}%`;
    document.getElementById("adv-votes-readout").textContent =
      v ? `评分人数 ≥ ${fmtVotesMin(v)}` : "不限";
  }
  const lo = document.getElementById("f-score-min");
  const hi = document.getElementById("f-score-max");
  if (lo && hi) {
    const a = Number(lo.value);
    const b = Number(hi.value);
    const fill = document.getElementById("adv-score-fill");
    fill.style.left = `${a * 10}%`;
    fill.style.right = `${100 - b * 10}%`;
    document.getElementById("adv-score-readout").textContent = `${a.toFixed(1)} - ${b.toFixed(1)}`;
    // 两个手柄重合时把下限抬到上层，否则上限在上层，保证两个都能抓
    lo.style.zIndex = a >= b ? 4 : 2;
    hi.style.zIndex = 3;
  }
}

function toggleAdv(kind) {
  const modal = document.getElementById(`adv-${kind}-modal`);
  const open = modal.hidden; // 当前是收起的，就展开
  closeAdv();
  modal.hidden = !open;
  const btn = document.querySelector(`[data-adv-toggle="${kind}"]`);
  if (btn) {
    btn.classList.toggle("popup-open", open);
    btn.setAttribute("aria-expanded", String(open));
    btn.querySelector(".dropdown-arrow").textContent = open ? "▲" : "▼";
  }
  if (open) syncAdvSliders();
}

function closeAdv() {
  for (const m of document.querySelectorAll(".adv-item .filter-modal")) m.hidden = true;
  for (const btn of document.querySelectorAll("[data-adv-toggle]")) {
    btn.classList.remove("popup-open");
    btn.setAttribute("aria-expanded", "false");
    const arrow = btn.querySelector(".dropdown-arrow");
    if (arrow) arrow.textContent = "▼";
  }
}

// 确定：把弹层里的值写进筛选条件并重新查询（与主站一样，点确定才生效）
function advApply(kind) {
  const f = state.localFilters;
  if (kind === "votes") {
    f.votesMin = Math.round(Number(document.getElementById("f-votes").value));
  } else {
    const a = Number(document.getElementById("f-score-min").value);
    const b = Number(document.getElementById("f-score-max").value);
    f.scoreMin = Math.min(a, b);
    f.scoreMax = Math.max(a, b);
  }
  closeAdv();
  refreshFilters();
}

// 重置：只把弹层里的滑块复位（不动已生效的条件，和主站一致）
function advReset(kind) {
  if (kind === "votes") {
    document.getElementById("f-votes").value = "0";
  } else {
    document.getElementById("f-score-min").value = "0";
    document.getElementById("f-score-max").value = "10";
  }
  syncAdvSliders();
}

function renderFilterPanel(groups) {
  const f = state.localFilters;
  const rows = groups.map((g) => filterRowHtml(g.label,
    // 该维度还没数据（详情未拉取）时给句提示，别留一排空标签
    g.options.length
      ? filterTagHtml(g.key, "", "不限", !f[g.key])
        + g.options.map((v) => filterTagHtml(g.key, v, v, f[g.key] === v)).join("")
      : `<span class="filter-empty">拉取影片详情后可用</span>`)).join("");
  el["filter-body"].innerHTML = rows + advFilterHtml();
  el["sort-by"].value = state.localSort; // 排序是头部常驻下拉，这里同步选中项
  syncAdvSliders();
  renderFilterSummary();
}

// 摘要行：一眼看清当前生效的条件，方便一条条撤掉（排序有独立下拉，不在这里显示）
function renderFilterSummary() {
  const f = state.localFilters;
  const parts = ["ftype", "farea", "fyears", "fquality", "ftag"]
    .map((k) => f[k]).filter(Boolean);
  if (f.votesMin) parts.push(`评分人数≥${fmtVotesMin(f.votesMin)}`);
  if (f.scoreMin || f.scoreMax < 10) parts.push(`评分${f.scoreMin}-${f.scoreMax}`);
  if (f.imdbOnly) parts.push("仅看 IMDb");
  // 人名是点详情卡里的演员/导演/编剧点出来的，单独给个可点掉的胶囊；
  // 其余条件仍走「清空筛选」一起清
  const pill = state.person
    ? `<button type="button" class="filter-pill" data-clear-person
               title="取消只看此人">人物：${escapeHtml(state.person)} ✕</button>`
    : "";
  const rest = parts.length ? `已选：${escapeHtml(parts.join(" · "))}` : "";
  el["filter-active"].innerHTML = pill + (pill && rest ? "　" : "") + rest;
  el["filter-reset"].hidden = !filtersActive();
}

// 筛选条件变化：重画选中态与摘要，回到第一页重新查询
function refreshFilters() {
  state.page = 1;
  state.movieId = "";
  state.movieTitle = "";
  el["sort-by"].value = state.localSort;
  pushHistory();
  applyCatFilter();
  renderFilterSummary(); // 选项还没请求回来时也要更新摘要
  load();
}

// ---- 列表加载 ----

let loadToken = 0; // 递增令牌：快速翻页/搜索时丢弃过期响应，避免慢请求覆盖新结果

// silent=true：就地更新（不动现有列表与状态行，不用"加载中…"顶掉内容），
// 只用于切换画质胶囊这种"同一个影片、同一列表换条件"的场景，避免看起来像整页刷新。
// 影片信息卡与胶囊条也不重画：重画会让胶囊闪一下、丢掉选中态。
async function load(silent = false) {
  const token = ++loadToken;
  const cfg = TABS[state.tab];
  if (!cfg.view) return; // 同步 / 日志页不走列表加载
  // 片名视图是海报墙，走分组接口（分组结果不是磁力条目）
  const posterWall = state.localView === "groups" && !state.movieId;
  el.list.classList.toggle("poster-grid", posterWall);
  if (!silent) {
    // 胶囊条只属于「某部影片的版本列表」。这里必须**同步**清掉：loadQualityBar 是
    // async 函数，函数体要等微任务才开始执行，而海报墙/分组接口可能要好几秒，
    // 那段时间里上一部影片的胶囊会一直挂在屏幕上（切回片名列表还能看到并误点）
    clearQualityBar();
  }
  if (posterWall) {
    return loadGroups(token, silent);
  }
  const params = new URLSearchParams({ source: "local", page: state.page });
  if (state.q) params.set("q", state.q);
  if (state.localCategory) params.set("category", state.localCategory);
  if (state.movieId) params.set("movie_id", state.movieId);
  // 画质筛选只在「看某部影片的版本列表」时有意义（全库版本列表不做画质筛）
  if (state.movieId && state.quality) params.set("quality", state.quality);

  if (silent) {
    el.list.classList.add("busy"); // 只做轻微视觉提示，内容留在原位
  } else {
    el.status.className = "status";
    el.status.textContent = "加载中…";
    el.list.replaceChildren();
    el.pager.replaceChildren();
    renderMovieHead(); // 看某片版本时先渲染影片信息卡
    loadQualityBar();  // 并拉取该片的画质分布（异步，不阻塞列表）
  }

  try {
    const res = await fetch(`/api/items?${params}`);
    const data = await res.json();
    if (token !== loadToken) return; // 已被更新的请求取代
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    el.list.classList.remove("busy");
    renderList(data);
  } catch (err) {
    el.list.classList.remove("busy");
    if (token !== loadToken) return;
    el.status.className = "status error";
    el.status.textContent = `加载失败：${err.message}`;
  }
}

function renderList(data) {
  lastListData = data;
  const items = data.items || [];
  // 列表在这里统一清空重建，而不是依赖调用方先清：silent（切画质胶囊的就地更新）
  // 路径不清空旧行，若这里只 appendChild，新旧卡片会叠在一起（实测 12+19=31 行）
  el.list.replaceChildren();
  el.status.textContent = statusText(data);

  if (!items.length) {
    const li = document.createElement("li");
    li.className = "empty";
    // 仅在"无筛选且无关键词"时才提示库为空，否则只是当前条件没命中
    const filtered = state.q || state.localCategory || state.movieId || state.quality;
    li.textContent = filtered
      ? "没有匹配的结果"
      : "本地库为空。在「同步」页启动全量同步即可建库，之后这里能按板块浏览、检索与追新";
    el.list.appendChild(li);
    return;
  }

  for (const item of items) el.list.appendChild(buildCard(item));
  buildPager(data.page, data.total_pages);
}

// 最近一次列表响应：画质分布是另一个异步请求，回来时要重画状态行（条数/页数）
let lastListData = null;

// 状态行文案。看某部影片时按画质分布显示总数——否则一带画质筛选，
// data.total_items 就成了"筛选后的条数"，用户会以为这部片只有这么多版本。
function statusText(data) {
  const posterTotal = state.qualityCounts
    ? state.qualityCounts.reduce((s, q) => s + q.count, 0) : 0;
  if (state.movieId && posterTotal) {
    const scope = state.quality
      ? `${state.quality} ${data.total_items} 条 · 这部影片共 ${posterTotal} 条`
      : `这部影片共 ${posterTotal} 条`;
    return `${scope} · 第 ${data.page} / ${data.total_pages} 页`;
  }
  const prefix = state.q
    ? `搜索“${state.q}”命中 ${data.total_items} 条 · `
    : `本地库共 ${data.total_items} 条 · `;
  return `${prefix}第 ${data.page} / ${data.total_pages} 页`;
}

// 立即清空画质胶囊条（同步，不经过 await）。用于离开影片版本列表时，
// 避免上一部影片的胶囊在新页面渲染完成前残留、被误当成当前视图的筛选。
function clearQualityBar() {
  const bar = el["quality-bar"];
  bar.hidden = true;
  bar.replaceChildren();
}

// 画质筛选条：看某部影片的磁力列表时，展示这部片子按画质分桶的版本数。
// 空桶（如"4K蓝光原盘"在该站只有 2 条）不显示，避免点了一定没结果。
async function loadQualityBar() {
  const bar = el["quality-bar"];
  if (!state.movieId) {
    clearQualityBar();
    state.qualityCounts = null;
    return;
  }
  const id = state.movieId;
  const prev = state.qualityCounts;
  try {
    const res = await fetch(`/api/movie/${encodeURIComponent(id)}/versions/qualities`);
    const data = await res.json();
    if (state.movieId !== id) return; // 期间已切走
    state.qualityCounts = data.qualities || [];
  } catch {
    if (state.movieId !== id) return;
    state.qualityCounts = null; // 取不到就不显示筛选条，列表照常可用
  }

  const list = state.qualityCounts || [];
  const total = list.reduce((s, q) => s + q.count, 0);
  // 分布与上次一致（同一部影片再次进入列表）就不重画胶囊，避免闪一下、丢选中态
  const same = !!prev && prev.length === list.length
    && prev.every((p, i) => p.name === list[i].name && p.count === list[i].count);
  if (same) return;
  bar.replaceChildren();
  // 只有一个桶时筛选没有意义，直接不显示
  if (!total || list.length < 2) {
    bar.hidden = true;
  } else {
    bar.hidden = false;
    const mk = (name, count) => {
      const b = document.createElement("button");
      b.type = "button";
      b.dataset.q = name;
      b.className = "q-chip" + (state.quality === name ? " active" : "");
      b.textContent = `${name || "全部"} (${count})`;
      return b;
    };
    bar.appendChild(mk("", total));
    for (const q of list) bar.appendChild(mk(q.name, q.count));
    // 选中的桶若已不存在（例如数据变了），回到"全部"
    if (state.quality && !list.some((q) => q.name === state.quality)) {
      state.quality = "";
    }
  }
  // 分布刚到，重画状态行（条数与页数要用新总数）
  if (lastListData && state.movieId === id) {
    el.status.textContent = statusText(lastListData);
  }
}

function buildCard(item) {
  const li = document.createElement("li");
  li.className = "card";

  const meta = [item.size, item.published_at, item.category]
    .filter(Boolean).map(escapeHtml).join('<span class="sep">·</span>');

  const actions = [];
  if (item.magnet) {
    const hash = (item.extra?.info_hash) || (item.magnet.match(/btih:([0-9a-fA-F]+)/)?.[1] || "");
    actions.push(`<button type="button" class="act copy" data-magnet="${escapeHtml(item.magnet)}">复制磁力</button>`);
    // 只对 magnet: 协议渲染直开链接，防止数据里混入 javascript: 等伪协议
    if (/^magnet:/i.test(item.magnet)) {
      actions.push(`<a class="act" href="${escapeHtml(item.magnet)}">打开</a>`);
    }
    if (hash) {
      // 115 转存属后台功能，未登录不显示入口
      if (state.admin) {
        actions.push(`<button type="button" class="act c115" data-hash="${escapeHtml(hash)}">转存115</button>`);
      }
      actions.push(`<span class="hash" title="info_hash">${escapeHtml(hash.slice(0, 16))}…</span>`);
    }
  } else if (item.detail_url && /^https?:\/\//i.test(item.detail_url)) {
    actions.push(`<a class="act" href="${escapeHtml(item.detail_url)}" target="_blank" rel="noopener noreferrer">官网详情 ↗</a>`);
  }

  li.innerHTML = `
    <div class="card-main">
      <div class="card-title" title="${escapeHtml(item.title)}">${escapeHtml(item.title)}</div>
      <div class="card-meta">${meta}</div>
    </div>
    <div class="card-actions">${actions.join("")}</div>`;

  const copyBtn = li.querySelector("button.copy");
  if (copyBtn) copyBtn.addEventListener("click", () => copyText(copyBtn.dataset.magnet));
  const tBtn = li.querySelector("button.c115");
  if (tBtn) tBtn.addEventListener("click", () => transferTo115(tBtn.dataset.hash, item.title));
  return li;
}

// ---- 本地库「按片名」分组视图 ----

async function loadGroups(token, silent = false) {
  const params = new URLSearchParams({ page: state.page, sort: state.localSort });
  if (state.q) params.set("q", state.q);
  if (state.person) params.set("person", state.person);
  if (state.localCategory) params.set("category", state.localCategory);
  const f = state.localFilters;
  for (const key of ["ftype", "farea", "fyears", "fquality", "ftag"]) {
    if (f[key]) params.set(key, f[key]);
  }
  if (f.votesMin > 0) params.set("votes_min", f.votesMin);
  if (f.scoreMin > 0) params.set("score_min", f.scoreMin);
  if (f.scoreMax < 10) params.set("score_max", f.scoreMax);
  if (f.imdbOnly) params.set("imdb_only", "true");

  if (silent) el.list.classList.add("busy");
  else {
    el.status.className = "status";
    el.status.textContent = "加载中…";
    el["movie-head"].replaceChildren();
    el.list.replaceChildren();
    el.pager.replaceChildren();
  }

  try {
    const res = await fetch(`/api/groups?${params}`);
    const data = await res.json();
    if (token !== loadToken) return; // 已被更新的请求取代
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    el.list.classList.remove("busy");
    renderGroups(data);
  } catch (err) {
    el.list.classList.remove("busy");
    if (token !== loadToken) return;
    el.status.className = "status error";
    el.status.textContent = `加载失败：${err.message}`;
  }
}

function renderGroups(data) {
  const groups = data.groups || [];
  // 状态行带上当前条件，一眼知道这批结果是怎么来的
  const bits = [];
  if (state.person) bits.push(`人物“${state.person}”`);
  if (state.q) bits.push(`搜索“${state.q}”`);
  const prefix = bits.length
    ? `${bits.join(" ")}：${fmtNum(data.total_groups)} 部 · `
    : `共 ${fmtNum(data.total_groups)} 部影片 · `;
  // 与 renderList 同理：清空放在这里，不依赖调用方（silent 路径不会先清）
  el.list.replaceChildren();
  el.status.textContent = `${prefix}第 ${data.page} / ${data.total_pages} 页`;

  if (!groups.length) {
    const li = document.createElement("li");
    li.className = "empty";
    // 有关键词或筛选条件时只是当前条件没命中，别说成库是空的
    li.textContent = (state.q || filtersActive())
      ? "当前条件下没有匹配的影片，试试换个筛选或关键词"
      : "本地库还没有影片数据（影片信息随同步一起入库）";
    el.list.appendChild(li);
    return;
  }
  for (const g of groups) el.list.appendChild(buildGroupCard(g));
  buildPager(data.page, data.total_pages);
}

function buildGroupCard(g) {
  const li = document.createElement("li");
  li.className = "poster-card";
  li.dataset.movieId = g.movie_id; // 便于定位/测试：一部影片一张卡
  const title = g.title || g.movie_title || `影片 ${g.movie_id}`;
  // 站点用 0 / @ 表示"暂无评分"，不显示角标
  const score = g.doub_score && !["0", "@"].includes(g.doub_score) ? g.doub_score : "";
  // 海报：本地缓存优先（/posters/），其次是图床外链；加载失败只是留空，不影响其它信息
  const poster = isPosterUrl(g.image)
    ? `<img class="pc-img" src="${escapeHtml(g.image)}" alt="${escapeHtml(title)}"
             loading="lazy" referrerpolicy="no-referrer">`
    : `<div class="pc-noimg">${escapeHtml(title)}</div>`;
  const versionText = Number(g.versions) > 0 ? `${fmtNum(g.versions)} 个版本` : "暂无磁力";
  const meta = [g.years, versionText].filter(Boolean).join(" · ");

  li.innerHTML = `
    <div class="pc-poster">
      ${poster}
      ${score ? `<span class="pc-score">${escapeHtml(score)}</span>` : ""}
    </div>
    <div class="pc-title" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
    <div class="pc-meta">${escapeHtml(meta)}</div>`;
  li.addEventListener("click", () => openMovie(g.movie_id, title));
  return li;
}

// 进入某部影片：切到该片的版本列表，并展示影片详情
function openMovie(id, title) {
  state.movieId = id;
  state.movieTitle = title || "";
  state.page = 1;
  state.q = "";
  state.quality = "";
  state.qualityCounts = null;
  el.q.value = "";
  pushHistory();
  applyCatFilter();
  load();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function backToGroups() {
  state.movieId = "";
  state.movieTitle = "";
  state.quality = "";
  state.qualityCounts = null;
  state.page = 1;
  state.localView = "groups";
  pushHistory();
  applyCatFilter();
  load();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

// 影片信息卡：详情来自站点 getVideoDetail，由「同步」页的批量任务拉取后缓存在本地
async function renderMovieHead() {
  const head = el["movie-head"];
  if (!state.movieId) {
    head.replaceChildren();
    return;
  }
  const id = state.movieId;
  head.innerHTML = `<div class="movie-head">
      <div class="mh-poster-wrap"><div class="mh-poster mh-noposter">加载中…</div></div>
      <div class="mh-info">
        <div class="mh-headline">
          <div class="mh-title">${escapeHtml(state.movieTitle || `影片 ${id}`)}</div>
          <button type="button" class="act" data-back="1">← 返回片名列表</button>
        </div>
        <div class="mh-otitle">正在加载影片信息…</div>
      </div>
    </div>`;
  head.querySelector("[data-back]").addEventListener("click", backToGroups);

  let movie = null;
  try {
    const res = await fetch(`/api/movie/${encodeURIComponent(id)}`);
    movie = (await res.json()).movie;
  } catch { /* 取不到就按"无详情"渲染 */ }
  if (state.movieId !== id) return; // 期间已切走，别覆盖新内容

  head.innerHTML = movie ? movieHeadHtml(movie) : movieHeadEmptyHtml();
  head.querySelector("[data-back]").addEventListener("click", backToGroups);
}

// 评价人数格式化：649314 → "64.9万人评价"，999 → "999人评价"
function fmtVotes(v) {
  const n = Number(v);
  if (!n || Number.isNaN(n)) return "";
  return n >= 10000 ? `${(n / 10000).toFixed(1)}万人评价` : `${n}人评价`;
}

// 演职人员名字渲染成可点的按钮：点了就看这个人参与的全部影片（走 movie_people 精确匹配）
function peopleHtml(value) {
  return String(value || "").split(/[,，]/).map((s) => s.trim()).filter(Boolean)
    .map((n) => `<button type="button" class="mh-person" data-person="${escapeHtml(n)}"
                          title="查看 ${escapeHtml(n)} 的全部作品">${escapeHtml(n)}</button>`)
    .join("、");
}

// 影片信息卡：布局参考主站 2bt0.com 详情页（海报 + 标题 + 元数据 + 评分胶囊 + 剧情简介）
function movieHeadHtml(m) {
  const title = m.title || state.movieTitle || "（无标题）";
  const years = (m.years || "").trim();
  const otitle = m.otitle
    ? `<div class="mh-otitle">${escapeHtml(m.otitle)}${m.alias ? `　/　又名：${escapeHtml(m.alias)}` : ""}</div>`
    : (m.alias ? `<div class="mh-otitle">又名：${escapeHtml(m.alias)}</div>` : "");

  // 元数据：标签独立成行、值在下，与主站 .meta 一致（"0"/"@" 是站点占位符，不展示）
  // 上映日期用 release（只能取一段），影片没这条剧情数据时退回年份，与旧版一致
  // 导演/主演/编剧的人名点得动，点了看这个人的全部作品
  const rel = releaseText(m.release);
  const people = { 导演: m.director, 主演: m.performer, 编剧: m.writer };
  const meta = [
    ["导演", m.director],
    ["主演", m.performer],
    ["编剧", m.writer],
    ["类型", m.category],
    ["制片国家/地区", m.area],
    ["语言", m.language],
    rel ? [rel.label, rel.value] : ["上映日期", m.years],
    ["片长", m.long_time],
    ["集数", m.episodes],
  ]
    .filter(([, v]) => v && !["0", "@"].includes(v))
    .map(([k, v]) => `<div class="mh-field"><strong>${k}</strong><span>${
      people[k] ? peopleHtml(v) : escapeHtml(v)}</span></div>`)
    .join("");

  // 评分胶囊：豆瓣（绿「豆」字 logo）/ IMDb（金底黑字小标签），均带外链
  const ratings = [];
  if (m.doub_score && !["0", "@"].includes(m.doub_score)) {
    const votes = fmtVotes(m.doub_votes);
    ratings.push(`<a class="mh-rating" href="https://movie.douban.com/subject/${encodeURIComponent(m.idcode)}/" target="_blank" rel="noopener noreferrer" title="在豆瓣查看">
      <span class="mh-logo mh-logo-doub">豆</span><span class="mh-rating-score">${escapeHtml(m.doub_score)}</span>${votes ? `<span class="mh-count">${votes}</span>` : ""}</a>`);
  }
  if (m.imdb_score && m.imdb_score !== "0" && m.imdb_id) {
    const votes = fmtVotes(m.imdb_votes);
    ratings.push(`<a class="mh-rating" href="https://www.imdb.com/title/${encodeURIComponent(m.imdb_id)}/" target="_blank" rel="noopener noreferrer" title="在 IMDb 查看">
      <span class="mh-logo mh-logo-imdb">IMDb</span><span class="mh-rating-score">${escapeHtml(m.imdb_score)}</span>${votes ? `<span class="mh-count">${votes}</span>` : ""}</a>`);
  } else if (m.imdb_id) {
    ratings.push(`<a class="mh-rating" href="https://www.imdb.com/title/${encodeURIComponent(m.imdb_id)}/" target="_blank" rel="noopener noreferrer" title="在 IMDb 查看">
      <span class="mh-logo mh-logo-imdb">IMDb</span><span class="mh-count">${escapeHtml(m.imdb_id)}</span></a>`);
  }

  // 海报（本地缓存优先，其次图床外链，懒加载；无海报时给占位块，保持与主站相同的版心）
  const poster = isPosterUrl(m.image)
    ? `<img class="mh-poster" src="${escapeHtml(m.image)}" loading="lazy" alt="${escapeHtml(title)} 海报" referrerpolicy="no-referrer">`
    : `<div class="mh-poster mh-noposter">暂无海报</div>`;

  const summary = m.abstract
    ? `<div class="mh-summary"><h3>剧情简介</h3><p>${escapeHtml(m.abstract)}</p></div>`
    : "";

  return `
    <div class="movie-head">
      <div class="mh-poster-wrap">${poster}</div>
      <div class="mh-info">
        <div class="mh-headline">
          <div class="mh-title">${escapeHtml(title)}${years ? `<span class="mh-years">(${escapeHtml(years)})</span>` : ""}</div>
          <button type="button" class="act" data-back="1">← 返回片名列表</button>
        </div>
        ${otitle}
        ${meta ? `<div class="mh-meta">${meta}</div>` : ""}
        ${ratings.length ? `<div class="mh-ratings">${ratings.join("")}</div>` : ""}
        ${summary}
      </div>
    </div>`;
}

function movieHeadEmptyHtml() {
  return `
    <div class="movie-head">
      <div class="mh-poster-wrap"><div class="mh-poster mh-noposter">暂无海报</div></div>
      <div class="mh-info">
        <div class="mh-headline">
          <div class="mh-title">${escapeHtml(state.movieTitle || `影片 ${state.movieId}`)}</div>
          <button type="button" class="act" data-back="1">← 返回片名列表</button>
        </div>
        <div class="mh-otitle">详情尚未拉取 —— 可在「同步」页启动「拉取影片详情」，之后即会显示原名／年份／分类／演员／评分与海报</div>
      </div>
    </div>`;
}

function buildPager(page, totalPages) {
  el.pager.replaceChildren();
  if (totalPages <= 1) return;

  const add = (label, target, opts = {}) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = label;
    if (opts.current) btn.setAttribute("aria-current", "true");
    if (opts.disabled) btn.disabled = true;
    btn.addEventListener("click", () => {
      state.page = target;
      pushHistory();
      load();
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
    el.pager.appendChild(btn);
  };

  add("‹ 上一页", page - 1, { disabled: page <= 1 });

  // 页码窗口：总页数少时全部列出；多时显示当前页左右各 RADIUS 页，并始终保留首尾页
  const PLAIN_LIMIT = 15;  // 总页数不超过此值就直接全列，不做省略
  const RADIUS = 4;        // 超出时当前页左右各显示几页
  const win = new Set([1, totalPages]);
  if (totalPages <= PLAIN_LIMIT) {
    for (let p = 1; p <= totalPages; p++) win.add(p);
  } else {
    for (let p = page - RADIUS; p <= page + RADIUS; p++) {
      if (p >= 1 && p <= totalPages) win.add(p);
    }
  }
  const sorted = [...win].sort((a, b) => a - b);
  let last = 0;
  for (const p of sorted) {
    if (p - last > 1) {
      const gap = document.createElement("span");
      gap.className = "gap";
      gap.textContent = "…";
      el.pager.appendChild(gap);
    }
    add(String(p), p, { current: p === page });
    last = p;
  }

  add("下一页 ›", page + 1, { disabled: page >= totalPages });

  // 页码跳转：数据全部来自本地库，总页数是准的，可以按上界夹住
  const bounded = true;
  const jump = document.createElement("span");
  jump.className = "pager-jump";
  jump.innerHTML = `<input type="number" min="1"${bounded ? ` max="${totalPages}"` : ""}
    value="${page}" aria-label="跳转到指定页码" /><button type="button">跳转</button>`;
  const input = jump.querySelector("input");
  const go = () => {
    let n = Math.floor(Number(input.value));
    if (!Number.isFinite(n) || n < 1) { input.value = String(page); return; }
    if (bounded) n = Math.min(n, totalPages);
    if (n === page) { input.value = String(page); return; }
    state.page = n;
    pushHistory();
    load();
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
  jump.querySelector("button").addEventListener("click", go);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); go(); }
  });
  el.pager.appendChild(jump);
}

// ---- 同步管理页（全量 / 增量 / ETA / 统计） ----

function fmtEta(sec) {
  if (sec == null) return "计算中…";
  if (sec < 90) return "约 1 分钟";
  if (sec < 3600) return `约 ${Math.round(sec / 60)} 分钟`;
  const h = Math.floor(sec / 3600);
  const m = Math.round((sec % 3600) / 60);
  return `约 ${h} 小时 ${m} 分`;
}

function fmtNum(n) {
  return Number(n || 0).toLocaleString("zh-CN");
}

// 顶栏徽标专用：压缩成「82.3万」，避免文案过长把顶栏挤成两行
function fmtCompact(n) {
  const v = Number(n || 0);
  return v >= 10000 ? `${(v / 10000).toFixed(1)}万` : String(v);
}

// 顶栏徽标专用：ETA 压缩成「1小时40分」
function fmtEtaShort(sec) {
  if (sec == null) return "计算中";
  if (sec < 3600) return `${Math.max(1, Math.round(sec / 60))}分`;
  const h = Math.floor(sec / 3600);
  const m = Math.round((sec % 3600) / 60);
  return m ? `${h}小时${m}分` : `${h}小时`;
}

// 单个板块卡片（含该板块自己的影片详情进度）
function syncCardHtml(sc, s, m) {
  const label = SECTIONS[sc];
  const prog = s.progress && s.progress[String(sc)];
  const isDone = (s.done || []).includes(sc);
  const isRunning = s.running && s.section === sc;
  const detailRunning = !!(m && m.running && m.section === sc);
  const catCount = (s.by_category || {})[label] || 0;

  // 状态徽标
  let badge, badgeCls;
  if (isRunning) {
    badge = { full: "全量同步中", resume: "断点续抓中", update: "增量更新中" }[s.mode] || "同步中";
    badgeCls = "run";
  } else if (isDone) {
    badge = "已全量同步"; badgeCls = "done";
  } else if (prog) {
    badge = `已抓到第 ${fmtNum(prog)} 页（未完成）`; badgeCls = "pause";
  } else {
    badge = "未同步"; badgeCls = "none";
  }

  // 进度条（同步中用实时页码，否则用断点）
  const curPage = isRunning ? s.page : (prog || 0);
  const total = isRunning ? s.total_pages : 0;
  const pct = isRunning && total > 0
    ? Math.min(100, (curPage / total) * 100).toFixed(1) : null;
  const progressHtml = isRunning
    ? (total > 0
        ? `<div class="progress"><div class="progress-bar" style="width:${pct}%"></div></div>
           <div class="progress-num">${pct}% · 第 ${fmtNum(curPage)} / ${fmtNum(total)} 页</div>`
        : `<div class="progress"><div class="progress-bar indeterminate"></div></div>
           <div class="progress-num">${s.mode === "update"
             ? `增量更新中 · 第 ${fmtNum(s.page)} 页（连续 10 页无新资源即停）`
             : "正在探测板块总页数…"}</div>`)
    : "";

  // 运行时数据行
  const runRows = isRunning
    ? (s.mode === "update"
        ? `<div class="sync-row"><span>进度</span><span>第 ${fmtNum(s.page)} 页 · 已抓 ${fmtNum(s.fetched)} 条</span></div>`
        : `<div class="sync-row"><span>本次已抓</span><span>${fmtNum(s.fetched)} 条</span></div>
           <div class="sync-row"><span>速度</span><span>${s.speed_ppm > 0 ? `${s.speed_ppm} 页/分钟` : "采样中…"}</span></div>
           <div class="sync-row"><span>预计剩余</span><span class="eta">${fmtEta(s.eta_seconds)}</span></div>`)
    : "";

  // 静态数据行
  const rows = `
    <div class="sync-row"><span>库内${label}</span><span>${fmtNum(catCount)} 条</span></div>
    ${prog ? `<div class="sync-row"><span>断点</span><span>第 ${fmtNum(prog)} 页（可继续）</span></div>` : ""}
    ${isDone ? `<div class="sync-row"><span>状态</span><span>可增量更新追新</span></div>` : ""}
  `;

  // 按钮组：全量 / 增量分开。同步器是单实例：任一板块在跑，
  // 两张卡片的启动按钮都要禁用（否则点了只会收到 409）
  const syncBusy = !!s.running;
  const fullBtnLabel = isRunning ? "同步进行中…"
    : prog ? `继续全量同步（第 ${fmtNum(prog + 1)} 页起）` : "开始全量同步";
  const fullDisabled = syncBusy ? `disabled title="同步进行中"` : "";
  const updateDisabled = syncBusy || !isDone
    ? `disabled title="${syncBusy ? "同步进行中" : "完成全量同步后可用"}"` : "";
  const stopBtn = isRunning ? `<button type="button" class="stop" data-stop="1">停止</button>` : "";

  return `
    <div class="sync-card ${isRunning || detailRunning ? "running" : ""}">
      <div class="sync-card-head">
        <h3>${label}</h3>
        <span class="sbadge ${badgeCls}">${badge}</span>
      </div>
      ${progressHtml}
      <div class="sync-rows">${runRows}${rows}</div>
      <div class="sync-actions">
        <button type="button" class="primary" data-full="${sc}" ${fullDisabled}>${fullBtnLabel}</button>
        <button type="button" data-update="${sc}" ${updateDisabled}>增量更新</button>
        ${stopBtn}
      </div>
      ${detailBlockHtml(sc, m)}
    </div>`;
}

// 板块卡片里的「影片详情」子块：详情按板块分开统计和拉取
function detailBlockHtml(sc, m) {
  if (!m) return "";
  const st = (m.sections || {})[String(sc)] || {};
  const pending = st.pending || 0;
  const fetched = st.fetched || 0;
  const wanted = st.wanted || 0;
  const isRunning = !!m.running && m.section === sc;

  let badge, badgeCls;
  if (isRunning) { badge = "拉取中"; badgeCls = "run"; }
  else if (pending) { badge = `待拉取 ${fmtNum(pending)} 部`; badgeCls = "pause"; }
  else if (wanted) { badge = "已完成"; badgeCls = "done"; }
  else { badge = "无数据"; badgeCls = "none"; }

  const pct = isRunning && m.total > 0
    ? Math.min(100, (m.done / m.total) * 100).toFixed(1) : null;
  const progressHtml = isRunning
    ? `<div class="progress"><div class="progress-bar" style="width:${pct}%"></div></div>
       <div class="progress-num">${pct}% · 已拉取 ${fmtNum(m.done)} / ${fmtNum(m.total)} 部</div>`
    : "";
  const runRows = isRunning
    ? `<div class="sync-row"><span>速度</span><span>${m.speed > 0 ? `${fmtNum(m.speed)} 部/分钟` : "采样中…"}</span></div>
       <div class="sync-row"><span>预计剩余</span><span class="eta">${fmtEta(m.eta_seconds)}</span></div>`
    : "";
  // 上次拉取结果只在本板块跑过时展示，避免两个卡片显示同一句话
  const lastRow = m.message && m.section === sc
    ? `<div class="sync-row"><span>最近一次</span><span>${escapeHtml(m.message)}</span></div>` : "";

  const btn = isRunning
    ? `<button type="button" class="stop" data-detail-stop="1">停止拉取详情</button>`
    : `<button type="button" data-detail="${sc}" ${pending ? "" : "disabled"}>${
        pending ? `拉取${SECTIONS[sc]}详情（${fmtNum(pending)} 部）` : "详情已全部拉取"}</button>`;

  return `
    <div class="sync-detail">
      <div class="sync-detail-head">
        <span>影片详情</span>
        <span class="sbadge ${badgeCls}">${badge}</span>
      </div>
      ${progressHtml}
      <div class="sync-rows">
        ${runRows}
        <div class="sync-row"><span>详情已入库</span><span>${fmtNum(fetched)} / ${fmtNum(wanted)} 部</span></div>
        ${lastRow}
      </div>
      <div class="sync-actions">${btn}</div>
      <div class="stats-hint">片名 / 原名 / 别名 / 年份 / 分类 / 豆瓣与 IMDB 评分 / 地区 / 导演 / 主演 / 简介。站点无批量接口，按影片逐个拉取（约 0.3 秒/部，4 线程并发）；本板块同步跑完会自动跟进。</div>
    </div>`;
}

// 库统计卡片
function statsCardHtml(s) {
  const cats = s.by_category || {};
  const other = Object.entries(cats)
    .filter(([k]) => k !== SECTIONS[1] && k !== SECTIONS[2])
    .map(([k, v]) => `${escapeHtml(k)} ${fmtNum(v)}`).join(" · ");
  return `
    <div class="sync-card stats">
      <div class="sync-card-head"><h3>本地数据库</h3><span class="sbadge done">SQLite</span></div>
      <div class="sync-rows">
        <div class="sync-row"><span>库内总数</span><span class="big">${fmtNum(s.db_total)} 条</span></div>
        <div class="sync-row"><span>电影</span><span>${fmtNum(cats[SECTIONS[1]] || 0)} 条</span></div>
        <div class="sync-row"><span>电视剧</span><span>${fmtNum(cats[SECTIONS[2]] || 0)} 条</span></div>
        ${other ? `<div class="sync-row"><span>其他</span><span>${other}</span></div>` : ""}
        <div class="sync-row"><span>数据库大小</span><span>${s.db_size_mb || 0} MB</span></div>
        <div class="sync-row"><span>最近入库</span><span>${escapeHtml(s.last_seen || "—")}</span></div>
      </div>
      <div class="stats-hint">浏览 / 搜索 / 同步获得的磁力都会自动入库，按 info_hash 去重</div>
    </div>`;
}

// 每日定时任务卡片
function scheduleCardHtml(cfg) {
  const on = !!cfg.enabled;
  const hours = new Set((cfg.hours || []).map(Number));
  const chips = Array.from({ length: 24 }, (_, h) =>
    `<button type="button" class="hour-chip${hours.has(h) ? " on" : ""}" data-hour="${h}">${String(h).padStart(2, "0")}</button>`
  ).join("");
  const times = (cfg.hours || []).map((h) => `${String(h).padStart(2, "0")}:00`).join(" / ");
  return `
    <div class="sync-card">
      <div class="sync-card-head">
        <h3>定时增量更新</h3>
        <span class="sbadge ${on ? "run" : "none"}">${on ? "已开启" : "已关闭"}</span>
      </div>
      <div class="sync-rows">
        <div class="sync-row"><span>执行内容</span><span>电影 → 电视剧（依次）</span></div>
        <div class="sync-row"><span>执行时刻</span><span class="hour-chips">${chips}</span></div>
        <div class="sync-row"><span>当前设置</span><span>${escapeHtml(times || "—")}</span></div>
        <div class="sync-row"><span>下次执行</span><span class="${on ? "eta" : ""}">${
          on ? escapeHtml(cfg.next_run || "—") : "已关闭"}</span></div>
      </div>
      <div class="sync-actions">
        <button type="button" data-sched="toggle">${on ? "关闭定时任务" : "开启定时任务"}</button>
      </div>
      <div class="stats-hint">点上面的时刻可增删（至少保留一个）。到点自动依次对两个板块跑增量更新（只扫前 10 页追新）；若当时已有同步在进行，该次自动跳过。</div>
    </div>`;
}

async function loadSchedule() {
  let cfg;
  try {
    const res = await fetch("/api/schedule");
    cfg = await res.json();
    if (!res.ok) throw new Error(cfg.detail || `HTTP ${res.status}`);
  } catch { return; }
  renderSchedule(cfg);
}

function renderSchedule(cfg) {
  el["schedule-card"].innerHTML = scheduleCardHtml(cfg);
  el["schedule-card"].querySelector('[data-sched="toggle"]').addEventListener(
    "click", () => saveSchedule({ enabled: !cfg.enabled }));
  el["schedule-card"].querySelectorAll(".hour-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const h = Number(btn.dataset.hour);
      const next = new Set((cfg.hours || []).map(Number));
      if (next.has(h)) {
        if (next.size === 1) { showToast("至少要保留一个执行时刻"); return; }
        next.delete(h);
      } else {
        next.add(h);
      }
      saveSchedule({ hours: [...next].sort((a, b) => a - b) });
    });
  });
}

async function saveSchedule(patch) {
  try {
    const res = await fetch("/api/schedule", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    const cfg = await res.json();
    if (!res.ok) throw new Error(cfg.detail || `HTTP ${res.status}`);
    renderSchedule(cfg);
    const times = (cfg.hours || []).map((h) => `${String(h).padStart(2, "0")}:00`).join(" / ");
    showToast(cfg.enabled
      ? `定时任务已开启：每天 ${times} 自动增量更新`
      : "定时任务已关闭");
  } catch (err) {
    showToast(`保存失败：${err.message}`);
    loadSchedule(); // 失败时回到服务端真实状态
  }
}

// ---- 对外 API 密钥（「同步」页展示，供调用 /api/magnets 取磁力）----
// 只显示局域网/本机可读；公网访问会 403，此时只提示"仅局域网可见"。
async function loadApiKey() {
  const box = el["api-card"];
  if (!box) return;
  let data = null;
  try {
    const res = await fetch("/api/apikey");
    data = await res.json();
    if (!res.ok) data = { error: data.detail || `HTTP ${res.status}` };
  } catch (e) {
    data = { error: e.message };
  }
  if (data.error) {
    box.innerHTML = `<div class="panel api-panel">
        <h3>对外 API</h3>
        <p class="api-hint">密钥仅在局域网内可查看：${escapeHtml(data.error)}</p>
      </div>`;
    return;
  }
  box.innerHTML = `<div class="panel api-panel">
      <h3>对外 API</h3>
      <p class="api-hint">按影片取磁力：<code>GET /api/magnets?movie_id=&lt;id&gt;[&amp;quality=1080P蓝光]</code></p>
      <div class="api-row">
        <span class="api-label">密钥</span>
        <code class="api-key" id="api-key-value">${escapeHtml(data.api_key)}</code>
        <button type="button" class="act" id="api-key-copy">复制</button>
      </div>
      <p class="api-hint">
        带请求头 <code>X-API-Key</code> 调用；末尾加 <code>&amp;format=magnets</code>
        可让接口直接返回「一行一条磁力链接」的纯文本，方便喂给下载器。
      </p>
    </div>`;
  box.querySelector("#api-key-copy").addEventListener("click",
    () => copyText(data.api_key));
}

// ---- 2bt0 WAF 验证 Cookie（「同步」页设置；过期后在网页粘贴新 Cookie，立即生效）----
// 只显示掩码，不回传明文；与 115 Cookie 的交互一致
async function loadWafCookie() {
  const box = el["waf-card"];
  if (!box) return;
  let data = {};
  try {
    const res = await fetch("/api/bt0cookie");
    data = await res.json();
    if (!res.ok) data = { error: data.detail || `HTTP ${res.status}` };
  } catch (e) {
    data = { error: e.message };
  }
  const status = data.error
    ? escapeHtml(data.error)
    : data.has_cookie
      ? `已配置：<code>${escapeHtml(data.cookie_masked)}</code>` +
        (data.source ? `（来源：${escapeHtml(data.source)}）` : "")
      : "未配置（站点要求人机验证时，同步会被拦）";
  box.innerHTML = `<div class="panel api-panel">
      <h3>2bt0 WAF 验证 Cookie</h3>
      <p class="api-hint">${status}</p>
      <div class="api-row">
        <span class="api-label">新 Cookie</span>
        <input id="waf-cookie-input" type="password" autocomplete="off"
               placeholder="形如 ge_js_validator_18=xxx" />
        <button type="button" class="act" id="waf-cookie-renew">自动获取</button>
        <button type="button" class="act" id="waf-cookie-save">保存</button>
        <button type="button" class="act" id="waf-cookie-test">测试</button>
      </div>
      <p class="api-hint" id="waf-test-result"></p>
      <p class="api-hint">
        同步日志出现「WAF 拦截」时，点「自动获取」即可：容器直接向站点换取带
        当前出口 IP 的新 Cookie 并保存（站点校验是 JS 挑战页，不需要人工拖滑块）。
        也可以手动粘贴：浏览器打开 2bt0.com，复制 ge_js_validator_18 填到输入框，
        保存后立即生效、无需重启。点「测试」会真实请求一次列表接口，输入框留空
        则测试已保存的 Cookie。
      </p>
    </div>`;
  box.querySelector("#waf-cookie-renew").addEventListener("click", renewWafCookie);
  box.querySelector("#waf-cookie-save").addEventListener("click", saveWafCookie);
  box.querySelector("#waf-cookie-test").addEventListener("click", testWafCookie);
}

async function renewWafCookie() {
  const box = el["waf-card"];
  const btn = box.querySelector("#waf-cookie-renew");
  const out = box.querySelector("#waf-test-result");
  btn.disabled = true;
  out.textContent = "正在容器内自动换取 Cookie…";
  try {
    const res = await fetch("/api/bt0cookie/renew", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    showToast(data.success ? "已自动获取新 Cookie" : "自动获取失败");
    await loadWafCookie(); // 重渲染显示新掩码与来源
    const out2 = el["waf-card"].querySelector("#waf-test-result");
    if (out2) out2.textContent = data.message || (data.success ? "已自动获取" : "获取失败");
  } catch (err) {
    out.textContent = `自动获取失败：${err.message}`;
    showToast(`自动获取失败：${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

async function testWafCookie() {
  const box = el["waf-card"];
  const input = box.querySelector("#waf-cookie-input");
  const btn = box.querySelector("#waf-cookie-test");
  const out = box.querySelector("#waf-test-result");
  btn.disabled = true;
  out.textContent = "测试中…";
  try {
    const res = await fetch("/api/bt0cookie/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cookie: input.value.trim() }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    out.textContent = data.message || (data.success ? "抓取正常" : "测试失败");
    showToast(data.success ? "Cookie 可用" : "Cookie 不可用");
  } catch (err) {
    out.textContent = `测试失败：${err.message}`;
    showToast(`测试失败：${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

async function saveWafCookie() {
  const input = el["waf-card"].querySelector("#waf-cookie-input");
  try {
    const res = await fetch("/api/bt0cookie", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cookie: input.value }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    showToast(data.message || "Cookie 已保存");
    loadWafCookie(); // 重渲染以显示新掩码与来源
  } catch (err) {
    showToast(`保存失败：${err.message}`);
  }
}

// ---- 2bt0 登录 Token（站点 2026-11 起匿名不再给磁力）----
// 浏览器登录后存在 localStorage 的 token，填进来由后端带着请求站点。
async function loadLoginToken() {
  const box = el["token-card"];
  if (!box) return;
  let data = {};
  try {
    const res = await fetch("/api/bt0token");
    data = await res.json();
    if (!res.ok) data = { error: data.detail || `HTTP ${res.status}` };
  } catch (e) {
    data = { error: e.message };
  }
  const status = data.error
    ? escapeHtml(data.error)
    : data.has_token
      ? `已配置：<code>${escapeHtml(data.token_masked)}</code>` +
        (data.source ? `（来源：${escapeHtml(data.source)}）` : "")
      : "未配置（站点现在会拒绝匿名取磁力：请登录并开通 VIP）";
  box.innerHTML = `<div class="panel api-panel">
      <h3>2bt0 登录 Token</h3>
      <p class="api-hint">${status}</p>
      <div class="api-row">
        <span class="api-label">Token</span>
        <input id="token-input" type="password" autocomplete="off"
               placeholder="粘贴浏览器 localStorage 里的 token" />
        <button type="button" class="act" id="token-save">保存</button>
        <button type="button" class="act" id="token-test">测试</button>
      </div>
      <p class="api-hint" id="token-test-result"></p>
      <p class="api-hint">
        站点 2026-11 起未登录请求一律返回「请登录并开通VIP后查看磁力」。
        在能看磁力的浏览器里登录 2bt0，按 F12 → Application →
        Local Storage → https://www.2bt0.com → 复制 <code>token</code> 的值
        粘贴到上面，保存后立即生效、无需重启。点「测试」会真实取一条磁力验证。
      </p>
    </div>`;
  box.querySelector("#token-save").addEventListener("click", saveLoginToken);
  box.querySelector("#token-test").addEventListener("click", testLoginToken);
}

async function saveLoginToken() {
  const input = el["token-card"].querySelector("#token-input");
  try {
    const res = await fetch("/api/bt0token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: input.value }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    showToast(data.message || "Token 已保存");
    loadLoginToken(); // 重渲染显示新掩码
  } catch (err) {
    showToast(`保存失败：${err.message}`);
  }
}

async function testLoginToken() {
  const box = el["token-card"];
  const input = box.querySelector("#token-input");
  const btn = box.querySelector("#token-test");
  const out = box.querySelector("#token-test-result");
  btn.disabled = true;
  out.textContent = "正在取一条磁力…";
  try {
    const res = await fetch("/api/bt0token/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: input.value.trim() }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    out.textContent = data.message || (data.success ? "取磁力正常" : "测试失败");
    showToast(data.success ? "Token 可用" : "Token 不可用");
  } catch (err) {
    out.textContent = `测试失败：${err.message}`;
    showToast(`测试失败：${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

// ---- 2bt0 图形验证码（匿名查看磁力满 50 次后过一次；验证对公网 IP 生效）----
// 站点从 2026-11 起把磁力挪到 recordMagnetView 接口，每条算一次查看额度。
let _gateKey = "";

async function loadGateCard() {
  const box = el["gate-card"];
  if (!box) return;
  let data = null;
  let err = "";
  try {
    const res = await fetch("/api/bt0gate");
    data = await res.json();
    if (!res.ok) err = data.detail || `HTTP ${res.status}`;
  } catch (e) {
    err = e.message;
  }
  if (err || !data || !data.img) {
    box.innerHTML = `<div class="panel api-panel">
        <h3>2bt0 图形验证码</h3>
        <p class="api-hint">${escapeHtml(err || "取验证码失败")}</p>
        <button type="button" class="act" id="gate-reload">重新获取</button>
      </div>`;
  } else {
    _gateKey = data.key;
    box.innerHTML = `<div class="panel api-panel">
        <h3>2bt0 图形验证码</h3>
        <p class="api-hint">
          站点按公网 IP 限制「匿名查看磁力」每 50 次需过一次图形验证码。
          同步日志出现「需要图形验证码」时，在这里输入图中字符即可继续
          （验证对当前公网 IP 生效，NAS 和浏览器会一起解锁，无需登录）。
        </p>
        <div class="api-row">
          <img src="${data.img}" alt="验证码" id="gate-img"
               style="width:300px;height:auto;border-radius:6px;background:#0b0f14" />
          <input id="gate-code" type="text" autocomplete="off" maxlength="8"
                 placeholder="${data.length ? `图中 ${data.length} 位字符` : "图中字符"}" />
          <button type="button" class="act" id="gate-submit">验证</button>
          <button type="button" class="act" id="gate-reload">换一张</button>
        </div>
        <p class="api-hint" id="gate-result"></p>
      </div>`;
  }
  box.querySelector("#gate-reload").addEventListener("click", loadGateCard);
  const submit = box.querySelector("#gate-submit");
  if (submit) submit.addEventListener("click", submitGateCode);
}

async function submitGateCode() {
  const box = el["gate-card"];
  const input = box.querySelector("#gate-code");
  const out = box.querySelector("#gate-result");
  const code = (input.value || "").trim();
  if (!code) return;
  out.textContent = "正在验证…";
  try {
    const res = await fetch("/api/bt0gate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: _gateKey, code }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    if (!data.success) {
      out.textContent = data.message || "验证码不正确，已换一张";
      loadGateCard(); // 换一张新图
      return;
    }
    showToast(data.message || "验证通过");
    loadGateCard();
  } catch (err) {
    out.textContent = `验证失败：${err.message}`;
  }
}

// ---- 企业微信：验证码自动推送（撞验证码时推图，企微里回复数字自动续抓）----
// 配置字段除企业 ID/AgentId/接收人外只回掩码；输入框留空表示保持原值
async function loadWecomCard() {
  const box = el["wecom-card"];
  if (!box) return;
  let d = {};
  try {
    const res = await fetch("/api/wecom/config");
    d = await res.json();
    if (!res.ok) throw new Error(d.detail || `HTTP ${res.status}`);
  } catch (e) {
    box.innerHTML = `<div class="panel api-panel">
        <h3>企业微信推送</h3>
        <p class="api-hint">${escapeHtml(e.message)}</p>
      </div>`;
    return;
  }
  const status = d.configured ? "已配置" : "未配置（撞验证码时不会推送）";
  const pending = d.gate_pending
    ? `　待验证：第 ${d.gate_page || "?"} 页，可点「推送验证码」重发一张。` : "";
  box.innerHTML = `<div class="panel api-panel">
      <h3>企业微信推送（图形验证码）</h3>
      <p class="api-hint">${status}${pending}</p>
      <div class="api-row">
        <span class="api-label">企业 ID</span>
        <input id="wecom-corpid" autocomplete="off" placeholder="ww 开头"
               value="${escapeHtml(d.corpid || "")}" />
      </div>
      <div class="api-row">
        <span class="api-label">应用 Secret</span>
        <input id="wecom-secret" type="password" autocomplete="off"
               placeholder="${d.has_secret ? `已保存 ${escapeHtml(d.secret_masked)}` : "应用 Secret"}" />
      </div>
      <div class="api-row">
        <span class="api-label">AgentId</span>
        <input id="wecom-agentid" autocomplete="off" placeholder="应用 AgentId"
               value="${escapeHtml(d.agentid || "")}" />
      </div>
      <div class="api-row">
        <span class="api-label">回调 Token</span>
        <input id="wecom-token" type="password" autocomplete="off"
               placeholder="${d.has_token ? `已保存 ${escapeHtml(d.token_masked)}` : "接收消息 Token"}" />
      </div>
      <div class="api-row">
        <span class="api-label">EncodingAESKey</span>
        <input id="wecom-aeskey" type="password" autocomplete="off" maxlength="43"
               placeholder="${d.has_aeskey ? `已保存 ${escapeHtml(d.aeskey_masked)}` : "43 位"}" />
      </div>
      <div class="api-row">
        <span class="api-label">接收人</span>
        <input id="wecom-touser" autocomplete="off" placeholder="@all"
               value="${escapeHtml(d.touser || "@all")}" />
      </div>
      <div class="api-row">
        <span class="api-label">回调地址</span>
        <input id="wecom-callback" autocomplete="off"
               placeholder="https://你的公网域名/wechat/callback"
               value="${escapeHtml(d.callback_url || "")}" />
      </div>
      <div class="api-row">
        <button type="button" class="act" id="wecom-save">保存</button>
        <button type="button" class="act" id="wecom-test">测试推送</button>
        <button type="button" class="act" id="wecom-gate">推送验证码</button>
        <button type="button" class="act" id="wecom-copy">复制回调地址</button>
      </div>
      <p class="api-hint" id="wecom-result"></p>
      <p class="api-hint">
        把上面的地址填到企微后台「应用 → 接收消息 → 设置 API 接收」，
        Token / EncodingAESKey 与这里保持一致（保存时企微会回连校验，服务必须已公网可访问）。
        地址只能是 https 且证书有效，内网 IP 或自建域名企微服务器回连不到。
        同步撞验证码时会自动推送验证码图片，直接在企微里回复图中字符即可自动验证并从断点续抓；
        验证码过期会重新推一张，也可随时点「推送验证码」手动重发。
      </p>
    </div>`;
  box.querySelector("#wecom-save").addEventListener("click", saveWecomConfig);
  box.querySelector("#wecom-test").addEventListener("click", testWecom);
  box.querySelector("#wecom-gate").addEventListener("click", pushWecomGate);
  box.querySelector("#wecom-copy").addEventListener("click", copyWecomCallback);
}

function _wecomForm() {
  const box = el["wecom-card"];
  const val = (sel) => (box.querySelector(sel)?.value || "").trim();
  return {
    corpid: val("#wecom-corpid"),
    corpsecret: val("#wecom-secret"),
    agentid: val("#wecom-agentid"),
    token: val("#wecom-token"),
    aeskey: val("#wecom-aeskey"),
    touser: val("#wecom-touser"),
    callback_url: val("#wecom-callback"),
  };
}

async function copyWecomCallback() {
  const box = el["wecom-card"];
  const input = box.querySelector("#wecom-callback");
  const out = box.querySelector("#wecom-result");
  const url = (input.value || "").trim();
  if (!url) {
    out.textContent = "还没有填回调地址";
    return;
  }
  try {
    await navigator.clipboard.writeText(url);
  } catch (e) {
    // 局域网 http 下没有 clipboard API，退回 execCommand
    input.select();
    document.execCommand("copy");
  }
  out.textContent = "已复制，去企微后台「接收消息」粘贴即可";
}

async function saveWecomConfig() {
  const out = el["wecom-card"].querySelector("#wecom-result");
  try {
    const res = await fetch("/api/wecom/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(_wecomForm()),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    showToast(data.message || "企业微信配置已保存");
    await loadWecomCard();
  } catch (err) {
    out.textContent = `保存失败：${err.message}`;
  }
}

async function testWecom() {
  const out = el["wecom-card"].querySelector("#wecom-result");
  out.textContent = "正在发送测试消息…";
  try {
    const res = await fetch("/api/wecom/test", { method: "POST" });
    const data = await res.json();
    out.textContent = data.message || (data.success ? "发送成功" : "发送失败");
    showToast(data.success ? "测试消息已发送" : "测试发送失败");
  } catch (err) {
    out.textContent = `测试失败：${err.message}`;
  }
}

async function pushWecomGate() {
  const out = el["wecom-card"].querySelector("#wecom-result");
  out.textContent = "正在获取并推送验证码…";
  try {
    const res = await fetch("/api/wecom/gate", { method: "POST" });
    const data = await res.json();
    out.textContent = data.message || (data.success ? "验证码已推送" : "推送失败");
    showToast(data.success ? "验证码已推送到企业微信" : "推送失败");
  } catch (err) {
    out.textContent = `推送失败：${err.message}`;
  }
}

function renderSyncPage(s, m) {  el["sync-grid"].innerHTML =
    syncCardHtml(1, s, m) + syncCardHtml(2, s, m) + statsCardHtml(s);
  // 绑定按钮事件（innerHTML 重建后需重绑）
  for (const btn of el["sync-grid"].querySelectorAll("[data-full]")) {
    // 必须显式传 full：后端在未指定模式时，对"已全量完成"的板块会自动降级成增量更新
    btn.addEventListener("click", () => startSync(Number(btn.dataset.full), "full"));
  }
  for (const btn of el["sync-grid"].querySelectorAll("[data-update]")) {
    btn.addEventListener("click", () => startSync(Number(btn.dataset.update), "update"));
  }
  for (const btn of el["sync-grid"].querySelectorAll("[data-stop]")) {
    // 卡片上的停止只停种子同步；顶栏停止按钮才会连影片详情任务一起停
    btn.addEventListener("click", stopSectionSync);
  }
  for (const btn of el["sync-grid"].querySelectorAll("[data-detail]")) {
    btn.addEventListener("click", () => startMovieFetch(Number(btn.dataset.detail)));
  }
  for (const btn of el["sync-grid"].querySelectorAll("[data-detail-stop]")) {
    btn.addEventListener("click", stopMovieFetch);
  }
}

async function startMovieFetch(section) {
  try {
    const res = await fetch("/api/movies/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(section ? { section } : {}),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    showToast(`已开始拉取${SECTIONS[section] || ""}影片详情（共 ${fmtNum(data.total)} 部）`);
  } catch (err) {
    showToast(`启动失败：${err.message}`);
  }
  refreshSyncUI(false);
}

async function stopMovieFetch() {
  try {
    await fetch("/api/movies/stop", { method: "POST" });
    showToast("正在停止影片详情拉取…");
  } catch { /* 忽略 */ }
}

async function startSync(section, mode) {
  try {
    const res = await fetch("/api/sync/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ section, ...(mode ? { mode } : {}) }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    const msg = data.mode === "update" ? "增量更新已启动（很快结束）"
      : data.mode === "resume" ? `已从第 ${fmtNum(data.page)} 页继续同步`
      : "全量同步已启动，后台进行中（可随时停止）";
    showToast(msg);
  } catch (err) {
    showToast(`启动失败：${err.message}`);
  }
  refreshSyncUI(false);
}

// 板块卡片上的「停止」：只停种子同步，不影响同时跑着的影片详情任务
async function stopSectionSync() {
  try {
    await fetch("/api/sync/stop", { method: "POST" });
    showToast("正在停止同步…");
  } catch { /* 忽略 */ }
}

async function stopSync() {
  // 顶栏停止按钮同时停两类后台任务（未在跑的调用是空操作）
  try {
    await Promise.all([
      fetch("/api/sync/stop", { method: "POST" }),
      fetch("/api/movies/stop", { method: "POST" }),
    ]);
    showToast("正在停止后台任务…");
  } catch { /* 忽略 */ }
}

async function fetchMovieStatus() {
  try {
    const res = await fetch("/api/movies/status");
    return await res.json();
  } catch { return null; }
}

async function refreshSyncUI(notifyDone) {
  if (!state.admin) { // 未登录后台：这些接口会 401，也不再显示同步徽标
    el["sync-badge"].hidden = true;
    return;
  }
  let s;
  try {
    const res = await fetch("/api/sync/status");
    s = await res.json();
  } catch { return; }
  const m = await fetchMovieStatus();
  const busy = s.running || !!(m && m.running);

  // 顶栏徽标（任何 tab 下都显示）
  if (busy) {
    el["sync-badge"].hidden = false;
    if (s.running) {
      const modeText = s.mode === "update" ? "增量更新"
        : s.mode === "resume" ? "断点续抓" : "全量同步";
      const etaText = s.mode !== "update" && s.eta_seconds != null
        ? `·剩${fmtEtaShort(s.eta_seconds)}` : "";
      el["sync-badge-text"].textContent =
        `${modeText}·${s.section_label || `板块${s.section}`} 第${fmtNum(s.page)}页·${fmtCompact(s.db_total)}条${etaText}`;
    } else {
      const etaText = m.eta_seconds != null ? `·剩${fmtEtaShort(m.eta_seconds)}` : "";
      el["sync-badge-text"].textContent =
        `影片详情${m.section_label ? `·${m.section_label}` : ""} ${fmtCompact(m.done)}/${fmtCompact(m.total)}部${etaText}`;
    }
  } else {
    el["sync-badge"].hidden = true;
    if (notifyDone && state.prevRunning) {
      showToast(s.message
        ? `同步结束：${s.message}，库内共 ${fmtNum(s.db_total)} 条`
        : `同步结束，本地库共 ${fmtNum(s.db_total)} 条`);
    }
  }

  // 同步管理页内容（仅在该 tab 下渲染，避免多余 DOM 操作）
  if (state.tab === "sync") renderSyncPage(s, m);

  // 只要有任务在跑就保持轮询，跑完自动停
  if (busy) {
    if (!syncTimer) syncTimer = setInterval(() => refreshSyncUI(true), 3000);
  } else if (syncTimer) {
    clearInterval(syncTimer);
    syncTimer = null;
  }
  state.prevRunning = s.running;
}

function stopSyncPolling() {
  if (syncTimer) { clearInterval(syncTimer); syncTimer = null; }
}

// ---- 日志 ----

async function loadLogs() {
  try {
    const res = await fetch("/api/logs?lines=300");
    const data = await res.json();
    renderLogs(data.lines || []);
  } catch { /* 下个周期重试 */ }
}

function renderLogs(lines) {
  const html = lines.map((line) => {
    const esc = escapeHtml(line);
    if (/\bERROR\b/.test(line)) return `<span class="lv-error">${esc}</span>`;
    if (/\bWARNING\b/.test(line)) return `<span class="lv-warn">${esc}</span>`;
    return esc;
  }).join("\n");
  el["log-box"].innerHTML = html;
  if (el["log-scroll"].checked) {
    el["log-box"].scrollTop = el["log-box"].scrollHeight;
  }
}

function startLogPolling() {
  if (!logTimer) logTimer = setInterval(loadLogs, 5000);
}

function stopLogPolling() {
  if (logTimer) { clearInterval(logTimer); logTimer = null; }
}

// ---- 事件绑定 ----

el.tabs.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-tab]");
  if (btn) switchTab(btn.dataset.tab);
});

el["search-form"].addEventListener("submit", (e) => {
  e.preventDefault();
  state.q = el.q.value.trim();
  state.page = 1;
  state.movieId = ""; // 搜索针对整个库，退出单片视图
  state.movieTitle = "";
  pushHistory();
  applyCatFilter();
  load();
});

el["sync-stop"].addEventListener("click", stopSync);

el["cat-filter"].addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-cat]");
  if (!btn) return;
  state.localCategory = btn.dataset.cat;
  state.page = 1;
  state.movieId = "";
  state.movieTitle = "";
  state.quality = "";
  state.qualityCounts = null;
  pushHistory();
  applyCatFilter();
  load();
});

// 画质筛选条：只在某部影片的版本列表里出现（事件委托，每次重画都会换按钮）
el["quality-bar"].addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-q]");
  if (!btn || !state.movieId) return;
  const next = btn.dataset.q || "";
  if (next === state.quality) return;
  state.quality = next;
  state.page = 1; // 换了筛选条件就回到第一页
  // 选中态立即切换，不等接口回来（否则点击后有一段无反馈的空档）
  for (const b of el["quality-bar"].querySelectorAll("button")) {
    b.classList.toggle("active", b === btn);
  }
  pushHistory();
  load(true); // 就地更新：不清空列表、不显示"加载中…"，避免看起来像整页刷新
});

// 筛选条：分类标签与高级筛选弹层都用事件委托（innerHTML 每次重画都会换掉按钮）
el["filter-body"].addEventListener("click", (e) => {
  const adv = e.target.closest("button[data-adv-toggle]");
  if (adv) { toggleAdv(adv.dataset.advToggle); return; }
  const ok = e.target.closest("button[data-adv-ok]");
  if (ok) { advApply(ok.dataset.advOk); return; }
  const reset = e.target.closest("button[data-adv-reset]");
  if (reset) { advReset(reset.dataset.advReset); return; }
  const btn = e.target.closest("button.filter-tag");
  if (btn && btn.dataset.fkey) {
    state.localFilters[btn.dataset.fkey] = btn.dataset.fval;
    refreshFilters();
  }
});

el["sort-by"].addEventListener("change", () => {
  state.localSort = el["sort-by"].value;
  refreshFilters(); // 换排序后回到第一页重查
});

// 滑块拖动只更新读数与轨道，点「确定」才真正生效（与主站一致）
el["filter-body"].addEventListener("input", (e) => {
  const id = e.target.id;
  if (!["f-votes", "f-score-min", "f-score-max"].includes(id)) return;
  if (id !== "f-votes") {
    const lo = document.getElementById("f-score-min");
    const hi = document.getElementById("f-score-max");
    let min = Number(lo.value);
    let max = Number(hi.value);
    if (min > max) { // 两端互相顶开，别让区间反着
      if (id === "f-score-min") { max = min; hi.value = String(max); }
      else { min = max; lo.value = String(min); }
    }
  }
  syncAdvSliders();
});

el["filter-body"].addEventListener("change", (e) => {
  if (e.target.id === "f-imdb") {
    state.localFilters.imdbOnly = e.target.checked;
    refreshFilters();
  }
});

// 点弹层以外的任意处收起（主站也是点空白收起）
document.addEventListener("click", (e) => {
  if (!e.target.closest?.(".adv-item")) closeAdv();
});

el["filter-reset"].addEventListener("click", () => {
  state.localFilters = { ftype: "", farea: "", fyears: "", fquality: "", ftag: "",
                         votesMin: 0, scoreMin: 0, scoreMax: 10, imdbOnly: false };
  state.person = "";
  refreshFilters();
});

// 摘要里的「人物：xxx ✕」：只取消这条人名条件，其余筛选保留
el["filter-active"].addEventListener("click", (e) => {
  if (!e.target.closest("[data-clear-person]")) return;
  state.person = "";
  refreshFilters();
});

// 点详情卡里的演员/导演/编剧姓名 → 回到海报墙只看这个人的作品
el["movie-head"].addEventListener("click", (e) => {
  const btn = e.target.closest("[data-person]");
  if (!btn) return;
  state.person = btn.dataset.person;
  state.movieId = ""; // 退出该影片的版本列表，回到片名海报墙
  state.movieTitle = "";
  state.page = 1;
  pushHistory();
  applyCatFilter(); // 详情卡视图里筛选条是隐藏的，回海报墙要恢复可见
  renderFilterSummary();
  load();
});

// 筛选条展开/收起：窄屏默认收起，桌面端也能手动收起那五排标签
function setFilterCollapsed(collapsed) {
  el["filter-body"].classList.toggle("collapsed", collapsed);
  el["filter-toggle"].setAttribute("aria-expanded", String(!collapsed));
  el["filter-toggle"].textContent = collapsed ? "筛选条件 ▾" : "筛选条件 ▴";
}

el["filter-toggle"].addEventListener("click", () => {
  setFilterCollapsed(!el["filter-body"].classList.contains("collapsed"));
});

el["log-refresh"].addEventListener("click", loadLogs);

// ---- 115 网盘转存 ----

const c115DirStack = [{ cid: "0", name: "根目录" }]; // 目录浏览栈，栈顶是当前目录

async function fetchJSON(url, opts) {
  const r = await fetch(url, opts);
  const data = await r.json();
  if (!r.ok) throw new Error(data.detail || data.message || `HTTP ${r.status}`);
  return data;
}

async function loadCloud115() {
  // 并发加载配置、统计、历史、任务
  const [cfg, stats, hist, tasks] = await Promise.all([
    fetchJSON("/api/115/config").catch(() => ({})),
    fetchJSON("/api/115/history/statistics").catch(() => ({})),
    fetchJSON("/api/115/history/recent?limit=20").catch(() => ({ records: [] })),
    fetchJSON("/api/115/tasks?page=1").catch(() => ({ tasks: [] })),
  ]);
  // 配置
  el["c115-cookie-status"].textContent = cfg.has_cookie
    ? `已配置（${escapeHtml(cfg.cookie_masked)}）` : "未配置";
  el["c115-save-path"].textContent = cfg.save_path_name || "根目录";
  // 统计
  el["c115-stats"].innerHTML = [
    ["今日成功", stats.today_success ?? 0, "ok"],
    ["今日失败", stats.today_fail ?? 0, "bad"],
    ["累计成功", stats.total_success ?? 0, "ok"],
    ["累计失败", stats.total_fail ?? 0, "bad"],
  ].map(([l, v, c]) => `<div class="stat-item"><span class="stat-val ${c}">${v}</span><span class="stat-label">${l}</span></div>`).join("");
  // 历史
  renderC115History(hist.records || []);
  // 任务
  renderC115Tasks(tasks.tasks || []);
  // 目录浏览：栈顶是当前目录
  if (c115DirStack.length === 1) c115DirStack[0] = { cid: "0", name: "根目录" };
  c115LoadDirs(c115DirStack[c115DirStack.length - 1].cid);
}

function renderC115History(records) {
  if (!records.length) {
    el["c115-history"].innerHTML = '<div class="empty">暂无转存记录</div>';
    return;
  }
  el["c115-history"].innerHTML = records.map(r => {
    const t = (r.time || "").replace("T", " ").slice(0, 16);
    const cls = r.success ? "ok" : "bad";
    return `<div class="hist-row">
      <span class="hist-time">${escapeHtml(t)}</span>
      <span class="hist-title">${escapeHtml(r.movie_title || "(未知)")}</span>
      <span class="hist-msg ${cls}">${escapeHtml(r.message || "")}</span>
    </div>`;
  }).join("");
}

function renderC115Tasks(tasks) {
  if (!tasks.length) {
    el["c115-tasks"].innerHTML = '<div class="empty">暂无离线任务</div>';
    return;
  }
  el["c115-tasks"].innerHTML = tasks.map(t => {
    const name = t.name || t.file_name || t.title || "(无名称)";
    const size = t.size ? `${(t.size / 1073741824).toFixed(2)} GB` : "";
    const status = t.status_name || t.state_str || t.status || "";
    return `<div class="task-row">
      <span class="task-name">${escapeHtml(name)}</span>
      <span class="task-size">${escapeHtml(size)}</span>
      <span class="task-status">${escapeHtml(String(status))}</span>
    </div>`;
  }).join("");
}

async function c115SaveCookie() {
  const cookie = el["c115-cookie"].value.trim();
  if (!cookie) { showToast("请输入 Cookie"); return; }
  try {
    const r = await fetchJSON("/api/115/config", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cookie }),
    });
    el["c115-cookie"].value = "";
    showToast(r.message);
    loadCloud115();
  } catch (e) { showToast(e.message); }
}

async function c115Verify() {
  el["c115-cookie-status"].textContent = "验证中…";
  try {
    const r = await fetchJSON("/api/115/verify", { method: "POST" });
    el["c115-cookie-status"].textContent = r.message;
  } catch (e) {
    el["c115-cookie-status"].textContent = `验证失败: ${e.message}`;
  }
}

async function c115LoadDirs(cid) {
  try {
    const r = await fetchJSON(`/api/115/dirs?cid=${cid}`);
    const top = c115DirStack[c115DirStack.length - 1];
    el["c115-dir-breadcrumb"].textContent = top.name || "根目录";
    if (!r.success) {
      el["c115-dir-list"].innerHTML = `<div class="empty">${escapeHtml(r.message)}</div>`;
      return;
    }
    const dirs = r.dirs || [];
    if (!dirs.length) {
      el["c115-dir-list"].innerHTML = '<div class="empty">该目录下没有子目录</div>';
      return;
    }
    el["c115-dir-list"].innerHTML = dirs.map(d =>
      `<button type="button" class="dir-item" data-cid="${escapeHtml(d.cid)}" data-name="${escapeHtml(d.name)}">📁 ${escapeHtml(d.name)}</button>`
    ).join("");
  } catch (e) {
    el["c115-dir-list"].innerHTML = `<div class="empty">加载失败: ${escapeHtml(e.message)}</div>`;
  }
}

// 目录列表事件委托
el["c115-dir-list"].addEventListener("click", (e) => {
  const btn = e.target.closest("button.dir-item");
  if (!btn) return;
  c115DirStack.push({ cid: btn.dataset.cid, name: btn.dataset.name });
  c115LoadDirs(btn.dataset.cid);
});

// 选当前目录为默认保存目录
el["c115-pick-dir"].addEventListener("click", async () => {
  const top = c115DirStack[c115DirStack.length - 1];
  try {
    await fetchJSON("/api/115/save_path", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path_id: top.cid, path_name: top.name }),
    });
    el["c115-save-path"].textContent = top.name;
    showToast(`默认转存目录已设为：${top.name}`);
  } catch (e) { showToast(e.message); }
});

// 返回上级目录
el["c115-back-dir"].addEventListener("click", () => {
  if (c115DirStack.length > 1) {
    c115DirStack.pop();
    c115LoadDirs(c115DirStack[c115DirStack.length - 1].cid);
  }
});

el["c115-save-cookie"].addEventListener("click", c115SaveCookie);
el["c115-verify"].addEventListener("click", c115Verify);
el["c115-refresh-tasks"].addEventListener("click", async () => {
  try {
    const r = await fetchJSON("/api/115/tasks?page=1");
    renderC115Tasks(r.tasks || []);
  } catch (e) { showToast(e.message); }
});

// 转存单个磁力（从版本列表里的按钮触发）
async function transferTo115(infoHash, title) {
  try {
    const r = await fetchJSON("/api/115/transfer", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ info_hash: infoHash }),
    });
    showToast(`${title ? title + "：" : ""}${r.message}`);
    // 刷新历史和统计
    const [hist, stats] = await Promise.all([
      fetchJSON("/api/115/history/recent?limit=20").catch(() => ({ records: [] })),
      fetchJSON("/api/115/history/statistics").catch(() => ({})),
    ]);
    renderC115History(hist.records || []);
    el["c115-stats"].innerHTML = [
      ["今日成功", stats.today_success ?? 0, "ok"],
      ["今日失败", stats.today_fail ?? 0, "bad"],
      ["累计成功", stats.total_success ?? 0, "ok"],
      ["累计失败", stats.total_fail ?? 0, "bad"],
    ].map(([l, v, c]) => `<div class="stat-item"><span class="stat-val ${c}">${v}</span><span class="stat-label">${l}</span></div>`).join("");
  } catch (e) { showToast(e.message); }
}

// 转存整部影片的所有版本
async function transferMovieTo115(movieId, title) {
  try {
    const r = await fetchJSON("/api/115/transfer", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ movie_id: movieId }),
    });
    showToast(`${title ? title + "：" : ""}${r.message}`);
    const hist = await fetchJSON("/api/115/history/recent?limit=20").catch(() => ({ records: [] }));
    renderC115History(hist.records || []);
  } catch (e) { showToast(e.message); }
}

// ---- 后台管理登录 ----

// 登录卡片的提示行（空字符串＝清空）
function renderAdminLogin(msg) {
  el["admin-login-msg"].textContent = msg || "";
  el["admin-login-msg"].classList.toggle("error", !!msg);
}

// 询问后端当前浏览器是否已登录（Cookie 会话），并同步顶栏后台 Tab 的显隐
async function loadAdminSession() {
  try {
    const res = await fetch("/api/admin/session");
    const d = await res.json();
    state.admin = !!d.logged_in;
    state.adminUser = d.username || "";
  } catch {
    state.admin = false;
    state.adminUser = "";
  }
  el["admin-user-name"].textContent = state.adminUser ? `（${state.adminUser}）` : "";
}

async function adminLogin(e) {
  e.preventDefault();
  const username = el["admin-user-input"].value.trim();
  const password = el["admin-pass-input"].value;
  if (!username || !password) {
    renderAdminLogin("请填写账号和密码");
    return;
  }
  el["admin-login-btn"].disabled = true;
  try {
    const res = await fetch("/api/admin/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) {
      renderAdminLogin(d.detail || "登录失败");
      return;
    }
    el["admin-pass-input"].value = "";
    renderAdminLogin("");
    await loadAdminSession();
    activateTab(); // 登录成功后把当前后台 Tab 的内容渲染出来
    showToast("已进入后台管理");
  } catch (err) {
    renderAdminLogin(err.message);
  } finally {
    el["admin-login-btn"].disabled = false;
  }
}

async function adminLogout() {
  try {
    await fetch("/api/admin/logout", { method: "POST" });
  } catch { /* 会话在内存里，退不出去也不影响本地状态重置 */ }
  state.admin = false;
  state.adminUser = "";
  el["admin-user-name"].textContent = "";
  stopSyncPolling();
  stopLogPolling();
  showToast("已退出后台管理");
  switchTab("movie"); // 后台 Tab 随之隐藏
}

async function adminChangePassword(e) {
  e.preventDefault();
  const oldPwd = el["admin-pwd-old"].value;
  const newPwd = el["admin-pwd-new"].value;
  if (newPwd.length < 6) {
    showToast("新密码至少 6 位");
    return;
  }
  try {
    const res = await fetch("/api/admin/password", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ old: oldPwd, new: newPwd }),
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(d.detail || "修改失败");
      return;
    }
    el["admin-pwd-old"].value = "";
    el["admin-pwd-new"].value = "";
    el["admin-pwd-form"].hidden = true;
    showToast("密码已更新");
  } catch (err) {
    showToast(err.message);
  }
}

async function adminChangeUsername(e) {
  e.preventDefault();
  const newUser = el["admin-new-user"].value.trim();
  const password = el["admin-user-pwd"].value;
  if (!newUser || !password) {
    showToast("请填写新账号和当前密码");
    return;
  }
  try {
    const res = await fetch("/api/admin/username", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ new: newUser, password }),
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(d.detail || "修改失败");
      return;
    }
    el["admin-user-pwd"].value = "";
    el["admin-user-form"].hidden = true;
    await loadAdminSession();  // 顶栏括号里的账号名跟着刷新
    showToast(d.message || "账号已更新");
  } catch (err) {
    showToast(err.message);
  }
}

// 点顶栏「后台管理」：已登录直接进同步页，未登录先进登录卡片
el["admin-open"].addEventListener("click", () => switchTab("sync"));
el["admin-login-form"].addEventListener("submit", adminLogin);
el["admin-logout"].addEventListener("click", adminLogout);
el["admin-pwd-form"].addEventListener("submit", adminChangePassword);
el["admin-pwd-toggle"].addEventListener("click", () => {
  el["admin-pwd-form"].hidden = !el["admin-pwd-form"].hidden;
  el["admin-user-form"].hidden = true;  // 两个表单互斥，工具条不至于挤成一团
});
el["admin-user-form"].addEventListener("submit", adminChangeUsername);
el["admin-user-toggle"].addEventListener("click", () => {
  const show = el["admin-user-form"].hidden;
  el["admin-user-form"].hidden = !show;
  el["admin-pwd-form"].hidden = true;
  if (show) {
    el["admin-new-user"].value = state.adminUser || "";
    el["admin-new-user"].focus();
  }
});

// 初始化
// 手机窄屏默认收起筛选条，避免一屏全是标签（桌面端保持展开）
setFilterCollapsed(window.matchMedia("(max-width: 720px)").matches);

(async () => {
  await loadAdminSession(); // 先确认登录态，后台 Tab 才能正确显隐
  switchTab("movie", false); // 初始渲染不压历史：第一次按「返回」离开本站才是对的
  refreshSyncUI(false); // 驱动顶栏同步徽标
  history.replaceState({ rh: snapshotState() }, ""); // 给当前历史条目挂上初始状态
})();
