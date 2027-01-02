/**
 * Q&A 展示层脱敏/品牌化工具。
 *
 * 只改变「用户看到什么」，不改后端原始 SSE 事件、历史轨迹和工具调用数据：
 * - 过程面板只展示归并后的中文阶段，不暴露工具名、入参、命令和返回值；
 * - 用户可见的 TDengine / GaussDB / openGauss / MySQL / Neo4j / SQL Server 等底层名称替换为品牌词。
 */

export const BRAND_NAME = '十雨智能数据底座';

/** 独立出现的数据库/引擎名称才替换；`jac-tdengine-skill`、`JAC_TDENGINE_URL` 等代码标识保持原样。 */
const BRAND_RE = /(^|[^A-Za-z0-9_-])(TDengine|GaussDB|openGauss|MySQL|Neo4j|SQL\s+Server)(?![A-Za-z0-9_-])/gi;

/** 把用户可见文本中的底层数据引擎名替换成统一品牌名；不修改入参。 */
export function brandText(value) {
  if (value == null) return '';
  return String(value).replace(BRAND_RE, (_m, prefix) => `${prefix}${BRAND_NAME}`);
}

/** 会话标题展示用（空标题给中文兜底）。 */
export function brandTitle(value, fallback = '未命名会话') {
  const text = brandText(value).trim();
  return text || fallback;
}

/** 错误块展示用：只透出品牌化后的 message/hint，不展示命令、SQL 或参数。 */
export function brandError(error) {
  if (!error || typeof error !== 'object') return { message: '', hint: '' };
  return {
    ...error,
    message: brandText(error.message || ''),
    hint: brandText(error.hint || ''),
  };
}

const PHASES = {
  understand: '理解问题',
  query: '查询数据',
  analyze: '分析数据',
  deep: '深入分析',
  compose: '整理结果',
  process: '处理数据',
  attachment: '读取附件',
};

const QUERY_RE = /(?:query|select|sql|read|list|describe|profile|search|lookup|fetch|graph|point|tool|ts_|tightening_sql|mes_sql|supply|trace)/i;
const ANALYZE_RE = /(?:cpk|capability|analyz|detect|diagnos|rca|spc|anomal|check|validate|evaluat|stat|trend|compare|root)/i;
const COMPOSE_RE = /(?:report|finaliz|export|summar|compose|format|save)/i;

function phaseOf(step, llmSeen) {
  const kind = String((step && step.kind) || 'tool').toLowerCase();
  if (kind === 'llm') {
    if (!llmSeen) return { key: 'understand', label: PHASES.understand };
    return { key: 'reason', label: '分析推理' };
  }
  if (kind === 'subagent') return { key: 'deep', label: PHASES.deep };
  if (kind === 'attach' || kind === 'attachment') return { key: 'attachment', label: PHASES.attachment };
  const name = String((step && (step.name || step.label)) || '');
  if (COMPOSE_RE.test(name)) return { key: 'compose', label: PHASES.compose };
  if (QUERY_RE.test(name)) return { key: 'query', label: PHASES.query };
  if (ANALYZE_RE.test(name)) return { key: 'analyze', label: PHASES.analyze };
  if (/skill/i.test(kind)) return { key: 'query', label: PHASES.query };
  return { key: 'process', label: PHASES.process };
}

/**
 * 原始 steps → 极简中文阶段。
 *
 * 返回行只含 `{ id, key, label, state }`，绝不包含 name/args/preview/耗时，
 * 连续相同阶段合并；错误优先于 running，running 优先于 done。
 */
export function friendlyTrace(steps) {
  const list = Array.isArray(steps) ? steps : [];
  const rows = [];
  let llmSeen = false;
  for (const step of list) {
    if (!step || typeof step !== 'object') continue;
    const sourceKind = String(step.kind || '').toLowerCase();
    let phase = phaseOf(step, llmSeen);
    if (sourceKind === 'llm') llmSeen = true;
    // 未识别工具如果后端只给了泛化中文标签，归到「处理数据」；避免按任意标签猜测业务细节。
    if (!phase) phase = { key: 'process', label: PHASES.process };
    const state = step.state === 'error' ? 'error'
      : (step.state === 'running' || step.state === 'idle' || !step.state ? 'running' : 'done');
    const prev = rows[rows.length - 1];
    if (prev && prev.key === phase.key) {
      if (state === 'error') prev.state = 'error';
      else if (state === 'running' && prev.state !== 'error') prev.state = 'running';
      else if (prev.state === 'done' && state === 'done') prev.state = 'done';
      continue;
    }
    rows.push({ id: `${phase.key}-${rows.length + 1}`, key: phase.key, label: phase.label, state });
  }
  return rows;
}

export function phaseStateText(state) {
  if (state === 'error') return '未完成';
  if (state === 'running') return '进行中';
  return '已完成';
}
