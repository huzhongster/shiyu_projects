/**
 * 数据底座（时序点位）页面的公共小工具 —— 纯函数，不含任何 I/O。
 *
 * ## 为什么要单独一个文件
 *
 * `DataFoundation.vue`（源卡片 + 网格）和 `PointTrend.vue`（单点曲线）都要格式化
 * 同一批后端字段（`stats` / `spec` / `guard` / `notes`）。各写一份必然漂移 ——
 * 典型后果是同一条曲线在网格上显示"σ=0.56"、在详情页显示"σ=0.6"，
 * 用户会以为是两个不同的数。
 *
 * ## 一条硬规矩：**没有数就显示 `—`，不显示 0**
 *
 * 后端在 `n<2` 时故意把 `sd` 返回 `null`（样本量不足时标准差无定义），
 * 在 `profile=decimated` 时把 `p50` 返回 `null`（降采样后不提供中位数）。
 * 这些 `null` 一旦被 `Number(null)||0` 变成 `0`，页面就会自信地显示
 * "标准差 0.00"——那是"完全没有波动"的意思，与"算不出来"是两回事。
 */
import { fmtNum } from '@/utils/format';
import { t } from '@/i18n/translate';

/** 数值 → 字符串；null/undefined/NaN → `—`。 */
export function num(v, digits = 2) {
  if (v == null || v === '') return '—';
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  if (digits === 0) return fmtNum(Math.round(n));
  return n.toFixed(digits);
}

/** 整数计数 → 带千分位；null → `—`。 */
export const count = (v) => (v == null ? '—' : fmtNum(v));

/** 毫秒时间戳 → 本地 `YYYY-MM-DD HH:mm:ss`；null → `—`。 */
export function toLocalText(ms) {
  if (ms == null) return '—';
  const d = new Date(Number(ms));
  if (Number.isNaN(d.getTime())) return '—';
  const p = (x, n = 2) => String(x).padStart(n, '0');
  return (
    `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ` +
    `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
  );
}

/** 平均采样间隔 → 人话（`1,923,595 ms` → `约 32 分钟`）。 */
export function intervalText(ms) {
  const n = Number(ms);
  if (!Number.isFinite(n) || n <= 0) return '—';
  if (n < 1000) return n + ' ms';
  const s = n / 1000;
  if (s < 60) return s.toFixed(s < 10 ? 1 : 0) + t(' 秒');
  const m = s / 60;
  if (m < 60) return m.toFixed(m < 10 ? 1 : 0) + t(' 分钟');
  const h = m / 60;
  if (h < 24) return h.toFixed(h < 10 ? 1 : 0) + t(' 小时');
  return (h / 24).toFixed(1) + t(' 天');
}

/**
 * 规格限 → 一行文字。`limitsValid=false` 或缺失时明确说明"无规格限"，
 * 而不是留空让人以为没加载出来。
 */
export function specText(spec) {
  if (!spec || spec.limitsValid === false) return t('无规格限');
  const has = spec.lsl != null && spec.usl != null;
  if (!has) return t('无规格限');
  const tr2 = spec.target != null ? t('，目标 {v}', { v: num(spec.target, 3) }) : '';
  return `LSL ${num(spec.lsl, 3)} / USL ${num(spec.usl, 3)}${tr2}`;
}

/**
 * 后端 `notes[]` / `guard.reason` 里带 markdown 强调（`**全量**`）——
 * 这些文字是给人和 Agent 两方看的，直接渲染会在屏幕上出现一对星号。
 * 统一在渲染前抹掉强调符，只保留文字。
 */
export const plain = (s) => (s == null ? '' : String(s).replace(/\*\*/g, ''));

/** 规格限是否可用于画线（必须两侧都齐）。 */
export const hasSpecLine = (spec) => !!(spec && spec.limitsValid !== false && spec.lsl != null && spec.usl != null);

/** 观测范围文字（`min ~ max`），用于网格缩略事实行。 */
export function observedRangeText(stats, unit) {
  if (!stats || stats.n == null || stats.n === 0) return '—';
  const u = unit ? ' ' + unit : '';
  return `${num(stats.min, 3)} ~ ${num(stats.max, 3)}${u}`;
}

/** `guard.code` → 标签配色。灰=不可用，黄=可用但算不了能力，绿=可算能力。 */
export function guardTagClass(guard) {
  const code = (guard && guard.code) || 'empty';
  if (code === 'ok') return 'tag-green';
  if (code === 'lagging' || code === 'no_limits') return 'tag-yellow';
  return 'tag-gray';
}

/**
 * 错误 → 一行可读文字。
 * `ApiError` 带 `hint`（后端给的排障建议），拼在后面比只显示 message 有用得多：
 * 用户看到"超过单次上限 2000"仍然不知道该干嘛，看到"改用 profile=decimated"才懂。
 */
export function describeError(e) {
  if (!e) return t('未知错误');
  const msg = e.message || String(e);
  return e.hint ? `${msg}（${e.hint}）` : msg;
}

/** 曲线详情页的时间窗预设。**天数**即可 —— 后端以"数据末端"为锚点往前推。 */
export const DAY_PRESETS = [
  { days: 1, label: '近 1 天' },
  { days: 3, label: '近 3 天' },
  { days: 7, label: '近 7 天' },
  { days: 30, label: '近 30 天' },
  { days: 90, label: '近 90 天' },
];

/** 数据源卡片配色（三个源的视觉区分，纯展示）。 */
export const SOURCE_STYLE = {
  tightening: { icon: '⊛', color: '#478FDC', desc: '车门铰链 / 限位器 / 锁体拧紧扭矩，带规格限与 OK/NOK 判定' },
  tool: { icon: '⚙', color: '#2380FC', desc: '焊装 / 涂装 / 总装产线工具参数（电流、转速、温度…）' },
  env: { icon: '☁', color: '#1BA86E', desc: '车间温湿度环境参数，4 条长期在线序列' },
};

/** 卡片描述 / 时间窗标签：常量里存中文源串，展示时过 `t()`（英文词典按中文源串索引） */
export const sourceDesc = (source) => (SOURCE_STYLE[source] || {}).desc || '';
