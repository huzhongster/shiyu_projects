<template>
  <div class="lv">
    <!-- ── 子应用态：一个头部 + 一个子应用 ────────────────────────── -->
    <template v-if="sub">
      <header class="lv-head">
        <el-button text class="lv-head__back" @click="back">
          <el-icon><ArrowLeft /></el-icon>
          <span class="lv-head__back-t">{{ t('实时应用') }}</span>
        </el-button>

        <h2 class="lv-head__title">{{ subTitle }}</h2>

        <el-radio-group v-model="windowMin" size="small" @change="onWindowChange">
          <el-radio-button v-for="m in WINDOW_MINUTES" :key="m" :value="m">
            {{ t(WINDOW_LABEL[m]) }}
          </el-radio-button>
        </el-radio-group>

        <LiveStatusChip
          class="lv-head__chip"
          :anchor="anchor"
          :tick-count="tickCount"
          :interval-ms="intervalMs"
          :paused="paused"
          :error="error"
          :loading="loading"
          :last-ok-at="lastOkAt"
          @refresh="refresh"
          @interval="setInterval"
          @pause="togglePause"
        />
      </header>

      <el-alert
        v-if="staleBanner"
        class="lv-banner"
        type="warning"
        :closable="false"
        show-icon
        :title="staleBanner"
      />

      <div class="lv-body">
        <component :is="currentApp" :snapshot="data" :loading="loading" :window-min="windowMin" />
      </div>
    </template>

    <!-- ── 入口态：4 个实时应用 ────────────────────────────────── -->
    <div v-else class="lv-home">
      <section class="lv-hero">
        <div class="lv-hero__l">
          <h2 class="lv-hero__title">{{ t('产线实时') }}</h2>
          <p class="lv-hero__sub">{{ heroSub }}</p>
        </div>
        <div class="lv-hero__stats">
          <div v-for="s in heroStats" :key="s.key" class="lv-hero__stat">
            <span class="lv-hero__k">{{ s.label }}</span>
            <b class="lv-hero__v">{{ s.value }}</b>
          </div>
        </div>
      </section>

      <el-alert
        v-if="staleBanner"
        class="lv-banner"
        type="warning"
        :closable="false"
        show-icon
        :title="staleBanner"
      />

      <HxErrorState v-if="error && !data" :error="error" @retry="refresh" />

      <section class="lv-grid">
        <button
          v-for="app in APPS"
          :key="app.id"
          type="button"
          class="lv-card"
          @click="open(app.id)"
        >
          <span class="lv-card__ico" aria-hidden="true">{{ app.icon }}</span>
          <span class="lv-card__body">
            <b class="lv-card__title">{{ t(app.titleKey) }}</b>
            <span class="lv-card__desc">{{ t(app.descKey) }}</span>
          </span>
          <span class="lv-card__go">→</span>
        </button>
      </section>

      <LiveStatusChip
        :anchor="anchor"
        :tick-count="tickCount"
        :interval-ms="intervalMs"
        :paused="paused"
        :error="error"
        :loading="loading"
        :last-ok-at="lastOkAt"
        @refresh="refresh"
        @interval="setInterval"
        @pause="togglePause"
      />
    </div>
  </div>
</template>

<script setup>
/**
 * `/live` —— 产线实时（一级入口）。
 *
 * ## 结构：入口态 + 4 个子应用
 *
 * 跟长城 `realtimedata` 一样是「先选应用，再进应用」：`/live` 给 4 张卡，
 * `/live/:sub` 才真正看数据。子应用用 `defineAsyncComponent` 懒加载 —— 设备表
 * 和事件流各有自己的排序/筛选逻辑，首屏不该带上。
 *
 * ## 快照只有一个、且在这个壳里取
 *
 * 子应用拿到的是**同一个 `snapshot` 对象**：KPI、工位、设备、事件、趋势来自
 * 后端同一次取数、同一个窗口，所以「KPI 说 35 道工序，工位卡加起来也是 35」
 * 一定成立。如果每个子应用各自去拉，切一次应用就会出现两套时间差。
 *
 * ## 轮询
 *
 * `useLivePoll` 负责单飞 / 竞态 / 切后台暂停 / 卸载清理（见该文件注释）。
 * 数据是冻结的时候，界面上唯一能看出「还在刷」的就是 `tickCount`。
 */
import { computed, defineAsyncComponent, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ArrowLeft } from '@element-plus/icons-vue';
import { useLocale } from '@/i18n';
import { useLivePoll } from '@/composables/useLivePoll';
import { getLiveSnapshot, WINDOW_MINUTES, WINDOW_LABEL, DEFAULT_WINDOW_MIN } from '@/api/live';
import { fmtAge, fmtStamp, fmtRate } from '@/utils/liveFormat';
import LiveStatusChip from '@/components/live/LiveStatusChip.vue';
import HxErrorState from '@/components/ui/HxErrorState.vue';

const Board = defineAsyncComponent(() => import('./Board.vue'));
const Stations = defineAsyncComponent(() => import('./Stations.vue'));
const Equipment = defineAsyncComponent(() => import('./Equipment.vue'));
const Events = defineAsyncComponent(() => import('./Events.vue'));

const APPS = [
  {
    id: 'board',
    icon: '▤',
    titleKey: '实时看板',
    descKey: '一屏看全：KPI、12 个工位、分桶趋势与最新事件',
    c: Board,
  },
  {
    id: 'stations',
    icon: '▥',
    titleKey: '工位状态',
    descKey: '12 个工位逐一看：工序、NG、节拍、过站、名下设备',
    c: Stations,
  },
  {
    id: 'equipment',
    icon: '⚙',
    titleKey: '设备状态',
    descKey: '24 台设备的在线/离线、自动/手动与所属工位',
    c: Equipment,
  },
  {
    id: 'events',
    icon: '≡',
    titleKey: '事件流',
    descKey: '工序完成、NG 判定与按键呼叫合并成一条时间线',
    c: Events,
  },
];

const APP_MAP = Object.fromEntries(APPS.map((a) => [a.id, a]));

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const sub = computed(() => {
  const s = route.params.sub;
  return APP_MAP[s] ? s : '';
});

const subTitle = computed(() => (sub.value ? t(APP_MAP[sub.value].titleKey) : ''));
const currentApp = computed(() => (sub.value ? APP_MAP[sub.value].c : null));

/* ── 窗口档位（跨会话记住） ─────────────────────────────────── */
const WINDOW_KEY = 'hx.live.window';
const readWindow = () => {
  try {
    const v = Number(window.localStorage.getItem(WINDOW_KEY));
    return WINDOW_MINUTES.includes(v) ? v : DEFAULT_WINDOW_MIN;
  } catch {
    return DEFAULT_WINDOW_MIN;
  }
};
const windowMin = ref(readWindow());

const onWindowChange = (v) => {
  try {
    window.localStorage.setItem(WINDOW_KEY, String(v));
  } catch {
    /* 隐私模式忽略 */
  }
  refresh();
};

/* ── 轮询 ───────────────────────────────────────────────────── */
const { data, error, loading, lastOkAt, tickCount, intervalMs, paused, refresh, pause, resume, setInterval } =
  useLivePoll(({ signal }) => getLiveSnapshot({ windowMin: windowMin.value, signal }));

const togglePause = () => (paused.value ? resume() : pause());

const anchor = computed(() => (data.value && data.value.anchor) || {});

const staleBanner = computed(() => {
  const a = anchor.value;
  if (!a.is_stale) return '';
  return t(
    '业务数据比数据库时钟落后 {age}（数据时刻 {at}）。这是演示库的冻结数据，锚点已按「5 张表最新业务时间」自动对齐；页面每 {s} 秒仍会重新取数一次。',
    { age: fmtAge(a.data_lag_seconds), at: fmtStamp(a.at, { withSeconds: true }), s: Math.round(intervalMs.value / 1000) }
  );
});

const heroSub = computed(() =>
  t('锚点取 5 张表最新业务时间的最大值，窗口内做统计：工位、设备、事件、趋势全部来自同一次取数。每 3~30 秒可调。')
);

const heroStats = computed(() => {
  const d = data.value || {};
  const k = d.kpis || {};
  return [
    { key: 'at', label: t('数据时刻'), value: fmtStamp((d.anchor || {}).at) },
    { key: 'stations', label: t('工位'), value: k.stations_total == null ? '—' : k.stations_total },
    { key: 'devices', label: t('设备'), value: k.devices_total == null ? '—' : k.devices_total },
    {
      key: 'ng',
      label: t('工序 NG 率'),
      value: fmtRate(k.ng_rate),
    },
  ];
});

const open = (id) => router.push(`/live/${id}`);
const back = () => router.push('/live');
</script>

<style scoped>
.lv {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
}

/* ── 子应用态 ─────────────────────────────────────────────── */
.lv-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 16px;
  padding: 10px 12px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.lv-head__back {
  padding: 0 4px;
  color: var(--c-text-2);
}

.lv-head__back-t {
  margin-left: 2px;
}

.lv-head__title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--text-title);
}

.lv-head__chip {
  flex: 1 1 26rem;
  min-width: 18rem;
}

.lv-banner {
  border-radius: var(--r-md);
}

.lv-body {
  min-height: 0;
}

/* ── 入口态 ───────────────────────────────────────────────── */
.lv-home {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.lv-hero {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px 24px;
  padding: 16px 18px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.lv-hero__title {
  margin: 0 0 4px;
  font-size: 17px;
  font-weight: 600;
  color: var(--text-title);
}

.lv-hero__sub {
  margin: 0;
  max-width: 46rem;
  font-size: 12px;
  line-height: 1.6;
  color: var(--c-text-2);
}

.lv-hero__stats {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 26px;
}

.lv-hero__stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.lv-hero__k {
  font-size: 12px;
  color: var(--c-text-3);
}

.lv-hero__v {
  font-size: 17px;
  font-weight: 600;
  color: var(--text-title);
  font-variant-numeric: tabular-nums;
}

.lv-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 12px;
}

.lv-card {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 16px;
  font: inherit;
  text-align: left;
  color: inherit;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, transform 0.15s ease;
}

.lv-card:hover,
.lv-card:focus-visible {
  border-color: var(--c-primary);
  box-shadow: 0 2px 12px rgba(15, 23, 42, 0.07);
  outline: none;
}

.lv-card__ico {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  flex: 0 0 auto;
  font-size: 20px;
  color: var(--c-primary);
  background: var(--c-primary-050);
  border-radius: var(--r-md);
}

.lv-card__body {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.lv-card__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-title);
}

.lv-card__desc {
  font-size: 12px;
  line-height: 1.5;
  color: var(--c-text-2);
}

.lv-card__go {
  margin-left: auto;
  color: var(--c-text-3);
}
</style>
