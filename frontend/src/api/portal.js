/**
 * 附件门户：限额 / 列表 / 上传（带进度）/ 下载 / 删除 / 清理。
 *
 * 上传是 `multipart/form-data`，字段名 **`files`**（可多个），会话 id 在 query
 * 里（`?thread_id=`）。后端逐文件「落盘 → 解析 → 索引」：**部分失败不算整批失败**，
 * 成功的进 `saved[]`（含 `file_id/parseStatus/summaryLine`），格式/大小被拒的进
 * `skipped[{name, code, message, hint}]`。解析失败的文件仍会进 `saved`，只是
 * `parseStatus=failed` —— 调用方必须同时看两个数组和 `parseStatus`。
 *
 * 环境没装 `python-multipart` 时后端返回 501 `NOT_IMPLEMENTED` —— 页面据此把
 * 上传按钮置灰并给出安装提示，而不是让用户点了没反应。
 */
import { API_BASE, httpDelete, httpDownload, httpGet, httpPost, httpUpload } from './http';

const BASE = '/api/v1/portal';
const enc = encodeURIComponent;

/** 上传超时：100MB 大文件 / 多图视觉解析 + 慢内网，给足 10 分钟 */
export const UPLOAD_TIMEOUT = 600000;

/**
 * 当前限额：直接返回 `conf/attachment_limits.json` 的快照
 * （`allowed_extensions / max_file_bytes / max_files_per_request /
 * rejected_with_hint / max_chars_total / retention_days …`）。
 *
 * 页面不要自己再写一份白名单 —— 用 `utils/attachment.js` 的
 * `limitsFromApi()` 收口成 `{allowedExts, maxMb, maxFiles, hints}`。
 */
export const getPortalLimits = () => httpGet(`${BASE}/limits`);

/** 附件列表；不传 threadId 则返回最近的全部附件 */
export const listAttachments = ({ threadId = '', limit = 200 } = {}) =>
  httpGet(`${BASE}/files`, threadId ? { thread_id: threadId, limit } : { limit });

/**
 * 上传附件。
 *
 * @param {string} threadId
 * @param {File[]|FileList} files
 * @param {{onProgress?: (ratio:number)=>void}} [opts]
 * @returns {Promise<{thread_id:string, saved:object[], skipped:object[]}>}
 *   `saved[i]` 含 `file_id/name/stored_name/kind/format/parseStatus/summaryLine/previewUrl`
 */
export function uploadAttachments(threadId, files, { onProgress } = {}) {
  const list = Array.from(files || []);
  const form = new FormData();
  for (const file of list) form.append('files', file, file.name);
  return httpUpload(`${BASE}/upload?thread_id=${enc(threadId || 'default')}`, form, {
    timeout: UPLOAD_TIMEOUT,
    onProgress,
  });
}

/** 删除单个附件（`stored_name` 是后端保存名，不是原始文件名） */
export const deleteAttachment = (threadId, storedName) =>
  httpDelete(`${BASE}/files/${enc(threadId)}/${enc(storedName)}`);

/** 清理过期附件（默认 dry_run=true，只报告不删） */
export const pruneAttachments = ({ days = 0, dryRun = true } = {}) =>
  httpPost(`${BASE}/prune?days=${days}&dry_run=${dryRun ? 'true' : 'false'}`);

/**
 * 附件的直链（`<a href download>` / 旧记录回退用）。
 * 新 DTO 自带 `previewUrl`（`?inline=1`），优先用它；这里保留给旧会话的
 * `stored_name` 字符串。
 *
 * 注意：这是**浏览器的直接请求**，不经过 `http.js` 的信封拆包 —— 后端回的是
 * `FileResponse` 二进制。想拿到错误信息请用 `httpDownload()`。
 */
export const attachmentUrl = (threadId, storedName) =>
  `${API_BASE}${BASE}/files/${enc(threadId)}/${enc(storedName)}`;
/**
 * 下载附件并触发浏览器保存。
 *
 * 与 `attachmentUrl` 的区别：走 `httpDownload`，后端如果回 JSON 错误
 * （文件已被清理、会话 id 不对）能弹出真实原因，而不是给用户一个空白页。
 *
 * 注意路径要传**相对**路径：`httpDownload` 内部会拼 `API_BASE`，
 * 直接用 `attachmentUrl()` 会拼出 `/api/v1/api/v1/…` 两次前缀。
 *
 * @returns {Promise<{filename:string}>}
 */
export const downloadAttachment = (threadId, storedName, fallbackName = '') =>
  httpDownload(`${BASE}/files/${enc(threadId)}/${enc(storedName)}`, undefined, {
    fallbackName: fallbackName || storedName,
  });