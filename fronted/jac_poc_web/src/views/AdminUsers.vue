<template>
  <div class="admin-page">
    <header class="admin-head">
      <div>
        <h1>账号管理</h1>
        <p>账号开通必须设置有效期；禁用会立即强制下线；续期、设置密码、解锁和删除操作均在弹窗内完成并即时反馈。</p>
      </div>
      <div class="head-actions">
        <span v-if="resourceStatus" class="status-pill">
          活跃会话 {{ resourceStatus.activeSessions }}/{{ resourceStatus.maxTotalSessions }} ·
          在途请求 {{ resourceStatus.inflightRequests }}/{{ resourceStatus.globalMaxInflightRequests }}
        </span>
        <button class="btn btn-sm" type="button" :disabled="loading" @click="load">{{ loading ? '刷新中…' : '刷新' }}</button>
      </div>
    </header>

    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="flash.text" class="flash" :class="flash.tone" role="status">{{ flash.text }}</p>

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
        <label>部门<input v-model.trim="create.deptName" maxlength="64" placeholder="例如：设备部" /></label>
        <label>邮箱<input v-model.trim="create.email" type="email" maxlength="128" /></label>
        <label>手机号<input v-model.trim="create.phone" maxlength="32" /></label>
        <label>飞书 open_id<input v-model.trim="create.feishuOpenId" maxlength="64" placeholder="ou_...（可稍后在资料中补充）" /></label>
      </div>
      <div class="create-actions">
        <button class="btn btn-sm btn-primary" type="submit" :disabled="creating">
          {{ creating ? '创建中…' : '创建' }}
        </button>
      </div>
      <p v-if="createdPassword" class="notice">
        通知通道未配置，初始密码仅显示一次：<strong>{{ createdPassword }}</strong>。请安全转交，用户首次登录必须修改。
      </p>
      <p v-else-if="createdDelivery" class="notice">
        初始密码已通过{{ createdDelivery.channel === 'email' ? '邮件' : '短信' }}发送至 {{ createdDelivery.destination }}。
      </p>
    </form>

    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>用户名</th><th>显示名</th><th>角色</th><th>部门 / 通知资料</th><th>状态</th>
            <th>有效期（本地时间）</th><th>密码状态</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="u in rows" :key="u.id">
            <td>{{ u.username }}</td>
            <td>{{ u.displayName }}</td>
            <td>{{ roleLabel[u.role] || u.role }}</td>
            <td>
              <div>{{ u.deptName || '未维护部门' }}</div>
              <div class="profile-contact">{{ u.email || '—' }} · {{ u.phone || '—' }}</div>
              <span class="tag" :class="u.feishuOpenId ? 'tag-green' : 'tag-gray'">{{ u.feishuOpenId ? '飞书已绑定' : '飞书未绑定' }}</span>
            </td>
            <td>
              <div class="status-cell">
                <span class="tag" :class="statusTone(u.status)">{{ statusLabel[u.status] || u.status }}</span>
                <span v-if="u.isLocked" class="tag tag-red" :title="lockTitle(u)">已锁定</span>
                <span v-if="u.status === 1 && isExpired(u)" class="tag tag-gray">已过期</span>
              </div>
            </td>
            <td :class="{ 'expired-text': isExpired(u) }">{{ fmtServerTime(u.accountExpiresAt) || '—' }}</td>
            <td><span class="tag" :class="passwordTone(u)">{{ passwordStatusLabel(u) }}</span></td>
            <td class="ops">
              <button v-if="u.status === 2" class="btn btn-sm" type="button" :disabled="rowBusy === u.id" @click="openApprove(u)">审批</button>
              <button v-if="u.status === 1 && !isSelf(u)" class="btn btn-sm" type="button" :disabled="rowBusy === u.id" @click="openDisable(u)">禁用</button>
              <button v-if="u.status === 0" class="btn btn-sm" type="button" :disabled="rowBusy === u.id" @click="openEnable(u)">启用</button>
              <button class="btn btn-sm" type="button" :disabled="rowBusy === u.id" @click="openProfile(u)">资料</button>
              <button class="btn btn-sm" type="button" :disabled="rowBusy === u.id" @click="openRenew(u)">续期</button>
              <button
                class="btn btn-sm"
                type="button"
                :disabled="rowBusy === u.id || !canUnlock(u)"
                :title="canUnlock(u) ? '解除登录失败锁定' : '当前账号未处于锁定状态'"
                @click="doUnlock(u)"
              >解锁</button>
              <button class="btn btn-sm" type="button" :disabled="rowBusy === u.id" @click="openPassword(u)">设置密码</button>
              <button class="btn btn-sm" type="button" :disabled="rowBusy === u.id" @click="openQuota(u)">资源配额</button>
              <button v-if="!isSelf(u)" class="btn btn-sm op-danger" type="button" :disabled="rowBusy === u.id" @click="openDelete(u)">删除</button>
            </td>
          </tr>
          <tr v-if="!loading && !rows.length">
            <td colspan="8" class="empty">暂无账号</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 账号操作弹窗：审批 / 续期 / 启用 / 禁用 / 设置密码 / 删除 -->
    <AppModal :open="!!modal.type" :title="modalTitle" @close="closeModal">
      <form id="admin-action-form" class="modal-form" @submit.prevent="submitModal">
        <template v-if="modal.type === 'approve'">
          <p class="modal-tip">审批通过账号：<b>{{ modal.user && modal.user.username }}</b></p>
          <label>角色
            <select v-model="modal.role">
              <option v-for="r in roles" :key="r" :value="r">{{ roleLabel[r] || r }}</option>
            </select>
          </label>
          <label>账号有效期（到期日当天 23:59:59）
            <input v-model="modal.date" type="date" :min="today" required />
          </label>
        </template>

        <template v-else-if="modal.type === 'profile'">
          <p class="modal-tip">维护账号 <b>{{ modal.user && modal.user.username }}</b> 的部门与通知联系方式。预警工单派单依赖这些信息。</p>
          <label>显示名<input v-model.trim="modal.displayName" maxlength="64" /></label>
          <label>部门<input v-model.trim="modal.deptName" maxlength="64" placeholder="例如：设备部" /></label>
          <label>邮箱<input v-model.trim="modal.email" type="email" maxlength="128" /></label>
          <label>手机号<input v-model.trim="modal.phone" maxlength="32" /></label>
          <label>飞书 open_id<input v-model.trim="modal.feishuOpenId" maxlength="64" placeholder="ou_..." /></label>
          <p class="modal-hint">飞书绑定可由管理员填写，或由系统按邮箱/手机在飞书通讯录中解析；未绑定且无其他可用渠道时会提示无法触达。</p>
          <div class="profile-test-row">
            <button class="btn btn-sm" type="button" :disabled="modal.notifyBusy" @click="sendTestNotify">
              {{ modal.notifyBusy ? '提交中…' : '发送测试通知' }}
            </button>
            <span v-if="modal.notifyNote" class="modal-hint">{{ modal.notifyNote }}</span>
          </div>
        </template>

        <template v-else-if="modal.type === 'renew'">
          <p class="modal-tip">
            账号：<b>{{ modal.user && modal.user.username }}</b><br />
            当前有效期：{{ fmtServerTime(modal.user && modal.user.accountExpiresAt) || '未设置' }}
          </p>
          <label>新的有效期（到期日当天 23:59:59）
            <input v-model="modal.date" type="date" :min="today" required />
          </label>
          <div class="date-presets">
            <button class="btn btn-sm" type="button" @click="setRenewPreset(90)">+3 个月</button>
            <button class="btn btn-sm" type="button" @click="setRenewPreset(180)">+6 个月</button>
            <button class="btn btn-sm" type="button" @click="setRenewPreset(365)">+1 年</button>
          </div>
          <p class="modal-hint">续期只调整账号有效期，不会把当前已登录的用户踢下线。</p>
        </template>

        <template v-else-if="modal.type === 'enable'">
          <p class="modal-tip">启用账号：<b>{{ modal.user && modal.user.username }}</b></p>
          <template v-if="modal.needExpiry">
            <p class="modal-warn">
              该账号有效期{{ modal.user && modal.user.accountExpiresAt ? '已过期' : '未设置' }}，启用前请设置新的有效期：
            </p>
            <label>账号有效期（到期日当天 23:59:59）
              <input v-model="modal.date" type="date" :min="today" required />
            </label>
          </template>
          <p v-else class="modal-tip">
            当前有效期：{{ fmtServerTime(modal.user && modal.user.accountExpiresAt) }}。启用后账号可正常登录。
          </p>
        </template>

        <template v-else-if="modal.type === 'disable'">
          <p class="modal-tip">确定禁用账号 <b>{{ modal.user && modal.user.username }}</b>？</p>
          <p class="modal-warn">禁用后该账号将被立即强制下线，无法登录或访问系统；后续可通过「启用」恢复。</p>
        </template>

        <template v-else-if="modal.type === 'password'">
          <p class="modal-tip">为账号 <b>{{ modal.user && modal.user.username }}</b> 直接设置新密码</p>
          <label>新密码
            <input v-model="modal.newPassword" type="password" autocomplete="new-password" maxlength="128" required />
          </label>
          <label>确认新密码
            <input v-model="modal.confirmPassword" type="password" autocomplete="new-password" maxlength="128" required />
          </label>
          <label class="checkbox-row">
            <input v-model="modal.forceChange" type="checkbox" />
            <span>下次登录必须修改密码</span>
          </label>
          <p class="modal-hint">
            至少 8 位（系统管理员 / 运维 / 审计员至少 12 位），包含至少两类字符，不能包含用户名、姓名、邮箱、手机号或生日，且不能与近期密码相同。
          </p>
          <label>管理员当前密码
            <input v-model="modal.adminPassword" type="password" autocomplete="current-password" maxlength="128" required />
          </label>
          <label>原因 / 工单号
            <input v-model.trim="modal.reason" type="text" maxlength="255" required />
          </label>
        </template>

        <template v-else-if="modal.type === 'delete'">
          <p class="modal-tip">
            确定删除账号 <b>{{ modal.user && modal.user.username }}</b>（{{ modal.user && (modal.user.displayName || modal.user.username) }}）？
          </p>
          <p class="modal-warn">
            删除后该账号及其登录设备、会话、历史密码与资源配额将被永久清除，且不可恢复；审计日志会保留。
          </p>
          <label>管理员当前密码
            <input v-model="modal.adminPassword" type="password" autocomplete="current-password" maxlength="128" required />
          </label>
          <label>删除原因 / 工单号
            <input v-model.trim="modal.reason" type="text" maxlength="255" required />
          </label>
        </template>

        <p v-if="modal.error" class="error" role="alert">{{ modal.error }}</p>
      </form>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="modal.busy" @click="closeModal">取消</button>
        <button
          class="btn btn-sm"
          :class="modal.type === 'delete' ? 'op-danger' : 'btn-primary'"
          type="submit"
          form="admin-action-form"
          :disabled="modal.busy"
        >{{ modal.busy ? '处理中…' : modalSubmitLabel }}</button>
      </template>
    </AppModal>

    <!-- 资源配额弹窗 -->
    <AppModal :open="quotaOpen" :title="`资源配额 · ${quotaTarget ? quotaTarget.username : ''}`" @close="quotaOpen = false">
      <form id="admin-quota-form" class="modal-form" @submit.prevent="saveQuota">
        <p class="modal-tip">数值最小/最大限额必须成对满足 min ≤ max，且不得超过系统硬上限。</p>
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
        <p v-if="quotaError" class="error" role="alert">{{ quotaError }}</p>
      </form>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="quotaOpen = false">取消</button>
        <button class="btn btn-sm btn-primary" type="submit" form="admin-quota-form" :disabled="busy">
          {{ busy ? '保存中…' : '保存' }}
        </button>
      </template>
    </AppModal>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import {
  approveAdminUser, createAdminUser, deleteAdminUser, getResourceStatus, listAdminUsers,
  listResourceQuotas, setAdminUserPassword, testAdminUserNotify, unlockAdminUser,
  updateAdminUser, updateResourceQuota,
} from '@/api';
import AppModal from '@/components/ui/AppModal.vue';
import { authState } from '@/store/auth';

const roles = ['sysadmin', 'ops', 'auditor', 'quality', 'process', 'engineer', 'supplier'];
const roleLabel = {
  sysadmin: '系统管理员', ops: '运维账号', auditor: '日志审计员', quality: '质量', process: '工艺',
  engineer: '工程师', supplier: '供应商',
};
const statusLabel = { 0: '禁用', 1: '启用', 2: '待审批' };
const statusTone = (s) => ({ 0: 'tag-red', 1: 'tag-green', 2: 'tag-yellow' }[s] || 'tag-gray');

const rows = ref([]);
const loading = ref(false);
const error = ref('');
const busy = ref(false);
const creating = ref(false);
const rowBusy = ref('');
const createdPassword = ref('');
const createdDelivery = ref(null);
const create = reactive({
  username: '', displayName: '', role: 'quality', expires: '', email: '', phone: '',
  deptName: '', feishuOpenId: '',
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

const flash = reactive({ text: '', tone: 'ok' });
let flashTimer = 0;
function showFlash(text, tone = 'ok') {
  flash.text = text;
  flash.tone = tone;
  window.clearTimeout(flashTimer);
  flashTimer = window.setTimeout(() => { flash.text = ''; }, 4500);
}
onBeforeUnmount(() => window.clearTimeout(flashTimer));

// ── 时间工具：后端返回 UTC-naive 字符串（YYYY-MM-DD HH:mm:ss），按 UTC 解析、按本地展示 ──
const pad2 = (n) => String(n).padStart(2, '0');
function parseServerUtc(value) {
  if (!value) return null;
  let s = String(value).trim();
  if (!s) return null;
  if (!/[zZ]|[+-]\d{2}:?\d{2}$/.test(s)) s = `${s.replace(' ', 'T')}Z`;
  else s = s.replace(' ', 'T');
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
}
function fmtServerTime(value) {
  if (!value) return '';
  const d = parseServerUtc(value);
  if (!d) return String(value);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} `
    + `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
}
function localDateStr(d) {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}
const today = computed(() => localDateStr(new Date()));
function dateAfterDays(days) {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() + days);
  return localDateStr(d);
}
function dateToEndOfDayIso(dateStr) {
  if (!dateStr) return '';
  const d = new Date(`${dateStr}T23:59:59`);
  return Number.isNaN(d.getTime()) ? '' : d.toISOString();
}
function validFutureDate(dateStr) {
  const iso = dateToEndOfDayIso(dateStr);
  return !!iso && new Date(iso).getTime() > Date.now();
}
function iso(value) {
  if (!value) return '';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toISOString();
}
function isExpired(u) {
  const d = parseServerUtc(u && u.accountExpiresAt);
  return !!d && d.getTime() <= Date.now();
}
function hasValidExpiry(u) {
  const d = parseServerUtc(u && u.accountExpiresAt);
  return !!d && d.getTime() > Date.now();
}
function lockTitle(u) {
  const until = fmtServerTime(u && u.lockedUntil);
  return until ? `登录失败已锁定，解锁时间 ${until}` : '登录失败已锁定';
}
function passwordStatusLabel(u) {
  if (u.passwordChangeReason === 'temp_password_expired') return '临时密码已过期';
  if (u.mustChangePassword) return '首次登录需改密';
  if (u.passwordChangeReason === 'password_expired') return '密码已过期';
  return '正常';
}
function passwordTone(u) {
  if (u.passwordChangeReason === 'temp_password_expired' || u.passwordChangeReason === 'password_expired') return 'tag-red';
  if (u.mustChangePassword) return 'tag-yellow';
  return 'tag-green';
}
function isSelf(u) {
  const me = authState.user;
  if (!me || !u) return false;
  return me.userUid === u.userUid || me.id === u.userUid;
}
function canUnlock(u) {
  return !!u && (u.isLocked || Number(u.failedAttempts || 0) > 0);
}

async function load() {
  error.value = '';
  loading.value = true;
  try {
    const data = await listAdminUsers({ page_size: 200 });
    rows.value = data.items || [];
  } catch (e) {
    rows.value = [];
    error.value = (e && e.message) || '加载失败';
    loading.value = false;
    return;
  }
  loading.value = false;
  try {
    const quotaData = await listResourceQuotas({ page_size: 200 });
    quotaDefaults.value = quotaData.defaults || {};
    quotaByUid.value = Object.fromEntries((quotaData.items || []).map((it) => [it.userUid, it.quota]));
    resourceStatus.value = await getResourceStatus();
  } catch (e) { /* 资源配额/状态失败不阻塞账号列表 */ }
}

// ── 资源配额 ───────────────────────────────────────────
function openQuota(u) {
  quotaTarget.value = u;
  quotaError.value = '';
  const q = { ...(quotaDefaults.value || {}), ...(quotaByUid.value[u.id] || {}) };
  for (const key of Object.keys(quota)) {
    quota[key] = Number.isFinite(Number(q[key])) ? Number(q[key]) : 0;
  }
  quotaOpen.value = true;
}

async function saveQuota() {
  if (!quotaTarget.value) return;
  quotaError.value = '';
  busy.value = true;
  try {
    const payload = {};
    for (const key of Object.keys(quota)) payload[key] = Number(quota[key]);
    await updateResourceQuota(quotaTarget.value.id, payload);
    const name = quotaTarget.value.username;
    quotaOpen.value = false;
    await load();
    showFlash(`已更新账号 ${name} 的资源配额`);
  } catch (e) {
    quotaError.value = (e && e.message) || '保存资源配额失败';
  } finally {
    busy.value = false;
  }
}

// ── 创建账号 ───────────────────────────────────────────
async function createUser() {
  error.value = '';
  createdPassword.value = '';
  createdDelivery.value = null;
  creating.value = true;
  try {
    const expires = iso(create.expires);
    if (!expires) throw new Error('请选择账号有效期');
    const data = await createAdminUser({
      username: create.username,
      displayName: create.displayName || null,
      role: create.role,
      accountExpiresAt: expires,
      email: create.email || null,
      phone: create.phone || null,
      deptName: create.deptName || null,
      feishuOpenId: create.feishuOpenId || null,
    });
    if (data && data.initialPassword) createdPassword.value = data.initialPassword;
    if (data && data.delivery) createdDelivery.value = data.delivery;
    create.username = '';
    create.displayName = '';
    create.email = '';
    create.phone = '';
    create.deptName = '';
    create.feishuOpenId = '';
    create.expires = '';
    await load();
    if (!(data && (data.initialPassword || data.delivery))) showFlash('账号已创建');
  } catch (e) {
    error.value = (e && e.message) || '创建失败';
  } finally {
    creating.value = false;
  }
}

// ── 操作弹窗 ───────────────────────────────────────────
const modal = reactive({
  type: '',
  user: null,
  error: '',
  busy: false,
  role: 'quality',
  date: '',
  needExpiry: false,
  newPassword: '',
  confirmPassword: '',
  forceChange: false,
  adminPassword: '',
  reason: '',
  displayName: '',
  deptName: '',
  email: '',
  phone: '',
  feishuOpenId: '',
  notifyBusy: false,
  notifyNote: '',
});
const modalTitle = computed(() => {
  const label = {
    approve: '审批账号', renew: '账号续期', enable: '启用账号', disable: '禁用账号',
    password: '设置密码', delete: '删除账号', profile: '账号资料',
  }[modal.type] || '';
  return modal.user ? `${label} · ${modal.user.username}` : label;
});
const modalSubmitLabel = computed(() => ({
  approve: '审批通过', renew: '确认续期', enable: '确认启用', disable: '确认禁用',
  password: '设置密码', delete: '确认删除', profile: '保存资料',
}[modal.type] || '确定'));

function resetModal() {
  Object.assign(modal, {
    type: '', user: null, error: '', busy: false, role: 'quality', date: '', needExpiry: false,
    newPassword: '', confirmPassword: '', forceChange: false, adminPassword: '', reason: '',
    displayName: '', deptName: '', email: '', phone: '', feishuOpenId: '',
    notifyBusy: false, notifyNote: '',
  });
}
function openModal(type, u, extra = {}) {
  resetModal();
  modal.type = type;
  modal.user = u;
  Object.assign(modal, extra);
}
function openApprove(u) {
  openModal('approve', u, {
    role: u.role && u.role !== 'supplier' ? u.role : 'quality',
    date: dateAfterDays(365),
  });
}
function openProfile(u) {
  openModal('profile', u, {
    displayName: u.displayName || '',
    deptName: u.deptName || '',
    email: u.email || '',
    phone: u.phone || '',
    feishuOpenId: u.feishuOpenId || '',
  });
}
async function sendTestNotify() {
  if (!modal.user) return;
  modal.notifyBusy = true;
  modal.notifyNote = '';
  modal.error = '';
  try {
    const data = await testAdminUserNotify(modal.user.id);
    const channels = (data && data.channels) || [];
    modal.notifyNote = channels.length
      ? `测试通知已加入队列：${channels.join(' + ')}`
      : '没有可用通知渠道，已记录为无法触达；请先补全联系方式';
  } catch (e) {
    modal.error = (e && e.message) || '发送测试通知失败';
  } finally {
    modal.notifyBusy = false;
  }
}
function openRenew(u) {
  const cur = parseServerUtc(u && u.accountExpiresAt);
  const date = cur && cur.getTime() > Date.now() ? localDateStr(cur) : dateAfterDays(365);
  openModal('renew', u, { date });
}
function setRenewPreset(days) { modal.date = dateAfterDays(days); }
function openEnable(u) {
  openModal('enable', u, { needExpiry: !hasValidExpiry(u), date: dateAfterDays(365) });
}
function openDisable(u) { openModal('disable', u); }
function openPassword(u) { openModal('password', u); }
function openDelete(u) { openModal('delete', u); }
function closeModal() {
  if (modal.busy) return;
  resetModal();
}

async function submitModal() {
  if (!modal.user || modal.busy) return;
  modal.error = '';
  const needDate = modal.type === 'approve' || modal.type === 'renew'
    || (modal.type === 'enable' && modal.needExpiry);
  if (needDate) {
    if (!modal.date) { modal.error = '请选择账号有效期日期'; return; }
    if (!validFutureDate(modal.date)) { modal.error = '账号有效期必须晚于当前时间'; return; }
  }
  if (modal.type === 'password') {
    if (!modal.newPassword) { modal.error = '请输入新密码'; return; }
    if (modal.newPassword !== modal.confirmPassword) { modal.error = '两次输入的新密码不一致'; return; }
    if (!modal.adminPassword) { modal.error = '请输入管理员当前密码'; return; }
    if (!modal.reason.trim()) { modal.error = '请填写设置密码的原因或工单号'; return; }
  }
  if (modal.type === 'delete') {
    if (!modal.adminPassword) { modal.error = '请输入管理员当前密码'; return; }
    if (!modal.reason.trim()) { modal.error = '请填写删除原因或工单号'; return; }
  }
  modal.busy = true;
  try {
    const u = modal.user;
    if (modal.type === 'approve') {
      await approveAdminUser(u.id, {
        role: modal.role,
        accountExpiresAt: dateToEndOfDayIso(modal.date),
      });
      showFlash(`已审批通过账号 ${u.username}（角色：${roleLabel[modal.role] || modal.role}）`);
    } else if (modal.type === 'profile') {
      await updateAdminUser(u.id, {
        displayName: modal.displayName || u.displayName,
        deptName: modal.deptName || null,
        email: modal.email || null,
        phone: modal.phone || null,
        feishuOpenId: modal.feishuOpenId || null,
      });
      showFlash(`账号 ${u.username} 的部门与通知资料已更新`);
    } else if (modal.type === 'renew') {
      await updateAdminUser(u.id, { accountExpiresAt: dateToEndOfDayIso(modal.date) });
      showFlash(`账号 ${u.username} 已续期至 ${modal.date} 23:59:59`);
    } else if (modal.type === 'enable') {
      const payload = { status: 1 };
      if (modal.needExpiry) payload.accountExpiresAt = dateToEndOfDayIso(modal.date);
      await updateAdminUser(u.id, payload);
      showFlash(`账号 ${u.username} 已启用`);
    } else if (modal.type === 'disable') {
      await updateAdminUser(u.id, { status: 0 });
      showFlash(`账号 ${u.username} 已禁用，并已强制下线其所有会话`);
    } else if (modal.type === 'password') {
      const data = await setAdminUserPassword(u.id, {
        newPassword: modal.newPassword,
        confirmPassword: modal.confirmPassword,
        adminPassword: modal.adminPassword,
        reason: modal.reason.trim(),
        forceChange: modal.forceChange,
      });
      showFlash(`已为账号 ${u.username} 设置新密码${data && data.mustChangePassword ? '（下次登录需修改密码）' : ''}，该用户需使用新密码重新登录`);
    } else if (modal.type === 'delete') {
      await deleteAdminUser(u.id, { adminPassword: modal.adminPassword, reason: modal.reason.trim() });
      showFlash(`账号 ${u.username} 已删除`);
    }
    modal.busy = false;
    resetModal();
    await load();
  } catch (e) {
    modal.error = (e && e.message) || '操作失败';
  } finally {
    modal.busy = false;
  }
}

async function doUnlock(u) {
  if (rowBusy.value || !canUnlock(u)) return;
  rowBusy.value = u.id;
  try {
    await unlockAdminUser(u.id);
    await load();
    showFlash(`账号 ${u.username} 已解锁，并清除登录失败限制`);
  } catch (e) {
    showFlash((e && e.message) || '解锁失败', 'error');
  } finally {
    rowBusy.value = '';
  }
}

onMounted(load);
</script>

<style scoped>
.admin-page { padding: 24px; display: grid; gap: 16px; }
.admin-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.admin-head h1 { margin: 0 0 6px; font-size: 22px; }
.admin-head p { margin: 0; color: #64748b; font-size: 13px; }
.head-actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.status-pill { font-size: 12px; color: #475569; background: #f1f5f9; padding: 4px 10px; border-radius: 999px; }
.create-card { background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 16px; display: grid; gap: 12px; }
.create-card h2 { margin: 0; font-size: 16px; }
.grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
label { display: grid; gap: 5px; font-size: 12px; color: #475569; }
input, select { height: 36px; border: 1px solid #cbd5e1; border-radius: 7px; padding: 0 9px; font: inherit; color: #0f172a; background: #fff; }
input[type="checkbox"] { height: 16px; width: 16px; padding: 0; }
.create-actions { display: flex; justify-content: flex-end; }
.table-wrap { overflow: auto; background: #fff; border-radius: 12px; border: 1px solid #e2e8f0; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 10px; border-bottom: 1px solid #eef2f7; text-align: left; white-space: nowrap; }
th { background: #f8fafc; font-weight: 600; color: #334155; }
.empty { text-align: center; color: #64748b; padding: 24px; }
.status-cell { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.expired-text { color: #b91c1c; }
.ops { display: flex; gap: 6px; flex-wrap: wrap; }
.ops .btn { min-height: 30px; min-width: 0; padding: 0 9px; font-size: 12px; }
.op-danger { background: #b91c1c; border-color: #b91c1c; color: #fff; }
.op-danger:hover { background: #991b1b; border-color: #991b1b; color: #fff; }
.op-danger:disabled { background: #f1f5f9; border-color: #cbd5e1; color: #94a3b8; }
.notice { margin: 0; padding: 10px; background: #eff6ff; color: #1d4ed8; border-radius: 8px; font-size: 13px; }
.error { margin: 0; padding: 10px; background: #fef2f2; color: #b91c1c; border-radius: 8px; font-size: 13px; }
.flash { margin: 0; padding: 10px 12px; border-radius: 8px; font-size: 13px; }
.flash.ok { background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0; }
.flash.error { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.modal-form { display: grid; gap: 12px; }
.modal-form label { font-size: 13px; color: #334155; }
.modal-tip { margin: 0; font-size: 13px; color: #334155; line-height: 1.6; }
.modal-warn { margin: 0; padding: 8px 10px; border-radius: 6px; background: #fff7ed; color: #9a3412; font-size: 12px; line-height: 1.6; }
.modal-hint { margin: 0; font-size: 12px; color: #64748b; line-height: 1.6; }
.profile-contact { font-size: 12px; color: #64748b; margin: 3px 0; word-break: break-all; }
.profile-test-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.checkbox-row { display: flex !important; align-items: center; gap: 8px; cursor: pointer; }
.date-presets { display: flex; gap: 8px; flex-wrap: wrap; }
.date-presets .btn { min-height: 30px; min-width: 0; padding: 0 10px; font-size: 12px; }
.quota-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 14px; }
@media (max-width: 900px) {
  .grid { grid-template-columns: 1fr; }
  .quota-grid { grid-template-columns: 1fr; }
}
</style>
