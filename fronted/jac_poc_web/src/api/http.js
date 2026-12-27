/**
 * HTTP 请求封装（基于 fetch，零三方依赖）
 * - 基础地址来自 VITE_API_BASE（.env），支持 vite proxy 时留空
 * - 统一超时 / 错误结构，便于后续接入真实后端业务逻辑
 */

import { t, getCurrentLang } from '../i18n/translate.js';
import { clearAuth, setAuthNotice, getSessionPolicy } from '../store/auth.js';
import { signedHeaders, updateServerClock } from '../auth/requestSigner.js';
import { supportsDeviceProof } from '../auth/secureContext.js';
import { isRecentlyActive } from '../auth/activity.js';

const BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '');
const DEFAULT_TIMEOUT = 15000;

/** 登录/注册/验证码接口的 401 属于业务错误，不触发全局跳转登录页 */
function isAuthEndpoint(path) {
  const p = String(path || '');
  return p.startsWith('/api/v1/auth/login')
    || p.startsWith('/api/v1/auth/register')
    || p.startsWith('/api/v1/auth/captcha')
    || p.startsWith('/api/v1/auth/auto-login')
    || p.startsWith('/api/v1/auth/device/activate')
    || p.startsWith('/api/v1/auth/password/forgot')
    || p.startsWith('/api/v1/auth/password/verify')
    || p.startsWith('/api/v1/auth/password/reset');
}

/** 这些端点发生在登录/设备证明之前，不能用设备密钥签名。 */
function skipsSigning(path) {
  const p = String(path || '');
  return p.startsWith('/api/v1/auth/login')
    || p.startsWith('/api/v1/auth/register')
    || p.startsWith('/api/v1/auth/captcha')
    || p.startsWith('/api/v1/auth/password/forgot')
    || p.startsWith('/api/v1/auth/password/verify')
    || p.startsWith('/api/v1/auth/password/reset');
}

/** 清除登录态并跳转到登录页（携带当前地址便于登录后返回） */
function redirectToLogin(path) {
  if (typeof window === 'undefined') return;
  try {
    const current = window.location.hash.replace(/^#/, '') || '/overview';
    if (current.startsWith('/login')) return;
    const redirect = encodeURIComponent(current);
    window.location.hash = `#/login?redirect=${redirect}`;
  } catch { /* 非浏览器环境忽略 */ }
}

/** 统一处理 401：非认证端点清理内存登录态并跳登录页 */
function redirectToPasswordChange() {
  try {
    if (!window.location.hash.startsWith('#/change-password')) {
      window.location.hash = '#/change-password';
    }
  } catch { /* 忽略 */ }
}

function handleAuthStatus(resp, path, payload) {
  if (resp && resp.status === 401 && !isAuthEndpoint(path)) {
    const reason = payload && payload.error && payload.error.detail
      ? payload.error.detail.reason : '';
    let notice = '登录已失效，请重新登录';
    if (reason === 'session_replaced') notice = '账号已在其他设备登录，当前会话已失效';
    else if (reason === 'session_expired') notice = '会话已超时，请重新登录';
    else if (reason === 'replay') notice = '请求已提交过，请刷新页面后重试';
    else if (reason === 'account_expired') notice = '账号已过有效期，请联系管理员续期';
    else if (reason === 'temp_password_expired') notice = '临时密码已过期，请联系管理员重置';
    else if (reason === 'pending_approval') notice = '账号待管理员审批';
    else if (reason === 'user_disabled') notice = '账号已被禁用，请联系管理员';
    setAuthNotice(notice);
    clearAuth();
    redirectToLogin(path);
  }
}

/**
 * 所有请求都带上当前界面语言，后端据此返回对应语种的文案。
 * 已登录请求由设备私钥签名并自动携带 HttpOnly Cookie；身份只从服务端会话解析。
 */
async function requestHeaders(method, url, path, body, extra, opts) {
  const policy = getSessionPolicy();
  const activeWindowMs = Math.max(5000, Number(policy.activityWindowSeconds || 60) * 1000);
  const headers = {
    'Accept-Language': getCurrentLang(),
    'X-JAC-User-Active': isRecentlyActive(activeWindowMs) ? '1' : '0',
    ...(extra || {}),
  };
  const sign = supportsDeviceProof() && !(opts && opts.sign === false) && !skipsSigning(path);
  if (sign) {
    try {
      Object.assign(headers, await signedHeaders(method, url, body));
    } catch (e) {
      throw new ApiError(e && e.message ? e.message : '无法生成设备签名，请使用 HTTPS 访问', { url });
    }
  }
  return headers;
}

function rememberServerTime(resp) {
  try {
    const value = resp && resp.headers && resp.headers.get('X-Server-Time');
    if (value) updateServerClock(Number(value));
  } catch { /* 忽略 */ }
}

export class ApiError extends Error {
  constructor(message, { status, url, payload, code, hint, detail } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.url = url;
    this.payload = payload;
    this.code = code;
    this.hint = hint;
    this.detail = detail;
  }
}

/**
 * 网关类错误的人话（502 只是「代理连不上后端」的信号，不是业务报错）。
 * 开发环境里最常见的成因：后端 server.py 正在重启，Vite 代理拿到
 * ECONNREFUSED 后回 502 —— 用户看到的却是「接口错误 502」，无从判断该不该重试。
 */
const GATEWAY_HINTS = {
  502: '后端服务未就绪（代理连不上后端），请稍后重试',
  503: '后端服务正在启动或重启，请稍后重试',
  504: '后端响应超时，请稍后重试',
};

/**
 * 从后端的错误信封里取人话：
 *   { code, data: null, error: { code, message, hint, detail }, message }
 * 400/404 一律带 error 段；早期接口只有 message。两者都兼容，
 * 实在没有才退回 HTTP 状态码——避免前端只显示「接口错误 400」。
 */
function pickError(payload, status) {
  const err = (payload && typeof payload === 'object' && payload.error) || {};
  const gatewayHint = GATEWAY_HINTS[status];
  const message =
    err.message ||
    (payload && typeof payload === 'object' ? payload.message : null) ||
    (gatewayHint ? t(gatewayHint) + ' (HTTP ' + status + ')' : null) ||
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

async function request(method, path, { params, body, timeout, silentAuth, keepalive, ...opts } = {}) {
  const qs = params
    ? '?' + new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== '')).toString()
    : '';
  const url = BASE + path + qs;
  const bodyText = body !== undefined && body !== null ? JSON.stringify(body) : undefined;

  let headers;
  try {
    headers = await requestHeaders(
      method, url, path, bodyText,
      bodyText ? { 'Content-Type': 'application/json' } : {}, opts,
    );
  } catch (e) {
    throw e;
  }

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout || DEFAULT_TIMEOUT);
  let resp;
  try {
    resp = await fetch(url, {
      method,
      signal: ctrl.signal,
      headers,
      body: bodyText,
      credentials: 'include',
      keepalive: Boolean(keepalive),
    });
  } catch (e) {
    throw new ApiError(e.name === 'AbortError' ? t('请求超时') : t('网络错误：') + e.message, { url });
  } finally {
    clearTimeout(timer);
  }
  rememberServerTime(resp);

  let payload = null;
  const text = await resp.text();
  try { payload = text ? JSON.parse(text) : null; } catch { payload = text; }

  if (!resp.ok) {
    const pReason = payload && payload.error && payload.error.detail && payload.error.detail.reason;
    if (resp.status === 403 && ['password_change_required', 'must_change_password', 'password_expired'].includes(pReason)) {
      redirectToPasswordChange();
    }
    if (!silentAuth) handleAuthStatus(resp, path, payload);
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
export const httpPatch = (path, body, opts) => request('PATCH', path, { body, ...(opts || {}) });
export const httpPut = (path, body, opts) => request('PUT', path, { body, ...(opts || {}) });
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
async function buildMultipartBody(formData) {
  const boundary = '----JAC' + Math.random().toString(16).slice(2) + Date.now().toString(16);
  const parts = [];
  const esc = (v) => String(v).replace(/\r|\n/g, ' ').replace(/"/g, '%22');
  for (const [name, value] of formData.entries()) {
    if (value instanceof Blob) {
      const filename = value.name || 'blob';
      parts.push(
        `--${boundary}\r\nContent-Disposition: form-data; name="${esc(name)}"; filename="${esc(filename)}"\r\n`,
        `Content-Type: ${value.type || 'application/octet-stream'}\r\n\r\n`,
        value,
        '\r\n',
      );
    } else {
      parts.push(
        `--${boundary}\r\nContent-Disposition: form-data; name="${esc(name)}"\r\n\r\n`,
        String(value),
        '\r\n',
      );
    }
  }
  parts.push(`--${boundary}--\r\n`);
  return {
    body: new Blob(parts),
    contentType: `multipart/form-data; boundary=${boundary}`,
  };
}

export async function httpUpload(path, formData, { timeout, onProgress } = {}) {
  const url = BASE + path;
  const { body, contentType } = await buildMultipartBody(formData);
  let headers;
  try {
    headers = await requestHeaders('POST', url, path, body, { 'Content-Type': contentType }, {});
  } catch (e) {
    throw e;
  }

  // fetch 拿不到上传进度，用 XHR 才支持 onProgress；没有回调时仍走 fetch
  if (typeof onProgress === 'function' && typeof XMLHttpRequest !== 'undefined') {
    return xhrUpload(url, path, body, headers, { timeout, onProgress });
  }

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout || 120000);
  let resp;
  try {
    resp = await fetch(url, {
      method: 'POST', body, signal: ctrl.signal, headers, credentials: 'include',
    });
  } catch (e) {
    throw new ApiError(e.name === 'AbortError' ? t('上传超时') : t('网络错误：') + e.message, { url });
  } finally {
    clearTimeout(timer);
  }
  rememberServerTime(resp);

  let payload = null;
  const text = await resp.text();
  try { payload = text ? JSON.parse(text) : null; } catch { payload = text; }

  if (!resp.ok) {
    handleAuthStatus(resp, path, payload);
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
function xhrUpload(url, path, body, headers, { timeout, onProgress }) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url, true);
    xhr.withCredentials = true;
    Object.keys(headers).forEach((k) => xhr.setRequestHeader(k, headers[k]));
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
        handleAuthStatus({ status: xhr.status }, path, payload);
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
    xhr.send(body);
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
  const headers = await requestHeaders('GET', url, path, null, {}, {});
  let resp;
  try {
    resp = await fetch(url, {
      method: 'GET', signal: ctrl.signal, headers, credentials: 'include',
    });
  } catch (e) {
    throw new ApiError(e.name === 'AbortError' ? t('请求超时') : t('网络错误：') + e.message, { url });
  } finally {
    clearTimeout(timer);
  }
  rememberServerTime(resp);

  if (!resp.ok) {
    const text = await resp.text();
    let payload = null;
    try { payload = text ? JSON.parse(text) : null; } catch { payload = text; }
    handleAuthStatus(resp, path, payload);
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
 * 受保护图片/二进制资源的 GET（带 Authorization，返回 Blob）。
 *
 * ``<img src="/api/v1/vision/...">`` 由浏览器直接发请求，不会携带 localStorage
 * 中的 Bearer Token，启用登录鉴权后会被 401 拦截并显示“原图加载失败”。
 * 前端先用本函数带令牌取回 Blob，再通过 ``URL.createObjectURL`` 给 ``<img>`` 使用。
 */
export async function httpGetBlob(path, params, { timeout } = {}) {
  const qs = params
    ? '?' + new URLSearchParams(Object.entries(params).filter(([, v]) => v != null && v !== '')).toString()
    : '';
  const url = BASE + path + qs;

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout || DEFAULT_TIMEOUT);
  const headers = await requestHeaders('GET', url, path, null, {}, {});
  let resp;
  try {
    resp = await fetch(url, {
      method: 'GET', signal: ctrl.signal, headers, credentials: 'include',
    });
  } catch (e) {
    throw new ApiError(e.name === 'AbortError' ? t('请求超时') : t('网络错误：') + e.message, { url });
  } finally {
    clearTimeout(timer);
  }
  rememberServerTime(resp);

  if (!resp.ok) {
    const text = await resp.text();
    let payload = null;
    try { payload = text ? JSON.parse(text) : null; } catch { payload = text; }
    handleAuthStatus(resp, path, payload);
    const e = pickError(payload, resp.status);
    throw new ApiError(e.message, { status: resp.status, url, payload, ...e });
  }
  return resp.blob();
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
 * @param {{onEvent?: (ev: any) => void, signal?: AbortSignal, timeout?: number, idleTimeout?: number}} [opts]
 */
export async function httpStream(path, body, { onEvent, signal, timeout, idleTimeout } = {}) {
  const url = BASE + path;
  // 与调用方的 signal 联动：外部 abort 时同时取消 fetch
  const ctrl = new AbortController();
  const onAbort = () => ctrl.abort();
  if (signal) {
    if (signal.aborted) ctrl.abort();
    else signal.addEventListener('abort', onAbort, { once: true });
  }

  // 两套超时，别混成一个：
  //   timeout      总时长上限（多轮工具调用可能很久，默认给足余量）；
  //   idleTimeout  两条 SSE 事件之间的最长空闲（服务端卡死/连接假活时兜底）。
  // 超时和用户主动停止必须能区分：前者转成 ApiError(code=timeout/timeout_idle)，
  // 后者保留 AbortError，上层才能显示不同的提示。
  const totalMs = timeout || 180000;
  let timedOut = false;
  let idleTimedOut = false;
  let timer = null;
  let idleTimer = null;

  const clearTimers = () => {
    if (timer) clearTimeout(timer);
    if (idleTimer) clearTimeout(idleTimer);
    timer = null;
    idleTimer = null;
  };

  const armIdle = () => {
    if (!idleTimeout) return;
    if (idleTimer) clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      idleTimedOut = true;
      ctrl.abort();
    }, idleTimeout);
  };

  timer = setTimeout(() => {
    timedOut = true;
    ctrl.abort();
  }, totalMs);
  armIdle();

  const timeoutError = () => {
    if (timedOut) {
      return new ApiError(t('生成超时'), { url, code: 'timeout', timeout: totalMs });
    }
    if (idleTimedOut) {
      return new ApiError(t('生成长时间无响应'), { url, code: 'timeout_idle', timeout: idleTimeout });
    }
    return null;
  };

  const bodyText = JSON.stringify(body || {});
  const headers = await requestHeaders(
    'POST', url, path, bodyText,
    { 'Content-Type': 'application/json', Accept: 'text/event-stream' }, {},
  );
  let resp;
  try {
    resp = await fetch(url, {
      method: 'POST',
      signal: ctrl.signal,
      headers,
      body: bodyText,
      credentials: 'include',
    });
  } catch (e) {
    clearTimers();
    if (signal) signal.removeEventListener('abort', onAbort);
    const timeoutErr = timeoutError();
    if (timeoutErr) throw timeoutErr;
    throw new ApiError(e.name === 'AbortError' ? t('请求已取消') : t('网络错误：') + e.message, { url });
  }

  if (!resp.ok || !resp.body) {
    // 500 / 422 时后端返回普通 JSON，读出来给人话
    let payload = null;
    try { payload = JSON.parse(await resp.text()); } catch { /* 非 JSON 忽略 */ }
    handleAuthStatus(resp, path, payload);
    clearTimers();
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
          armIdle(); // 有帧到达就把空闲计时器续上
        }
        idx = buf.search(/\r?\n\r?\n/);
      }
    }
  } catch (e) {
    const timeoutErr = timeoutError();
    if (timeoutErr) throw timeoutErr;
    throw e;
  } finally {
    clearTimers();
    if (signal) signal.removeEventListener('abort', onAbort);
    try { reader.cancel(); } catch { /* 已关闭 */ }
  }
}
