/**
 * 巡检计划参数的「一屏摘要」。
 *
 * ## 只翻译键名，不推导业务
 *
 * 参数值全部来自后端 `conf/inspect_plans.json`（或页面里改过的库值）。这里做的
 * 只是「键名 → 人话 + 单位」，取值照抄。少一个键就跳过这一段，**绝不补默认值**：
 * 界面上出现一个配置里没有的数字，比显示 `—` 危险得多。
 *
 * 各 kind 的键不同（SPC 看 σ 倍数，停机看事件阈值），所以表格是静态的、按种类
 * 分组；新增种类没登记时摘要显示 `—`，详情弹窗里仍然能看到完整 JSON。
 */

/**
 * 每个种类要展示的键，顺序即展示顺序。
 * `[键名, 中文标签]`
 */
export const PARAM_FIELDS = {
  spc: [
    ['window_hours', '窗口(h)'],
    ['sigma_k', 'σ倍数'],
    ['min_points', '最少点数'],
  ],
  cpk: [
    ['window_hours', '窗口(h)'],
    ['min_samples', '最少样本'],
    ['warn_below', '预警<'],
    ['alarm_below', '告警<'],
  ],
  plan: [
    ['window_hours', '窗口(h)'],
    ['shortfall_warn', '预警缺口'],
    ['shortfall_alarm', '告警缺口'],
  ],
  downtime: [
    ['window_hours', '窗口(h)'],
    ['event_warn', '事件预警'],
    ['event_alarm', '事件告警'],
    ['shift_alarm', '班次告警'],
  ],
  alarm_repeat: [
    ['window_hours', '窗口(h)'],
    ['repeat_warn', '预警重复'],
    ['repeat_alarm', '告警重复'],
  ],
  spec_gap: [['stale_days', '未更新(天)']],
};

/** 值是「空」的判定：`0` 和 `false` 是有效配置，不能丢。 */
const has = (value) => value !== undefined && value !== null && value !== '';

/**
 * @param {string} kind 巡检种类
 * @param {Record<string, any>} [params] 计划参数
 * @returns {string} 例如 `窗口(h) 24 · σ倍数 3 · 3 个目标列`
 */
export function paramSummary(kind, params = {}) {
  const fields = PARAM_FIELDS[kind] || [];
  const parts = [];
  const source = params || {};
  for (const [key, label] of fields) {
    if (!has(source[key])) continue;
    parts.push(`${label} ${source[key]}`);
  }
  // 目标列是数组，只数个数：具体是哪些列在详情弹窗里看得到
  const targets = source.targets;
  if (Array.isArray(targets) && targets.length) parts.push(`${targets.length} 个目标列`);
  return parts.length ? parts.join(' · ') : '—';
}

/**
 * 台账时间列：去掉年份，统一到秒。
 * @param {string | null | undefined} value
 */
export function shortTime(value) {
  if (!value) return '—';
  const text = String(value);
  return text.length >= 19 ? text.slice(5, 19) : text;
}

/**
 * 时间列的另一种格式：去掉秒。
 * 列表里「首次 / 最近」两行要挤在一列，秒没有信息量。
 * @param {string | null | undefined} value
 */
export function shortMinute(value) {
  if (!value) return '—';
  const text = String(value);
  return text.length >= 16 ? text.slice(5, 16) : text;
}
