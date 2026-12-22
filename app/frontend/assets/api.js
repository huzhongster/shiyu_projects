/* API 客户端：统一错误归一化、401 自动刷新重试、5xx 退避重试。
 *
 * 令牌策略：
 *   访问令牌只放内存（页面刷新即失效，靠 /auth/refresh 静默恢复）
 *   刷新令牌由后端写 HttpOnly Cookie，JS 读不到
 *   绝不写 localStorage，绝不放进 URL
 */
const BASE = (window.__SKILLHUB_API__ || '/api/v1');

export class ApiError extends Error {
  constructor(message, { code = 'UNKNOWN', status = 0, details = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.details = details;
  }
  get isAuth() { return this.status === 401; }
  get isNetwork() { return this.status === 0; }
  get retryable() { return this.status >= 500 || this.status === 429; }
}

const state = {
  accessToken: null,
  user: null,
  refreshing: null,
};

export const auth = {
  get user() { return state.user; },
  get isLoggedIn() { return Boolean(state.user && state.accessToken); },
  setSession(user, tokens) {
    state.user = user;
    state.accessToken = tokens?.access_token ?? null;
  },
  clear() {
    state.user = null;
    state.accessToken = null;
  },
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function rawFetch(path, { method = 'GET', body, headers = {}, timeout = 20000, skipAuth = false } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  const finalHeaders = { Accept: 'application/json', ...headers };
  if (body !== undefined) finalHeaders['Content-Type'] = 'application/json';
  if (state.accessToken && !skipAuth) finalHeaders['Authorization'] = `Bearer ${state.accessToken}`;

  try {
    const res = await fetch(`${BASE}${path}`, {
      method,
      headers: finalHeaders,
      credentials: 'include', // 始终带上 Cookie，刷新令牌靠它
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
    });
    return res;
  } finally {
    clearTimeout(timer);
  }
}

async function parseError(res) {
  let payload = null;
  try { payload = await res.json(); } catch { /* 非 JSON 响应 */ }
  const err = payload?.error;
  return new ApiError(
    err?.message || `请求失败（HTTP ${res.status}）`,
    { code: err?.code || `HTTP_${res.status}`, status: res.status, details: err?.details ?? null }
  );
}

/** 静默续期：只用 Cookie 换新的访问令牌，失败即视为未登录。
 *  刻意不走 request()，避免 401 触发递归刷新。 */
async function tryRefresh() {
  if (state.refreshing) return state.refreshing;
  state.refreshing = (async () => {
    try {
      const res = await rawFetch('/auth/refresh', {
        method: 'POST',
        body: {},        // 空 body 合法：令牌走 HttpOnly Cookie
        timeout: 10000,
        skipAuth: true,  // 续期不需要旧令牌
      });
      if (!res.ok) return false;
      const data = await res.json();
      auth.setSession(data.user, data.tokens);
      return true;
    } catch {
      return false;
    } finally {
      state.refreshing = null;
    }
  })();
  return state.refreshing;
}

/** 核心请求：401 时静默刷新一次并重放；5xx/429 指数退避重试最多 2 次。 */
export async function request(path, options = {}) {
  const { retries = options.method && options.method !== 'GET' ? 0 : 2, ...init } = options;

  let lastError;
  for (let attempt = 0; attempt <= retries; attempt += 1) {
    let res;
    try {
      res = await rawFetch(path, init);
    } catch (e) {
      lastError = new ApiError('无法连接服务器，请检查网络后重试', { code: 'NETWORK_ERROR', status: 0 });
      if (attempt < retries) { await sleep(300 * 2 ** attempt); continue; }
      throw lastError;
    }

    if (res.status === 401 && !init.__isRetryAfterRefresh) {
      const refreshed = await tryRefresh();
      if (refreshed) {
        return request(path, { ...init, __isRetryAfterRefresh: true, retries: 0 });
      }
      auth.clear();
      throw await parseError(res);
    }

    if (res.ok) {
      if (res.status === 204) return null;
      const text = await res.text();
      return text ? JSON.parse(text) : null;
    }

    const err = await parseError(res);
    if (err.retryable && attempt < retries) {
      await sleep(300 * 2 ** attempt);
      lastError = err;
      continue;
    }
    throw err;
  }
  throw lastError ?? new ApiError('请求失败');
}

/* ── 端点封装 ───────────────────────────────────────────────────────── */
export const api = {
  register: (payload) => request('/auth/register', { method: 'POST', body: payload, retries: 0 }),
  login: (payload) => request('/auth/login', { method: 'POST', body: payload, retries: 0 }),

  /** 启动时调用：有 Cookie 就恢复会话，没有就返回 false。 */
  restoreSession: () => tryRefresh(),
  refresh: () => tryRefresh(),

  logout: () => request('/auth/logout', { method: 'POST', body: {}, retries: 0 }),
  me: () => request('/auth/me', { retries: 0 }),

  listSkills: (params = {}) => {
    const qs = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '')
    ).toString();
    return request(`/skills${qs ? `?${qs}` : ''}`);
  },
  stats: () => request('/skills/stats'),
  installed: () => request('/skills/installed'),
  detail: (slug) => request(`/skills/${encodeURIComponent(slug)}/detail`),

  install: (slug) => request(`/skills/${encodeURIComponent(slug)}/install`, { method: 'POST', retries: 0 }),
  uninstall: (slug) => request(`/skills/${encodeURIComponent(slug)}/install`, { method: 'DELETE', retries: 0 }),
  installAll: () => request('/skills/install-all', { method: 'POST', retries: 0 }),
  uninstallAll: () => request('/skills/installed', { method: 'DELETE', retries: 0 }),

  /* 生效目录：安装后技能落盘的位置，可手工改 */
  getActivation: () => request('/me/activation', { retries: 0 }),
  updateActivation: (payload) => request('/me/activation', { method: 'PUT', body: payload, retries: 0 }),
  syncActivation: () => request('/me/activation/sync', { method: 'POST', retries: 0 }),
  purgeActivation: () => request('/me/activation', { method: 'DELETE', retries: 0 }),
};
