import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { computeIdleState, isRecentlyActive, markActive } from '../src/auth/activity.js';

test('闲置状态计算：正常、临近超时与过期', () => {
  const base = { lastActivityAt: 1_000_000, idleTtlMs: 60_000, warningMs: 10_000 };
  const active = computeIdleState({ ...base, nowMs: 1_005_000 });
  assert.equal(active.warning, false);
  assert.equal(active.expired, false);
  assert.equal(active.remainingSeconds, 55);

  const warning = computeIdleState({ ...base, nowMs: 1_055_000 });
  assert.equal(warning.warning, true);
  assert.equal(warning.expired, false);

  const expired = computeIdleState({ ...base, nowMs: 1_060_001 });
  assert.equal(expired.expired, true);
  assert.equal(expired.remainingSeconds, 0);
});

test('活动窗口只认可最近的真实输入', () => {
  markActive(50_000);
  assert.equal(isRecentlyActive(60_000, 60_000), true);
  assert.equal(isRecentlyActive(60_000, 120_000), false);
});

test('前端实现包含会话策略、活动头、闲置退出与资源配额入口', () => {
  const root = new URL('../', import.meta.url).pathname;
  const http = fs.readFileSync(root + 'src/api/http.js', 'utf8');
  const idle = fs.readFileSync(root + 'src/auth/idle.js', 'utf8');
  const store = fs.readFileSync(root + 'src/store/auth.js', 'utf8');
  const admin = fs.readFileSync(root + 'src/views/AdminUsers.vue', 'utf8');
  assert.match(http, /X-JAC-User-Active/);
  assert.match(http, /keepalive/);
  assert.match(idle, /logoutAccount/);
  assert.match(idle, /会话已自动结束/);
  assert.match(store, /setSessionPolicy/);
  assert.match(admin, /资源配额/);
  assert.ok(fs.existsSync(root + 'src/components/IdleWarningModal.vue'));
});
