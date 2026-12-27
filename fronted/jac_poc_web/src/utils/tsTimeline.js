/**
 * 近 7 天异常时间轴的纯几何/命中函数。
 *
 * 组件里只保留响应式状态和事件，映射、分道、容差命中都放这里，
 * 这样 7 天轴、短段、零长度段和重叠段可以脱离浏览器单测。
 */
export const DAY_MS = 86_400_000;
export const TIMELINE_LANES = 3;
export const TIMELINE_WIDTH = 1000;

const num = (value) => {
  if (value == null || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
};

/**
 * 时间轴真实范围。
 * 优先使用后端检测窗口（已经裁剪到曲线真实首末样本），
 * 其次用 dataWindow 的首末点，最后才退化为“数据末端往前 7 天”。
 */
export function timelineBounds(slow, fallbackEnd = null) {
  const win = (slow && slow.window) || {};
  let startMs = num(win.startMs);
  let endMs = num(win.stopMs);
  let source = 'window';
  if (!(endMs > startMs)) {
    const dw = (slow && slow.dataWindow) || {};
    startMs = num(dw.firstTsMs);
    endMs = num(dw.lastTsMs);
    source = 'dataWindow';
  }
  if (!(endMs > startMs)) {
    const fallback = num(fallbackEnd);
    endMs = fallback;
    startMs = fallback == null ? null : fallback - 7 * DAY_MS;
    source = 'fallback';
  }
  if (!(endMs > startMs)) {
    return { startMs: 0, endMs: 0, spanMs: 0, valid: false, source: 'none' };
  }
  return { startMs, endMs, spanMs: endMs - startMs, valid: true, source };
}

/** 同一时刻可能被多个 detector 命中，按类型/起止/规则码去重，避免色块和列表重复。 */
export function dedupeSegments(segments) {
  const seen = new Set();
  return (segments || []).filter((seg) => {
    const key = `${seg.type || ''}|${seg.startMs ?? ''}|${seg.endMs ?? ''}|${seg.ruleCode || ''}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** 毫秒 → 0–1 比例；默认 clamp，零跨度返回 0。 */
export function ratioAt(ms, startMs, endMs, clamp = true) {
  const start = num(startMs);
  const end = num(endMs);
  const value = num(ms);
  if (start == null || end == null || value == null || end <= start) return 0;
  const ratio = (value - start) / (end - start);
  return clamp ? Math.max(0, Math.min(1, ratio)) : ratio;
}

/** 0–1 比例 → 毫秒，并夹在时间轴范围里。 */
export function msAtRatio(ratio, startMs, endMs) {
  const start = num(startMs);
  const end = num(endMs);
  if (start == null || end == null || end <= start) return start || 0;
  const r = Math.max(0, Math.min(1, num(ratio) || 0));
  return start + r * (end - start);
}

/** 段的严重度：同一点命中多个重叠段时，提示优先展示更严重的那个。 */
const SEGMENT_RANK = {
  limit_high: 90,
  limit_low: 90,
  abnormal_jitter: 80,
  shift: 70,
  jitter: 60,
  drift: 50,
  stuck: 40,
  missing: 30,
  outlier: 20,
};

/**
 * 段 → 时间轴色块。
 *
 * - `visualWidth` 保留真实宽度，不把短段撑成 30 分钟；
 * - `tiny` 段给一个独立命中矩形，视觉上只画竖线/菱形；
 * - `lane` 用贪心分道，避免相邻异常互相覆盖。
 */
export function buildSegmentBars(segments, startMs, endMs, { lanes = TIMELINE_LANES } = {}) {
  const start = num(startMs);
  const end = num(endMs);
  if (start == null || end == null || end <= start) return [];
  const laneCount = Math.max(1, Number(lanes) || TIMELINE_LANES);
  const laneEnds = new Array(laneCount).fill(-Infinity);
  const rows = (segments || [])
    .map((seg) => {
      const a = num(seg.startMs);
      const b = num(seg.endMs);
      if (a == null || b == null) return null;
      return { ...seg, startMs: a, endMs: Math.max(a, b) };
    })
    .filter(Boolean)
    .sort((a, b) => a.startMs - b.startMs || a.endMs - b.endMs);

  return rows.map((seg) => {
    let lane = laneEnds.findIndex((last) => last <= seg.startMs);
    if (lane < 0) {
      // 全部 lane 都重叠：放到最早结束的那条，至少让后一段仍可点击
      lane = laneEnds.indexOf(Math.min(...laneEnds));
    }
    laneEnds[lane] = Math.max(laneEnds[lane], seg.endMs);
    const x = ratioAt(seg.startMs, start, end) * TIMELINE_WIDTH;
    const right = ratioAt(seg.endMs, start, end) * TIMELINE_WIDTH;
    const rawWidth = Math.max(0, right - x);
    const tiny = rawWidth < 2;
    const visualWidth = tiny ? 1.2 : rawWidth;
    const hitWidth = Math.max(8, rawWidth);
    return {
      ...seg,
      lane,
      x,
      rawWidth,
      visualWidth,
      hitX: Math.max(0, Math.min(TIMELINE_WIDTH, x - (hitWidth - rawWidth) / 2)),
      hitWidth: Math.min(TIMELINE_WIDTH, hitWidth),
      tiny,
    };
  });
}

/**
 * 时间点命中段；除了真实区间，还允许一个像素容差（由组件按时间轴宽度换算）。
 * 重叠时按类型严重度、再按开始时间排序。
 */
export function resolveSegmentAt(segments, ms, toleranceMs = 0) {
  const value = num(ms);
  if (value == null) return null;
  const tol = Math.max(0, num(toleranceMs) || 0);
  const hits = (segments || []).filter((seg) => {
    const a = num(seg.startMs);
    const b = num(seg.endMs);
    return a != null && b != null && value >= a - tol && value <= b + tol;
  });
  if (!hits.length) return null;
  return hits.sort((a, b) => (
    (SEGMENT_RANK[b.type] || 0) - (SEGMENT_RANK[a.type] || 0)
    || b.startMs - a.startMs
  ))[0];
}

/**
 * 时间轴上的孤立点：不属于任何检测段的越限/野值点。
 * 段已经用色块表达，避免同一个时刻重复画两种标记。
 */
export function buildTimelinePoints(points, segments, { limit = 120 } = {}) {
  const segs = (segments || []).filter((s) => num(s.startMs) != null && num(s.endMs) != null);
  const seen = new Set();
  const rows = [];
  for (const point of points || []) {
    const ts = num(point.tsMs);
    if (ts == null) continue;
    const inSegment = segs.some((seg) => ts >= num(seg.startMs) && ts <= num(seg.endMs));
    if (inSegment) continue;
    const key = `${ts}|${point.type || ''}`;
    if (seen.has(key)) continue;
    seen.add(key);
    rows.push({ ...point, tsMs: ts });
  }
  rows.sort((a, b) => a.tsMs - b.tsMs);
  return rows.length > limit ? rows.slice(rows.length - limit) : rows;
}

/** 时间轴刻度文案：窄窗口显示时分，跨多天显示月日。 */
export function tickLabel(ms, spanMs, fmtClock) {
  const format = typeof fmtClock === 'function' ? fmtClock : (value) => String(value);
  const text = String(format(ms) || '');
  return Number(spanMs) < 6 * DAY_MS ? text.slice(5, 16) : text.slice(5, 10);
}

/** 聚合后的色块类型 → 图例分组（用于“越限/抖动/漂移/卡滞/孤立点”）。 */
export function segmentGroup(type) {
  const value = String(type || '');
  if (value.startsWith('limit')) return 'limit';
  if (value === 'jitter' || value === 'abnormal_jitter') return 'jitter';
  if (value === 'drift') return 'drift';
  if (value === 'stuck' || value === 'missing' || value === 'shift') return 'stuck';
  return 'other';
}
