<template>
  <div class="layout">
    <div class="sidebar-mask" :class="{ show: sidebarOpen }" @click="sidebarOpen = false"></div>
    <aside class="sidebar" :class="{ open: sidebarOpen }">
      <div class="brand">
        <div class="brand-logo">JAC</div>
        <div>
          <div class="brand-name">{{ t('app.name') }}</div>
          <div class="brand-sub">{{ t('app.sub') }}</div>
        </div>
      </div>
      <nav class="menu" :aria-label="t('common.menuAria')">
        <div class="menu-item" v-for="m in MENU" :key="m.id">
          <div class="menu-title" :class="{ active: view === m.id && !m.children }" @click="clickMenu(m)"
               role="button" tabindex="0" @keyup.enter="clickMenu(m)">
            <span class="menu-icon">{{ m.icon }}</span><span class="menu-label">{{ t(m.titleKey) }}</span>
            <span v-if="m.children" class="menu-arrow" :class="{ open: openMenus.has(m.id) }">▶</span>
          </div>
          <div class="submenu" v-if="m.children && openMenus.has(m.id)">
            <div class="submenu-item" v-for="c in m.children" :key="c.id"
                 :class="{ active: view === m.id && sub === c.id }" @click="clickSub(m, c)"
                 role="button" tabindex="0" @keyup.enter="clickSub(m, c)">
              <span class="dot"></span>{{ t(c.titleKey) }}
            </div>
          </div>
        </div>
      </nav>
    </aside>

    <div class="main">
      <header class="topbar">
        <button class="menu-toggle" @click="sidebarOpen = true" :aria-label="t('common.openMenu')">☰</button>
        <!-- 顶栏只放面包屑；页面大标题下沉到内容区左上角（规范 03 / 04） -->
        <div class="crumb" aria-hidden="true">
          <span>{{ t('app.name') }}</span><b> / </b><span>{{ t(TITLES[view]) }}</span><template v-if="sub"><b> / </b><span>{{ t(SUB_TITLES[sub]) }}</span></template>
        </div>
        <div class="topbar-spacer"></div>
        <LangSwitch />
        <div class="topbar-clock">{{ clock }}</div>
        <button class="alarm-bell" @click="openAlarmCenter" :aria-label="t('menu.alarm')" :title="badgeTitle">
          ⚠<span class="alarm-badge">{{ alarmCount }}</span>
        </button>
      </header>
      <main class="content">
        <div class="page-head">
          <div class="page-title">{{ t(TITLES[view]) }}<small v-if="sub">{{ t(SUB_TITLES[sub]) }}</small></div>
        </div>
        <!-- 视图通过 show-alarm 事件把告警对象冒泡到根组件，由 AlarmModal 统一展示 -->
        <router-view @show-alarm="showAlarm" />
      </main>
    </div>

    <AlarmModal v-if="curAlarm" :alarm="curAlarm" @close="curAlarm = null" />
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { MENU, TITLES, SUB_TITLES } from '@/config/menu';
import { getAlarms, getInspectStats } from '@/api';
import AlarmModal from '@/components/AlarmModal.vue';
import LangSwitch from '@/components/LangSwitch.vue';
import { useLocale } from '@/i18n';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const openMenus = ref(new Set(['spc']));
const curAlarm = ref(null);
const sidebarOpen = ref(false);
const clock = ref('');
const alarms = ref([]);
/** 巡检告警池里「待处理」的数量（后端 /inspect/stats.pending） */
const inspectPending = ref(0);
let badgeTimer = null;

/** 当前一级/二级视图由路由推导，菜单高亮与标题随之联动 */
const view = computed(() => route.path.split('/')[1] || 'overview');
const sub = computed(() => route.path.split('/')[2] || '');

const redCount = computed(() => alarms.value.filter((a) => a.level !== '预警').length);
/** 宫格角标 = 报警中心非预警提醒 + 巡检待处理告警，两者都算“等人看的事” */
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

function clickMenu(m) {
  if (m.children) {
    const s = new Set(openMenus.value);
    s.has(m.id) ? s.delete(m.id) : s.add(m.id);
    openMenus.value = s;
  }
  sidebarOpen.value = false;
  router.push('/' + m.id); // 带子页的走 redirect 到第一个子页
}
function clickSub(m, c) {
  sidebarOpen.value = false;
  router.push('/' + m.id + '/' + c.id);
}
function openAlarmCenter() { router.push('/alarm'); }
function showAlarm(a) { curAlarm.value = a; }

// 路由变化时自动展开所属一级菜单
watch(view, (v) => {
  const m = MENU.find((x) => x.id === v);
  if (m && m.children && !openMenus.value.has(v)) {
    const s = new Set(openMenus.value);
    s.add(v);
    openMenus.value = s;
  }
}, { immediate: true });

onMounted(async () => {
  tick();
  setInterval(tick, 1000);
  await loadBadge();
  // 例行化巡检默认每 5 分钟一轮：角标必须跟着刷新，不能只在首屏拉一次
  badgeTimer = setInterval(loadBadge, 15000);
});

onUnmounted(() => { if (badgeTimer) clearInterval(badgeTimer); });

async function loadBadge() {
  // 两个数据源互不影响：一个挂了不要让另一个也清零
  try {
    alarms.value = await getAlarms();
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
