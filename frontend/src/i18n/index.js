/**
 * i18n 入口（Vue 侧）。
 *
 * - `vue-i18n` 负责提供 `$t` / devtools / 未来可能用到的 `<i18n-t>`；
 * - 真正给业务代码用的 `t()` 是本文件的包装：**字典里有词就走 vue-i18n，
 *   没有就把 key 原样返回**。这样中文原文可以直接当 key 用（详见 `translate.js`），
 *   页面永远不会出现 `menu.overview` 这种裸露 key。
 */
import { createI18n } from 'vue-i18n';
import zhCN from './locales/zh-CN';
import enUS from './locales/en-US';
import {
  registerMessages, getMessages, setCurrentLang, getCurrentLang, normalizeLang, lookup, format,
} from './translate';
import { setLanguage } from '@/store';

registerMessages('zh-CN', zhCN);
registerMessages('en-US', enUS);

export const STORAGE_KEY = 'appLanguage';

/** 读取用户上次选择；无记录/异常时回落中文（演示面向国内客户） */
export function readSavedLang() {
  try {
    return normalizeLang(localStorage.getItem(STORAGE_KEY) || 'zh-CN');
  } catch {
    return 'zh-CN';
  }
}

export const i18n = createI18n({
  legacy: false,
  globalInjection: true,
  locale: readSavedLang(),
  fallbackLocale: 'zh-CN',
  messages: { 'zh-CN': zhCN, 'en-US': enUS },
  // 中文原文 key（如「总览驾驶舱」）在 en 字典里没有时不该刷警告
  missingWarn: false,
  fallbackWarn: false,
});

setCurrentLang(i18n.global.locale.value);

/** 响应式当前语言（`lang.value` / 模板中 `lang`） */
export const lang = i18n.global.locale;

function applyDocument(locale) {
  if (typeof document === 'undefined') return;
  document.documentElement.lang = locale;
  // `document.title` 交给路由的 afterEach 维护（它拼「页面名 · 应用名」）。
  // 这里只在标题还空着时垫一个兜底值，避免切换语言把当前页名冲掉。
  if (!document.title) document.title = t('app.title');
}

/**
 * 取译文。
 * @param {string} key 语义 key（`menu.overview`）或中文原文（`总览驾驶舱`）
 * @param {Record<string, any>} [params] 具名插值参数
 */
export function t(key, params) {
  const g = i18n.global;
  try {
    if (g.te(key)) return g.t(key, params || {});
  } catch {
    /* te 对非字符串 key 可能抛错，走下面的兜底 */
  }
  const value = lookup(getCurrentLang(), key);
  return format(value === undefined ? key : value, params);
}

/** 切换语言：vue-i18n + 内核 + localStorage + <html lang> + <title> */
export function setLang(next) {
  const locale = normalizeLang(next);
  i18n.global.locale.value = locale;
  setCurrentLang(locale);
  try {
    localStorage.setItem(STORAGE_KEY, locale);
  } catch {
    /* 隐私模式下 localStorage 可能不可写，忽略 */
  }
  applyDocument(locale);
}

/** 首屏同步 document 元信息（main.js 挂载前调用） */
export function initLocale() {
  applyDocument(getCurrentLang());
  // 长城语言包是异步拉取的（`public/data/languages.json`，746 条），
  // 这里不 await：先渲染，词条到了再由 vue-i18n 的响应式补上。
  loadCcMessages();
}

/** 组合式用法：`const { t, lang, setLang } = useLocale()` */
export function useLocale() {
  return { t, lang, setLang };
}

/* ────────────────────────────────────────────────────────────────
 * 长城语言包桥接
 *
 * 五个页面（产线实时数据 / 数据底座 / Agent 用量 / AI 人效 / 首页壳）是
 * **逐字复制**长城前端的，它们内部全部用 `useI18n()` + `$t('semantic.key')`
 * 取词，词典就是长城的 `public/data/languages.json`（746 条、两级点号 key）。
 *
 * 华翔自己的 i18n 是「中文原文即 key」的扁平词条，两套体系互不干扰：
 * 这里把长城的点号 key **展开成嵌套对象**后 `mergeLocaleMessage` 进同一个
 * vue-i18n 实例，同时也深合并进 `translate.js` 的 registry（这样 `t()`
 * 也能查到）。华翔自有词条优先，只有 `CC_OVERRIDES` 里点名的品牌词条被覆盖。
 * ──────────────────────────────────────────────────────────────── */

const CC_LANGUAGE_URL = 'data/languages.json';

/** 长城词典里的品牌名不能出现在华翔界面，这里按语言覆盖。 */
const CC_OVERRIDES = {
  'zh-CN': {
    'login.title': '峰梅-草莓🍓智能工厂底座',
    'ask.default_title': '华翔 · 峰梅 MES 数据智能工厂 · 智能分析助手',
    'ask.intro.title': '峰梅华翔电池包装配智能工厂运营工作台',
    'menu.item_ask': 'AI智能运营驾驶舱',
    'menu.item_data_foundation': '数据底座',
    'menu.item_production': '生产运营',
    // 侧边栏菜单项：`config/menu.ts` 里 `nameKey: 'menu.item_inspect'`。
    // 长城词典没有这一项，必须在这里补，否则中文界面会回退成 key 本身。
    'menu.item_inspect': '例行化巡检中心',
  },
  'en-US': {
    'login.title': 'Fengmei · Strawberry 🍓 Smart Factory Foundation',
    'ask.default_title': 'Huaxiang · Fengmei MES Data Agent · Intelligent Analyst',
    'ask.intro.title': 'Fengmei Huaxiang Battery Pack Assembly Smart Factory Workbench',
    'menu.item_ask': 'AI Operations Cockpit',
    'menu.item_data_foundation': 'Data Foundation',
    'menu.item_production': 'Production Ops',
    'menu.item_inspect': 'Routine Inspection Center',
  },
};

let ccLoadPromise = null;

/** `a.b.c` → `{ a: { b: { c: value } } }` */
function setNested(target, dotted, value) {
  const parts = String(dotted).split('.');
  let cur = target;
  for (let i = 0; i < parts.length - 1; i += 1) {
    const key = parts[i];
    if (typeof cur[key] !== 'object' || cur[key] === null) cur[key] = {};
    cur = cur[key];
  }
  cur[parts[parts.length - 1]] = value;
}

/**
 * 把扁平覆盖表转成嵌套对象。
 *
 * 覆盖表的 key 是点号字符串，必须走 `setNested` —— 直接 `target[key] = v`
 * 会在顶层存下一个叫 `"login.title"` 的字面 key，vue-i18n 按路径永远取不到。
 */
function nestedOverrides(locale) {
  const out = {};
  for (const [key, value] of Object.entries(CC_OVERRIDES[locale] || {})) {
    setNested(out, key, value);
  }
  return out;
}

/** 就地深合并，`source` 覆盖 `target` 的同名叶子。 */
function deepMerge(target, source) {
  for (const [key, value] of Object.entries(source || {})) {
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      if (typeof target[key] !== 'object' || target[key] === null) target[key] = {};
      deepMerge(target[key], value);
    } else {
      target[key] = value;
    }
  }
  return target;
}

function mergeCcMessages(locale, nested) {
  try {
    i18n.global.mergeLocaleMessage(locale, nested);
  } catch (err) {
    console.warn('[i18n] mergeLocaleMessage 失败：', err);
  }
  try {
    // registry 是整体替换语义，因此先把已有词条取出来深合并再写回
    registerMessages(locale, deepMerge(getMessages(locale) || {}, nested));
  } catch (err) {
    console.warn('[i18n] registry 合并失败：', err);
  }
}

/**
 * 拉取并合并长城语言包。**只拉一次**，重复调用返回同一个 Promise。
 * 失败不抛错（词条缺失时页面显示 key，不影响其它功能）。
 */
export function loadCcMessages() {
  if (ccLoadPromise) return ccLoadPromise;
  const base = String(import.meta.env.BASE_URL || './').replace(/\/+$/, '');
  ccLoadPromise = fetch(`${base}/${CC_LANGUAGE_URL}`)
    .then((res) => (res.ok ? res.json() : Promise.reject(new Error(`HTTP ${res.status}`))))
    .then((body) => {
      const rows = Array.isArray(body) ? body : body && body.data;
      if (!Array.isArray(rows)) throw new Error('languages.json 结构异常');
      const zh = {};
      const en = {};
      for (const row of rows) {
        if (!row || !row.code) continue;
        if (row.text_zh) setNested(zh, row.code, row.text_zh);
        if (row.text_en) setNested(en, row.code, row.text_en);
      }
      mergeCcMessages('zh-CN', deepMerge(zh, nestedOverrides('zh-CN')));
      mergeCcMessages('en-US', deepMerge(en, nestedOverrides('en-US')));
      return true;
    })
    .catch((err) => {
      // 不写具体方言来源，避免打包产物里出现别的工厂名（见 tools/verify_cc_parity.py）。
      console.warn('[i18n] 外部语言包加载失败，回落到内置词典：', err);
      return false;
    });
  return ccLoadPromise;
}

/**
 * 语言切换入口 —— `components/LanguageSwitch.vue` 直接调它。
 *
 * 一次调用同时同步四处状态：vue-i18n locale（页面文案）、`translate.js`
 * 内核（`t()` 的兜底）、`localStorage.appLanguage`、`appStore.language`
 * （开关高亮）。
 *
 * @param {'zh'|'en'|'zh-CN'|'en-US'} next
 * @returns {'zh-CN'|'en-US'}
 */
export function applyLanguage(next) {
  const locale = normalizeLang(next);
  const appLanguage = locale === 'en-US' ? 'en' : 'zh';
  setLang(locale);
  try {
    setLanguage(appLanguage);
  } catch (err) {
    console.warn('[i18n] 同步 appStore.language 失败：', err);
  }
  loadCcMessages();
  return locale;
}

export default i18n;
