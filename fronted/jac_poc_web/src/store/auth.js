/**
 * 登录态：令牌只存在于 HttpOnly Cookie，前端仅在内存保存用户展示信息。
 * 刷新页面后由路由守卫通过 /auth/me 或 /auth/auto-login 恢复。
 */
import { reactive } from 'vue';

const NOTICE_KEY = 'jac_auth_notice';

export const authState = reactive({
  user: null,
  ready: false,
  sessionPolicy: null,
});

export const DEFAULT_SESSION_POLICY = {
  idleTtlSeconds: 1800,
  absoluteTtlSeconds: 28800,
  warningSeconds: 60,
  activityWindowSeconds: 60,
  maxSessionsPerAccount: 1,
};

export function getToken() {
  return '';
}

export function setSession(_token, user) {
  setUser(user);
}

export function setUser(user) {
  authState.user = user || null;
}

export function setSessionPolicy(policy) {
  if (!policy || typeof policy !== 'object') return authState.sessionPolicy;
  const next = { ...DEFAULT_SESSION_POLICY };
  for (const key of Object.keys(DEFAULT_SESSION_POLICY)) {
    const value = Number(policy[key]);
    if (Number.isFinite(value) && value >= 0) next[key] = value;
  }
  if (!next.idleTtlSeconds) next.idleTtlSeconds = DEFAULT_SESSION_POLICY.idleTtlSeconds;
  authState.sessionPolicy = next;
  return next;
}

export function getSessionPolicy() {
  return authState.sessionPolicy || DEFAULT_SESSION_POLICY;
}

export function clearAuth() {
  authState.user = null;
  authState.ready = false;
  authState.sessionPolicy = null;
  try {
    localStorage.removeItem('jac_auth_token');
    localStorage.removeItem('jac_auth_user');
  } catch { /* 隐私模式忽略 */ }
}

export function isAuthenticated() {
  return Boolean(authState.user);
}

export function currentRole() {
  return (authState.user && authState.user.role) || '';
}

export function currentDisplayName() {
  const u = authState.user;
  return (u && (u.displayName || u.username)) || '';
}

export function setAuthNotice(message) {
  try { sessionStorage.setItem(NOTICE_KEY, String(message || '')); } catch { /* 忽略 */ }
}

export function consumeAuthNotice() {
  try {
    const value = sessionStorage.getItem(NOTICE_KEY) || '';
    sessionStorage.removeItem(NOTICE_KEY);
    return value;
  } catch {
    return '';
  }
}

export function clearLegacyAuthStorage() {
  try {
    localStorage.removeItem('jac_auth_token');
    localStorage.removeItem('jac_auth_user');
  } catch { /* 忽略 */ }
}


export function hasPermission(permission) {
  const list = (authState.user && authState.user.permissions) || [];
  return Array.isArray(list) && list.includes(permission);
}

export function passwordChangeRequired() {
  return Boolean(authState.user && authState.user.passwordChangeRequired);
}
