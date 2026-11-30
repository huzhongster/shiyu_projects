/**
 * HTTP 请求封装（基于 fetch，零三方依赖）
 * - 基础地址来自 VITE_API_BASE（.env），支持 vite proxy 时留空
 * - 统一超时 / 错误结构，便于后续接入真实后端业务逻辑
 */

import { t, getCurrentLang } from '../i18n/translate.js';

const BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '');
const DEFAULT_TIMEOUT = 15000;

/** 所有请求都带上当前界面语言，后端据此返回对应语种的文案 */
function langHeaders(extra) {
  return { 'Accept-Language': getCurrentLang(), ...(extra || {}) };
}

export class ApiError extends Error {
  constructor(message, { status, url, payload, code, hint, detail, cancelled } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.url = url;
    this.payload = payload;
    this.code = code;
    this.hint = hint;
    this.detail = detail;
    // 被调用方主动取消（组件卸载 / 新一轮轮询开始）时为 true。
    // 取消**不是错误**，调用方应当静默丢弃，不要弹提示、不要写 error 状态。
    this.cancelled = Boolean(cancelled);
  }
}

/** 外部 AbortSignal 取消"请求已取消"的错误，调用方据此静默跳过 */
export function isCancelled(err) {
  return Boolean(err && (err.cancelled || err.name === 'AbortError'));
}

/**
 * 从后端的错误信封里取人话：
 *   { code, data: null, error: { code, message, hint, detail }, message }
 * 400/404 一律带 error 段；早期接口只有 message。两者都兼容，
 * 实在没有才退回 HTTP 状态码——避免前端只显示「接口错误 400」。
 */
function pickError(payload, status) {
  const err = (payload && typeof payload === 'object' && payload.error) || {};
  const message =
    err.message ||
    (payload && typeof payload === 'object' ? payload.message : null) ||
    t('接口错误 ') + status;
  return {
    // 后端 error.hint 是排障用的通用提示（「检查查询串/字段名」），
    // 拼进 message 只会干扰用户，单独挂在 error.hint 上即可。
    message,
    code: err.code ?? (payload && typeof payload === 'object' ? payload.code : undefined),
    hint: err.hint,
    detail: err.detail,
  };
}

/**
 * 把外部的 AbortSignal 接到本次请求的内部 controller 上。
 *
 * 为什么需要：轮询器每次刷新都要把"上一轮还在飞"的请求掐掉，否则慢请求晚到的
 * 结果会盖住快请求的新结果（数据看起来在乱跳）。外部 signal 已经 abort 时立刻
 * 联动，避免发出一份注定作废的请求。返回值是解绑函数，在 finally 里调用。
 */
function linkSignal(signal, ctrl) {
  if (!signal) return () => {};
  if (signal.aborted) {
    ctrl.abort();
    return () => {};
  }
  const onAbort = () => ctrl.abort();
  signal.addEventListener('abort', onAbort, { once: true });
  return () => signal.removeEventListener('abort', onAbort);
}

async function request(method, path, { params, body, timeout, signal } = {}) {
  const qs = params
    ? '?' + new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== '')).toString()
    : '';
  const url = BASE + path + qs;

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout || DEFAULT_TIMEOUT);
  const unlink = linkSignal(signal, ctrl);
  let resp;
  try {
    resp = await fetch(url, {
      method,
      signal: ctrl.signal,
      headers: langHeaders(body ? { 'Content-Type': 'application/json' } : {}),
      body: body ? JSON.stringify(body) : undefined,
      // 需要带 Cookie / Token 时在此扩展：headers: { Authorization: `Bearer ${token}` }
    });
  } catch (e) {
    if (signal && signal.aborted) {
      throw new ApiError(t('请求已取消'), { url, cancelled: true });
    }
    throw new ApiError(e.name === 'AbortError' ? t('请求超时') : t('网络错误：') + e.message, { url });
  } finally {
    clearTimeout(timer);
  }

  let payload = null;
  let text = '';
  try {
    text = await resp.text();
  } catch (e) {
    if (signal && signal.aborted) {
      throw new ApiError(t('请求已取消'), { url, status: resp.status, cancelled: true });
    }
    throw new ApiError(t('网络错误：') + e.message, { url, status: resp.status });
  } finally {
    unlink();
  }
  try { payload = text ? JSON.parse(text) : null; } catch { payload = text; }

  if (!resp.ok) {
    const e = pickError(payload, resp.status);
    throw new ApiError(e.message, { status: resp.status, url, payload, ...e });
  }
  // 统一约定：后端返回 { code, data, message } 时自动拆包
  if (payload && typeof payload === 'object' && 'code' in payload && 'data' in payload) {
    if (payload.code !== 0 && payload.code !== 200) {
      const e = pickError(payload, resp.status);
      throw new ApiError(e.message || t('业务错误 ') + payload.code, {
        status: resp.status, url, payload, ...e,
      });
    }
    const data = payload.data;
    // 分页接口把 total / page / pages 放在 meta 里，而这里只返回 data。
    // 给数组挂一个**不可枚举**的 __meta，v-for / JSON 序列化都不受影响，
    // 组件用 pageMeta(rows) 取总条数。
    if (data && typeof data === 'object' && payload.meta) {
      try {
        Object.defineProperty(data, '__meta', {
          value: payload.meta, enumerable: false, configurable: true, writable: true,
        });
      } catch { /* 冻结对象忽略 */ }
    }
    return data;
  }
  return payload;
}

/** 取分页信息（total / page / pages），无分页时返回 null */
export const pageMeta = (data) => (data && data.__meta) || null;

export const httpGet = (path, params, opts) => request('GET', path, { params, ...(opts || {}) });
export const httpPost = (path, body, opts) => request('POST', path, { body, ...(opts || {}) });
export const httpPut = (path, body, opts) => request('PUT', path, { body, ...(opts || {}) });
export const httpPatch = (path, body, opts) => request('PATCH', path, { body, ...(opts || {}) });
export const httpDelete = (path, params, opts) => request('DELETE', path, { params, ...(opts || {}) });

/** 接口基础地址（空串 = 同源相对路径，走 vite proxy / 网关） */
export const API_BASE = BASE;

/**
 * `multipart/form-data` 上传（附件）。
 *
 * **不要手写 `Content-Type`**：浏览器要为 FormData 自动补 `boundary`，
 * 手写 `multipart/form-data` 反而会让后端解析失败（RFC 7578 要求带 boundary）。
 * 其余行为（超时 / 错误信封拆包 / `__meta`）与 `request()` 完全一致，
 * 因为上传接口同样返回 `{code,data,message,meta}`。
 *
 * @param {string} path
 * @param {FormData} formData
 * @param {{timeout?: number, onProgress?: (ratio: number) => void}} [opts]
 */
export async function httpUpload(path, formData, { timeout, onProgress } = {}) {
  const url = BASE + path;

  // fetch 拿不到上传进度，用 XHR 才支持 onProgress；没有回调时仍走 fetch
  if (typeof onProgress === 'function' && typeof XMLHttpRequest !== 'undefined') {
    return xhrUpload(url, formData, { timeout, onProgress });
  }

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout || 120000);
  let resp;
  try {
    resp = await fetch(url, { method: 'POST', body: formData, signal: ctrl.signal, headers: langHeaders() });
  } catch (e) {
    throw new ApiError(e.name === 'AbortError' ? t('上传超时') : t('网络错误：') + e.message, { url });
  } finally {
    clearTimeout(timer);
  }

  let payload = null;
  const text = await resp.text();
  try { payload = text ? JSON.parse(text) : null; } catch { payload = text; }

  if (!resp.ok) {
    const e = pickError(payload, resp.status);
    throw new ApiError(e.message, { status: resp.status, url, payload, ...e });
  }
  if (payload && typeof payload === 'object' && 'code' in payload && 'data' in payload) {
    if (payload.code !== 0 && payload.code !== 200) {
      const e = pickError(payload, resp.status);
      throw new ApiError(e.message || t('业务错误 ') + payload.code, {
        status: resp.status, url, payload, ...e,
      });
    }
    return payload.data;
  }
  return payload;
}

/** XHR 版本（为了 `upload.onprogress`）；包络处理与 fetch 版保持一致。 */
function xhrUpload(url, formData, { timeout, onProgress }) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url, true);
    xhr.setRequestHeader('Accept-Language', getCurrentLang());
    xhr.timeout = timeout || 120000;
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && ev.total) onProgress(ev.loaded / ev.total);
    };
    xhr.onerror = () => reject(new ApiError(t('网络错误：上传失败'), { url }));
    xhr.ontimeout = () => reject(new ApiError(t('上传超时'), { url }));
    xhr.onload = () => {
      let payload = null;
      try { payload = xhr.responseText ? JSON.parse(xhr.responseText) : null; } catch { payload = xhr.responseText; }
      if (xhr.status < 200 || xhr.status >= 300) {
        const e = pickError(payload, xhr.status);
        reject(new ApiError(e.message, { status: xhr.status, url, payload, ...e }));
        return;
      }
      if (payload && typeof payload === 'object' && 'code' in payload && 'data' in payload) {
        if (payload.code !== 0 && payload.code !== 200) {
          const e = pickError(payload, xhr.status);
          reject(new ApiError(e.message || t('业务错误 ') + payload.code, {
            status: xhr.status, url, payload, ...e,
          }));
          return;
        }
        resolve(payload.data);
        return;
      }
      resolve(payload);
    };
    xhr.send(formData);
  });
}

/**
 * 从 `Content-Disposition` 里取文件名。
 * 优先 RFC 5987 的 `filename*=UTF-8''%E4%B8%AD%E6%96%87.md`（中文安全），
 * 退化到 `filename="..."`，都没有就返回 null 交给调用方兜底。
 */
function filenameFromDisposition(header) {
  if (!header) return null;
  const star = /filename\*=\s*UTF-8''([^;]+)/i.exec(header);
  if (star) {
    try { return decodeURIComponent(star[1].trim()); } catch { /* 继续尝试 ASCII 兜底 */ }
  }
  const plain = /filename\s*=\s*"([^"]+)"/i.exec(header) || /filename\s*=\s*([^;]+)/i.exec(header);
  return plain ? plain[1].trim() : null;
}

/**
 * 二进制/文本下载：GET 原始响应 → 触发浏览器保存。
 *
 * 非 2xx 时后端返回的是 JSON 信封而不是文件，所以这里按 `text()` 解析后
 * 抛 `ApiError`，避免把一段错误 JSON 存成 `.md` 文件。
 *
 * @param {string} path
 * @param {object} [params]
 * @param {{fallbackName?: string, timeout?: number}} [opts]
 * @returns {Promise<{filename: string, blob: Blob}>}
 */
export async function httpDownload(path, params, { fallbackName = 'download', timeout } = {}) {
  const qs = params
    ? '?' + new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== '')).toString()
    : '';
  const url = BASE + path + qs;

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout || DEFAULT_TIMEOUT);
  let resp;
  try {
    resp = await fetch(url, { method: 'GET', signal: ctrl.signal, headers: langHeaders() });
  } catch (e) {
    throw new ApiError(e.name === 'AbortError' ? t('请求超时') : t('网络错误：') + e.message, { url });
  } finally {
    clearTimeout(timer);
  }

  if (!resp.ok) {
    const text = await resp.text();
    let payload = null;
    try { payload = text ? JSON.parse(text) : null; } catch { payload = text; }
    const e = pickError(payload, resp.status);
    throw new ApiError(e.message, { status: resp.status, url, payload, ...e });
  }

  const blob = await resp.blob();
  const filename =
    filenameFromDisposition(resp.headers.get('Content-Disposition')) || fallbackName;

  const href = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = href;
  a.download = filename;
  a.rel = 'noopener';
  document.body.appendChild(a);
  a.click();
  a.remove();
  // 立刻 revoke 会让部分浏览器拿到空文件，给一拍缓冲
  setTimeout(() => URL.revokeObjectURL(href), 4000);

  return { filename, blob };
}

/**
 * POST + `text/event-stream` 逐帧消费（SSE）。
 *
 * 后端格式固定为 `data: {json}\n\n`（见 `core/chat_runtime.sse`），
 * 所以这里只做三件事：拆帧 → `JSON.parse` → 回调 `onEvent`。
 *
 * - 返回 Promise，流结束（或 abort）时 resolve，正常路径不抛错
 * - `onEvent` 抛错会中止读取并把异常抛给调用方，避免坏帧被当成“流还在跑”
 * - 与 `httpGet` 不同，这里**没有包络**：SSE 帧本身就是业务数据，
 *   错误通过 `type === 'error'` 的帧或非 2xx 响应体表达
 *
 * @param {string} path
 * @param {any} body
 * @param {{onEvent?: (ev: any) => void, signal?: AbortSignal, timeout?: number}} [opts]
 */
export async function httpStream(path, body, { onEvent, signal, timeout } = {}) {
  const url = BASE + path;
  // 与调用方的 signal 联动：外部 abort 时同时取消 fetch
  const ctrl = new AbortController();
  const onAbort = () => ctrl.abort();
  if (signal) {
    if (signal.aborted) ctrl.abort();
    else signal.addEventListener('abort', onAbort, { once: true });
  }
  // 流式请求的超时是“总时长”而不是“空闲时长”，给足余量（冷启动 + 多轮工具调用）
  const timer = setTimeout(() => ctrl.abort(), timeout || 180000);

  let resp;
  try {
    resp = await fetch(url, {
      method: 'POST',
      signal: ctrl.signal,
      headers: langHeaders({ 'Content-Type': 'application/json', Accept: 'text/event-stream' }),
      body: JSON.stringify(body || {}),
    });
  } catch (e) {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
    throw new ApiError(e.name === 'AbortError' ? t('请求已取消') : t('网络错误：') + e.message, { url });
  }

  if (!resp.ok || !resp.body) {
    // 500 / 422 时后端返回普通 JSON，读出来给人话
    let payload = null;
    try { payload = JSON.parse(await resp.text()); } catch { /* 非 JSON 忽略 */ }
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
    const e = pickError(payload, resp.status);
    throw new ApiError(e.message, { status: resp.status, url, payload, ...e });
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buf = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      // 帧以空行分隔；\r\n 也兼容（某些代理会改写换行）
      let idx = buf.search(/\r?\n\r?\n/);
      while (idx >= 0) {
        const frame = buf.slice(0, idx);
        buf = buf.slice(idx + (buf[idx] === '\r' ? 4 : 2));
        const data = frame
          .split(/\r?\n/)
          .filter((l) => l.startsWith('data:'))
          .map((l) => l.slice(5).replace(/^ /, ''))
          .join('\n');
        if (data && data !== '[DONE]') {
          let ev = null;
          try { ev = JSON.parse(data); } catch { ev = { type: 'raw', data }; }
          if (onEvent) onEvent(ev);
        }
        idx = buf.search(/\r?\n\r?\n/);
      }
    }
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
    try { reader.cancel(); } catch { /* 已关闭 */ }
  }
}
