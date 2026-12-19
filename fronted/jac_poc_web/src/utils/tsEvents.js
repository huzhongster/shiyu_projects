/**
 * 时序事件模型（纯函数，可单测）。
 *
 * 后端每次扫描只给「当前窗口内的命中」，没有事件 id。前端按
 * `entity|param|ruleCode|kind` 聚合成一条事件：区间重叠（容差 120s）就延长，
 * 不重叠就关旧开新；窗口里消失超过 120s 自动闭环。
 */
export const LEVEL_RANK = { 红灯: 3, 判异: 2, 预警: 1, 正常: 0 };
export const MERGE_TOLERANCE_MS = 120_000;
export const MAX_LIVE_EVENTS = 60;

const pad = (n) => String(n).padStart(2, '0');

/** 本地时间 `YYYY-MM-DD HH:mm:ss`（禁止 toISOString：会偏 8 小时）。 */
export function fmtClock(ms) {
  if (ms == null || Number.isNaN(Number(ms))) return '';
  const d = new Date(Number(ms));
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} `
    + `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

/** 解析 `YYYY-MM-DD HH:mm(:ss)` / ISO / epoch 毫秒，返回本地毫秒。 */
export function parseClock(value) {
  if (value == null || value === '') return null;
  if (typeof value === 'number') return value;
  const text = String(value).trim();
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/.exec(text);
  if (m) {
    return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)).getTime();
  }
  const t = Date.parse(text);
  return Number.isNaN(t) ? null : t;
}

export function levelRank(level) {
  return LEVEL_RANK[level] || 0;
}

export function higherLevel(a, b) {
  return levelRank(a) >= levelRank(b) ? a : b;
}

export function levelClass(level) {
  const zh = { normal: '正常', warning: '预警', abnormal: '判异', alarm: '红灯' }[level] || level;
  return { 红灯: 'red', 判异: 'judge', 预警: 'warn', 正常: 'ok' }[zh] || 'muted';
}

const RULE_NAMES = {
  'TS-LIMIT-HIGH': '越上限',
  'TS-LIMIT-LOW': '越下限',
  'TS-OUTLIER': '野值',
  'TS-JITTER': '抖动',
  'TS-JITTER-ABN': '异常抖动',
  'TS-DRIFT': '趋势漂移',
  'TS-STUCK': '卡滞/死值',
  'TS-MISSING': '缺测',
  'TS-SHIFT': '台阶突变',
};

const SEGMENT_RULE = {
  limit_high: 'TS-LIMIT-HIGH',
  limit_low: 'TS-LIMIT-LOW',
  jitter: 'TS-JITTER',
  abnormal_jitter: 'TS-JITTER-ABN',
  drift: 'TS-DRIFT',
  stuck: 'TS-STUCK',
  missing: 'TS-MISSING',
  shift: 'TS-SHIFT',
};

export function eventKeyOf(finding) {
  return [finding.entity || '', finding.param || '', finding.ruleCode || '', finding.kind || ''].join('|');
}

/** 后端展平 finding → 前端事件。 */
export function fromFinding(finding, windowStartMs = 0) {
  const seg = finding.segment || {};
  const point = finding.point || {};
  const startMs = Number(
    seg.startMs ?? finding.occurredMs ?? parseClock(finding.occurredAt) ?? windowStartMs
  );
  const endMs = Number(seg.endMs ?? startMs);
  const peak = finding.value ?? point.value ?? seg.peak;
  return {
    id: `${eventKeyOf(finding)}|${startMs}`,
    key: eventKeyOf(finding),
    origin: 'live',
    status: 'ongoing',
    kind: finding.kind || 'ts_anomaly',
    ruleCode: finding.ruleCode || '',
    ruleName: finding.ruleName || RULE_NAMES[finding.ruleCode] || finding.ruleCode || '',
    level: finding.level || '预警',
    entity: finding.entity || '',
    deviceCode: finding.deviceCode || '',
    deviceName: finding.deviceName || '',
    param: finding.param || '',
    unit: finding.unit || '',
    title: finding.title || '',
    detail: finding.detail || '',
    value: peak,
    peak,
    threshold: finding.threshold,
    startMs,
    endMs,
    lastSeenMs: endMs,
    count: 1,
    truncatedStart: startMs <= windowStartMs + 60_000,
    segmentType: seg.type || '',
  };
}

/** 把一次扫描的 findings 合并进事件列表；返回新数组（不改入参）。 */
export function mergeFindings(prev, findings, windowStartMs, windowEndMs) {
  const out = (prev || []).map((e) => ({ ...e }));
  const index = new Map();
  for (const e of out) {
    if (e.origin === 'live') index.set(e.key, e);
  }

  for (const finding of findings || []) {
    const inc = fromFinding(finding, windowStartMs);
    const cur = index.get(inc.key);
    if (!cur) {
      out.push(inc);
      index.set(inc.key, inc);
      continue;
    }
    const overlaps = inc.startMs <= cur.endMs + MERGE_TOLERANCE_MS
      && inc.endMs >= cur.startMs - MERGE_TOLERANCE_MS;
    if (overlaps) {
      cur.startMs = Math.min(cur.startMs, inc.startMs);
      cur.endMs = Math.max(cur.endMs, inc.endMs);
      cur.lastSeenMs = Math.max(cur.lastSeenMs, inc.lastSeenMs);
      cur.status = 'ongoing';
      cur.level = higherLevel(cur.level, inc.level);
      cur.count += inc.count;
      if (Math.abs(inc.peak || 0) >= Math.abs(cur.peak || 0)) {
        cur.peak = inc.peak;
        cur.value = inc.value;
      }
      cur.detail = inc.detail || cur.detail;
      cur.title = inc.title || cur.title;
      cur.truncatedStart = cur.truncatedStart && inc.truncatedStart;
    } else {
      // 同一规则的新一轮：先闭环旧事件，再并行开一条新事件。
      cur.status = 'closed';
      out.push(inc);
      index.set(inc.key, inc);
    }
  }

  for (const e of out) {
    if (e.origin === 'live' && e.status === 'ongoing'
      && windowEndMs - e.lastSeenMs > MERGE_TOLERANCE_MS) {
      e.status = 'closed';
    }
  }

  const live = out
    .filter((e) => e.origin === 'live')
    .sort((a, b) => {
      if (a.status !== b.status) return a.status === 'ongoing' ? -1 : 1;
      return b.endMs - a.endMs;
    })
    .slice(0, MAX_LIVE_EVENTS);
  const slow = out.filter((e) => e.origin === 'slow');
  return [...live, ...slow];
}

/** 7 天慢通道的异常段 → 历史事件（用于时间轴与「历史」页签）。 */
export function seedSlowEvents(segments, { entity = '', param = '', unit = '', limit = 24 } = {}) {
  const rows = Array.isArray(segments) ? segments.slice(-limit) : [];
  return rows.map((seg) => {
    const ruleCode = SEGMENT_RULE[seg.type] || '';
    const startMs = Number(seg.startMs || 0);
    const endMs = Number(seg.endMs || startMs);
    return {
      id: `slow|${seg.type}|${startMs}`,
      key: `slow|${seg.type}|${startMs}`,
      origin: 'slow',
      status: 'closed',
      kind: 'ts_anomaly',
      ruleCode,
      ruleName: RULE_NAMES[ruleCode] || seg.type || '',
      level: seg.level || '预警',
      entity,
      deviceCode: '',
      deviceName: '',
      param,
      unit,
      title: '',
      detail: seg.detail || '',
      value: seg.peak,
      peak: seg.peak,
      threshold: null,
      startMs,
      endMs,
      lastSeenMs: endMs,
      count: 1,
      truncatedStart: false,
      segmentType: seg.type,
      minutes: seg.minutes,
    };
  });
}

/** 事件在窗口内的并集覆盖分钟数（先合并重叠，再求和）。 */
export function coverageMinutes(events, startMs, endMs) {
  const spans = (events || [])
    .filter((e) => e.endMs >= startMs && e.startMs <= endMs)
    .map((e) => [Math.max(e.startMs, startMs), Math.min(e.endMs, endMs)])
    .sort((a, b) => a[0] - b[0]);
  let total = 0;
  let curStart = null;
  let curEnd = null;
  for (const [s, e] of spans) {
    if (curStart == null) {
      curStart = s;
      curEnd = e;
    } else if (s <= curEnd) {
      curEnd = Math.max(curEnd, e);
    } else {
      total += curEnd - curStart;
      curStart = s;
      curEnd = e;
    }
  }
  if (curStart != null) total += curEnd - curStart;
  return Math.max(0, Math.round(total / 60_000));
}
