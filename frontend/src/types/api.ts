/**
 * 后端接口的 TypeScript 类型声明（**纯类型，零运行时**）。
 *
 * 关于这个文件，先说清楚三件事：
 *
 * 1. 当前前端是**纯 JavaScript**（无 tsconfig / 无 typescript 依赖），构建时不参与校验。
 *    这些声明是给**编辑器**用的：
 *    ```js
 *    /** @typedef {import('@/types/api').ResultSet} ResultSet *\/
 *    /** @type {ResultSet} *\/ const rs = await httpPost('/api/v1/data/query', body);
 *    ```
 *    一旦将来接 TS，直接 `import type { … } from '@/types/api'` 即可。
 *
 * 2. 类型的来源是 `docs/api-reference.md`（由 OpenAPI 生成）+ 真实抓取的响应。
 *    想拿**机器生成**的版本：`npx openapi-typescript docs/openapi.json -o src/types/openapi.d.ts`
 *    （自动生成的是全量 87 个端点，字段更全但可读性差；本文件是手挑的高频类型 + 注释）。
 *
 * 3. 后端信封是 `{code, message, data, meta}`，但 `http.js` **已经拆包**，
 *    所以你拿到的直接是 `data`。`Envelope<T>` 只在需要 `meta`（分页）或调试时有用。
 */

/* ============================== 通用 ============================== */

/** 分页信息（在 `meta` 里；`http.js` 会以不可枚举的 `__meta` 挂在 data 上） */
export interface PageMeta {
  total?: number;
  page?: number;
  size?: number;
  offset?: number;
  [key: string]: unknown;
}

/** 后端统一信封。`code === 0` ⇒ `data` 一定存在 */
export interface Envelope<T = unknown, M = PageMeta> {
  code: number;
  message: string;
  data: T;
  meta?: M;
  /** 仅失败时出现 */
  error?: ApiErrorPayload | null;
}

export interface ApiErrorPayload {
  code: number;
  symbol: string;
  message: string;
  hint?: string | null;
  detail?: unknown;
}

/** 错误码（与 `core/api_errors.py` 的 `ErrorCode` 一一对应） */
export type ErrorCode =
  | 0        // OK
  | 40001    // BAD_PARAM
  | 40002    // BAD_TIME_RANGE
  | 40003    // UNKNOWN_TABLE
  | 40004    // UNKNOWN_COLUMN
  | 40005    // UNKNOWN_SKILL
  | 40006    // UNKNOWN_SUBAGENT
  | 40101    // UNAUTHORIZED
  | 40301    // SQL_FORBIDDEN
  | 40302    // PATH_FORBIDDEN
  | 40401    // NOT_FOUND
  | 40901    // CONFLICT
  | 42201    // UNPROCESSABLE
  | 42901    // RATE_LIMITED
  | 50001    // INTERNAL
  | 50101    // NOT_IMPLEMENTED
  | 50301    // STORE_UNAVAILABLE
  | 50302;   // AGENT_UNAVAILABLE

/* ============================ 结果集 ============================ */

/** 列的语义类型。整列无值时是 `null` 且 `all_null: true` */
export type ColumnValueType = 'number' | 'bool' | 'str' | 'array' | 'object' | 'null';

export interface ColumnType {
  name: string;
  type: ColumnValueType;
  nullable: boolean;
  all_null: boolean;
}

/**
 * 标准结果集（`/api/v1/data/query`、`/data/sample/{table}`、`/data/bundle` 的每条）。
 *
 * 注意：`rows` 是**对象数组**，列顺序看 `columns`；缺列的行**不会有**那个 key。
 */
export interface ResultSet<Row = Record<string, unknown>> {
  columns: string[];
  column_types: ColumnType[];
  rows: Row[];
  row_count: number;
  /** true ⇒ 还有更多，被 `max_rows` 截断了 */
  truncated: boolean;
  latency_ms: number;
  driver: string;
  title?: string;
  warnings?: string[];
  /** 实际执行的 SQL，建议放进「查看 SQL」 */
  sql?: string;
}

export interface QueryBody {
  /** 单条 SELECT / WITH；只读守卫会校验（写操作 → 403 / 40301） */
  sql: string;
  /** 默认 1000，上限 20000 */
  max_rows?: number;
  title?: string;
}

export interface ProfileColumn {
  column: string;
  non_null: number;
  null_ratio: number;
  distinct: number;
  constant: boolean;
  all_null: boolean;
  top_values: { value: unknown; count: number }[];
  min: number | string | null;
  max: number | string | null;
  mean: number | null;
}

export interface ProfileResult {
  row_count: number;
  truncated: boolean;
  latency_ms: number;
  driver: string;
  columns: ProfileColumn[];
  constant_columns: string[];
  all_null_columns: string[];
  sql: string;
}

export interface BundleStatement extends Partial<ResultSet> {
  index: number;
  ok: boolean;
  /** `ok: false` 时才有 */
  error?: string;
}

export interface BundleResult {
  statements: BundleStatement[];
  statement_count: number;
  ok_count: number;
  failed_count: number;
  total_rows: number;
  elapsed_ms: number;
}

/* ============================== 系统 ============================== */

/** `GET /health`（**裸对象，无信封**） */
export interface HealthResponse {
  ok: boolean;
  service: string;
  time: string;
  uptime_s: number;
  agent: { ready: boolean };
  llm: { model: string; configured: boolean };
  db: {
    server: string;
    port: number;
    user: string;
    database: string;
    schema: string;
    configured: boolean;
    password_source: string;
  };
  skills: number;
  cache: { entries: number; live: number };
}

/** `GET /chat/health`（**裸对象，无信封**） */
export interface ChatHealth {
  ready: boolean;
  model: string;
  error: string | null;
  sessions: number;
}

export interface MetaResponse {
  service: string;
  llm: {
    model: string;
    base_url: string;
    configured: boolean;
    temperature: number;
    max_tokens: number;
  };
  subagents: number;
  subagent_load_errors: unknown[];
  tools: number;
  tables: number;
  endpoints: string[];
}

export interface ToolInfo {
  name: string;
  description: string;
  /** JSON Schema 片段；`anyOf` 处理可空参数 */
  args: Record<string, unknown>;
}

export interface SubagentInfo {
  name: string;
  description: string;
  tools: string[];
  middleware: string[];
  skills: string[];
}

export interface SkillInfo {
  name: string;
  executable: boolean;
  entry: string;
  description: string;
}

/* ======================= 表清单（质量中心选表） ======================= */

/** `GET /api/v1/catalog/tables` 的单行形状。 */
export interface TableSummary {
  table: string;
  comment: string;
  domain: string;
  domain_label: string;
  column_count: number;
  primary_keys: string[];
  business_key: string;
  is_log: boolean;
}

/* ============================ 导出批次 ============================ */

export interface ExportItemBody {
  /** 文件名（不含扩展名），留空按 SQL 推导 */
  name?: string;
  /** 单条只读 SELECT（与 tool 二选一） */
  sql?: string;
  /** 或给 build_* 生成器名 */
  tool?: string;
  args?: Record<string, unknown>;
  /** 该项最多导出多少行，默认 20000 */
  max_rows?: number;
  /** 仅元信息标注 */
  table?: string;
}

export interface ExportBody {
  items: ExportItemBody[];
  /** 批次标签，会进目录名 */
  tag?: string;
}

export interface ExportFile {
  name: string;
  csv: string;
  rows: number;
  columns: number;
  column_names: string[];
  bytes: number;
  sha256: string;
  table: string;
  generated_at: string;
  truncated: boolean;
  /** 后端已 URL 编码，直接交给 `httpDownload()` */
  download_url: string;
  path: string;
}

export interface ExportBatch {
  batch: string;
  tag: string;
  created_at: string;
  file_count: number;
  failed_count?: number;
  total_rows: number;
  total_bytes?: number;
  files?: ExportFile[];
  /** 单项失败不拖垮整批 */
  failed?: { name: string; error: string }[];
  legacy?: boolean;
  dir?: string;
}

/* ============================== 会话 ============================== */

export interface ConversationSummary {
  thread_id: string;
  title: string;
  title_source: 'auto' | 'user';
  preview: string;
  last_role: string;
  turns: number;
  messages: number;
  bytes: number;
  attachments: number;
  updated_at: string;
}

export interface ChatMessage {
  ts: string;
  role: 'user' | 'assistant' | string;
  content: string;
  failed: boolean;
  extras?: Record<string, unknown>;
}

/** `GET /api/v1/conversations/{thread_id}` —— 注意 `messages` 是**数组** */
export interface ConversationDetail {
  thread_id: string;
  messages: ChatMessage[];
  count: number;
  total: number;
  limit: number;
  offset: number;
  turns: number;
  answers: number;
  failed_answers: number;
  attachments: number;
  attachment_bytes: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationStats {
  thread_id: string;
  turns: number;
  messages: number;
  answers: number;
  failed_answers: number;
  attachments: number;
  attachment_bytes: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationExport {
  thread_id: string;
  markdown: string;
  chars: number;
  filename: string;
  stats: ConversationStats;
}

/** 回答后生成的报告产物（PDF / Markdown） */
export interface ReportArtifact {
  id: string;
  name: string;
  title: string;
  /** 小写后缀，不含点 */
  ext: 'pdf' | 'md' | string;
  /** report=PDF 主报告；md=Markdown */
  kind: 'report' | 'md' | string;
  format?: string;
  mime: string;
  size: number;
  mtime: number;
  /** 相对项目根路径，直接传给 GET /download?path= */
  path: string;
  is_primary: boolean;
  status?: 'ready' | string;
}

/* ============================== 附件 ============================== */

export interface PortalLimits {
  max_file_bytes: number;
  /** 图片单独限额（视觉解析更慢、更贵） */
  max_image_bytes: number;
  /** 单次请求总数上限（图片 + 文档） */
  max_files_per_request: number;
  /** 图片单独配额 */
  max_images_per_request: number;
  /** 文档单独配额 */
  max_documents_per_request: number;
  max_total_bytes: number;
  max_chars_per_file: number;
  max_chars_total: number;
  max_preview_chars: number;
  retention_days: number;
  ttl_days: number;
  /** 单份附件摘要的内联上限 */
  inline_chars: number;
  /** 一轮问答所有附件摘要的总上限 */
  inline_total_chars: number;
  inline_table_rows: number;
  inline_sheets: number;
  pdf_vision_enabled: boolean;
  pdf_vision_pages: number;
  allowed_extensions: string[];
  /** 被拒格式 → 转格式建议，直接展示给用户 */
  rejected_with_hint: Record<string, string>;
  upload_root: string;
  limits_file: string;
  /** false ⇒ 后端缺 python-multipart，应禁用上传入口 */
  multipart_available: boolean;
}

export interface AttachmentRecord {
  /** 稳定附件 id；传给 `/chat/stream` 的 `attachments[]` 优先用它 */
  file_id: string;
  attachmentId: string;
  name: string;
  /** 磁盘保存名（随消息发送后仍有效）；旧客户端继续传它也兼容 */
  stored_name: string;
  ext: string;
  /** 文件大类：document / image */
  kind: 'document' | 'image';
  /** 解析类型：text / markdown / csv / tsv / json / html / docx / xlsx / xls / pdf / pptx / ppt / image */
  format: string | null;
  mime: string;
  size: number;
  bytes: number;
  sha256: string;
  status: string;
  /** ready / failed；failed 仍可发送，模型会看到失败原因 */
  parseStatus: 'ready' | 'failed' | null;
  pages: number;
  sheets: number;
  rows: number;
  chars: number;
  /** 「Excel 工作簿 · 3 张表 · 200 行」 */
  summaryLine: string;
  /** 注入对话的摘要（表格预览 + 正文开头） */
  summary: string;
  error: string | null;
  path: string;
  /** 同源相对路径；`?inline=1` 可直接给 <img> */
  previewUrl: string;
  createdAt: string;
  /** 已截到 max_preview_chars */
  preview: string;
  /** 同会话同内容时后端复用旧记录 */
  duplicated?: boolean;
}

export interface UploadResult {
  thread_id: string;
  saved: AttachmentRecord[];
  /** 部分失败是正常返回值，不是错误 */
  skipped: { name: string; code: number; message: string; hint?: string }[];
}

/* ============================ 规范限 / 过程能力 ============================ */

export interface Specification {
  table: string;
  column: string;
  lsl: number | null;
  usl: number | null;
  target: number | null;
  unit: string;
  note: string;
  source: string;
  revision: number;
  updated_at?: string;
}

export type CapabilityStatus =
  | 'ok'
  | 'spec_missing'
  | 'insufficient_samples'
  | 'constant_column'
  | 'not_analyzable'
  | 'insufficient_history';

export interface CapabilityOverall {
  n: number;
  mean: number | null;
  min: number | null;
  max: number | null;
  status: CapabilityStatus;
  warnings: string[];
  stdev: number | null;
  pstdev: number | null;
  cp: number | null;
  cpk: number | null;
  pp: number | null;
  ppk: number | null;
  ooc: number;
  ooc_ppm: number | null;
  grade: string;
  advice: string;
  cpk_ppk_gap: number | null;
}

/** `POST /api/v1/quality/capability` —— **算不出来也是 HTTP 200 + status** */
export interface CapabilityResult {
  table: string;
  column: string;
  status: CapabilityStatus;
  spec: Specification | null;
  overall: CapabilityOverall;
  groups: unknown[];
  group_by: string;
  row_count: number;
  truncated: boolean;
  driver: string;
  sql: string;
  /** 已经是给用户看的中文 */
  message: string;
}

export interface SpcResult {
  table: string;
  column: string;
  chart: string;
  status: CapabilityStatus;
  message: string;
  n: number;
  center: number | null;
  sigma: number | null;
  mr_bar: number | null;
  ucl: number | null;
  lcl: number | null;
  points: { index: number; value: number; ts: string; mr: number | null }[];
  violations: unknown[];
  violation_count: number;
  row_count: number;
  truncated: boolean;
  sql: string;
}

export interface QualityOverview {
  generated_at: string;
  spec: { items: number; revision: number; numeric_columns: number; covered: number; ratio: number };
  capability: {
    snapshots: number;
    columns_tracked: number;
    columns_ok: number;
    weakest: unknown;
  };
  uncovered_tables: string[];
}

/* ============================== 用量 ============================== */

export interface UsageTotals {
  requests: number;
  ok_requests: number;
  failed_requests: number;
  threads: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  elapsed_ms: number;
  tool_calls: number;
  llm_calls: number;
  answer_chars: number;
  success_rate: number;
  tokens_per_request: number;
}

export interface UsageSummary {
  days: number;
  thread_id: string;
  totals: UsageTotals;
  latency: { avg_ms: number; p95_ms: number; max_ms: number };
  by_model: Record<string, unknown>;
  by_kind: Record<string, unknown>;
  daily: { date: string; requests: number; total_tokens: number }[];
}

/** 单价未配置时 `cost` 为 `null` —— **不要显示 0 元** */
export interface CostResult {
  days: number;
  currency: string;
  configured: boolean;
  models: { model: string; prompts: number; completions: number; cost: number | null }[];
  total_cost: number | null;
  hint: string;
}

export interface PricingResult {
  currency: string;
  unit: 'per_1m_tokens' | string;
  models: Record<string, { input: number | null; output: number | null }>;
  default: { input: number | null; output: number | null };
  configured: boolean;
  path: string;
  hint: string;
}

/* ============================== 人效 ============================== */

export interface EfficiencyAssumptions {
  currency: string;
  hourly_rate: number;
  minutes_saved_per_success: number;
  minutes_saved_per_tool_call: number;
  counted_kinds: string[];
}

/** 节省工时/金额是**估算**，必须同时展示 `assumptions` + `disclaimer` */
export interface EfficiencySummary {
  days: number;
  requests: number;
  ok_requests: number;
  active_threads: number;
  requests_per_day: number;
  total_tokens: number;
  tokens_per_request: number;
  tool_calls_per_request: number;
  llm_calls_per_request: number;
  success_rate: number;
  latency: { avg_ms: number; p95_ms: number; max_ms: number };
  ai_minutes: number;
  saved_minutes: number;
  saved_hours: number;
  saved_value: number;
  currency: string;
  leverage: number;
  leverage_note: string;
  assumptions: EfficiencyAssumptions;
  disclaimer: string;
}

/* ============================ SSE 事件 ============================ */

interface BaseEvent {
  /** 相对流开始的毫秒数 —— 时间轴用这个，别用到达时间做差 */
  at_ms: number;
}

export type ChatEvent =
  | (BaseEvent & { type: 'start'; thread_id: string; model: string })
  | (BaseEvent & {
      type: 'step';
      step_id: string;
      kind: 'llm' | 'tool';
      state: 'running' | 'done';
      label?: string;
      duration_ms?: number;
    })
  | (BaseEvent & { type: 'tool_start'; step_id: string; name: string; args: string; node?: string })
  | (BaseEvent & {
      type: 'tool_end';
      step_id: string;
      name: string;
      ok: boolean;
      preview: string;
      duration_ms: number;
    })
  | (BaseEvent & { type: 'subagent_start'; name: string })
  | (BaseEvent & { type: 'subagent_end'; name: string; ok: boolean; duration_ms: number })
  /** **只承载最终答案**的增量文本；旁白不会走这里 */
  | (BaseEvent & { type: 'token'; text: string })
  | (BaseEvent & { type: 'message'; text: string })
  | (BaseEvent & { type: 'usage'; input_tokens: number; output_tokens: number })
  | (BaseEvent & { type: 'error'; code: number; message: string; hint?: string })
  | (BaseEvent & { type: 'done'; chars: number })
  | (BaseEvent & { type: 'heartbeat' })
  | (BaseEvent & { type: 'meta' });

export interface ChatRequestBody {
  /** 1–4000 字 */
  message: string;
  /** 传相同值可续聊；服务端有落盘历史 */
  thread_id?: string;
  history?: { role: string; content: string }[];
  /** 已上传附件的 `stored_name`；留空则自动带本会话最近 1 个 */
  attachments?: string[];
}
