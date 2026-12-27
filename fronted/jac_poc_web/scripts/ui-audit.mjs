// JAC 基础设计规范 UI 审计：1512×982 下读取 computed style 并断言骨架/令牌。
// 用法：JAC_TEST_TOKEN=... node scripts/ui-audit.mjs http://127.0.0.1:5174
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { ensureWebSocket, launchArgs, resolveBrowser } from './browser.mjs';

ensureWebSocket('ui-audit.mjs');

const BASE = process.argv[2] || 'http://127.0.0.1:5174';
const TOKEN = (process.env.JAC_TEST_TOKEN || '').trim();
const W = 1512;
const H = 982;
const PORT = 9335;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

class CDP {
  constructor(url) {
    this.ws = new WebSocket(url);
    this.id = 0;
    this.pending = new Map();
  }
  open() {
    return new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', () => reject(new Error('CDP websocket error')));
      this.ws.addEventListener('message', (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.id && this.pending.has(msg.id)) {
          const { resolve: res, reject: rej } = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          if (msg.error) rej(new Error(msg.error.message));
          else res(msg.result);
        }
      });
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(sessionId ? { id, method, params, sessionId } : { id, method, params }));
      setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error(`${method} timeout`));
        }
      }, 60000);
    });
  }
}

const { bin: browser } = resolveBrowser();
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'ui-audit-'));
const proc = spawn(browser, launchArgs({ port: PORT, profileDir: profile }), { stdio: 'ignore' });

let version = null;
for (let i = 0; i < 100; i++) {
  try {
    version = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();
    if (version.webSocketDebuggerUrl) break;
  } catch {
    /* browser still starting */
  }
  await sleep(250);
}
if (!version?.webSocketDebuggerUrl) throw new Error('浏览器 CDP 启动失败');

const cdp = new CDP(version.webSocketDebuggerUrl);
await cdp.open();
const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
const S = (method, params) => cdp.send(method, params, sessionId);
await S('Page.enable');
await S('Runtime.enable');
if (TOKEN) {
  await S('Page.addScriptToEvaluateOnNewDocument', {
    source: `try { localStorage.setItem('jac_auth_token', ${JSON.stringify(TOKEN)}); } catch (e) {}`,
  });
}
await S('Emulation.setDeviceMetricsOverride', {
  width: W, height: H, deviceScaleFactor: 1, mobile: false,
});

async function evaluate(expression) {
  const out = await S('Runtime.evaluate', {
    expression,
    awaitPromise: true,
    returnByValue: true,
  });
  if (out.exceptionDetails) {
    throw new Error(out.exceptionDetails.text || 'Runtime.evaluate failed');
  }
  return out.result?.value;
}

async function goto(route, waitMs = 2600) {
  await S('Page.navigate', { url: BASE + route });
  await sleep(waitMs);
}

const READ_LAYOUT = `(() => {
  const rect = (el) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return { x: r.x, y: r.y, width: r.width, height: r.height, top: r.top, left: r.left, right: r.right, bottom: r.bottom };
  };
  const style = (el, pseudo) => el ? getComputedStyle(el, pseudo) : null;
  const topbar = document.querySelector('.topbar');
  const topbarLogo = document.querySelector('.topbar-logo');
  const topbarTabs = document.querySelector('.topbar-tabs');
  const topbarActiveTab = document.querySelector('.topbar-tab.active');
  const topbarIdleTab = document.querySelector('.topbar-tab:not(.active)');
  const topbarTool = document.querySelector('.topbar-tool');
  const topbarAdmin = document.querySelector('.topbar-admin');
  const topbarHelp = document.querySelector('.topbar-help');
  const sidebar = document.querySelector('.sidebar');
  const sidebarSearch = document.querySelector('.sidebar-search');
  const active = document.querySelector('.menu-title.active, .submenu-item.active');
  const menuIcon = document.querySelector('.menu-title .menu-icon-svg');
  const layoutEl = document.querySelector('.layout');
  const content = document.querySelector('.content');
  const first = content ? content.firstElementChild : null;
  const tableHead = document.querySelector('.tbl th');
  const btnSm = document.querySelector('.btn-sm');
  const btnPrimary = document.querySelector('.btn-primary');
  const pageTitle = document.querySelector('.page-title');
  const welcomeBar = document.querySelector('.ov-welcome-bar');
  const welcomeTitle = document.querySelector('.ov-welcome-title');
  const moduleGrid = document.querySelector('.ov-module-grid');
  const moduleCards = [...document.querySelectorAll('.ov-module-card')].map((card) => ({
    ...rect(card),
    radius: style(card).borderRadius,
    padding: style(card).padding,
    tag: card.tagName,
    href: card.getAttribute('href'),
    title: card.querySelector('.ov-module-title')?.textContent.trim() || '',
    iconBg: card.querySelector('.ov-module-icon') ? style(card.querySelector('.ov-module-icon')).backgroundColor : null,
    metricColor: card.querySelector('.ov-module-metric dd') ? style(card.querySelector('.ov-module-metric dd')).color : null,
    descFontSize: card.querySelector('.ov-module-desc') ? style(card.querySelector('.ov-module-desc')).fontSize : null,
  }));
  const moduleIcon = document.querySelector('.ov-module-card .ov-module-icon svg');
  const moduleTitle = document.querySelector('.ov-module-card .ov-module-title');
  const moduleMetric = document.querySelector('.ov-module-card .ov-module-metric dd');
  const menuLabel = document.querySelector('.menu-label');
  const crumb = document.querySelector('.app-breadcrumb');
  const crumbItems = crumb ? [...crumb.querySelectorAll('.app-breadcrumb__item')].map((li) => {
    const a = li.querySelector('a');
    const el = li.querySelector('a, [aria-current="page"], span:not(.app-breadcrumb__sep)') || li;
    return {
      text: el.textContent.trim(),
      tag: el.tagName,
      href: a ? a.getAttribute('href') : null,
      ariaCurrent: el.getAttribute('aria-current'),
      color: style(el).color,
      fontSize: style(el).fontSize,
      lineHeight: style(el).lineHeight,
    };
  }) : null;
  const out = {
    viewport: { w: innerWidth, h: innerHeight },
    topbar: topbar ? { ...rect(topbar), bg: style(topbar).backgroundColor, borderBottom: style(topbar).borderBottomWidth } : null,
    topbarLogo: topbarLogo ? {
      ...rect(topbarLogo),
      src: topbarLogo.getAttribute('src'),
      naturalWidth: topbarLogo.naturalWidth,
      naturalHeight: topbarLogo.naturalHeight,
      alt: topbarLogo.getAttribute('alt'),
    } : null,
    topbarTabs: topbarTabs ? rect(topbarTabs) : null,
    topbarActiveTab: topbarActiveTab ? {
      ...rect(topbarActiveTab),
      bg: style(topbarActiveTab).backgroundColor,
      color: style(topbarActiveTab).color,
      fontSize: style(topbarActiveTab).fontSize,
    } : null,
    topbarIdleTab: topbarIdleTab ? { color: style(topbarIdleTab).color, fontSize: style(topbarIdleTab).fontSize } : null,
    topbarTool: topbarTool ? { fontSize: style(topbarTool).fontSize, color: style(topbarTool).color } : null,
    topbarAdmin: topbarAdmin ? { fontSize: style(topbarAdmin).fontSize, color: style(topbarAdmin).color } : null,
    topbarHelp: topbarHelp ? { fontSize: style(topbarHelp).fontSize, color: style(topbarHelp).color } : null,
    sidebar: sidebar ? { ...rect(sidebar), bg: style(sidebar).backgroundColor } : null,
    sidebarSearch: sidebarSearch ? { ...rect(sidebarSearch), radius: style(sidebarSearch).borderRadius, bg: style(sidebarSearch).backgroundColor } : null,
    activeMenu: active ? { ...rect(active), bg: style(active).backgroundColor } : null,
    menuIcon: menuIcon ? { ...rect(menuIcon), tag: menuIcon.tagName } : null,
    menuLabel: menuLabel ? { fontSize: style(menuLabel).fontSize, color: style(menuLabel).color } : null,
    menuOverflow: [...document.querySelectorAll('.menu-label, .submenu-label')].filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => el.textContent.trim()),
    content: content ? rect(content) : null,
    firstBlock: first ? rect(first) : null,
    tableHead: tableHead ? { bg: style(tableHead).backgroundColor, fontSize: style(tableHead).fontSize } : null,
    btnSm: btnSm ? {
      height: rect(btnSm).height, radius: style(btnSm).borderRadius,
      fontSize: style(btnSm).fontSize, fontWeight: style(btnSm).fontWeight,
      color: style(btnSm).color, borderColor: style(btnSm).borderColor, bg: style(btnSm).backgroundColor,
    } : null,
    btnPrimary: btnPrimary ? {
      height: rect(btnPrimary).height, radius: style(btnPrimary).borderRadius,
      color: style(btnPrimary).color, bg: style(btnPrimary).backgroundColor,
      borderColor: style(btnPrimary).borderColor,
    } : null,
    pageTitle: pageTitle ? {
      ...rect(pageTitle),
      fontSize: style(pageTitle).fontSize,
      lineHeight: style(pageTitle).lineHeight,
      fontWeight: style(pageTitle).fontWeight,
      color: style(pageTitle).color,
    } : null,
    welcomeBar: welcomeBar ? { ...rect(welcomeBar), radius: style(welcomeBar).borderRadius, padding: style(welcomeBar).padding } : null,
    welcomeTitle: welcomeTitle ? {
      fontSize: style(welcomeTitle).fontSize,
      lineHeight: style(welcomeTitle).lineHeight,
      fontWeight: style(welcomeTitle).fontWeight,
      color: style(welcomeTitle).color,
    } : null,
    moduleGrid: moduleGrid ? { ...rect(moduleGrid), columns: style(moduleGrid).gridTemplateColumns } : null,
    moduleCount: moduleCards.length,
    moduleCards,
    moduleIcon: moduleIcon ? rect(moduleIcon) : null,
    moduleTitle: moduleTitle ? {
      fontSize: style(moduleTitle).fontSize,
      lineHeight: style(moduleTitle).lineHeight,
      fontWeight: style(moduleTitle).fontWeight,
      color: style(moduleTitle).color,
    } : null,
    moduleMetric: moduleMetric ? {
      fontSize: style(moduleMetric).fontSize,
      lineHeight: style(moduleMetric).lineHeight,
      fontWeight: style(moduleMetric).fontWeight,
      color: style(moduleMetric).color,
    } : null,
    breadcrumbs: crumb ? {
      ...rect(crumb),
      label: crumb.getAttribute('aria-label'),
      items: crumbItems,
      aboveTitle: pageTitle ? rect(crumb).bottom <= rect(pageTitle).top + 1 : null,
    } : null,
    breadcrumbPresent: Boolean(crumb),
    canvas: {
      bodyBg: style(document.body).backgroundColor,
      layoutBg: layoutEl ? style(layoutEl).backgroundColor : null,
      contentBg: content ? style(content).backgroundColor : null,
      bodyImage: style(document.body).backgroundImage,
      layoutImage: layoutEl ? style(layoutEl).backgroundImage : null,
      contentImage: content ? style(content).backgroundImage : null,
    },
    body: { fontSize: style(document.body).fontSize, lineHeight: style(document.body).lineHeight },
    allFontSizes: [...new Set([...document.querySelectorAll('body *')].map((el) => getComputedStyle(el).fontSize))].sort(),
  };
  return out;
})()`;

const failures = [];
function check(name, actual, expected) {
  const ok = typeof expected === 'function' ? expected(actual) : actual === expected;
  if (!ok) failures.push({ name, actual, expected: typeof expected === 'function' ? 'predicate' : expected });
  return ok;
}
const near = (value, expected, delta = 1) => Math.abs(Number(value) - expected) <= delta;
const rgb = (r, g, b) => `rgb(${r}, ${g}, ${b})`;
const rgba = (r, g, b, a) => `rgba(${r}, ${g}, ${b}, ${a})`;

await goto('/#/overview', 3200);
const overview = await evaluate(READ_LAYOUT);
check('authenticated overview loaded', overview.topbar !== null, true);
check('topbar height', Math.round(overview.topbar?.height || 0), 48);
check('topbar bg', overview.topbar?.bg, rgb(218, 230, 244));
check('topbar no border', overview.topbar?.borderBottom, '0px');
check('logo official png', overview.topbarLogo?.src, (v) => String(v || '').endsWith('/assets/jac-group-logo.png'));
check('logo natural size loaded', overview.topbarLogo?.naturalWidth > 0, true);
check('logo width', Math.round(overview.topbarLogo?.width || 0), 97);
check('logo height', Math.round(overview.topbarLogo?.height || 0), 30);
check('logo x', Math.round(overview.topbarLogo?.x || 0), 28);
check('logo y', Math.round(overview.topbarLogo?.y || 0), 9);
check('topbar tabs x', Math.round(overview.topbarTabs?.x || 0), (v) => near(v, 179));
check('topbar tabs y', Math.round(overview.topbarTabs?.y || 0), 12);
check('topbar tabs width', Math.round(overview.topbarTabs?.width || 0), 236);
check('topbar tabs height', Math.round(overview.topbarTabs?.height || 0), 24);
check('topbar active tab bg', overview.topbarActiveTab?.bg, 'rgb(255, 255, 255)');
check('topbar active tab color', overview.topbarActiveTab?.color, rgb(17, 17, 17));
check('topbar idle tab color', overview.topbarIdleTab?.color, rgb(102, 102, 102));
check('topbar tool font', overview.topbarTool?.fontSize, '12px');
check('topbar tool color', overview.topbarTool?.color, rgb(51, 51, 51));
check('topbar admin font', overview.topbarAdmin?.fontSize, '14px');
check('topbar admin color', overview.topbarAdmin?.color, rgb(17, 17, 17));
check('topbar help font', overview.topbarHelp?.fontSize, '12px');
check('topbar help color', overview.topbarHelp?.color, rgb(19, 136, 244));
check('sidebar width', Math.round(overview.sidebar?.width || 0), 250);
check('sidebar bg', overview.sidebar?.bg, rgb(218, 230, 244));
check('sidebar search x', Math.round(overview.sidebarSearch?.x || 0), 9);
check('sidebar search y', Math.round(overview.sidebarSearch?.y || 0), 55);
check('sidebar search width', Math.round(overview.sidebarSearch?.width || 0), 232);
check('sidebar search height', Math.round(overview.sidebarSearch?.height || 0), 32);
check('menu active full row width', Math.round(overview.activeMenu?.width || 0), 250);
check('menu active x', Math.round(overview.activeMenu?.x || 0), 0);
check('menu active bg', overview.activeMenu?.bg, rgb(203, 217, 233));
check('menu icon is svg', overview.menuIcon?.tag, 'svg');
check('menu icon width', Math.round(overview.menuIcon?.width || 0), 16);
check('menu icon height', Math.round(overview.menuIcon?.height || 0), 16);
check('content start x', Math.round(overview.firstBlock?.x || 0), (v) => near(v, 263));
check('content start y', Math.round(overview.firstBlock?.y || 0), (v) => near(v, 60));
check('content width', Math.round(overview.firstBlock?.width || 0), (v) => near(v, 1239));
check('menu item font', overview.menuLabel?.fontSize, '14px');
check('menu item color', overview.menuLabel?.color, rgb(17, 17, 17));
check('overview welcome bar radius', overview.welcomeBar?.radius, '8px');
check('overview welcome bar padding', overview.welcomeBar?.padding, '20px');
check('overview welcome title size', overview.welcomeTitle?.fontSize, '40px');
check('overview welcome title line-height', overview.welcomeTitle?.lineHeight, '48px');
check('overview welcome title weight', overview.welcomeTitle?.fontWeight, '400');
check('overview module grid columns', overview.moduleGrid?.columns, (v) => String(v || '').split(/\s+/).length === 3);
check('overview module count', overview.moduleCount, 9);
check('overview module titles', overview.moduleCards?.map((c) => c.title), (v) => (
  Array.isArray(v) && v.length === 9 && v[0] === '统一质量数据底座' && v[4] === '设备预测性维护' && v[8] === '质量智能质检赋能'
));
check('overview module card tag', overview.moduleCards?.[0]?.tag, 'A');
check('overview module card href', overview.moduleCards?.[0]?.href, '#/datahub/ingest');
check('overview module card radius', overview.moduleCards?.[0]?.radius, '8px');
check('overview module card padding', overview.moduleCards?.[0]?.padding, '20px');
check('overview module card height', Math.round(overview.moduleCards?.[0]?.height || 0), (v) => v >= 180);
check('overview module icon bg primary', overview.moduleCards?.[0]?.iconBg, rgb(82, 119, 158));
check('overview module accent color distinct', new Set((overview.moduleCards || []).map((c) => c.iconBg)).size, (v) => v >= 4);
check('overview module first metric highlighted', overview.moduleCards?.[0]?.metricColor, rgb(82, 119, 158));
check('overview module desc size', overview.moduleCards?.[0]?.descFontSize, '14px');
check('overview module icon size', Math.round(overview.moduleIcon?.width || 0), 32);
check('overview module title size', overview.moduleTitle?.fontSize, '20px');
check('overview module title line-height', overview.moduleTitle?.lineHeight, '28px');
check('overview module title weight', overview.moduleTitle?.fontWeight, '700');
check('overview module metric size', overview.moduleMetric?.fontSize, '20px');
check('overview module metric weight', overview.moduleMetric?.fontWeight, '700');
check('overview canvas body bg', overview.canvas.bodyBg, rgb(247, 245, 245));
check('overview canvas layout bg', overview.canvas.layoutBg, rgb(247, 245, 245));
check('overview no body background image', overview.canvas.bodyImage, 'none');
check('overview no layout background image', overview.canvas.layoutImage, 'none');
check('overview no content background image', overview.canvas.contentImage, 'none');
check('overview breadcrumb present', overview.breadcrumbPresent, true);
check('overview breadcrumb item count', overview.breadcrumbs?.items?.length, 2);
check('overview breadcrumb home text', overview.breadcrumbs?.items?.[0]?.text, '首页');
check('overview breadcrumb home link', overview.breadcrumbs?.items?.[0]?.tag, 'A');
check('overview breadcrumb current text', overview.breadcrumbs?.items?.[1]?.text, '总览驾驶舱');
check('overview breadcrumb current aria-current', overview.breadcrumbs?.items?.[1]?.ariaCurrent, 'page');
check('overview breadcrumb top y', Math.round(overview.breadcrumbs?.y || 0), 60);
const allowed = new Set(['40px', '24px', '20px', '16px', '14px', '12px', '10px']);
const badFonts = (overview.allFontSizes || []).filter((s) => !allowed.has(s));
check('font size closure', badFonts, (v) => v.length === 0);
check('zh sidebar overflow', overview.menuOverflow, (v) => Array.isArray(v) && v.length === 0);

// 9 宫格整卡点击跳转
await evaluate("(() => { const card = document.querySelector('.ov-module-card'); if (card) card.click(); return true; })()");
await sleep(1800);
const entryClick = await evaluate("({ hash: location.hash, title: document.querySelector('.page-title')?.childNodes[0]?.textContent?.trim(), grid: Boolean(document.querySelector('.ov-module-grid')) })");
check('overview module card click navigates', entryClick.hash.includes('/datahub/ingest'), true);
check('overview module card click target title', entryClick.title, '统一质量数据底座');
check('overview module click left overview', entryClick.grid, false);

await goto('/#/inspect/plan', 2600);
const inspect = await evaluate(READ_LAYOUT);
check('page title size', inspect.pageTitle?.fontSize, '24px');
check('page title line-height', inspect.pageTitle?.lineHeight, '32px');
check('page title weight', inspect.pageTitle?.fontWeight, '400');
check('page title color', inspect.pageTitle?.color, rgb(17, 17, 17));
check('small button height', Math.round(inspect.btnSm?.height || 0), 36);
check('small button radius', inspect.btnSm?.radius, '8px');
check('small button font', inspect.btnSm?.fontSize, '14px');
check('small button weight', inspect.btnSm?.fontWeight, '500');
check('small button outline color', inspect.btnSm?.color, rgb(82, 119, 158));
check('small button outline border', inspect.btnSm?.borderColor, rgb(82, 119, 158));
check('small button white bg', inspect.btnSm?.bg, 'rgb(255, 255, 255)');
check('primary button bg', inspect.btnPrimary?.bg, rgb(82, 119, 158));
check('primary button color', inspect.btnPrimary?.color, 'rgb(255, 255, 255)');
check('primary button radius', inspect.btnPrimary?.radius, '8px');
check('breadcrumb present', inspect.breadcrumbPresent, true);
check('breadcrumb above title', inspect.breadcrumbs?.aboveTitle, true);
check('breadcrumb item count', inspect.breadcrumbs?.items?.length, 3);
check('breadcrumb home text', inspect.breadcrumbs?.items?.[0]?.text, '首页');
check('breadcrumb home link', inspect.breadcrumbs?.items?.[0]?.tag, 'A');
check('breadcrumb home href', inspect.breadcrumbs?.items?.[0]?.href, '#/overview');
check('breadcrumb ancestor link', inspect.breadcrumbs?.items?.[1]?.tag, 'A');
check('breadcrumb ancestor no aria-current', inspect.breadcrumbs?.items?.[1]?.ariaCurrent, null);
check('breadcrumb current tag', inspect.breadcrumbs?.items?.[2]?.tag, 'SPAN');
check('breadcrumb current aria-current', inspect.breadcrumbs?.items?.[2]?.ariaCurrent, 'page');
check('breadcrumb current no href', inspect.breadcrumbs?.items?.[2]?.href, null);
check('breadcrumb font size', inspect.breadcrumbs?.items?.[0]?.fontSize, '12px');
check('breadcrumb line-height', inspect.breadcrumbs?.items?.[0]?.lineHeight, '20px');
check('breadcrumb ancestor color', inspect.breadcrumbs?.items?.[0]?.color, rgb(102, 102, 102));
check('breadcrumb current color', inspect.breadcrumbs?.items?.[2]?.color, rgb(17, 17, 17));
check('inspect font size closure', (inspect.allFontSizes || []).filter((s) => !allowed.has(s)), (v) => v.length === 0);

// 前序菜单可点击跳转
await evaluate("(() => { const a = document.querySelector('.app-breadcrumb__link'); if (a) a.click(); return true; })()");
await sleep(900);
const afterCrumbClick = await evaluate("({ hash: location.hash, crumb: Boolean(document.querySelector('.app-breadcrumb')) })");
check('breadcrumb home click navigates', afterCrumbClick.hash.includes('/overview'), true);
check('breadcrumb visible after click overview', afterCrumbClick.crumb, true);

// 问答全屏页隐藏面包屑
await goto('/#/qa', 2400);
const qa = await evaluate("({ crumb: Boolean(document.querySelector('.app-breadcrumb')), flush: Boolean(document.querySelector('.content--flush')) })");
check('qa breadcrumb hidden', qa.crumb, false);
check('qa flush content', qa.flush, true);

await goto('/#/inspect/plan', 2200);
await evaluate("localStorage.setItem('appLanguage', 'en-US'); location.reload(); true");
await sleep(3200);
const english = await evaluate(READ_LAYOUT);
check('english sidebar overflow', english.menuOverflow, (v) => Array.isArray(v) && v.length === 0);
check('english font size closure', (english.allFontSizes || []).filter((s) => !allowed.has(s)), (v) => v.length === 0);
check('english breadcrumb present', english.breadcrumbPresent, true);
check('english breadcrumb home', english.breadcrumbs?.items?.[0]?.text, 'Home');
check('english breadcrumb current aria-current', english.breadcrumbs?.items?.[2]?.ariaCurrent, 'page');

const result = { ok: failures.length === 0, base: BASE, viewport: { w: W, h: H }, overview, inspect, qa, english, failures };
console.log(JSON.stringify(result, null, 2));

try { await cdp.send('Browser.close'); } catch { /* ignore */ }
cdp.ws.close();
setTimeout(() => proc.kill(), 300);
process.exit(failures.length ? 1 : 0);
