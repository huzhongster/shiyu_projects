<template>
  <div>
    <div v-if="msg" class="panel mb14 alarm-msg">{{ msg }}</div>

    <div class="panel">
      <div class="panel-title panel-title--bar alarm-head">
        <span>{{ t('报警中心') }}</span>
        <span class="alarm-head__actions">
          <button class="btn btn-sm" type="button" :disabled="loading" @click="reloadAll">
            {{ loading ? t('刷新中…') : t('刷新') }}
          </button>
          <button class="btn btn-sm" type="button" @click="openSilence()">{{ t('区域静默') }}</button>
          <button v-if="canRules" class="btn btn-sm" type="button" @click="rulesOpen = true">
            {{ t('责任人规则') }}
          </button>
          <button v-if="canSweep" class="btn btn-sm" type="button" :disabled="sweeping" @click="runSweep">
            {{ sweeping ? t('扫描中…') : t('补跑超时回退') }}
          </button>
        </span>
      </div>
      <FilterBar @submit="applyFilters">
        <label class="filter-field"><span>{{ t('等级') }}</span>
          <select v-model="filter" class="filter-select" @change="applyFilters">
            <option v-for="f in LEVELS" :key="f" :value="f">{{ tEnum('level', f) }}</option>
          </select>
        </label>
        <label class="filter-field"><span>{{ t('common.search') }}</span>
          <input v-model.trim="keyword" class="search-input"
                 :placeholder="t('搜索工单号 / 点位 / 标题（如 RW001）')"
                 @keyup.enter="applyFilters" />
        </label>
        <template #actions>
          <button class="btn btn-sm btn-primary" type="submit" :disabled="loading">{{ t('common.query') }}</button>
          <button class="btn btn-sm" type="button" @click="resetFilters" :disabled="loading || (!keyword && filter === '全部')">{{ t('common.reset') }}</button>
          <span class="muted">{{ t('共 {n} 起；带「⚠ 查看根因」红色按钮的可穿透到根因描述与追溯细节', { n: total }) }}</span>
        </template>
      </FilterBar>

      <div v-if="selectedNos.length" class="alarm-batch">
        <span>{{ t('已选择 {n} 张工单', { n: selectedNos.length }) }}</span>
        <button class="btn btn-sm btn-primary" type="button" :disabled="!canBatchConfirm" @click="openBatch('confirm')">
          {{ t('批量确认并认领') }}
        </button>
        <button class="btn btn-sm" type="button" :disabled="!canBatchClose" @click="openBatch('close')">
          {{ t('批量闭环') }}
        </button>
        <button class="btn btn-sm" type="button" @click="clearSelection">{{ t('清空选择') }}</button>
      </div>

      <div class="alarm-table-wrap">
        <table class="tbl alarm-table">
          <thead>
            <tr>
              <th class="alarm-check">
                <input type="checkbox" :aria-label="t('全选可操作工单')"
                       :checked="allSelectableChecked" :disabled="!selectableRows.length"
                       @change="toggleAll" />
              </th>
              <th>{{ t('等级') }}</th>
              <th>{{ t('标题') }}</th>
              <th>{{ t('来源') }}</th>
              <th>{{ t('时间') }}</th>
              <th>{{ t('工单 / 处理人') }}</th>
              <th>{{ t('处理时限') }}</th>
              <th>{{ t('关联工单') }}</th>
              <th>{{ t('操作') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="a in alarms" :key="a.id + a.time"
                class="alarm-item"
                :class="{
                  'row-alarm': a.level === '红灯',
                  'row-warn': a.level !== '红灯' && a.status === '待处理',
                  'alarm-row-closed': ticketOf(a).status === '已闭环',
                  'alarm-row-muted': ticketOf(a).suppressed,
                }">
              <td class="alarm-check">
                <input type="checkbox" :aria-label="t('选择工单 {no}', { no: ticketOf(a).ticketNo || a.id })"
                       :checked="selectedNos.includes(ticketOf(a).ticketNo)"
                       :disabled="!selectable(a)"
                       @change="toggleSelect(a)" />
              </td>
              <td><span class="tag" :class="lvlTag(a.level)">{{ tEnum('level', a.level) }}</span></td>
              <td>
                <div class="alarm-title">{{ a.title }}</div>
                <div class="alarm-sub mono">{{ a.id }}</div>
              </td>
              <td>{{ t(a.source) }}</td>
              <td class="mono">{{ a.time }}</td>
              <td>
                <template v-if="ticketOf(a).available">
                  <button class="alarm-ticket-link" type="button" :title="t('查看工单详情、通知记录与操作流水')"
                          @click="openDetail(a)">
                    {{ ticketOf(a).ticketNo }}
                  </button>
                  <span class="tag alarm-ticket-status" :class="statusTag(ticketOf(a).status)">
                    {{ ticketOf(a).status || '—' }}
                  </span>
                  <span v-if="ticketOf(a).suppressed" class="tag tag-gray">{{ t('静默中') }}</span>
                  <div v-if="ticketOf(a).assigneeName" class="alarm-owner">
                    {{ t('处理人') }} <b>{{ ticketOf(a).assigneeName }}</b>
                    <template v-if="ticketOf(a).assigneeDept"> · {{ ticketOf(a).assigneeDept }}</template>
                  </div>
                  <div v-else class="alarm-owner alarm-owner--dim">
                    {{ ticketOf(a).returnCount ? t('退回待认领') : t('待指派') }}
                  </div>
                  <div v-if="ticketOf(a).backupAssigneeName" class="alarm-sub">
                    {{ t('备份') }} {{ ticketOf(a).backupAssigneeName }}
                  </div>
                  <div v-if="notifyText(ticketOf(a))" class="alarm-notify-mini" :title="notifyTitle(ticketOf(a))">
                    {{ notifyText(ticketOf(a)) }}
                  </div>
                </template>
                <template v-else>
                  <span class="tag tag-gray" :title="ticketOf(a).reason || ''">
                    {{ t('未纳入闭环') }}
                  </span>
                  <div v-if="ticketOf(a).reason" class="alarm-sub">{{ ticketOf(a).reason }}</div>
                </template>
              </td>
              <td>
                <template v-if="ticketOf(a).handleDueAt">
                  <div class="alarm-due" :class="{ 'is-over': ticketOf(a).overdue }">
                    {{ ticketOf(a).status === '处理中' ? dueLabel(t, ticketOf(a)) : shortTime(ticketOf(a).handleDueAt) }}
                  </div>
                  <div class="alarm-sub">{{ shortTime(ticketOf(a).handleDueAt) }}</div>
                  <div v-if="ticketOf(a).returnCount" class="alarm-sub alarm-sub--warn">
                    {{ t('已退回 {n} 次', { n: ticketOf(a).returnCount }) }}
                  </div>
                </template>
                <span v-else class="muted">—</span>
              </td>
              <td class="mono">{{ ticketOf(a).rwNo || a.rw || a.action?.rw || '—' }}</td>
              <td class="alarm-actions">
                <template v-if="ticketOf(a).available">
                  <button v-if="ticketOf(a).status === '待处理'" class="btn btn-sm btn-primary" type="button"
                          :disabled="loading || !ticketOf(a).actions?.confirm"
                          :title="ticketOf(a).disabledReasons?.confirm || ''"
                          @click="openAction('confirm', a)">
                    {{ t('确认并认领') }}
                  </button>
                  <button v-else-if="ticketOf(a).status === '处理中' && !ticketOf(a).actions?.close"
                          class="btn btn-sm" type="button" disabled
                          :title="ticketOf(a).disabledReasons?.close || ticketOf(a).disabledReasons?.confirm || ''">
                    {{ ticketOf(a).assigneeName ? t('已认领') : t('确认') }}
                  </button>
                  <button v-if="ticketOf(a).actions?.close" class="btn btn-sm btn-primary" type="button"
                          :disabled="loading" @click="openAction('close', a)">
                    {{ t('闭环') }}
                  </button>
                  <button v-if="ticketOf(a).actions?.dispatch" class="btn btn-sm" type="button"
                          :disabled="loading" @click="openAction('dispatch', a)">
                    {{ t('派单') }}
                  </button>
                  <button v-if="ticketOf(a).actions?.reassign" class="btn btn-sm" type="button"
                          :disabled="loading" @click="openAction('reassign', a)">
                    {{ t('转派') }}
                  </button>
                  <button v-if="ticketOf(a).actions?.reopen" class="btn btn-sm" type="button"
                          :disabled="loading" @click="openAction('reopen', a)">
                    {{ t('回撤闭环') }}
                  </button>
                  <button v-if="ticketOf(a).status !== '已闭环' && canSilence" class="btn btn-sm" type="button"
                          :disabled="loading" @click="openSilence(a)">
                    {{ t('静默') }}
                  </button>
                  <button class="btn btn-sm" type="button" @click="openDetail(a)">{{ t('详情') }}</button>
                </template>
                <button v-if="a.rootCause" class="btn btn-sm btn-alarm" type="button" @click="show(a)">
                  ⚠ {{ t('查看根因') }}
                </button>
                <button v-else class="btn btn-sm" type="button" @click="show(a)">{{ t('查看详情') }}</button>
                <button v-if="evidenceJumpFor(a)" class="btn btn-sm alarm-evidence-btn" type="button"
                        @click="goEvidence(a)">
                  {{ evidenceJumpFor(a).label }}
                </button>
              </td>
            </tr>
            <tr v-if="!alarms.length"><td colspan="9" class="muted">{{ t('当前筛选条件下无报警') }}</td></tr>
          </tbody>
        </table>
      </div>

      <AppPager
        :page="page"
        :pages="pages"
        :total="total"
        :total-label="t('common.total', { n: total })"
        :aria-label="t('报警中心')"
        @change="onPage"
      />
    </div>

    <div v-if="err" class="panel">
      <div class="panel-title">{{ t('报警数据加载失败') }}</div>
      <div class="muted">{{ err }}</div>
    </div>
    <div v-else-if="loading && !alarms.length" class="panel muted">{{ t('报警数据加载中…') }}</div>
    <div v-else-if="!alarms.length" class="panel muted">{{ t('当前筛选条件下无报警') }}</div>

    <WarningActionModal
      :open="!!actionState"
      :mode="actionState?.mode || 'confirm'"
      :ticket="actionState?.ticket || null"
      :meta="meta"
      :assignees="assignees"
      @close="actionState = null"
      @done="onActionDone"
      @stale="onActionStale"
    />

    <WarningDetailModal
      :open="!!detailState"
      :ticket-no="detailState?.ticketNo || ''"
      :alarm="detailState?.alarm || null"
      :meta="meta"
      :hide-evidence-jump="true"
      @close="detailState = null"
      @changed="load"
    />

    <WarningSilenceModal
      :open="silenceOpen"
      :preset-area="silencePresetArea"
      :base-date="silenceBaseDate"
      @close="silenceOpen = false"
      @changed="load"
    />

    <WarningOwnerRulesModal
      :open="rulesOpen"
      :meta="meta"
      :assignees="assignees"
      @close="rulesOpen = false"
      @changed="loadAssignees"
    />

    <WarningBatchModal
      :open="!!batchState"
      :mode="batchState?.mode || 'confirm'"
      :tickets="batchState?.tickets || []"
      :meta="meta"
      @close="batchState = null"
      @changed="load"
      @done="onBatchDone"
    />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import {
  getAlarms,
  getWarningAssignees,
  getWarningMeta,
  getWarningTicket,
  sweepWarningTickets,
} from '@/api';
import { pageMeta } from '@/api/http';
import { PAINT_ALARM_KINDS_CSV } from '@/config/alarmScope';
import { hasPermission } from '@/store/auth';
import { lvlTag } from '@/utils/format';
import {
  dueLabel,
  errMsg,
  evidenceJump,
  shortTime,
} from '@/utils/warningWorkflow';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';
import AppPager from '@/components/ui/AppPager.vue';
import FilterBar from '@/components/ui/FilterBar.vue';
import WarningActionModal from '@/components/warning/WarningActionModal.vue';
import WarningDetailModal from '@/components/warning/WarningDetailModal.vue';
import WarningSilenceModal from '@/components/warning/WarningSilenceModal.vue';
import WarningOwnerRulesModal from '@/components/warning/WarningOwnerRulesModal.vue';
import WarningBatchModal from '@/components/warning/WarningBatchModal.vue';

const { t } = useLocale();
const router = useRouter();
const emit = defineEmits(['show-alarm']);

const LEVELS = ['全部', '红灯', '判异', '预警'];
const pageSize = 20;

const alarms = ref([]);
const err = ref('');
const msg = ref('');
const loading = ref(false);
const filter = ref('全部');
const keyword = ref('');
const page = ref(1);
const total = ref(0);
const meta = ref({});
const assignees = ref([]);
const actionState = ref(null);
const detailState = ref(null);
const silenceOpen = ref(false);
const silencePresetArea = ref('');
const silenceBaseDate = ref('');
const rulesOpen = ref(false);
const sweeping = ref(false);
const selectedNos = ref([]);
const batchState = ref(null);
let flashTimer = null;

const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));
const selectableRows = computed(() => alarms.value.filter(selectable));
const selectedRows = computed(() => alarms.value.filter((a) => selectedNos.value.includes(ticketOf(a).ticketNo)));
const allSelectableChecked = computed(() => selectableRows.value.length > 0
  && selectableRows.value.every((a) => selectedNos.value.includes(ticketOf(a).ticketNo)));
const canBatchConfirm = computed(() => selectedRows.value.some((a) => ticketOf(a).actions?.confirm));
const canBatchClose = computed(() => selectedRows.value.some((a) => ticketOf(a).actions?.close));

function hasPerm(permission) {
  const list = meta.value.permissions || [];
  return list.includes(permission) || hasPermission(permission);
}

const canSilence = computed(() => hasPerm('warning:silence'));
const canRules = computed(() => hasPerm('warning:config'));
const canSweep = computed(() => hasPerm('warning:dispatch') || hasPermission('ops:execute'));

function ticketOf(row) {
  return row?.warningTicket || { available: false, reason: t('未纳入闭环') };
}

function evidenceJumpFor(row) {
  return evidenceJump(t, ticketOf(row));
}

function goEvidence(row) {
  const jump = evidenceJumpFor(row);
  if (!jump) return;
  router.push({ path: jump.path, query: jump.query });
}

function selectable(row) {
  const wt = ticketOf(row);
  return Boolean(wt.available && wt.ticketNo && (wt.actions?.confirm || wt.actions?.close));
}

function clearSelection() {
  selectedNos.value = [];
}

function toggleSelect(row) {
  const no = ticketOf(row).ticketNo;
  if (!no) return;
  if (selectedNos.value.includes(no)) selectedNos.value = selectedNos.value.filter((x) => x !== no);
  else selectedNos.value = [...selectedNos.value, no];
}

function toggleAll() {
  if (allSelectableChecked.value) selectedNos.value = [];
  else selectedNos.value = selectableRows.value.map((a) => ticketOf(a).ticketNo);
}

function openBatch(mode) {
  const field = mode === 'close' ? 'close' : 'confirm';
  const tickets = selectedRows.value
    .filter((a) => ticketOf(a).actions?.[field])
    .map((a) => ticketOf(a));
  if (!tickets.length) return;
  batchState.value = { mode, tickets };
}

async function onBatchDone({ message } = {}) {
  batchState.value = null;
  clearSelection();
  if (message) flash(message);
  await load();
}

function statusTag(status) {
  return {
    待处理: 'tag-yellow',
    处理中: 'tag-blue',
    已派单: 'tag-blue',
    已闭环: 'tag-green',
  }[status] || 'tag-gray';
}

function notifyText(ticket) {
  const s = ticket?.notificationSummary;
  if (!s || !s.total || !s.latest) return '';
  const latest = s.latest;
  const parts = [latest.eventLabel, latest.channelLabel, latest.statusLabel].filter(Boolean);
  let text = t('通知：{v}', { v: parts.join(' · ') });
  if (s.failed) text += ` · ${t('失败/待处理 {n}', { n: s.failed })}`;
  return text;
}

function notifyTitle(ticket) {
  const s = ticket?.notificationSummary;
  if (!s || !s.latest) return '';
  return s.latest.lastError || '';
}

function flash(message) {
  msg.value = message;
  if (flashTimer) clearTimeout(flashTimer);
  flashTimer = setTimeout(() => { msg.value = ''; flashTimer = null; }, 5000);
}

const show = (a) => emit('show-alarm', a);

async function load() {
  loading.value = true;
  err.value = '';
  try {
    const rows = await getAlarms({
      pool: 'inspect',
      kind: 'inspect',
      inspect_kind: PAINT_ALARM_KINDS_CSV,
      days: 0,
      with_warning: 1,
      page: page.value,
      page_size: pageSize,
      ...(filter.value !== '全部' ? { level: filter.value } : {}),
      ...(keyword.value ? { keyword: keyword.value } : {}),
    });
    const pm = pageMeta(rows);
    alarms.value = rows || [];
    total.value = pm?.total ?? alarms.value.length;
  } catch (e) {
    alarms.value = [];
    total.value = 0;
    err.value = t('接口调用失败：') + errMsg(e);
  } finally {
    loading.value = false;
  }
}

async function loadMeta() {
  try {
    meta.value = await getWarningMeta('paint');
  } catch (e) {
    meta.value = {};
  }
}

async function loadAssignees() {
  try {
    assignees.value = (await getWarningAssignees('paint')) || [];
  } catch (e) {
    assignees.value = [];
  }
}

async function reloadAll() {
  await Promise.all([loadMeta(), loadAssignees()]);
  await load();
}

function applyFilters() {
  page.value = 1;
  clearSelection();
  load();
}

function resetFilters() {
  keyword.value = '';
  filter.value = '全部';
  page.value = 1;
  clearSelection();
  load();
}

function onPage(next) {
  page.value = next;
  clearSelection();
  load();
}

async function openAction(mode, row) {
  const ticketSummary = ticketOf(row);
  if (!ticketSummary.available || !ticketSummary.ticketNo) return;
  let ticket = ticketSummary;
  try {
    const fresh = await getWarningTicket(ticketSummary.ticketNo, 'paint');
    if (fresh) ticket = { ...ticketSummary, ...fresh };
  } catch (e) {
    // 列表摘要已有 version/actions，仍允许弹窗尝试，服务端会再次校验
  }
  actionState.value = { mode, ticket, alarm: row };
}

async function onActionDone({ message } = {}) {
  actionState.value = null;
  clearSelection();
  if (message) flash(message);
  await load();
}

async function onActionStale() {
  actionState.value = null;
  clearSelection();
  flash(t('工单状态已更新，已刷新列表，请重新操作'));
  await load();
}

async function openDetail(row) {
  const ticketSummary = ticketOf(row);
  if (!ticketSummary.available || !ticketSummary.ticketNo) return;
  detailState.value = { ticketNo: ticketSummary.ticketNo, alarm: row };
}

function openSilence(row = null) {
  const base = row?.time ? String(row.time).slice(0, 10)
    : (alarms.value[0]?.time ? String(alarms.value[0].time).slice(0, 10)
      : new Date().toISOString().slice(0, 10));
  silencePresetArea.value = row ? (ticketOf(row).areaName || '') : '';
  silenceBaseDate.value = base;
  silenceOpen.value = true;
}

async function runSweep() {
  sweeping.value = true;
  try {
    const res = await sweepWarningTickets('paint');
    flash(t('超时扫描完成：扫描 {a} 条，自动退回 {b} 条', {
      a: res?.scanned || 0, b: res?.returned || 0,
    }));
    await load();
  } catch (e) {
    flash(errMsg(e));
  } finally {
    sweeping.value = false;
  }
}

onMounted(() => {
  reloadAll();
});

onBeforeUnmount(() => {
  if (flashTimer) clearTimeout(flashTimer);
});
</script>

<style scoped>
.alarm-msg {
  padding: 10px 14px; border-radius: var(--r-sm);
  background: var(--c-success-bg); color: var(--c-success); font-size: var(--fs-body);
}
.alarm-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.alarm-head__actions { display: flex; gap: 7px; align-items: center; }
.alarm-batch {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  margin: 10px 0; padding: 9px 11px; border-radius: var(--r-md);
  background: var(--c-primary-05); border: 1px solid var(--c-primary-20);
  font-size: var(--fs-sm);
}
.alarm-check { width: 36px; text-align: center; }
.alarm-table-wrap { overflow-x: auto; }
.alarm-title { font-size: var(--fs-body); line-height: var(--lh-body); color: var(--c-text-1); }
.alarm-sub { color: var(--c-text-3); font-size: var(--fs-aux); }
.alarm-sub--warn { color: var(--c-warning); }
.alarm-table td { vertical-align: middle; }
.alarm-table .alarm-actions { white-space: nowrap; }
.alarm-table .alarm-actions .btn { margin-right: 6px; margin-bottom: 4px; }
.alarm-evidence-btn { border-color: var(--c-primary); color: var(--c-primary); background: var(--c-primary-05); font-weight: 700; }
.alarm-evidence-btn:hover { background: var(--c-primary-10); }
.alarm-ticket-link {
  border: none; background: transparent; padding: 0; cursor: pointer;
  color: var(--c-primary); font-family: var(--font-num); font-weight: 700;
  font-size: var(--fs-body); text-decoration: underline; text-underline-offset: 2px;
}
.alarm-ticket-status { margin-left: 6px; }
.alarm-owner { margin-top: 4px; font-size: var(--fs-xs); color: var(--c-text-2); }
.alarm-owner--dim { color: var(--c-text-3); }
.alarm-notify-mini { margin-top: 4px; font-size: var(--fs-xs); color: var(--c-text-3); }
.alarm-due { font-size: var(--fs-sm); font-weight: 600; color: var(--c-text-1); }
.alarm-due.is-over { color: var(--c-danger); }
.alarm-row-closed { opacity: 0.78; }
.alarm-row-muted { background: var(--c-bg-fill); }
</style>
