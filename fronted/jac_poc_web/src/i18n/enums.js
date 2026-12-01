/**
 * 枚举值显示映射。
 *
 * 后端大量字段（告警等级、整改状态、风险等级、色带、IQC 结论…）的中文值
 * **既是展示文案又是业务 key**（`?level=红灯`、`r.status === '已闭环'`）。
 * 因此前端**绝不改写这些值**，只在「显示」这一步翻成英文：
 *
 * ```js
 * tEnum('level', alarm.level)   // zh: '红灯'  en: 'Red'
 * ```
 *
 * 未知值原样返回，避免把没登记的新枚举吞成空串。
 */
import { getCurrentLang, lookup } from './translate.js';

/**
 * @param {string} group `level` / `status` / `risk` / `band` / `iqc` / `yesno` / `source` / `dim`
 * @param {string} value 后端中文枚举值
 * @param {string} [fallback] 值为空时的占位（默认 `—`）
 */
export function tEnum(group, value, fallback = '—') {
  const raw = value === null || value === undefined ? '' : String(value).trim();
  if (!raw) return fallback;
  if (!getCurrentLang().startsWith('en')) return raw;
  return lookup('en-US', `enum.${group}.${raw}`) ?? raw;
}

/** 是否已登记该枚举（用于 dev 校验/测试） */
export function hasEnum(group, value) {
  return lookup('en-US', `enum.${group}.${String(value)}`) !== undefined;
}
