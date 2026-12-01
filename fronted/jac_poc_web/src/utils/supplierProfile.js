/**
 * T1 供应商质量画像的纯函数工具（无 DOM、无请求，便于 node --test 直接测）。
 *
 * 后端口径见 `services/supplier_t1.py` 与 `conf/supplier_t1_weights.json`：
 * - 六维权重合计 100：来料合格率 28 / 过程能力 28 / 交付履约 14 / 整改及时率 10 /
 *   变更频次 10 / 索赔 10
 * - 风险色带：A/B → 绿，C → 黄，D/E → 红；一票否决直接压到红
 *
 * 只放「口径」类逻辑：颜色映射、排序、锚点解读、单位格式化。展示细节留在组件里。
 */
import { t, tr } from '../i18n/translate.js';

/** 红 → 黄 → 绿 的展示顺序（红最紧急） */
export const BAND_ORDER = { 红: 0, 黄: 1, 绿: 2 };

/** 色带 → CSS 语义后缀（对应 dashboard.css 的 --c-danger / --c-warning / --c-success） */
export const BAND_CODES = { 红: 'red', 黄: 'yellow', 绿: 'green' };

/** 色带 → 人话 */
export const BAND_LABELS = { 红: '红色预警', 黄: '黄色关注', 绿: '绿色正常' };

/** 等级 → 色带（与后端 bands.by_grade 保持一致；后端是唯一事实来源，这里只做兜底展示） */
export function bandOfGrade(grade) {
  const g = String(grade || '').trim().toUpperCase();
  if (g === 'A' || g === 'B') return '绿';
  if (g === 'C') return '黄';
  if (g === 'D' || g === 'E') return '红';
  return '';
}

/** 色带 → 'red' | 'yellow' | 'green' | 'gray' */
export function bandCode(band) {
  return BAND_CODES[String(band || '').trim()] || 'gray';
}

/** 色带 → 展示短语（未知色带回落到「—」） */
export const BAND_LABELS_EN = { 红: 'Red alert', 黄: 'Yellow watch', 绿: 'Green normal' };

export function bandLabel(band) {
  const key = String(band || '').trim();
  return BAND_LABELS[key] ? tr(BAND_LABELS[key], BAND_LABELS_EN[key]) : '—';
}

/** 按「红 → 黄 → 绿，其次风险分降序、总分升序」排序（不修改入参） */
export function sortByBand(rows) {
  const list = Array.isArray(rows) ? rows.slice() : [];
  return list.sort((a, b) => {
    const ba = BAND_ORDER[a && a.band] ?? 9;
    const bb = BAND_ORDER[b && b.band] ?? 9;
    if (ba !== bb) return ba - bb;
    const ra = Number(a && a.riskScore);
    const rb = Number(b && b.riskScore);
    if (Number.isFinite(ra) && Number.isFinite(rb) && ra !== rb) return rb - ra;
    return (Number(a && a.score) || 0) - (Number(b && b.score) || 0);
  });
}

/** 分数 → 展示串，`null/undefined` 统一成「—」（不要显示 0，语义不同） */
export function fmtScore(score, digits = 2) {
  if (score === null || score === undefined || score === '') return '—';
  const n = Number(score);
  if (!Number.isFinite(n)) return '—';
  return n.toFixed(digits).replace(/\.?0+$/, '') || '0';
}

/** 金额：后端索赔额单位是「万元」，这里补单位，不用 toLocaleString 免得 CJK 环境下变空格 */
export function fmtAmount(wan) {
  if (wan === null || wan === undefined || wan === '') return '—';
  const n = Number(wan);
  if (!Number.isFinite(n)) return '—';
  return t('{v} 万元', { v: n.toFixed(2) });
}

/** 次数/批次类计数：整数就不带小数点 */
export function fmtCount(value, unit = '') {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  const text = Number.isInteger(n) ? String(n) : String(Number(n.toFixed(2)));
  return unit ? `${text} ${unit}` : text;
}

/** 六维平均分（用以后端 summary 缺失时前端兜底） */
export function dimAvg(dims) {
  const has = (v) => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
  const list = (Array.isArray(dims) ? dims : []).filter((d) => d && has(d.score));
  if (!list.length) return null;
  const sum = list.reduce((acc, d) => acc + Number(d.score), 0);
  return Number((sum / list.length).toFixed(2));
}

/**
 * 解读某个指标的锚点：满分对应的阈值、0 分对应的阈值。
 *
 * anchors 形如 `[[80, 0], [99.5, 100], [100, 100]]`（值, 得分）。判定型指标（只有 0/100
 * 两档）会返回同一侧，这时 `full === zero` 说明它其实是「符合 / 不符合」的门槛。
 */
export function anchorTargets(indicator) {
  const anchors = (indicator && indicator.anchors) || [];
  if (!Array.isArray(anchors) || !anchors.length) return { full: null, zero: null };
  const pairs = anchors
    .filter((a) => Array.isArray(a) && a.length >= 2)
    .map((a) => [Number(a[0]), Number(a[1])]);
  const full = pairs.find(([, s]) => s >= 99.999);
  const zero = pairs.slice().reverse().find(([, s]) => s <= 0.001);
  return {
    full: full ? full[0] : null,
    zero: zero ? zero[0] : null,
  };
}

/** 把锚点解读成人话：「≤0 批 满分 · ≥8 批 0 分」；不可解读时返回空串 */
export function anchorHint(indicator) {
  const { full, zero } = anchorTargets(indicator);
  const unit = (indicator && indicator.unit) || '';
  const num = (v) => (Number.isInteger(v) ? String(v) : String(v));
  const parts = [];
  if (full !== null) parts.push(t('{v}{unit} 满分', { v: num(full), unit }));
  if (zero !== null && zero !== full) parts.push(t('{v}{unit} 0 分', { v: num(zero), unit }));
  return parts.join(' · ');
}

/** 事件来源 → 展示标签（变更明细表用） */
export function eventSourceLabel(source) {
  const s = String(source || '').trim().toLowerCase();
  if (s === 'iqc') return tr('让步接收', 'Concession');
  if (s === 'rectify') return tr('工程变更', 'Engineering change');
  return source ? String(source) : '—';
}

/**
 * 过程能力快照 → 展示用文案。
 *
 * **POC 数据的已知缺口**：`mes_supplier_process_sample` 只覆盖 T2/T3，T1 一律无样本，
 * 后端会给中性 80 分并返回 `cpkMin: null`。这种情况必须显示「无过程数据」，
 * 不能显示成 0 或「良好」——否则等于把"没测"说成"测了且合格"。
 */
export function processSnapshot(process) {
  const p = process || {};
  const cpkMin = p.cpkMin === null || p.cpkMin === undefined ? null : Number(p.cpkMin);
  const cpkOkPct = p.cpkOkPct === null || p.cpkOkPct === undefined ? null : Number(p.cpkOkPct);
  const hasData = cpkMin !== null && Number.isFinite(cpkMin);
  return {
    hasData,
    cpkMin,
    cpkOkPct,
    spcRed: Number(p.spcRed) || 0,
    spcJudge: Number(p.spcJudge) || 0,
    text: hasData ? `Cpk_min ${cpkMin.toFixed(2)}` : t('无过程数据'),
    note: hasData ? '' : t('T1 无过程样本，该维（权重 28）记中性 80 分'),
  };
}

/** 色带分布（前端兜底统计，正常应直接用后端 summary.bands） */
export function bandCounts(rows) {
  const out = { 红: 0, 黄: 0, 绿: 0 };
  (Array.isArray(rows) ? rows : []).forEach((r) => {
    const b = String((r && r.band) || '').trim();
    if (b in out) out[b] += 1;
  });
  return out;
}
