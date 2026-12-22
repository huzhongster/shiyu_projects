/* 汽车制造全场景 Agent 技能市场 —— 前端控制器
 *
 * 数据全部来自后端 API，前端不再持有全量技能常量。
 * 安装/卸载走服务端持久化，跨设备共享同一账号状态。
 */
import { api, auth, ApiError } from './api.js';

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

const CAT_ACCENT = {
  '01-基础平台': ['rgba(79,209,165,.14)', '#4fd1a5'],
  '02-整车工艺': ['rgba(90,157,248,.14)', '#5a9df8'],
  '03-运营管理': ['rgba(224,169,74,.14)', '#e0a94a'],
  '04-项目管理': ['rgba(164,139,240,.14)', '#a48bf0'],
  '05-座椅集群': ['rgba(224,108,117,.14)', '#e06c75'],
  '06-电池集群': ['rgba(79,209,165,.14)', '#4fd1a5'],
  '07-底盘集群': ['rgba(90,157,248,.14)', '#5a9df8'],
  '08-压铸集群': ['rgba(224,169,74,.14)', '#e0a94a'],
  '09-座舱集群': ['rgba(164,139,240,.14)', '#a48bf0'],
  '10-三电集群': ['rgba(79,209,165,.14)', '#4fd1a5'],
  '11-长尾集群': ['rgba(224,108,117,.14)', '#e06c75'],
  '12-平台支撑': ['rgba(90,157,248,.14)', '#5a9df8'],
};

const FEATURED = ['welding-quality', 'line-analysis', 'quality-diagnosis', 'torque-assembly', 'apqp-project', 'battery-coating'];
const PAGE_SIZE = 60;

const state = {
  skills: [],
  total: 0,
  offset: 0,
  filter: { q: '', category: null, priority: null, scope: 'all', sort: 'sequence' },
  categories: [],
  loading: false,
  featured: [],
  pending: new Set(),
  log: [],
  logSeq: 0,
};

const abortable = { timer: null };
const debounce = (fn, ms = 320) => {
  clearTimeout(abortable.timer);
  abortable.timer = setTimeout(fn, ms);
};

/* ── 渲染：技能卡 ───────────────────────────────────────────────────── */
function iconOf(s) {
  const words = s.slug.split('-').filter(Boolean);
  const head = words[0] || 's';
  return (head[0] || 's').toUpperCase() + (head[1] || '').toLowerCase();
}

function installButton(s, small) {
  const busy = state.pending.has(s.slug);
  const label = busy ? '处理中' : s.installed ? '卸载' : '安装';
  const sign = s.installed ? '−' : '+';
  const cls = ['inst', s.installed ? 'on' : '', busy ? 'busy' : ''].filter(Boolean).join(' ');
  const t = s.installed ? `点击卸载 ${esc(s.display_name)}` : `点击安装 ${esc(s.display_name)}`;
  return `<button class="${cls}" data-slug="${esc(s.slug)}" title="${t}" ${busy ? 'disabled' : ''}>`
    + `<span class="sign">${busy ? '·' : sign}</span>${label}</button>`;
}

function featuredCard(s) {
  const [bg, fg] = CAT_ACCENT[s.category] || CAT_ACCENT['01-基础平台'];
  return `<article class="feat">
    <div class="feat-top">
      <span class="ic" style="background:${bg};color:${fg}">${esc(iconOf(s))}</span>
      <div style="min-width:0;flex:1">
        <div class="feat-name">${esc(s.display_name)}</div>
        <div class="feat-slug">${esc(s.slug)}</div>
      </div>
      <span class="chip-p ${esc(s.priority.toLowerCase())}">${esc(s.priority)}</span>
    </div>
    <p class="feat-desc">${esc(s.capability)}</p>
    <div class="feat-foot">
      <span class="mini">${esc(s.scene)} · ${s.metric_count} 指标</span>
      <span class="foot-btns">
        <button class="link-btn" data-detail="${esc(s.slug)}" title="查看说明书与指标窗口">详情</button>
        ${installButton(s, true)}
      </span>
    </div>
  </article>`;
}

function skillCard(s) {
  const [bg, fg] = CAT_ACCENT[s.category] || CAT_ACCENT['01-基础平台'];
  return `<article class="card${s.installed ? ' installed' : ''}" data-slug="${esc(s.slug)}">
    <div class="card-top">
      <span class="ic" style="background:${bg};color:${fg}">${esc(iconOf(s))}</span>
      <div class="card-id">
        <div class="card-name">${esc(s.display_name)}</div>
        <div class="card-meta">${esc(s.slug)}</div>
      </div>
      <span class="chip-p ${esc(s.priority.toLowerCase())}">${esc(s.priority)}</span>
    </div>
    <p class="card-cap">${esc(s.capability)}</p>
    <div class="card-foot">
      <span class="mini"><b>${esc(s.default_table)}</b> · ${s.metric_count}M/${s.root_cause_count}R</span>
      <span class="foot-btns">
        <button class="link-btn" data-detail="${esc(s.slug)}" title="查看说明书与指标窗口">详情</button>
        ${installButton(s)}
      </span>
    </div>
  </article>`;
}

function renderGrid() {
  const grid = $('grid');
  if (!state.skills.length) {
    grid.innerHTML = '';
    $('empty').style.display = 'block';
  } else {
    $('empty').style.display = 'none';
    grid.innerHTML = state.skills.map(skillCard).join('');
  }
  const shown = state.skills.length;
  $('resultHint').textContent = state.loading
    ? '加载中…'
    : (shown < state.total ? `显示 ${shown} / ${state.total} skills` : `${state.total} skills`);
  $('loadMore').style.display = shown < state.total ? 'inline-flex' : 'none';
}

function renderFeatured() {
  $('featGrid').innerHTML = state.featured.map(featuredCard).join('');
}

function renderCats() {
  const all = [{ key: null, label: '全部', total: state.statsAll?.total_skills ?? 0 }].concat(
    state.categories.map((c) => ({ key: c.label, label: c.label, total: c.total }))
  );
  $('cats').innerHTML = all.map((c) => {
    const on = (state.filter.category ?? null) === c.key ? ' class="on"' : '';
    return `<button data-cat="${esc(c.key ?? '')}"${on}>${esc(c.label)}<span class="n">${c.total}</span></button>`;
  }).join('');
}

function renderCounters() {
  const installedCount = state.statsAll?.installed_by_me ?? 0;
  $('cOn').textContent = installedCount;
  $('topCount').textContent = installedCount;
  $('cAll').textContent = state.statsAll?.total_skills ?? 0;
}

function renderPills() {
  const installed = state.skills.filter((s) => s.installed);
  const host = $('pills');
  if (!installed.length) {
    host.innerHTML = '<span class="log-empty">— 尚无已安装技能 —</span>';
    return;
  }
  host.innerHTML = installed
    .map((s) => `<span class="pill">${esc(s.slug)}<button data-remove="${esc(s.slug)}" title="卸载">×</button></span>`)
    .join('');
}

function pushLog(kind, label, ms) {
  state.logSeq += 1;
  state.log.push({ kind, label, ms, id: state.logSeq });
  if (state.log.length > 60) state.log.shift();
  const body = $('log');
  body.innerHTML = state.log.map((l) => {
    const op = l.kind === 'install' ? 'install' : l.kind === 'remove' ? 'remove' : 'info';
    const cls = l.kind === 'remove' ? 'op del' : 'op';
    const rt = typeof l.ms === 'number' ? `<span class="rt">${l.ms.toFixed(0)} ms</span>` : '';
    return `<div class="ln"><span class="${cls}">${op}</span><span class="nm">${esc(l.label)}</span>${rt}</div>`;
  }).join('');
  body.scrollTop = body.scrollHeight;
  $('sessionHint').textContent = `${state.statsAll?.installed_by_me ?? 0} installed · ${state.logSeq} ops`;
}

function toast(message, kind = 'ok') {
  const el = $('toast');
  el.textContent = message;
  el.className = `toast show ${kind}`;
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.className = 'toast'; }, 3200);
}

/* ── 渲染：用户区 ───────────────────────────────────────────────────── */
function renderUser() {
  const logged = auth.isLoggedIn;
  $('userArea').innerHTML = logged
    ? `<div class="user-chip" id="userChip" title="${esc(auth.user.email)}">
         <span class="avatar">${esc(auth.user.initials)}</span>
         <span class="uname">${esc(auth.user.display_name)}</span>
       </div>
       <button class="ghost-btn" id="logoutBtn">退出</button>`
    : `<button class="btn-primary small" id="openAuth">登录 / 注册</button>`;

  $('authBanner').style.display = logged ? 'none' : 'flex';
  document.querySelector('.lock-note').style.display = logged ? 'none' : 'inline';
}

/* ── 数据加载 ───────────────────────────────────────────────────────── */
async function loadStats() {
  const stats = await api.stats();
  state.statsAll = stats;
  state.categories = stats.categories;
  renderCats();
  renderCounters();
  $('sSkills').innerHTML = `${stats.total_skills}<span class="u">个</span>`;
  $('sCats').innerHTML = `${stats.total_categories}<span class="u">类</span>`;
  $('sMetric').innerHTML = `${stats.total_metrics}<span class="u">项</span>`;
  $('sRule').innerHTML = `${stats.total_root_causes}<span class="u">条</span>`;
  $('sUsers').textContent = stats.registered_users;
  $('heroCount').textContent = stats.total_skills;
}

async function loadSkills({ append = false } = {}) {
  state.loading = true;
  renderGrid();
  try {
    const params = { limit: PAGE_SIZE, offset: append ? state.offset : 0, sort: state.filter.sort };
    if (state.filter.q) params.q = state.filter.q;
    if (state.filter.category) params.category = state.filter.category;
    if (state.filter.priority) params.priority = state.filter.priority;
    if (state.filter.scope !== 'all') params.scope = state.filter.scope;

    const data = await api.listSkills(params);
    state.skills = append ? state.skills.concat(data.items) : data.items;
    state.total = data.total;
    state.offset = state.skills.length;

    if (!append) {
      const featured = await api.listSkills({ priority: 'P0', limit: 60, sort: 'sequence' });
      const byslug = new Map(featured.items.map((s) => [s.slug, s]));
      state.featured = FEATURED.map((slug) => byslug.get(slug)).filter(Boolean);
      if (state.featured.length < FEATURED.length) {
        state.featured = (await api.listSkills({ limit: 6 })).items;
      }
      renderFeatured();
    }
  } catch (e) {
    handleError(e, '加载技能列表失败');
  } finally {
    state.loading = false;
    renderGrid();
    renderPills();
  }
}

async function reloadInstalled() {
  if (auth.isLoggedIn) {
    const list = await api.installed();
    const owned = new Set(list.map((s) => s.slug));
    state.skills.forEach((s) => { s.installed = owned.has(s.slug); });
    state.featured.forEach((s) => { s.installed = owned.has(s.slug); });
  } else {
    state.skills.forEach((s) => { s.installed = false; });
    state.featured.forEach((s) => { s.installed = false; });
  }
  renderFeatured();
  renderGrid();
  renderPills();
}

function handleError(e, fallback) {
  if (e instanceof ApiError) {
    if (e.isNetwork) toast('无法连接服务器，请检查网络', 'err');
    else toast(e.message || fallback, 'err');
  } else {
    toast(fallback, 'err');
    console.error(e);
  }
}

/* ── 交互：安装 / 卸载 ──────────────────────────────────────────────── */
function findSkill(slug) {
  return state.skills.find((s) => s.slug === slug) || state.featured.find((s) => s.slug === slug);
}

async function toggle(slug) {
  const skill = findSkill(slug);
  if (!skill || state.pending.has(slug)) return;

  if (!auth.isLoggedIn) {
    openAuth('登录后才能安装技能');
    return;
  }

  state.pending.add(slug);
  paintButtons(slug);

  const t0 = performance.now();
  try {
    if (skill.installed) {
      const res = await api.uninstall(slug);
      skill.installed = false;
      const act = res?.activation;
      if (act && act.ok === false) toast('已卸载，但清理生效目录失败', 'err');
      pushLog('remove', slug + (act?.deactivated ? ' · 已失效' : ''), performance.now() - t0);
    } else {
      const res = await api.install(slug);
      skill.installed = true;
      if (res && typeof res.installed_total === 'number') {
        state.statsAll.installed_by_me = res.installed_total;
      }
      const act = res?.activation;
      if (act && act.ok === false) toast('已安装，但写入生效目录失败', 'err');
      pushLog('install', slug + (act?.ok ? ' · 已生效' : ''), performance.now() - t0);
    }
    await Promise.all([loadStats(), reloadInstalled(), loadActivation()]);
    // 详情弹窗开着的话同步刷新它的安装态
    if (detail.slug === slug) renderDetail();
  } catch (e) {
    handleError(e, skill.installed ? '卸载失败' : '安装失败');
  } finally {
    state.pending.delete(slug);
    paintButtons(slug);
  }
}

function paintButtons(slug) {
  const skill = findSkill(slug);
  if (!skill) return;
  document.querySelectorAll(`.inst[data-slug="${CSS.escape(slug)}"]`).forEach((btn) => {
    const busy = state.pending.has(slug);
    const fresh = installButton(skill);
    const tmp = document.createElement('div');
    tmp.innerHTML = fresh;
    const next = tmp.firstElementChild;
    btn.replaceWith(next);
  });
}

/* ── 交互：认证 ─────────────────────────────────────────────────────── */
let authMode = 'login';

function openAuth(reason) {
  $('authModal').classList.add('show');
  if (reason) $('authHint').textContent = reason;
  setTimeout(() => $('authEmail').focus(), 60);
}

function closeAuth() {
  $('authModal').classList.remove('show');
  $('authForm').reset();
  $('authError').textContent = '';
}

function setAuthMode(mode) {
  authMode = mode;
  $('tabLogin').classList.toggle('on', mode === 'login');
  $('tabRegister').classList.toggle('on', mode === 'register');
  $('nameField').style.display = mode === 'register' ? 'block' : 'none';
  $('authSubmit').textContent = mode === 'register' ? '创建账号' : '登录';
  $('authError').textContent = '';
}

async function submitAuth(ev) {
  ev.preventDefault();
  const email = $('authEmail').value.trim();
  const password = $('authPassword').value;
  const displayName = $('authName').value.trim();
  const btn = $('authSubmit');

  $('authError').textContent = '';
  btn.disabled = true;
  btn.textContent = '处理中…';

  try {
    const payload = authMode === 'register'
      ? { email, password, display_name: displayName || email.split('@')[0] }
      : { email, password };
    const data = authMode === 'register' ? await api.register(payload) : await api.login(payload);
    auth.setSession(data.user, data.tokens);
    closeAuth();
    renderUser();
    pushLog('info', `${authMode === 'register' ? '注册并登录' : '登录'} ${data.user.display_name}`, undefined);
    toast(`欢迎，${data.user.display_name}`);
    await Promise.all([loadStats(), loadSkills(), loadActivation()]);
  } catch (e) {
    if (e instanceof ApiError && e.details?.fields) {
      $('authError').textContent = e.details.fields.map((f) => f.message).join('；');
    } else if (e instanceof ApiError) {
      $('authError').textContent = e.message;
    } else {
      $('authError').textContent = '操作失败，请重试';
    }
  } finally {
    btn.disabled = false;
    btn.textContent = authMode === 'register' ? '创建账号' : '登录';
  }
}

async function doLogout() {
  try {
    await api.logout();
  } catch { /* 本地状态仍需清掉 */ }
  auth.clear();
  renderUser();
  pushLog('info', '已退出登录', undefined);
  toast('已退出登录');
  await Promise.all([loadStats(), loadSkills()]);
}

/* ── 事件绑定 ───────────────────────────────────────────────────────── */
function bind() {
  document.addEventListener('click', (ev) => {
    const btn = ev.target.closest('button');
    if (!btn) return;

    if (btn.classList.contains('inst')) { toggle(btn.dataset.slug); return; }
    if (btn.dataset.remove) { toggle(btn.dataset.remove); return; }
    if (btn.dataset.detail) { openDetail(btn.dataset.detail); return; }
    if (btn.dataset.dtab) {
      detail.tab = btn.dataset.dtab;
      paintDetailTabs();
      renderDetailBody();
      return;
    }
    if (btn.dataset.scroll) {
      $(btn.dataset.scroll)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      return;
    }

    if (btn.dataset.cat !== undefined) {
      state.filter.category = btn.dataset.cat || null;
      renderCats();
      loadSkills();
      return;
    }
    if (btn.dataset.scope) {
      state.filter.scope = btn.dataset.scope;
      document.querySelectorAll('#scope button').forEach((b) => b.classList.toggle('on', b === btn));
      loadSkills();
      return;
    }
    if (btn.dataset.prio !== undefined) {
      state.filter.priority = state.filter.priority === btn.dataset.prio ? null : btn.dataset.prio;
      document.querySelectorAll('[data-prio]').forEach((b) => b.classList.toggle('on', b.dataset.prio === state.filter.priority));
      loadSkills();
      return;
    }
    if (btn.dataset.sort) {
      state.filter.sort = btn.dataset.sort;
      loadSkills();
      return;
    }

    switch (btn.id) {
      case 'openAuth': openAuth(); break;
      case 'logoutBtn': doLogout(); break;
      case 'closeAuth': closeAuth(); break;
      case 'closeDetail': closeDetail(); break;
      case 'dToggle': toggle(btn.dataset.slug); break;
      case 'dLogin': openAuth('登录后才能安装技能'); break;
      case 'actSave': saveActivation(); break;
      case 'actSync': syncActivation(); break;
      case 'actPurge': purgeActivation(); break;
      case 'tabLogin': setAuthMode('login'); break;
      case 'tabRegister': setAuthMode('register'); break;
      case 'installAll': installAll(); break;
      case 'clearAll': uninstallAll(); break;
      case 'clearLog':
        state.log = []; state.logSeq = 0;
        $('log').innerHTML = '<div class="log-empty">等待操作…在技能卡片上点击「安装」开始。</div>';
        $('sessionHint').textContent = 'idle';
        break;
      case 'loadMore':
        loadSkills({ append: true });
        break;
      case 'jumpInstall':
        state.filter.scope = 'installed';
        document.querySelectorAll('#scope button').forEach((b) => b.classList.toggle('on', b.dataset.scope === 'installed'));
        loadSkills();
        $('installPanel').scrollIntoView({ behavior: 'smooth', block: 'center' });
        break;
      default: break;
    }
  });

  $('q').addEventListener('input', (e) => {
    state.filter.q = e.target.value;
    debounce(() => loadSkills());
  });

  $('authForm').addEventListener('submit', submitAuth);
  $('authModal').addEventListener('click', (e) => { if (e.target === $('authModal')) closeAuth(); });
  $('detailModal').addEventListener('click', (e) => { if (e.target === $('detailModal')) closeDetail(); });

  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); $('q').focus(); }
    if (e.key === 'Escape') { closeAuth(); closeDetail(); }
  });
}

async function installAll() {
  if (!auth.isLoggedIn) { openAuth('登录后才能批量安装'); return; }
  const t0 = performance.now();
  try {
    const res = await api.installAll();
    pushLog('install', `◆ 批量安装 ${res.installed} 个（跳过 ${res.skipped}）`, performance.now() - t0);
    toast(`已安装 ${res.installed} 个技能`);
    // 服务端已全量落库，重新拉当前页 + 统计，避免只改本地一页造成状态漂移
    await Promise.all([loadStats(), loadSkills(), loadActivation()]);
  } catch (e) { handleError(e, '批量安装失败'); }
}

async function uninstallAll() {
  if (!auth.isLoggedIn) { openAuth('登录后才能操作'); return; }
  if (!state.statsAll?.installed_by_me) { toast('当前没有已安装的技能'); return; }
  const t0 = performance.now();
  try {
    const res = await api.uninstallAll();
    pushLog('remove', `◇ 清空 ${res.removed} 个`, performance.now() - t0);
    toast(`已卸载 ${res.removed} 个技能`);
    await Promise.all([loadStats(), loadSkills(), loadActivation()]);
  } catch (e) { handleError(e, '清空失败'); }
}

/* ── 极简 Markdown 渲染器（零依赖） ──────────────────────────────────
 * 顺序很关键：先把整段文本做 HTML 转义，再套 Markdown 规则。
 * 这样文档里的 <script> 只会变成可见文本，不会被执行。
 * 链接另外做协议白名单，挡掉 javascript: 之类的伪协议。
 * ------------------------------------------------------------------ */
const MD_ESCAPE = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' };
const SAFE_URL = /^(https?:|\/|#|mailto:)/i;
const isTableSep = (line) => /^[\s|:-]+$/.test(line) && line.includes('-');

function mdInline(text) {
  return text
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_m, label, url) =>
      `<a href="${SAFE_URL.test(url) ? url : '#'}" target="_blank" rel="noopener">${label}</a>`);
}

/* SKILL.md 开头的 YAML front-matter 单独成块渲染。
 * 那段是给运行时读的元数据（name / description / allowed-tools …），
 * 混在正文里会散成一串 "description: >" 的裸文本，读起来很别扭。
 * 这里解析成键值块——内容一条不少，只是把排版做正。 */
function fmBlockHtml(raw) {
  const rows = [];
  let cur = null;
  for (const line of String(raw).split('\n')) {
    const kv = /^([A-Za-z0-9_.-]+)\s*:\s*(.*)$/.exec(line);
    if (kv) {
      if (cur) rows.push(cur);
      cur = { k: kv[1], v: kv[2].trim() };
    } else if (cur && /^\s+\S/.test(line)) {
      cur.v = `${cur.v} ${line.trim()}`.trim();   // 折行续写（description: > 之后）
    }
  }
  if (cur) rows.push(cur);
  if (!rows.length) return '';
  const body = rows.map(({ k, v }) => {
    const val = v.replace(/^[>|]-?/, '').trim() || '—';
    return `<div class="md-fm-row"><span class="md-fm-k">${esc(k)}</span>`
      + `<span class="md-fm-v">${esc(val)}</span></div>`;
  }).join('');
  return `<div class="md-fm"><div class="md-fm-h">SKILL.md 元数据</div>${body}</div>`;
}

function mdToHtml(markdown) {
  let src = String(markdown ?? '').replace(/\r\n?/g, '\n');

  // 先摘掉 front-matter，剩下的正文再走常规 Markdown 规则
  let fmHtml = '';
  const fm = /^---\n([\s\S]*?)\n---[ \t]*(?:\n|$)/.exec(src);
  if (fm) {
    fmHtml = fmBlockHtml(fm[1]);
    src = src.slice(fm[0].length);
  }

  const lines = src.replace(/[&<>"]/g, (c) => MD_ESCAPE[c]).split('\n');
  const out = [];
  let inList = false;
  let i = 0;

  const closeList = () => { if (inList) { out.push('</ul>'); inList = false; } };
  const cells = (line) => line.replace(/^\s*\|/, '').replace(/\|\s*$/, '').split('|').map((c) => c.trim());

  while (i < lines.length) {
    const line = lines[i];

    if (line.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      closeList();
      const head = cells(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(cells(lines[i]));
        i += 1;
      }
      out.push('<div class="md-tw"><table class="md-t"><thead><tr>'
        + head.map((h) => `<th>${mdInline(h)}</th>`).join('')
        + '</tr></thead><tbody>'
        + rows.map((r) => `<tr>${head.map((_h, k) => `<td>${mdInline(r[k] ?? '')}</td>`).join('')}</tr>`).join('')
        + '</tbody></table></div>');
      continue;
    }

    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading) {
      closeList();
      const level = Math.min(heading[1].length + 1, 6);
      out.push(`<h${level} class="md-h">${mdInline(heading[2])}</h${level}>`);
      i += 1;
      continue;
    }

    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      closeList();
      out.push('<hr class="md-hr" />');
      i += 1;
      continue;
    }

    const bullet = /^\s*(?:[-*+]|\d+\.)\s+(.*)$/.exec(line);
    if (bullet) {
      if (!inList) { out.push('<ul class="md-ul">'); inList = true; }
      out.push(`<li>${mdInline(bullet[1])}</li>`);
      i += 1;
      continue;
    }

    if (!line.trim()) { closeList(); i += 1; continue; }

    closeList();
    out.push(`<p class="md-p">${mdInline(line)}</p>`);
    i += 1;
  }
  closeList();
  return fmHtml + out.join('');
}

const num = (v, digits = 2) => (typeof v === 'number' ? v.toFixed(digits) : '—');
const bytes = (n) => (n > 1024 ? `${(n / 1024).toFixed(1)} KB` : `${n} B`);

/* ── 技能详情弹窗 ───────────────────────────────────────────────────── */
const detail = { slug: null, tab: 'doc', data: null };

function paintDetailTabs() {
  document.querySelectorAll('#dTabs .tab').forEach((b) => {
    b.classList.toggle('on', b.dataset.dtab === detail.tab);
  });
}

async function openDetail(slug) {
  detail.slug = slug;
  detail.tab = 'doc';
  detail.data = null;
  $('detailModal').classList.add('show');
  paintDetailTabs();
  $('dName').textContent = slug;
  $('dSlug').textContent = '';
  $('dMetaBar').innerHTML = '';
  $('dAction').innerHTML = '';
  $('dPath').textContent = '';
  $('dPrio').style.display = 'none';
  $('dBody').innerHTML = '<div class="log-empty">加载中…</div>';

  try {
    detail.data = await api.detail(slug);
    renderDetail();
  } catch (e) {
    $('dBody').innerHTML = `<div class="log-empty">详情加载失败：${esc(e?.message || '未知错误')}</div>`;
    if (e instanceof ApiError && e.isNetwork) toast('无法连接服务器', 'err');
  }
}

function closeDetail() {
  $('detailModal').classList.remove('show');
  detail.slug = null;
  detail.data = null;
}

function renderDetail() {
  const d = detail.data;
  if (!d) return;

  const [bg, fg] = CAT_ACCENT[d.category] || CAT_ACCENT['01-基础平台'];
  $('dIcon').setAttribute('style', `background:${bg};color:${fg}`);
  $('dIcon').textContent = iconOf(d);
  $('dName').textContent = d.display_name;
  $('dSlug').textContent = d.slug;

  const prio = $('dPrio');
  prio.style.display = '';
  prio.className = `chip-p ${String(d.priority || '').toLowerCase()}`;
  prio.textContent = d.priority;

  const cached = findSkill(d.slug);
  const installed = cached ? cached.installed : d.installed;

  $('dMetaBar').innerHTML = [
    d.scene && `工序 ${esc(d.scene)}`,
    d.default_table && `数据表 ${esc(d.default_table)}`,
    `v${esc(d.version)}`,
    `${d.metrics.length} 指标`,
    `${d.root_causes.length} 根因规则`,
    d.data_sources.length ? d.data_sources.join(' / ') : '',
    installed ? '已安装' : '未安装',
  ].filter(Boolean).map((t) => `<span class="d-chip">${t}</span>`).join('');

  $('dPath').textContent = d.source_path;
  $('dAction').innerHTML = auth.isLoggedIn
    ? `<button class="btn-primary small" id="dToggle" data-slug="${esc(d.slug)}">${installed ? '卸载并失效' : '安装并生效'}</button>`
    : '<button class="btn-primary small" id="dLogin">登录后安装</button>';

  renderDetailBody();
}

function renderDetailBody() {
  const d = detail.data;
  if (!d) return;

  if (detail.tab === 'doc') {
    $('dBody').innerHTML = d.skill_md
      ? `<div class="md">${mdToHtml(d.skill_md)}</div>`
      : '<div class="log-empty">该技能没有 SKILL.md</div>';
    return;
  }

  if (detail.tab === 'metrics') {
    if (!d.metrics.length) {
      $('dBody').innerHTML = '<div class="log-empty">该技能未定义指标窗口</div>';
      return;
    }
    const rows = d.metrics.map((m) => `<tr>
      <td class="mono">${esc(m.col)}</td>
      <td>${esc(m.label)}</td>
      <td class="dim mono">${esc(m.unit || '—')}</td>
      <td class="mono">${num(m.lsl)}</td>
      <td class="mono">${num(m.usl)}</td>
      <td class="mono dim">${m.weight == null ? '—' : num(m.weight)}</td>
      <td class="mono dim">${m.drift_window == null ? '—' : `${num(m.drift_window, 0)} 点 / ${num(m.drift_tol)}`}</td>
    </tr>`).join('');
    $('dBody').innerHTML = `<table class="md-t"><thead><tr>
      <th>列名</th><th>指标</th><th>单位</th><th>LSL</th><th>USL</th><th>权重</th><th>漂移窗口</th>
    </tr></thead><tbody>${rows}</tbody></table>`;
    return;
  }

  if (detail.tab === 'rules') {
    if (!d.root_causes.length) {
      $('dBody').innerHTML = '<div class="log-empty">该技能未定义根因规则</div>';
      return;
    }
    const cards = d.root_causes.map((r, i) => `<div class="rc">
      <div class="rc-top">
        <span class="rc-idx mono">${esc(r.id || `RC${i + 1}`)}</span>
        <span class="rc-title">${esc(r.title)}</span>
        <span class="rc-conf mono">置信度 ${num(r.confidence)}</span>
      </div>
      <div class="rc-cond mono">${esc(r.metric)} ${esc(r.op)}${r.threshold == null ? '' : ` ${r.threshold}`}</div>
      <div class="rc-line"><b>判据</b><span>${esc(r.evidence)}</span></div>
      <div class="rc-line"><b>动作</b><span>${esc(r.action)}</span></div>
    </div>`).join('');
    const actions = Object.entries(d.actions || {});
    const actHtml = actions.length
      ? `<h3 class="md-h" style="margin-top:18px">分级建议动作</h3>` + actions.map(([sev, items]) =>
          `<div class="rc-line"><b>${esc(sev)}</b><span>${items.map(esc).join('；')}</span></div>`).join('')
      : '';
    $('dBody').innerHTML = cards + actHtml;
    return;
  }

  if (detail.tab === 'files') {
    if (!d.files.length) {
      $('dBody').innerHTML = '<div class="log-empty">源目录为空</div>';
      return;
    }
    const lis = d.files.map((f) => `<li>
      <span class="fl-k ${f.kind}">${f.kind === 'dir' ? 'DIR' : 'FILE'}</span>
      <span class="mono fl-p">${esc(f.path)}</span>
      <span class="mono fl-s">${f.kind === 'dir' ? '' : bytes(f.size)}</span>
    </li>`).join('');
    $('dBody').innerHTML = `<div class="fl-hint">源目录共 ${d.files.length} 项 · ${esc(d.source_path)}</div><ul class="fl">${lis}</ul>`;
  }
}

/* ── 生效目录面板 ───────────────────────────────────────────────────── */
let actState = null;
// 请求序号：面板有多条并发刷新路径（进页面、安装/卸载后、重新同步后、保存后），
// 而 HTTP 响应不保证按发出顺序返回。没有序号的话，一个更早发出、更晚返回的
// GET 会把刚保存好的新状态覆盖回旧值，界面就永久卡在过期数据上。
let actSeq = 0;

function renderActivation(st) {
  actState = st;
  $('actRoot').value = st.root;
  $('actMode').value = st.mode;
  $('actRoot').disabled = false;
  $('actMode').disabled = false;

  const badge = $('actBadge');
  badge.textContent = st.active_count ? `${st.active_count} 个生效中` : '已就绪';
  badge.className = 'act-badge on';

  $('actStats').innerHTML = [
    ['根目录', st.root_exists ? '存在' : '待创建'],
    ['配置来源', st.root_source === 'runtime' ? '界面修改' : '.env 默认值'],
    ['物化方式', st.mode === 'symlink' ? 'symlink 软链接' : 'copy 复制'],
    ['生效数量', String(st.active_count)],
  ].map(([k, v]) => `<div class="act-stat"><span class="k">${esc(k)}</span><span class="v mono">${esc(v)}</span></div>`).join('');

  $('actList').innerHTML = st.skills.length
    ? st.skills.map((s) => `<span class="pill act-pill" title="${esc(s.path)}">${esc(s.slug)}<em>${esc(s.mode)}</em></span>`).join('')
    : '<span class="log-empty">— 尚无生效中的技能 —</span>';

  $('actHint').textContent = st.warnings.length
    ? st.warnings.join('；')
    : '改完路径会自动把已装技能同步到新位置。目录里会生成 ACTIVE_SKILLS.json 索引与每个技能的 SKILL.md。';
}

async function loadActivation() {
  const seq = ++actSeq;
  if (!auth.isLoggedIn) {
    $('actBadge').textContent = '未登录';
    $('actBadge').className = 'act-badge off';
    $('actRoot').value = '';
    $('actRoot').disabled = true;
    $('actMode').disabled = true;
    $('actStats').innerHTML = '';
    $('actList').innerHTML = '<span class="log-empty">登录后可查看与配置生效目录</span>';
    $('actHint').textContent = '登录后可配置。安装技能时会把 SKILL.md 与 skill.json 物化到此目录，Agent 运行时从这里读取。';
    return;
  }
  try {
    const st = await api.getActivation();
    if (seq !== actSeq) return;   // 已有更新的请求发出，这次的结果已过期，丢弃
    renderActivation(st);
  } catch (e) {
    if (seq === actSeq) handleError(e, '生效目录加载失败');
  }
}

async function saveActivation() {
  const root = $('actRoot').value.trim();
  const mode = $('actMode').value;
  const t0 = performance.now();
  try {
    const st = await api.updateActivation({ root, mode });
    // 保存的返回值就是权威状态，直接用它渲染；
    // 同时推进序号，让此刻仍在路上的 loadActivation() 结果作废，避免旧值盖新值。
    actSeq += 1;
    renderActivation(st);
    pushLog('info', `生效目录已更新 → ${st.active_count} 个技能已重同步`, performance.now() - t0);
    toast('生效目录已更新');
  } catch (e) {
    handleError(e, '生效目录保存失败');
  }
}

async function syncActivation() {
  const t0 = performance.now();
  try {
    const res = await api.syncActivation();
    await loadActivation();
    pushLog('info', `重新同步 ${res.synced} 个技能（清理 ${res.removed} 个）`, performance.now() - t0);
    toast(`已同步 ${res.synced} 个技能`);
    if (res.warnings?.length) toast(res.warnings[0], 'err');
  } catch (e) {
    handleError(e, '同步失败');
  }
}

async function purgeActivation() {
  try {
    const res = await api.purgeActivation();
    await loadActivation();
    pushLog('remove', `清空生效产物 ${res.removed} 项`, undefined);
    toast('生效目录已清空（安装记录保留）');
  } catch (e) {
    handleError(e, '清空失败');
  }
}

/* ── 启动 ───────────────────────────────────────────────────────────── */
async function boot() {
  bind();
  setAuthMode('login');
  pushLog('info', '连接后端…', undefined);

  let backendOk = true;
  try {
    await api.restoreSession();
  } catch (e) {
    if (e instanceof ApiError && e.isNetwork) backendOk = false;
  }

  if (!backendOk) {
    renderUser();
    toast('后端未连接，列表无法加载', 'err');
    pushLog('remove', '后端不可达', undefined);
    return;
  }

  renderUser();

  if (auth.isLoggedIn) {
    pushLog('info', `会话已恢复：${auth.user.display_name}`, undefined);
  } else {
    pushLog('info', '匿名浏览模式', undefined);
  }

  try {
    await loadStats();
    await loadSkills();
    await loadActivation();
  } catch (e) {
    handleError(e, '初始化失败');
  }
}

boot();
