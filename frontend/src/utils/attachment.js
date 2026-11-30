/**
 * 附件相关的纯函数（不碰 DOM / 不碰网络），方便 `node --test` 直接单测。
 *
 * 与后端 `conf/attachment_limits.json` 的关系：
 * 这里的默认值只是**兜底**，真实限额由 `GET /api/v1/portal/limits` 下发的
 * 原始配置（`allowed_extensions / max_file_bytes / max_image_bytes /
 * max_files_per_request`）经 `limitsFromApi()` 覆盖 —— 前端只在本地做
 * 「别传了，先提示」的快速拦截，最终判定权在后端。
 *
 * 同时负责**新旧附件形状归一**：旧会话的 `extras.attachments` 是
 * `["20261124-xxx.csv"]` 字符串数组，新会话是 DTO 对象数组。所有组件都先过
 * `normalizeAttachment()`，避免历史回放出现 `[object Object]`。
 */
import { t } from '../i18n/translate.js';

/**
 * `accept` 属性值（兜底；实际用 `acceptAttr(limits)`）。
 *
 * 顺序 = 后端的 `allowed_extensions`：文本 → 表格 → 文档 → 图片。
 */
export const ACCEPT = [
  '.csv', '.tsv', '.txt', '.md', '.log', '.sql',
  '.xlsx', '.xls', '.pdf', '.docx', '.pptx', '.ppt',
  '.json', '.html', '.htm',
  '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif',
].join(',');

/** 图片后缀：后端会走视觉模型转文字 */
export const IMAGE_EXTS = new Set(['.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif']);

export const DEFAULT_LIMITS = {
  /** 单次待发附件总数（图片 + 文档） */
  maxFiles: 20,
  /** 图片单独配额 */
  maxImageFiles: 10,
  /** 文档单独配额 */
  maxDocFiles: 10,
  maxMb: 100,
  maxImageMb: 10,
  allowedExts: ACCEPT.split(','),
  /** 后端对「不支持的格式」给出的可操作建议：`{'.doc': '…'}` */
  hints: {},
};

/** 取小写后缀（含点）；`.tar.gz` 只算 `.gz`，与后端 `Path(name).suffix` 一致 */
export function extOf(name) {
  const base = String(name || '').split(/[\\/]/).pop() || '';
  const dot = base.lastIndexOf('.');
  return dot <= 0 ? '' : base.slice(dot).toLowerCase();
}

/**
 * 后端 `/portal/limits` 的原始配置 → 前端限额对象。
 *
 * 字段缺失时**保留兜底值**，接口挂了也不能把上传按钮锁死。
 *
 * @param {object} payload `{code, data}` 信封或已经拆包过的 `data`
 * @returns {{maxFiles:number, maxMb:number, maxImageMb:number,
 *   allowedExts:string[], hints:Record<string,string>}}
 */
export function limitsFromApi(payload) {
  const src = (payload && payload.data) || payload || {};
  const out = {
    ...DEFAULT_LIMITS,
    allowedExts: DEFAULT_LIMITS.allowedExts.slice(),
    hints: { ...DEFAULT_LIMITS.hints },
  };

  const exts = Array.isArray(src.allowed_extensions) ? src.allowed_extensions : [];
  const cleaned = exts.map((e) => String(e || '').trim().toLowerCase()).filter((e) => e.startsWith('.'));
  if (cleaned.length) out.allowedExts = cleaned;

  const bytes = Number(src.max_file_bytes) || 0;
  if (bytes > 0) out.maxMb = Math.max(1, Math.floor(bytes / (1024 * 1024)));

  const imageBytes = Number(src.max_image_bytes) || 0;
  if (imageBytes > 0) {
    out.maxImageMb = Math.max(1, Math.floor(imageBytes / (1024 * 1024)));
  } else {
    const imageMb = Number(src.max_image_mb) || 0;
    if (imageMb > 0) out.maxImageMb = Math.max(1, Math.floor(imageMb));
  }

  const maxFiles = Number(src.max_files_per_request) || 0;
  if (maxFiles > 0) out.maxFiles = Math.floor(maxFiles);

  const maxImages = Number(src.max_images_per_request) || 0;
  if (maxImages > 0) out.maxImageFiles = Math.floor(maxImages);

  const maxDocs = Number(src.max_documents_per_request) || 0;
  if (maxDocs > 0) out.maxDocFiles = Math.floor(maxDocs);

  if (src.rejected_with_hint && typeof src.rejected_with_hint === 'object') {
    for (const [ext, hint] of Object.entries(src.rejected_with_hint)) {
      out.hints[String(ext).toLowerCase()] = String(hint || '');
    }
  }
  return out;
}

/** `<input accept>` 用的字符串（由限额推导，别写死） */
export function acceptAttr(limits = DEFAULT_LIMITS) {
  const exts = (limits && limits.allowedExts) || DEFAULT_LIMITS.allowedExts;
  return exts.join(',');
}

/** 后缀 → 'image' | 'document' | ''（未知） */
export function fileKind(name, limits = DEFAULT_LIMITS) {
  const ext = extOf(name);
  const allowed = (limits && limits.allowedExts) || DEFAULT_LIMITS.allowedExts;
  if (!ext || !allowed.includes(ext)) return '';
  return IMAGE_EXTS.has(ext) ? 'image' : 'document';
}

/** 人话大小：1024 进制，1 位小数（`1.5 MB`） */
export function formatBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n <= 0) return '0 B';
  if (n < 1024) return n + ' B';
  const units = ['KB', 'MB', 'GB'];
  let value = n / 1024;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return `${value.toFixed(1)} ${units[i]}`;
}

/** 文件大类的展示名（消息气泡里的 chip 用） */
export function kindLabel(kind) {
  return kind === 'image' ? t('图片') : t('文档');
}

/** 图标字形（不引入图标库，权重低） */
export function kindIcon(kind) {
  return kind === 'image' ? '🖼' : '📄';
}

/**
 * 上传进度换算：`XMLHttpRequest.upload.onprogress` 给的是 0~1 的**比率**，
 * 而 chip 上显示的是百分数。这里统一收口，避免把 1.0 直接渲染成「1%」。
 */
export function progressPercent(ratio) {
  const n = Number(ratio);
  if (!Number.isFinite(n) || n <= 0) return 0;
  return Math.min(100, Math.round(n * 100));
}

/**
 * 上传前本地校验，返回 `{ok: File[], rejected: [{file, name, reason}]}`。
 *
 * 规则与后端保持一致（免得用户传完才被拒）：
 * - 后缀不在白名单 → 拒绝
 * - 图片按 `maxImageMb`，文档按 `maxMb` → 拒绝
 * - 已有 + 新增的图片数超过 `maxImageFiles` → 拒绝
 * - 已有 + 新增的文档数超过 `maxDocFiles` → 拒绝
 * - 已有 + 新增总数超过 `maxFiles` → 拒绝
 * - 同名文件**允许**同时选择（后端会自动加 -2/-3 后缀）
 */
export function validateFiles(files, opts = {}) {
  const limits = { ...DEFAULT_LIMITS, ...(opts || {}) };
  const existing = Array.isArray(opts.existing) ? opts.existing : [];
  const ok = [];
  const rejected = [];
  const maxFiles = Number(limits.maxFiles) || DEFAULT_LIMITS.maxFiles;
  const maxImageFiles = Number(limits.maxImageFiles) || maxFiles;
  const maxDocFiles = Number(limits.maxDocFiles) || maxFiles;

  // 已上传/待上传的条目可能已经带 kind（DTO），旧字符串则按后缀判断
  let imageCount = 0;
  let docCount = 0;
  for (const item of existing) {
    const kind = (item && (item.kind === 'image' || item.kind === 'document'))
      ? item.kind
      : fileKind(item && item.name, limits);
    if (kind === 'image') imageCount += 1;
    else if (kind === 'document') docCount += 1;
  }

  for (const file of Array.from(files || [])) {
    const name = String((file && file.name) || '');
    if (!file || !name) continue;

    const kind = fileKind(name, limits);
    if (!kind) {
      const ext = extOf(name);
      // 后端对 doc/zip 这类有「怎么办」的建议，优先用它 ——
      // 只说「不支持的格式」用户不知道该转成什么。
      const hint = (limits.hints || {})[ext];
      rejected.push({
        file,
        name,
        reason: hint || t('不支持的格式 {ext}', { ext: ext || t('(无后缀)') }),
      });
      continue;
    }
    if (kind === 'image' && imageCount >= maxImageFiles) {
      rejected.push({ file, name, reason: t('图片最多 {n} 张', { n: maxImageFiles }) });
      continue;
    }
    if (kind === 'document' && docCount >= maxDocFiles) {
      rejected.push({ file, name, reason: t('文档最多 {n} 个', { n: maxDocFiles }) });
      continue;
    }
    if (imageCount + docCount >= maxFiles) {
      rejected.push({ file, name, reason: t('单次最多 {n} 个附件', { n: maxFiles }) });
      continue;
    }
    const limitMb = kind === 'image' ? Number(limits.maxImageMb) : Number(limits.maxMb);
    if (limitMb > 0 && Number(file.size) > limitMb * 1024 * 1024) {
      rejected.push({
        file,
        name,
        reason: t('{kind}超过 {mb}MB 上限', {
          kind: kind === 'image' ? t('图片') : t('文件'),
          mb: limitMb,
        }),
      });
      continue;
    }
    if (kind === 'image') imageCount += 1;
    else docCount += 1;
    ok.push(file);
  }
  return { ok, rejected };
}

const _LEGACY_FORMAT_KINDS = new Set(['text', 'table', 'json', 'html', 'pdf', 'docx']);

/**
 * 新旧附件形状 → 统一对象。
 *
 * - 旧历史：`"20261124-xxx.csv"` → `{name, stored_name, kind:'document'}`
 * - 新 DTO：`{file_id, name, kind:'image', format:'png', parseStatus:'ready', …}`
 * - 兼容长城字段名：`attachmentId / parse_status / summary_line / preview_url`
 */
export function normalizeAttachment(value) {
  if (!value) return null;
  if (typeof value === 'string') {
    const name = value;
    const ext = extOf(name);
    return {
      file_id: '',
      attachmentId: '',
      name,
      stored_name: name,
      storedName: name,
      ext,
      kind: IMAGE_EXTS.has(ext) ? 'image' : 'document',
      format: '',
      mime: '',
      size: 0,
      bytes: 0,
      status: 'sent',
      parseStatus: '',
      summaryLine: '',
      summary: '',
      error: '',
      previewUrl: '',
      ref: name,
    };
  }

  const dto = value || {};
  const name = String(dto.name || dto.stored_name || dto.storedName || t('未命名'));
  const ext = String(dto.ext || extOf(name)).toLowerCase();
  const rawKind = String(dto.kind || '');
  // 旧记录 kind 存的是解析类型（table/pdf/...），新记录才是 document/image
  const legacyFormat = _LEGACY_FORMAT_KINDS.has(rawKind) ? rawKind : '';
  const kind = rawKind === 'image'
    ? 'image'
    : (rawKind === 'document' ? 'document' : (IMAGE_EXTS.has(ext) ? 'image' : 'document'));
  const format = String(dto.format || legacyFormat || '').toLowerCase();
  const fileId = String(dto.file_id || dto.attachmentId || dto.id || '');
  const storedName = String(dto.stored_name || dto.storedName || '');
  const size = Number(dto.size ?? dto.bytes ?? 0);
  return {
    file_id: fileId,
    attachmentId: fileId,
    name,
    stored_name: storedName,
    storedName,
    ext,
    kind,
    format,
    mime: String(dto.mime || ''),
    size,
    bytes: size,
    status: String(dto.status || 'sent'),
    parseStatus: String(dto.parseStatus || dto.parse_status || ''),
    summaryLine: String(dto.summaryLine || dto.summary_line || ''),
    summary: String(dto.summary || ''),
    error: String(dto.error || dto.parse_error || ''),
    previewUrl: String(dto.previewUrl || dto.preview_url || ''),
    ref: fileId || storedName || name,
  };
}

/** 发给后端的附件引用：优先 file_id，回退旧 stored_name / 文件名 */
export function attachmentRef(value) {
  const item = normalizeAttachment(value);
  return item ? item.ref : '';
}

/** 后端 dto → 气泡 chip 需要的展示字段 */
export function toChip(dto) {
  const item = normalizeAttachment(dto) || normalizeAttachment({ name: t('未命名') });
  return {
    id: item.file_id,
    ref: item.ref,
    name: item.name,
    kind: item.kind,
    format: item.format,
    size: formatBytes(item.bytes),
    status: item.parseStatus || item.status || 'ready',
    error: item.error,
    summaryLine: item.summaryLine,
    previewUrl: item.previewUrl,
  };
}

/** 上传返回的 DTO → 展示/发送用对象（保留 parseStatus 供 chip 显示失败原因） */
export function toAttachment(dto) {
  return normalizeAttachment(dto);
}
