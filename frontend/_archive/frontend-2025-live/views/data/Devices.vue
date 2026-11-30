<template>
  <StationDetailPanel
    v-if="code"
    :key="code"
    :code="code"
    :window-min="windowMin"
    @back="closeDetail"
  />

  <div v-else class="dv">
    <section class="dv-hero">
      <div class="dv-hero__l">
        <h2 class="dv-hero__title">{{ t('工位与设备') }}</h2>
        <p class="dv-hero__sub">
          {{
            t('数据底座里的实物视角：Pack_RouteProcessLifeCycle 的工序、Pack_StationCrossInfo 的过站、Pack_EquipmentStatus 的设备状态按工位对齐。点任意工位进详情。')
          }}
        </p>
      </div>
      <div class="dv-hero__stats">
        <div v-for="s in heroStats" :key="s.key" class="dv-hero__stat">
          <span class="dv-hero__k">{{ s.label }}</span>
          <b class="dv-hero__v">{{ s.value }}</b>
        </div>
      </div>
    </section>

    <div class="dv-toolbar">
      <el-input v-model="keyword" class="dv-toolbar__search" :placeholder="t('搜索工位 / 设备编号')" clearable />
      <el-radio-group v-model="view" size="small">
        <el-radio-button value="cards">{{ t('卡片') }}</el-radio-button>
        <el-radio-button value="table">{{ t('表格') }}</el-radio-button>
      </el-radio-group>
      <span class="dv-toolbar__hit">{{ t('命中 {n} / {total}', { n: matched.length, total: stations.length }) }}</span>
      <el-button text @click="reset">{{ t('重置') }}</el-button>
      <span class="dv-toolbar__chip mono">{{ t('数据时刻') }} {{ fmtStamp(anchor.at, { withSeconds: true }) }}</span>
      <el-button size="small" :loading="loading" @click="refresh">{{ t('刷新') }}</el-button>
    </div>

    <HxErrorState v-if="error && !snapshot" :error="error" @retry="refresh" />

    <template v-if="view === 'cards'">
      <div v-if="matched.length" class="dv-grid">
        <StationCard v-for="s in matched" :key="s.code" :station="s" @open="openStation" />
      </div>
      <HxEmpty v-else icon="search" :text="t('没有匹配的工位')" :desc="t('清空搜索框再看。')" />
    </template>

    <section v-else class="panel">
      <div class="panel-title">
        {{ t('工位清单') }}
        <span class="dv-sub">{{ t('按工序条数倒序；点工位号进详情') }}</span>
      </div>
      <table v-if="matched.length" class="tbl">
        <thead>
          <tr>
            <th>{{ t('工位') }}</th>
            <th>{{ t('状态') }}</th>
            <th class="is-num">{{ t('工序') }}</th>
            <th class="is-num">{{ t('NG') }}</th>
            <th class="is-num">{{ t('NG 率') }}</th>
            <th class="is-num">{{ t('平均节拍') }}</th>
            <th class="is-num">{{ t('P90 节拍') }}</th>
            <th class="is-num">{{ t('过站') }}</th>
            <th class="is-num">{{ t('设备 / 离线') }}</th>
            <th>{{ t('最近过站') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="s in matched" :key="s.code">
            <td>
              <button type="button" class="dv-link mono" @click="openStation(s)">{{ s.code }}</button>
            </td>
            <td>
              <span class="tag" :class="levelTag(s.level)">{{ levelLabel(s.level) }}</span>
            </td>
            <td class="is-num">{{ s.steps }}</td>
            <td class="is-num" :class="{ 'dv-bad': s.ng > 0 }">{{ s.ng }}</td>
            <td class="is-num">{{ fmtRate(s.ng_rate) }}</td>
            <td class="is-num">{{ fmtSec(s.avg_cycle_s) }}</td>
            <td class="is-num">{{ fmtSec(s.p90_cycle_s) }}</td>
            <td class="is-num">{{ s.crossings }}</td>
            <td class="is-num">
              {{ s.devices }}
              <span v-if="s.devices_offline" class="tag tag-red">{{ t('离线 {n}', { n: s.devices_offline }) }}</span>
            </td>
            <td class="mono dv-muted">{{ s.last_cross_at ? fmtStamp(s.last_cross_at) : '—' }}</td>
          </tr>
        </tbody>
      </table>
      <HxEmpty v-else icon="search" :text="t('没有匹配的工位')" :desc="t('清空搜索框再看。')" />
    </section>

    <p class="dv-foot">
      {{
        t('口径：同一窗口内的一次取数（/api/v1/live/snapshot，parts=kpis,stations,devices），工位数与设备数与实时看板完全一致；工位「状态」按窗口内日均工序量分档（无设备=离线、无工序=空闲、<3 道/天=偏闲、≥10 道/天=繁忙）。')
      }}
    </p>
  </div>
</template>

<script setup>
/**
 * 数据底座 · 工位设备。
 *
 * 布置参考长城「数据底座详情页」：上面一条 hero 概览 → 工具栏 → 卡片/表格网格 →
 * 点进去是同一页内的详情态（不改路由前缀）。和 `/live/stations` 的区别是**视角**：
 * 那边是「现在什么情况」，这边是「底座里有哪些实物、分别挂在哪些表上」，
 * 所以多一个表格视图方便扫读，详情面板则完全复用。
 */
import { computed, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useLocale } from '@/i18n';
import { useLivePoll } from '@/composables/useLivePoll';
import { getLiveSnapshot } from '@/api/live';
import { fmtRate, fmtSec, fmtStamp, LEVEL_LABEL, LEVEL_TAG } from '@/utils/liveFormat';
import HxEmpty from '@/components/ui/HxEmpty.vue';
import HxErrorState from '@/components/ui/HxErrorState.vue';
import StationCard from '@/components/live/StationCard.vue';
import StationDetailPanel from '@/components/live/StationDetailPanel.vue';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const keyword = ref('');
const view = ref('cards');
const windowMin = 1440;

const { data, error, loading, refresh } = useLivePoll(
  // kpis 必须一起要：顶部四个数字来自它，而服务端只在 parts 含 kpis 时回传这一段。
  ({ signal }) => getLiveSnapshot({ windowMin, parts: ['kpis', 'stations', 'devices'], signal }),
  { intervalMs: 10000 }
);

const snapshot = computed(() => data.value);
const anchor = computed(() => (data.value && data.value.anchor) || {});
const stations = computed(() => (data.value && data.value.stations) || []);
const devices = computed(() => (data.value && data.value.devices) || []);

const code = computed(() => {
  const c = route.query.code;
  return typeof c === 'string' && c ? c.toUpperCase() : '';
});

const matched = computed(() => {
  const kw = keyword.value.trim().toUpperCase();
  const list = stations.value.filter((s) => {
    if (!kw) return true;
    if (String(s.code || '').toUpperCase().includes(kw)) return true;
    return devices.value.some(
      (d) =>
        String(d.station || '').toUpperCase() === String(s.code || '').toUpperCase() &&
        String(d.code || '').toUpperCase().includes(kw)
    );
  });
  return list.slice().sort((a, b) => b.steps - a.steps || String(a.code).localeCompare(String(b.code)));
});

const heroStats = computed(() => {
  const k = (data.value && data.value.kpis) || {};
  return [
    { key: 'stations', label: t('工位'), value: k.stations_total == null ? '—' : k.stations_total },
    { key: 'devices', label: t('设备'), value: k.devices_total == null ? '—' : k.devices_total },
    { key: 'offline', label: t('离线设备'), value: k.devices_offline == null ? '—' : k.devices_offline },
    { key: 'steps', label: t('窗口内工序'), value: k.steps == null ? '—' : k.steps },
  ];
});

const levelLabel = (lv) => t(LEVEL_LABEL[lv] || LEVEL_LABEL.idle);
const levelTag = (lv) => LEVEL_TAG[lv] || LEVEL_TAG.idle;

const reset = () => {
  keyword.value = '';
};

const openStation = (station) => router.push({ path: route.path, query: { code: station.code } });
const closeDetail = () => router.push({ path: route.path });
</script>

<style scoped>
.dv {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.dv-hero {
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

.dv-hero__title {
  margin: 0 0 4px;
  font-size: 17px;
  font-weight: 600;
  color: var(--text-title);
}

.dv-hero__sub {
  margin: 0;
  max-width: 48rem;
  font-size: 12px;
  line-height: 1.6;
  color: var(--c-text-2);
}

.dv-hero__stats {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 26px;
}

.dv-hero__stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.dv-hero__k {
  font-size: 12px;
  color: var(--c-text-3);
}

.dv-hero__v {
  font-size: 17px;
  font-weight: 600;
  color: var(--text-title);
  font-variant-numeric: tabular-nums;
}

.dv-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  padding: 10px 12px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.dv-toolbar__search {
  width: 20rem;
  max-width: 100%;
}

.dv-toolbar__hit {
  font-size: 12px;
  color: var(--c-text-2);
}

.dv-toolbar__chip {
  margin-left: auto;
  font-size: 12px;
  color: var(--c-text-2);
}

.dv-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(196px, 1fr));
  gap: 10px;
}

.dv-sub {
  margin-left: 8px;
  font-size: 12px;
  font-weight: 400;
  color: var(--c-text-3);
}

.dv-muted {
  color: var(--c-text-3);
}

.dv-bad {
  color: var(--c-danger);
  font-weight: 600;
}

.dv-link {
  padding: 0;
  font: inherit;
  color: var(--c-primary);
  background: none;
  border: none;
  cursor: pointer;
}

.dv-link:hover {
  text-decoration: underline;
}

.is-num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.dv-foot {
  margin: 0;
  padding: 10px 12px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--c-text-2);
  background: var(--c-bg-fill);
  border-radius: var(--r-md);
}
</style>
