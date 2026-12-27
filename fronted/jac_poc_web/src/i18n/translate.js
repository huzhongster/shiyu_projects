/**
 * 轻量翻译内核（**不依赖 Vue / 浏览器**，可被 `node --test` 直接 import）。
 *
 * ## 为什么需要它
 *
 * 本项目有大量纯函数工具（`utils/supplierProfile.js`、`utils/spcChart.js` …）
 * 会被 `scripts/*.test.mjs` 在 Node 里直接加载。这些工具里也有用户可见文案
 * （色带名、单位、锚点解读）。如果它们直接 import `vue-i18n`，单测就得在无
 * DOM 环境里拉起整个 Vue 运行时。
 *
 * 因此把「字典 + 当前语言 + 取词」抽成本模块，Vue 侧（`i18n/index.js`）只负责
 * 把语言变化同步进来。
 *
 * ## 两级 key 策略
 *
 * 1. **语义 key**（`menu.overview`、`common.close`）：中英各写一份。
 * 2. **中文原文 key**（`总览驾驶舱`）：中文环境下字典里查不到，直接把 key 当译文
 *    返回——等于「中文不需要维护一份字典」；英文环境在 `en-US.js` 的扁平区补译文。
 *
 * 这样新增文案时只要在模板里写 `t('中文原句')`，漏翻时英文界面最多显示中文，
 * 绝不会出现 `menu.overview` 这种裸露的 key。
 */

/** 字典表：locale -> messages（嵌套对象） */
const registry = new Map();

/** 当前语言（短横线 BCP-47：`zh-CN` / `en-US`） */
let currentLang = 'zh-CN';

export const SUPPORTED_LANGS = ['zh-CN', 'en-US'];

/** 宽松归一：`en` / `english` / `en-US` → `en-US`，其余一律 `zh-CN` */
export function normalizeLang(value) {
  const s = String(value || '').trim().toLowerCase();
  return s.startsWith('en') ? 'en-US' : 'zh-CN';
}

export function registerMessages(locale, messages) {
  registry.set(normalizeLang(locale), messages || {});
}

export function getMessages(locale) {
  return registry.get(normalizeLang(locale)) || {};
}

export function setCurrentLang(locale) {
  currentLang = normalizeLang(locale);
}

export function getCurrentLang() {
  return currentLang;
}

export function isEnglish() {
  return currentLang === 'en-US';
}

/**
 * 取词：先按「整串 key」命中（中文原文 key 走这条），再按点号路径下钻。
 * 找不到返回 `undefined`（由调用方决定回落策略）。
 */
export function lookup(locale, key) {
  const messages = getMessages(locale);
  if (!messages || typeof messages !== 'object') return undefined;
  if (Object.prototype.hasOwnProperty.call(messages, key)) {
    const direct = messages[key];
    return typeof direct === 'string' ? direct : undefined;
  }
  const parts = String(key).split('.');
  let cur = messages;
  for (const p of parts) {
    if (cur == null || typeof cur !== 'object' || !(p in cur)) return undefined;
    cur = cur[p];
  }
  return typeof cur === 'string' ? cur : undefined;
}

/** `{name}` 具名插值；未提供的参数原样保留，方便暴露漏传 */
export function format(template, params) {
  if (!params) return String(template);
  return String(template).replace(/\{(\w+)\}/g, (m, k) =>
    Object.prototype.hasOwnProperty.call(params, k) ? String(params[k]) : m);
}

/**
 * 取译文。当前语言缺词时回落为 key 本身（中文原文 key 即正确答案）。
 */
export function t(key, params) {
  const value = lookup(currentLang, key);
  return format(value === undefined ? key : value, params);
}

/** 二选一：中文环境取 `zh`，英文环境取 `en`（用于后端枚举等场景） */
export function tr(zh, en) {
  return isEnglish() ? en : zh;
}
