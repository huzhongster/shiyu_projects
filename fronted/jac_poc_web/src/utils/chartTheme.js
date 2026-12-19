/**
 * JAC SRM 基础设计规范 —— 图表主题。
 *
 * ECharts 的 option 是 JS 对象，读不到 CSS 变量；颜色在这里集中定义，
 * 页面/工具函数不得再硬编码主题色。
 */
export const CHART_COLORS = {
  primary: '#52779E',
  brand: '#CC000C',
  danger: '#CC000C',
  warning: '#EB6100',
  success: '#1BA86E',
  text: '#666666',
  textStrong: '#111111',
  muted: '#999999',
  line: '#F3F3F3',
  controlLine: 'rgba(17, 17, 17, 0.12)',
};

/** 分类色板：主色族打头，语义色随后；超出部分用同色透明度派生。 */
export const CHART_PALETTE = [
  CHART_COLORS.primary,
  CHART_COLORS.danger,
  CHART_COLORS.warning,
  CHART_COLORS.success,
  CHART_COLORS.text,
  CHART_COLORS.muted,
  'rgba(82, 119, 158, 0.55)',
  'rgba(102, 102, 102, 0.55)',
];

export const CHART_FONT = '"Alibaba PuHuiTi 3.0", "Alibaba PuHuiTi", "PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif';

/** 16 进制色 + 透明度 → rgba；用于面积图/浅底。 */
export function alpha(hex, opacity) {
  const raw = String(hex || '').replace('#', '');
  if (raw.length !== 6) return hex;
  const n = Number.parseInt(raw, 16);
  const r = (n >> 16) & 255;
  const g = (n >> 8) & 255;
  const b = n & 255;
  return `rgba(${r}, ${g}, ${b}, ${opacity})`;
}
