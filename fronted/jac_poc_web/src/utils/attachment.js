/**
 * 附件相关的纯函数（不碰 DOM / 不碰网络），方便 `node --test` 直接单测。
 *
 * 与后端 `conf/attachment_limits.json` 的关系：
 * 这里的默认值只是**兜底**，真实限额由上传接口返回的 `data.limits`
 * （`maxFiles / maxMb / maxImageMb / allowedExts`）覆盖——前端只在本地做
 * 「别传了，先提示」的快速拦截，最终判定权在后端。
 */
import { t } from '../i18n/translate.js';

/** `accept` 属性值（用户选择器里的「所有支持的格式」） */
export const ACCEPT = [
  '.txt', '.md', '.csv', '.json', '.log',
  '.docx', '.xlsx', '.pdf',
  '.png', '.jpg', '.jpeg', '.webp', '.bmp',
].join(',');

export const IMAGE_EXTS = new Set(['.png', '.jpg', '.jpeg', '.webp', '.bmp']);

export const DEFAULT_LIMITS = {
  maxFiles: 3,
  maxMb: 20,
  maxImageMb: 5,
  allowedExts: ACCEPT.split(','),
};

/** 取小写后缀（含点）；`.tar.gz` 只算 `.gz`，与后端 `Path(name).suffix` 一致 */
export function extOf(name) {
  const base = String(name || '').split(/[\\/]/).pop() || '';
  const dot = base.lastIndexOf('.');
  return dot <= 0 ? '' : base.slice(dot).toLowerCase();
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
 * 上传前本地校验，返回 `{ok: File[], rejected: [{file, name, reason}]}`。
 *
 * 规则与后端保持一致（免得用户传完才被拒）：
 * - 后缀不在白名单 → 拒绝
 * - 图片按 `maxImageMb`，文档按 `maxMb` → 拒绝
 * - 已有 + 新增合计超过 `maxFiles` → 拒绝（只提示，不自动挤掉老文件）
 * - 同名文件重复选择 → 忽略（避免用户拖两次同一张图）
 *
 * @param {File[]|FileList} files 新选的文件
 * @param {{existing?: Array<{name:string}>, maxFiles?: number, maxMb?: number,
 *   maxImageMb?: number, allowedExts?: string[]}} [opts]
 */
export function validateFiles(files, opts = {}) {
  const limits = { ...DEFAULT_LIMITS, ...(opts || {}) };
  const existing = Array.isArray(opts.existing) ? opts.existing : [];
  const ok = [];
  const rejected = [];
  const taken = new Set(existing.map((f) => String((f && f.name) || '')));
  const maxFiles = Number(limits.maxFiles) || DEFAULT_LIMITS.maxFiles;

  for (const file of Array.from(files || [])) {
    const name = String((file && file.name) || '');
    if (!file || !name) continue;
    if (taken.has(name)) continue; // 重复选择：静默忽略，不打扰用户

    const kind = fileKind(name, limits);
    if (!kind) {
      rejected.push({ file, name, reason: t('不支持的格式 {ext}', { ext: extOf(name) || t('(无后缀)') }) });
      continue;
    }
    if (existing.length + ok.length >= maxFiles) {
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
    taken.add(name);
    ok.push(file);
  }
  return { ok, rejected };
}

/** 后端 dto → 气泡 chip 需要的展示字段 */
export function toChip(dto) {
  const kind = (dto && dto.kind) || fileKind(dto && dto.name) || 'document';
  return {
    id: (dto && (dto.attachmentId || dto.id)) || '',
    name: (dto && dto.name) || t('未命名'),
    kind,
    size: formatBytes(dto && dto.bytes),
    status: (dto && dto.status) || 'ready',
    error: (dto && dto.error) || '',
    previewUrl: (dto && dto.previewUrl) || '',
  };
}
