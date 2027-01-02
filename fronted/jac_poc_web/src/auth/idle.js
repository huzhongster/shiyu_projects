/**
 * 会话闲置监控：按服务端下发的 sessionPolicy 提示并自动退出。
 * 计时基于 Date.now()，后台标签页定时器被节流时仍能按真实时间判断。
 */
import { reactive } from 'vue';
import { getCurrentUser, logoutAccount } from '@/api';
import {
  clearAuth, getSessionPolicy, isAuthenticated, setAuthNotice,
} from '@/store/auth';
import {
  attachActivityListeners, computeIdleState, detachActivityListeners,
  getLastActivityAt, markActive,
} from './activity';

export const idleState = reactive({
  visible: false,
  remainingSeconds: 0,
});

let started = false;
let timer = null;
let expiring = false;
let visibilityHandler = null;

function redirectToLogin() {
  if (typeof window === 'undefined') return;
  try {
    const current = window.location.hash.replace(/^#/, '') || '/overview';
    if (current.startsWith('/login')) return;
    window.location.hash = `#/login?redirect=${encodeURIComponent(current)}`;
  } catch { /* 忽略 */ }
}

export async function expireSession() {
  if (expiring) return;
  expiring = true;
  stopIdleWatch();
  idleState.visible = false;
  setAuthNotice('长时间未操作，会话已自动结束；如已勾选 30 天自动登录，重新打开浏览器可自动恢复');
  try {
    await logoutAccount({
      silentAuth: true,
      sign: false,
      keepalive: true,
      params: { keep_remember: 1 },
    });
  } catch { /* 网络不可用时仍清理本地状态 */ }
  clearAuth();
  redirectToLogin();
  expiring = false;
}

export async function continueSession() {
  markActive(Date.now());
  idleState.visible = false;
  try {
    await getCurrentUser({ silentAuth: true });
  } catch (e) {
    if (e && e.status === 401) {
      await expireSession();
      return;
    }
  }
  checkIdle();
}

export function checkIdle(nowMs = Date.now()) {
  if (!started) return;
  if (!isAuthenticated()) {
    stopIdleWatch();
    return;
  }
  const policy = getSessionPolicy();
  const state = computeIdleState({
    lastActivityAt: getLastActivityAt(),
    nowMs,
    idleTtlMs: Number(policy.idleTtlSeconds) * 1000,
    warningMs: Number(policy.warningSeconds) * 1000,
  });
  idleState.remainingSeconds = state.remainingSeconds;
  idleState.visible = state.warning;
  if (state.expired) {
    expireSession();
  }
}

export function startIdleWatch() {
  if (started) return;
  started = true;
  attachActivityListeners();
  markActive(Date.now());
  checkIdle();
  timer = setInterval(() => checkIdle(), 1000);
  try {
    visibilityHandler = () => checkIdle();
    document.addEventListener('visibilitychange', visibilityHandler);
  } catch { /* 忽略 */ }
}

export function stopIdleWatch() {
  started = false;
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
  idleState.visible = false;
  try {
    if (visibilityHandler) document.removeEventListener('visibilitychange', visibilityHandler);
  } catch { /* 忽略 */ }
  visibilityHandler = null;
  detachActivityListeners();
}
