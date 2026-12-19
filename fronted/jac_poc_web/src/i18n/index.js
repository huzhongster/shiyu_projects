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
  registerMessages, setCurrentLang, getCurrentLang, normalizeLang, lookup, format,
} from './translate';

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
  document.title = t('app.title');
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
}

/** 组合式用法：`const { t, lang, setLang } = useLocale()` */
export function useLocale() {
  return { t, lang, setLang };
}

export default i18n;
