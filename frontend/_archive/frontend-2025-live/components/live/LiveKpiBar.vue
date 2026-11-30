<template>
  <div class="lkb">
    <HxKpi
      v-for="item in items"
      :key="item.key"
      :label="item.label"
      :value="item.value"
      :unit="item.unit"
      :tip="item.tip"
      :tone="item.tone"
      :loading="loading"
    >
      <template v-if="item.foot" #foot>{{ item.foot }}</template>
    </HxKpi>
  </div>
</template>

<script setup>
/**
 * 实时 KPI 带（8 张卡）。
 *
 * 数值口径全部来自后端 `/live/snapshot` 的 `kpis`，前端**只做格式化**：
 * 在组件里重算 NG 率 / 节拍，界面就会和服务端的工位明细、事件流对不上。
 *
 * `null` 一律显示 `—`（HxKpi 已经处理），**不要** `|| 0`：窗口内没有样本时
 * 显示 0 包下线，会被当成真的没生产。
 */
import { computed } from 'vue';
import HxKpi from '@/components/ui/HxKpi.vue';
import { useLocale } from '@/i18n';
import { fmtRate, fmtSec } from '@/utils/liveFormat';

const props = defineProps({
  /** `/live/snapshot` 的 `kpis` 段 */
  kpis: { type: Object, default: null },
  loading: { type: Boolean, default: false },
});

const { t } = useLocale();

const k = computed(() => props.kpis || {});

const items = computed(() => {
  const d = k.value;
  return [
    {
      key: 'steps',
      label: t('窗口工序'),
      value: d.steps == null ? null : d.steps,
      unit: t('条'),
      tip: t('窗口内顶层工序（StepLevel=0）已完成（Status=2）且未跳过的记录数。'),
      foot: t('顶层已完成'),
    },
    {
      key: 'ng_rate',
      label: t('工序 NG 率'),
      value: fmtRate(d.ng_rate),
      unit: '',
      tone: d.ng_rate == null ? '' : d.ng_rate >= 20 ? 'bad' : d.ng_rate >= 8 ? 'warn' : 'good',
      tip: t('分母是同一批顶层已完成工序，分子是 Result=2 的记录。这是工序判定口径，和测试表的良率不是一回事。'),
      foot: d.ng == null ? '' : t('NG {n} 条', { n: d.ng }),
    },
    {
      key: 'avg_cycle_s',
      label: t('平均节拍'),
      value: fmtSec(d.avg_cycle_s),
      unit: '',
      tip: t('顶层已完成工序的 CycleSeconds 算术平均。样本少时波动很大。'),
      foot: t('P90 {v}', { v: fmtSec(d.p90_cycle_s) }),
    },
    {
      key: 'crossings',
      label: t('过站次数'),
      value: d.crossings == null ? null : d.crossings,
      unit: t('次'),
      tip: t('窗口内 Pack_StationCrossInfo 的进站记录数（该表一个电池包一条）。'),
      foot: t('窗口内进站'),
    },
    {
      key: 'done_packs',
      label: t('窗口下线'),
      value: d.done_packs == null ? null : d.done_packs,
      unit: t('包'),
      tone: 'good',
      tip: t('按 EndTime 落在窗口内统计。注意不能用 PackStatus=1 —— 这张表里 1 一条都没有。'),
      foot: t('按完成时间'),
    },
    {
      key: 'wip_packs',
      label: t('当前在制'),
      value: d.wip_packs == null ? null : d.wip_packs,
      unit: t('包'),
      tip: t('PackStatus=0 的全部电池包，**与窗口无关**（是当前快照，不是窗口内新增）。'),
      foot: t('当前快照'),
    },
    {
      key: 'devices',
      label: t('在线设备'),
      value: d.devices_total == null ? null : `${d.devices_online} / ${d.devices_total}`,
      unit: t('台'),
      tone: d.devices_offline ? 'warn' : '',
      tip: t('每台设备取最新一条状态记录的 IsOutLine 判定。没有取设备段时为 —。'),
      foot: d.devices_offline ? t('离线 {n} 台', { n: d.devices_offline }) : t('全部在线'),
    },
    {
      key: 'stations',
      label: t('活跃工位'),
      value: d.stations_total == null ? null : `${d.stations_active} / ${d.stations_total}`,
      unit: t('个'),
      tip: t('窗口内至少有一道顶层已完成工序的工位数。'),
      foot: d.stations_total
        ? t('{n} 个工位无数据', { n: d.stations_total - d.stations_active })
        : '',
    },
  ];
});
</script>

<style scoped>
.lkb {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(148px, 1fr));
  gap: 10px;
}
</style>
