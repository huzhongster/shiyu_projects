/**
 * 用户活动跟踪：只把真实输入视为“活动”，后台轮询不刷新活动时间。
 * 纯函数同时导出，便于 Node 单测。
 */
export const ACTIVITY_EVENTS = ['pointerdown', 'keydown', 'touchstart', 'wheel', 'scroll', 'pointermove'];

let lastActivityAt = Date.now();
let attached = false;
let targetEl = null;
let lastPointerMark = 0;

export function markActive(nowMs = Date.now()) {
  lastActivityAt = Number(nowMs);
  return lastActivityAt;
}

export function getLastActivityAt() {
  return lastActivityAt;
}

export function isRecentlyActive(windowMs = 60000, nowMs = Date.now()) {
  return Number(nowMs) - Number(lastActivityAt) <= Math.max(0, Number(windowMs));
}

export function computeIdleState({ lastActivityAt: last = lastActivityAt, nowMs = Date.now(),
  idleTtlMs = 1800000, warningMs = 60000 } = {}) {
  const idle = Math.max(0, Number(idleTtlMs));
  const warn = Math.max(0, Math.min(Number(warningMs), idle));
  const remaining = Math.max(0, Number(last) + idle - Number(nowMs));
  return {
    remainingMs: remaining,
    remainingSeconds: Math.ceil(remaining / 1000),
    warning: remaining > 0 && remaining <= warn,
    expired: remaining <= 0,
  };
}

function handleActivity(event) {
  if (event && event.type === 'pointermove') {
    const now = Date.now();
    if (now - lastPointerMark < 5000) return;
    lastPointerMark = now;
  }
  markActive(Date.now());
}

export function attachActivityListeners(win = typeof window !== 'undefined' ? window : null) {
  if (attached || !win || !win.addEventListener) return;
  targetEl = win;
  for (const name of ACTIVITY_EVENTS) {
    win.addEventListener(name, handleActivity, { passive: true });
  }
  attached = true;
  markActive(Date.now());
}

export function detachActivityListeners() {
  if (!attached || !targetEl) return;
  for (const name of ACTIVITY_EVENTS) {
    targetEl.removeEventListener(name, handleActivity);
  }
  attached = false;
  targetEl = null;
}
