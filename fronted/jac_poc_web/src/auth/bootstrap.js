/**
 * 会话恢复：
 * - 同一标签页内靠服务端会话 Cookie 调 /auth/me；
 * - 只有浏览器重新启动（sessionStorage 无标记）才尝试自动登录，避免闲置
 *   超时后又被自动登录悄悄续期；
 * - 自动登录用浏览器锁 + 短期本地标记串行化，防止多标签页并发轮换令牌。
 */
import { autoLogin, getCurrentUser } from '@/api';
import {
  authState, clearAuth, clearLegacyAuthStorage, setAuthNotice,
  setSessionPolicy, setUser,
} from '@/store/auth';
import { getDeviceIdentity } from './deviceKey';
import { supportsDeviceProof } from './secureContext.js';

const TAB_MARK = 'jac_auth_tab_active';
const AUTO_MARK = 'jac_auto_login_at';
const AUTO_LOCK = 'jac-auto-login';
let pending = null;

function hasTabMark() {
  try { return sessionStorage.getItem(TAB_MARK) === '1'; } catch { return false; }
}

function markTab() {
  try { sessionStorage.setItem(TAB_MARK, '1'); } catch { /* 忽略 */ }
}

function recentAutoLogin() {
  try {
    const last = Number(localStorage.getItem(AUTO_MARK) || 0);
    return Number.isFinite(last) && Date.now() - last < 15000;
  } catch { return false; }
}

function markAutoLogin() {
  try { localStorage.setItem(AUTO_MARK, String(Date.now())); } catch { /* 忽略 */ }
}

async function withAutoLock(fn) {
  if (navigator && navigator.locks && navigator.locks.request) {
    return navigator.locks.request(AUTO_LOCK, fn);
  }
  return fn();
}

async function doRestore(allowAuto) {
  clearLegacyAuthStorage();
  const freshLaunch = !hasTabMark();
  markTab();
  try {
    const data = await getCurrentUser({ silentAuth: true });
    if (data && data.user) {
      if (data.sessionPolicy) setSessionPolicy(data.sessionPolicy);
      setUser(data.user);
      authState.ready = true;
      return data.user;
    }
  } catch (e) {
    if (!e || e.status !== 401) {
      authState.ready = true;
      return null;
    }
    const reason = e.detail && e.detail.reason;
    if (reason === 'session_replaced') {
      setAuthNotice('账号已在其他设备登录，当前会话已失效');
    } else if (reason === 'session_expired') {
      setAuthNotice('会话已超时，请重新登录');
    }
  }
  if (!allowAuto || !freshLaunch) {
    clearAuth();
    authState.ready = true;
    return null;
  }

  try {
    if (supportsDeviceProof()) await getDeviceIdentity();
    let user = null;
    await withAutoLock(async () => {
      if (recentAutoLogin()) {
        try {
          const me = await getCurrentUser({ silentAuth: true });
          if (me && me.user) user = me.user;
        } catch { /* 已有会话失效时再尝试轮换令牌 */ }
        if (user) return;
      }
      const data = await autoLogin();
      if (data && data.user) {
        if (data.sessionPolicy) setSessionPolicy(data.sessionPolicy);
        user = data.user;
        markAutoLogin();
      }
    });
    if (user) {
      setUser(user);
      authState.ready = true;
      return user;
    }
  } catch (e) {
    const reason = e && e.detail && e.detail.reason;
    if (reason === 'remember_reuse') setAuthNotice('自动登录令牌已失效，请重新登录');
  }
  clearAuth();
  authState.ready = true;
  return null;
}

export async function restoreSession(allowAuto = true) {
  if (authState.user) return authState.user;
  if (pending) return pending;
  pending = doRestore(allowAuto);
  try {
    return await pending;
  } finally {
    pending = null;
  }
}
