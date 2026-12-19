<template>
  <div class="admin-page">
    <header class="admin-head">
      <div>
        <h1>账号管理</h1>
        <p>账号开通必须设置有效期；新账号和重置密码首次登录必须修改密码。</p>
      </div>
      <div class="head-actions">
        <span v-if="resourceStatus" class="status-pill">
          活跃会话 {{ resourceStatus.activeSessions }}/{{ resourceStatus.maxTotalSessions }} ·
          在途请求 {{ resourceStatus.inflightRequests }}/{{ resourceStatus.globalMaxInflightRequests }}
        </span>
        <button class="ghost" @click="load">刷新</button>
      </div>
    </header>

    <form class="create-card" @submit.prevent="createUser">
      <h2>创建账号</h2>
      <div class="grid">
        <label>用户名<input v-model.trim="create.username" required maxlength="64" /></label>
        <label>显示名<input v-model.trim="create.displayName" maxlength="64" /></label>
        <label>角色
          <select v-model="create.role">
            <option v-for="r in roles" :key="r" :value="r">{{ roleLabel[r] || r }}</option>
          </select>
        </label>
        <label>账号有效期<input v-model="create.expires" type="datetime-local" required /></label>
        <label>邮箱<input v-model.trim="create.email" type="email" maxlength="128" /></label>
        <label>手机号<input v-model.trim="create.phone" maxlength="32" /></label>
      </div>
      <button type="submit" :disabled="busy">创建</button>
      <p v-if="createdPassword" class="notice">
        通知通道未配置，初始密码仅显示一次：<strong>{{ createdPassword }}</strong>。请安全转交，用户首次登录必须修改。
      </p>
    </form>

    <p v-if="error" class="error">{{ error }}</p>
    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>用户名</th><th>显示名</th><th>角色</th><th>状态</th><th>有效期</th><th>密码状态</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="u in rows" :key="u.id">
            <td>{{ u.username }}</td>
            <td>{{ u.displayName }}</td>
            <td>{{ roleLabel[u.role] || u.role }}</td>
            <td>{{ statusLabel[u.status] || u.status }}</td>
            <td>{{ u.accountExpiresAt || '—' }}</td>
            <td>{{ u.passwordChangeRequired ? '必须修改' : (u.mustChangePassword ? '首次登录改密' : '正常') }}</td>
            <td class="ops">
              <button v-if="u.status === 2" @click="approve(u)">审批</button>
              <button v-if="u.status === 1" @click="setStatus(u, 0)">禁用</button>
              <button v-if="u.status === 0" @click="setStatus(u, 1)">启用</button>
              <button @click="extend(u)">续期</button>
              <button @click="unlock(u)">解锁</button>
              <button @click="resetPwd(u)">重置密码</button>
              <button @click="openQuota(u)">资源配额</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="quotaOpen" class="quota-mask" role="dialog" aria-modal="true" aria-label="资源配额">
      <form class="quota-card" @submit.prevent="saveQuota">
        <h3>资源配额 · {{ quotaTarget && quotaTarget.username }}</h3>
        <p class="quota-tip">数值最小/最大限额必须成对满足 min ≤ max，且不得超过系统硬上限。</p>
        <div class="quota-grid">
          <label>最小并发请求<input v-model.number="quota.minConcurrentRequests" type="number" min="1" required /></label>
          <label>最大并发请求<input v-model.number="quota.maxConcurrentRequests" type="number" min="1" required /></label>
          <label>最小每分钟请求<input v-model.number="quota.minRequestsPerMinute" type="number" min="1" required /></label>
          <label>最大每分钟请求<input v-model.number="quota.maxRequestsPerMinute" type="number" min="1" required /></label>
          <label>最小日流量(bytes)<input v-model.number="quota.minUploadBytesPerDay" type="number" min="0" required /></label>
          <label>最大日流量(bytes)<input v-model.number="quota.maxUploadBytesPerDay" type="number" min="0" required /></label>
          <label>并发会话上限<input v-model.number="quota.maxSessions" type="number" min="1" required /></label>
          <label>单请求体上限(bytes)<input v-model.number="quota.maxRequestBodyBytes" type="number" min="1024" required /></label>
        </div>
        <p v-if="quotaError" class="error">{{ quotaError }}</p>
        <div class="quota-actions">
          <button type="submit" :disabled="busy">保存</button>
          <button type="button" class="ghost" @click="quotaOpen = false">取消</button>
        </div>
      </form>
    </div>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue';
import {
  approveAdminUser, createAdminUser, getResourceStatus, listAdminUsers,
  listResourceQuotas, resetAdminUserPassword, unlockAdminUser,
  updateAdminUser, updateResourceQuota,
} from '@/api';

const roles = ['sysadmin', 'ops', 'auditor', 'quality', 'process', 'engineer', 'supplier'];
const roleLabel = {
  sysadmin: '系统管理员', ops: '运维账号', auditor: '日志审计员', quality: '质量', process: '工艺',
  engineer: '工程师', supplier: '供应商',
};
const statusLabel = { 0: '禁用', 1: '启用', 2: '待审批' };
const rows = ref([]);
const error = ref('');
const busy = ref(false);
const createdPassword = ref('');
const create = reactive({
  username: '', displayName: '', role: 'quality', expires: '', email: '', phone: '',
});
const quotaDefaults = ref({});
const quotaByUid = ref({});
const quotaOpen = ref(false);
const quotaTarget = ref(null);
const quotaError = ref('');
const quota = reactive({
  minConcurrentRequests: 1, maxConcurrentRequests: 4,
  minRequestsPerMinute: 10, maxRequestsPerMinute: 120,
  minUploadBytesPerDay: 1048576, maxUploadBytesPerDay: 104857600,
  maxSessions: 1, maxRequestBodyBytes: 33554432,
});
const resourceStatus = ref(null);

function iso(value) {
  if (!value) return '';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toISOString();
}

async function load() {
  error.value = '';
  try {
    const data = await listAdminUsers({ page_size: 200 });
    rows.value = data.items || [];
    const quotaData = await listResourceQuotas({ page_size: 200 });
    quotaDefaults.value = quotaData.defaults || {};
    quotaByUid.value = Object.fromEntries((quotaData.items || []).map((it) => [it.userUid, it.quota]));
    resourceStatus.value = await getResourceStatus();
  } catch (e) { error.value = (e && e.message) || '加载失败'; }
}

function openQuota(u) {
  quotaTarget.value = u;
  quotaError.value = '';
  const q = { ...(quotaDefaults.value || {}), ...(quotaByUid.value[u.id] || {}) };
  for (const key of Object.keys(quota)) {
    if (Number.isFinite(Number(q[key]))) quota[key] = Number(q[key]);
  }
  quotaOpen.value = true;
}

async function saveQuota() {
  if (!quotaTarget.value) return;
  quotaError.value = ''; busy.value = true;
  try {
    const payload = {};
    for (const key of Object.keys(quota)) payload[key] = Number(quota[key]);
    await updateResourceQuota(quotaTarget.value.id, payload);
    quotaOpen.value = false;
    await load();
  } catch (e) { quotaError.value = (e && e.message) || '保存资源配额失败'; }
  finally { busy.value = false; }
}

async function createUser() {
  error.value = ''; createdPassword.value = ''; busy.value = true;
  try {
    const data = await createAdminUser({
      username: create.username, displayName: create.displayName || null,
      role: create.role, accountExpiresAt: iso(create.expires),
      email: create.email || null, phone: create.phone || null,
    });
    if (data.initialPassword) createdPassword.value = data.initialPassword;
    create.username = ''; create.displayName = ''; create.email = ''; create.phone = '';
    await load();
  } catch (e) { error.value = (e && e.message) || '创建失败'; }
  finally { busy.value = false; }
}

async function approve(u) {
  const role = window.prompt('设置角色（sysadmin/ops/quality/process/engineer/supplier）', 'quality');
  if (!role) return;
  const expiry = window.prompt('设置账号有效期（ISO 日期时间，如 2027-12-31T23:59:59+08:00）', '');
  if (!expiry) return;
  try { await approveAdminUser(u.id, { role: role.trim(), accountExpiresAt: iso(expiry) }); await load(); }
  catch (e) { error.value = (e && e.message) || '审批失败'; }
}

async function setStatus(u, status) {
  let expiry = u.accountExpiresAt;
  if (status === 1 && !expiry) {
    expiry = window.prompt('启用前请设置账号有效期（ISO 日期时间）', '');
    if (!expiry) return;
  }
  try {
    await updateAdminUser(u.id, status === 1 && expiry ? { status, accountExpiresAt: iso(expiry) } : { status });
    await load();
  } catch (e) { error.value = (e && e.message) || '操作失败'; }
}

async function extend(u) {
  const value = window.prompt('新的账号有效期（ISO 日期时间）', u.accountExpiresAt || '');
  if (!value) return;
  try { await updateAdminUser(u.id, { accountExpiresAt: iso(value) }); await load(); }
  catch (e) { error.value = (e && e.message) || '续期失败'; }
}

async function unlock(u) {
  try { await unlockAdminUser(u.id); await load(); }
  catch (e) { error.value = (e && e.message) || '解锁失败'; }
}

async function resetPwd(u) {
  const adminPassword = window.prompt('请输入当前管理员密码以确认重置');
  if (!adminPassword) return;
  const reason = window.prompt('请输入重置原因或工单号');
  if (!reason) return;
  try {
    const data = await resetAdminUserPassword(u.id, { adminPassword, reason });
    window.alert(`临时密码已通过${data.channel === 'email' ? '邮件' : '短信'}发送至 ${data.destination}`);
    await load();
  } catch (e) { error.value = (e && e.message) || '重置失败'; }
}

onMounted(load);
</script>

<style scoped>
.admin-page { padding: 24px; display: grid; gap: 18px; }
.admin-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.admin-head h1 { margin: 0 0 6px; font-size: 22px; }
.admin-head p { margin: 0; color: #64748b; font-size: 13px; }
.create-card { background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 16px; display: grid; gap: 12px; }
.create-card h2 { margin: 0; font-size: 16px; }
.grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
label { display: grid; gap: 5px; font-size: 12px; color: #475569; }
input, select { height: 36px; border: 1px solid #cbd5e1; border-radius: 7px; padding: 0 9px; }
button { height: 34px; padding: 0 12px; border: 0; border-radius: 7px; background: #be123c; color: #fff; cursor: pointer; font-weight: 600; }
button.ghost { background: #e2e8f0; color: #334155; }
button:disabled { opacity: .6; }
.table-wrap { overflow: auto; background: #fff; border-radius: 12px; border: 1px solid #e2e8f0; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 10px; border-bottom: 1px solid #eef2f7; text-align: left; white-space: nowrap; }
.ops { display: flex; gap: 6px; flex-wrap: wrap; }
.ops button { height: 28px; font-size: 12px; background: #334155; }
.notice { margin: 0; padding: 10px; background: #eff6ff; color: #1d4ed8; border-radius: 8px; font-size: 13px; }
.error { margin: 0; padding: 10px; background: #fef2f2; color: #b91c1c; border-radius: 8px; font-size: 13px; }
@media (max-width: 900px) { .grid { grid-template-columns: 1fr; } }
</style>

<style scoped>
.head-actions { display: flex; align-items: center; gap: 12px; }
.status-pill { font-size: 12px; color: #475569; background: #f1f5f9; padding: 4px 10px; border-radius: 999px; }
.quota-mask { position: fixed; inset: 0; z-index: 200; display: grid; place-items: center; background: rgba(7, 20, 38, 0.5); }
.quota-card { width: min(720px, calc(100vw - 32px)); padding: 22px; border-radius: 14px; background: #fff; box-shadow: 0 24px 60px rgba(0, 0, 0, 0.3); }
.quota-card h3 { margin: 0 0 8px; }
.quota-tip { margin: 0 0 14px; color: #64748b; font-size: 13px; }
.quota-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 14px; }
.quota-grid label { display: grid; gap: 4px; font-size: 13px; color: #334155; }
.quota-grid input { padding: 8px; border: 1px solid #cbd5e1; border-radius: 8px; }
.quota-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 16px; }
</style>
