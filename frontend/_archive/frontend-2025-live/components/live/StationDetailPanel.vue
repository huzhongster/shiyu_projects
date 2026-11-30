<template>
  <div class="sdd">
    <header class="sdd-head">
      <el-button text class="sdd-head__back" @click="$emit('back')">
        <el-icon><ArrowLeft /></el-icon>{{ t('返回工位列表') }}
      </el-button>
      <b class="sdd-head__code mono">{{ code }}</b>
      <span v-if="station.level" class="tag" :class="levelTag">{{ levelLabel }}</span>
      <span class="sdd-head__win">{{ t('窗口') }}：{{ t(windowLabel) }}</span>
      <span class="sdd-head__tick mono">{{ t('第 {n} 次刷新', { n: tickCount }) }}</span>
      <el-button size="small" :loading="loading" @click="refresh">{{ t('刷新') }}</el-button>
    </header>

    <HxErrorState v-if="error && !data" :error="error" @retry="refresh" />
    <el-alert
      v-if="staleText"
      class="sdd-alert"
      type="warning"
      :closable="false"
      show-icon
      :title="staleText"
    />

    <template v-if="station.code">
      <div class="sdd-facts">
        <span class="tag tag-gray">{{ t('设备 {n} 台', { n: station.devices }) }}</span>
        <span v-if="station.devices_offline" class="tag tag-red">
          {{ t('离线 {n} 台', { n: station.devices_offline }) }}
        </span>
        <span class="tag tag-blue">{{ t('工序 {n} 条', { n: station.steps }) }}</span>
        <span class="tag" :class="station.ng ? 'tag-red' : 'tag-green'">
          {{ t('NG {n} 条', { n: station.ng }) }}
        </span>
        <span class="tag tag-yellow">{{ t('NG 率 {v}', { v: fmtRate(station.ng_rate) }) }}</span>
        <span class="tag tag-gray">{{ t('平均节拍 {v}', { v: fmtSec(station.avg_cycle_s) }) }}</span>
        <span class="tag tag-gray">{{ t('P90 {v}', { v: fmtSec(station.p90_cycle_s) }) }}</span>
        <span class="tag tag-gray">{{ t('过站 {n} 次', { n: station.crossings }) }}</span>
        <span class="tag tag-gray">{{ t('空闲 {v}', { v: fmtMinutes(station.idle_minutes) }) }}</span>
      </div>

      <div class="sdd-kpis">
        <HxKpi :label="t('工序')" :value="station.steps" :unit="t('条')" :loading="loading" />
        <HxKpi :label="t('NG')" :value="station.ng" :unit="t('条')" :loading="loading" />
        <HxKpi :label="t('NG 率')" :value="fmtRate(station.ng_rate)" :loading="loading" />
        <HxKpi :label="t('平均节拍')" :value="fmtSec(station.avg_cycle_s)" :loading="loading" />
        <HxKpi :label="t('P90 节拍')" :value="fmtSec(station.p90_cycle_s)" :loading="loading" />
        <HxKpi :label="t('过站')" :value="station.crossings" :unit="t('次')" :loading="loading" />
        <HxKpi
          :label="t('最近过站')"
          :value="station.last_cross_at ? fmtStamp(station.last_cross_at) : null"
          :foot="station.last_cross_age_s == null ? '' : t('{age}前', { age: fmtAge(station.last_cross_age_s) })"
          :loading="loading"
        />
      </div>

      <section class="panel">
        <div class="panel-title">
          {{ t('窗口内工序与节拍') }}
          <span class="sdd-sub mono">{{ windowRange }}</span>
        </div>
        <HxChart v-if="trendHasData" :option="trendOption" :height="280" :loading="loading" />
        <HxEmpty v-else :text="t('这个窗口里没有已完成工序')" :desc="t('把窗口调大再看。')" />
      </section>

      <div class="grid grid-2">
        <section class="panel">
          <div class="panel-title">
            {{ t('过程分布') }}
            <span class="sdd-sub">{{ t('{n} 道工序', { n: processes.length }) }}</span>
          </div>
          <table v-if="processes.length" class="tbl">
            <thead>
              <tr>
                <th>{{ t('过程') }}</th>
                <th class="is-num">{{ t('条数') }}</th>
                <th class="is-num">{{ t('NG') }}</th>
                <th class="is-num">{{ t('平均节拍') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="p in processes" :key="p.code">
                <td>
                  <span class="mono">{{ p.code }}</span>
                  <span class="sdd-muted"> {{ p.name }}</span>
                </td>
                <td class="is-num">{{ p.steps }}</td>
                <td class="is-num" :class="{ 'sdd-bad': p.ng > 0 }">{{ p.ng }}</td>
                <td class="is-num">{{ fmtSec(p.avg_cycle_s) }}</td>
              </tr>
            </tbody>
          </table>
          <HxEmpty v-else :text="t('这个窗口里没有工序记录')" />
        </section>

        <section class="panel">
          <div class="panel-title">
            {{ t('名下设备') }}
            <span class="sdd-sub">{{ t('每台设备取最新一条状态记录') }}</span>
          </div>
          <table v-if="devices.length" class="tbl">
            <thead>
              <tr>
                <th>{{ t('设备') }}</th>
                <th>{{ t('状态') }}</th>
                <th>{{ t('模式') }}</th>
                <th>{{ t('状态时刻') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="d in devices" :key="d.code">
                <td class="mono">{{ d.code }}</td>
                <td>
                  <span class="tag" :class="d.state === 'online' ? 'tag-green' : 'tag-red'">
                    {{ d.state === 'online' ? t('在线') : t('离线') }}
                  </span>
                </td>
                <td>{{ d.auto === true ? t('自动') : d.auto === false ? t('手动') : '—' }}</td>
                <td class="mono sdd-muted">{{ fmtStamp(d.at, { withSeconds: true }) }}</td>
              </tr>
            </tbody>
          </table>
          <HxEmpty v-else :text="t('这台工位名下没有设备')" />
        </section>
      </div>

      <section class="panel">
        <div class="panel-title">
          {{ t('最近工序记录') }}
          <span class="sdd-sub">{{ t('最近 {n} 条 · 按开始时间倒序', { n: recent.length }) }}</span>
        </div>
        <table v-if="recent.length" class="tbl">
          <thead>
            <tr>
              <th>{{ t('开始时间') }}</th>
              <th>{{ t('电池包') }}</th>
              <th>{{ t('过程') }}</th>
              <th>{{ t('结果') }}</th>
              <th class="is-num">{{ t('节拍') }}</th>
              <th>{{ t('执行') }}</th>
              <th class="is-num">{{ t('次数') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(r, i) in recent" :key="`${r.at}-${i}`" :class="{ 'row-alarm': r.result === 2 }">
              <td class="mono">{{ r.at }}</td>
              <td class="mono">{{ r.pack || '—' }}</td>
              <td>
                <span class="mono">{{ r.code }}</span>
                <span class="sdd-muted"> {{ r.name }}</span>
              </td>
              <td>
                <span class="tag" :class="resultTag(r.result)">{{ resultLabel(r.result) }}</span>
              </td>
              <td class="is-num">{{ fmtSec(r.cycle_s) }}</td>
              <td>{{ execLabel(r.exec) }}</td>
              <td class="is-num">{{ r.attempt == null ? '—' : r.attempt }}</td>
            </tr>
          </tbody>
        </table>
        <HxEmpty v-else :text="t('这个窗口里没有工序记录')" />
      </section>

      <p class="sdd-foot">
        {{ t('口径：顶层工序（StepLevel=0）且已完成（Status=2）且未跳过（Result≠3）；节拍取 CycleSeconds 的算术平均与最近秩法 P90；过站取 Pack_StationCrossInfo 进站记录。与服务端 /live/stations 完全一致。') }}
      </p>
    </template>
  </div>
</template>

<script setup>
/**
 * 单个工位的实时明细面板（自取数，10 秒一轮）。
 *
 * 两端共用：`/live/stations` 的下钻和 `/data/devices` 的详情都是这一个组件，
 * 避免两处实现出现两套口径。
 */
import { computed } from 'vue';
import { ArrowLeft } from '@element-plus/icons-vue';
import { useLocale } from '@/i18n';
import { useLivePoll } from '@/composables/useLivePoll';
import { getStationDetail, WINDOW_LABEL } from '@/api/live';
import { baseAxis } from '@/utils/chart';
import HxChart from '@/components/ui/HxChart.vue';
import HxEmpty from '@/components/ui/HxEmpty.vue';
import HxKpi from '@/components/ui/HxKpi.vue';
import HxErrorState from '@/components/ui/HxErrorState.vue';
import {
  fmtRate,
  fmtSec,
  fmtAge,
  fmtStamp,
  fmtMinutes,
  LEVEL_LABEL,
  LEVEL_TAG,
  resultLabel,
  execLabel,
} from '@/utils/liveFormat';

const props = defineProps({
  /** 工位编号，如 `ST001` */
  code: { type: String, required: true },
  windowMin: { type: Number, default: 1440 },
  anchor: { type: String, default: 'auto' },
});

defineEmits(['back']);

const { t } = useLocale();

const { data, error, loading, tickCount, refresh } = useLivePoll(
  ({ signal }) =>
    getStationDetail(props.code, { windowMin: props.windowMin, anchor: props.anchor, signal }),
  { intervalMs: 10000 }
);

const station = computed(() => (data.value && data.value.station) || {});
const processes = computed(() => (data.value && data.value.processes) || []);
const devices = computed(() => (data.value && data.value.devices) || []);
const recent = computed(() => (data.value && data.value.recent) || []);
const series = computed(() => (data.value && data.value.series) || {});
const windowLabel = computed(() => t(WINDOW_LABEL[props.windowMin] || ''));

const levelLabel = computed(() => t(LEVEL_LABEL[station.value.level] || LEVEL_LABEL.idle));
const levelTag = computed(() => LEVEL_TAG[station.value.level] || LEVEL_TAG.idle);

const staleText = computed(() => {
  const a = (data.value && data.value.anchor) || {};
  if (!a.is_stale) return '';
  return t('业务数据比数据库时钟落后 {age}，数据时刻 {at}。', {
    age: fmtAge(a.data_lag_seconds),
    at: fmtStamp(a.at, { withSeconds: true }),
  });
});

const windowRange = computed(() => {
  const w = (data.value && data.value.window) || {};
  if (!w.start) return '';
  return `${fmtStamp(w.start, { withSeconds: true })} → ${fmtStamp(w.end, { withSeconds: true })}`;
});

const trendHasData = computed(() => {
  const s = series.value;
  return Boolean(s.steps && s.steps.some((v) => Number(v) > 0));
});

const trendOption = computed(() => {
  const s = series.value;
  return {
    animation: false,
    grid: { left: 46, right: 54, top: 34, bottom: 30 },
    tooltip: { trigger: 'axis' },
    legend: {
      top: 0,
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { color: '#6B7280', fontSize: 12 },
      data: [t('工序'), t('NG'), t('平均节拍')],
    },
    xAxis: baseAxis({ type: 'category', data: s.labels || [], boundaryGap: true }),
    yAxis: [
      baseAxis({ type: 'value', name: t('条'), nameTextStyle: { color: '#6B7280', fontSize: 11 } }),
      baseAxis({
        type: 'value',
        name: t('秒'),
        nameTextStyle: { color: '#6B7280', fontSize: 11 },
        splitLine: { show: false },
      }),
    ],
    series: [
      {
        name: t('工序'),
        type: 'bar',
        data: s.steps || [],
        barMaxWidth: 16,
        itemStyle: { color: '#409EFF', borderRadius: [3, 3, 0, 0] },
      },
      {
        name: t('NG'),
        type: 'bar',
        data: s.ng || [],
        barMaxWidth: 16,
        itemStyle: { color: '#EA4335', borderRadius: [3, 3, 0, 0] },
      },
      {
        name: t('平均节拍'),
        type: 'line',
        yAxisIndex: 1,
        data: s.avg_cycle_s || [],
        smooth: true,
        symbol: 'circle',
        symbolSize: 5,
        connectNulls: false,
        lineStyle: { width: 2, color: '#FF9800' },
        itemStyle: { color: '#FF9800' },
      },
    ],
  };
});

const resultTag = (v) => (v === 2 ? 'tag-red' : v === 4 ? 'tag-yellow' : v === 3 ? 'tag-gray' : 'tag-green');
</script>

<style scoped>
.sdd {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sdd-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  padding: 10px 12px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.sdd-head__back {
  padding: 0 4px;
  color: var(--c-text-2);
}

.sdd-head__code {
  font-size: 16px;
  font-weight: 700;
  color: var(--text-title);
}

.sdd-head__win,
.sdd-head__tick {
  font-size: 12px;
  color: var(--c-text-2);
}

.sdd-head__tick {
  margin-left: auto;
}

.sdd-alert {
  border-radius: var(--r-md);
}

.sdd-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.sdd-kpis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(136px, 1fr));
  gap: 10px;
}

.sdd-sub {
  margin-left: 8px;
  font-size: 12px;
  font-weight: 400;
  color: var(--c-text-3);
}

.sdd-muted {
  color: var(--c-text-3);
}

.sdd-bad {
  color: var(--c-danger);
  font-weight: 600;
}

.is-num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.sdd-foot {
  margin: 0;
  padding: 10px 12px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--c-text-2);
  background: var(--c-bg-fill);
  border-radius: var(--r-md);
}
</style>
