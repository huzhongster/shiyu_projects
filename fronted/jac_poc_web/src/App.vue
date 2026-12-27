<template>
  <router-view v-if="isPublicRoute" />
  <template v-else>
    <AppShell
      :view="view"
      :sub="sub"
      :title="pageTitle"
      :subtitle="pageSubtitle"
      :breadcrumbs="breadcrumbs"
      :hide-page-header="hidePageHeader"
      :flush="isQa"
      :clock="clock"
      :alarm-count="alarmCount"
      :badge-title="badgeTitle"
      @open-alarm="openAlarmCenter"
    >
      <router-view @show-alarm="showAlarm" />
    </AppShell>

    <AlarmModal v-if="curAlarm" :alarm="curAlarm" @close="curAlarm = null" />
    <IdleWarningModal />
  </template>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { TITLES, SUB_TITLES } from '@/config/menu';
import { buildBreadcrumbs } from '@/config/breadcrumb';
import { PAINT_ALARM_KINDS_CSV } from '@/config/alarmScope';
import { getAlarms, getInspectStats } from '@/api';
import AlarmModal from '@/components/AlarmModal.vue';
import IdleWarningModal from '@/components/IdleWarningModal.vue';
import AppShell from '@/components/layout/AppShell.vue';
import { useLocale } from '@/i18n';
import { isAuthenticated } from '@/store/auth';
import { startIdleWatch, stopIdleWatch } from '@/auth/idle';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const curAlarm = ref(null);
const clock = ref('');
const alarms = ref([]);
const inspectPending = ref(0);
let badgeTimer = null;
let clockTimer = null;
const isPublicRoute = computed(() => route.meta.public === true);

const view = computed(() => route.path.split('/')[1] || 'overview');
const sub = computed(() => {
  const seg = route.path.split('/')[2] || '';
  return seg && SUB_TITLES[seg] ? seg : '';
});
const isQa = computed(() => view.value === 'qa' || (view.value === 'maintenance' && sub.value === 'qa'));
const hidePageHeader = computed(() => view.value === 'overview' || isQa.value);
const pageTitle = computed(() => t(TITLES[view.value] || 'app.name'));
const pageSubtitle = computed(() => (sub.value ? t(SUB_TITLES[sub.value]) : ''));
const breadcrumbs = computed(() => buildBreadcrumbs({ view: view.value, sub: sub.value }));

const redCount = computed(() => alarms.value.filter((a) => a.level !== '预警').length);
const alarmCount = computed(() => redCount.value + inspectPending.value);
const badgeTitle = computed(() =>
  t('报警中心 {red} 条 · 巡检待处理 {pending} 条（每 15 秒自动刷新）', {
    red: redCount.value,
    pending: inspectPending.value,
  }));

function tick() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  clock.value =
    d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' +
    p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
}

function openAlarmCenter() {
  router.push('/alarm');
}
function showAlarm(a) {
  curAlarm.value = a;
}

// 顶层 AlarmModal 不属于任何页面；路由切换时关闭，避免弹窗跨页残留。
watch(() => route.fullPath, () => { curAlarm.value = null; });

function stopTimers() {
  if (clockTimer) { clearInterval(clockTimer); clockTimer = null; }
  if (badgeTimer) { clearInterval(badgeTimer); badgeTimer = null; }
}

watch(isPublicRoute, async (isPublic) => {
  stopTimers();
  if (isPublic) {
    stopIdleWatch();
    curAlarm.value = null;
    return;
  }
  tick();
  clockTimer = setInterval(tick, 1000);
  startIdleWatch();
  await loadBadge();
  if (!isPublicRoute.value) badgeTimer = setInterval(loadBadge, 15000);
}, { immediate: true });

watch(() => isAuthenticated(), (ok) => {
  if (ok && !isPublicRoute.value) startIdleWatch();
  else stopIdleWatch();
}, { immediate: true });

onMounted(() => {
  if (!isPublicRoute.value) tick();
});

onUnmounted(() => {
  stopTimers();
  stopIdleWatch();
});

async function loadBadge() {
  if (!isAuthenticated()) return;
  try {
    alarms.value = await getAlarms({
      pool: 'inspect',
      kind: 'inspect',
      inspect_kind: PAINT_ALARM_KINDS_CSV,
      days: 0,
    });
  } catch (e) {
    console.error(t('报警数据加载失败：'), e);
    alarms.value = [];
  }
  try {
    const s = await getInspectStats();
    inspectPending.value = Number(s?.pending) || 0;
  } catch (e) {
    console.error(t('巡检告警统计加载失败：'), e);
    inspectPending.value = 0;
  }
}
</script>
