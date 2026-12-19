<template>
  <div class="rec-detail">
    <table class="rec-tbl">
      <thead>
        <tr>
          <th>{{ t('工位') }}</th>
          <th>{{ t('拧紧号') }}</th>
          <th>{{ t('JOB / 程序组') }}</th>
          <th>{{ t('扭矩规格 N·m') }}</th>
          <th>{{ t('扭矩') }}</th>
          <th>{{ t('角度规格 °') }}</th>
          <th>{{ t('角度') }}</th>
          <th>{{ t('判定') }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in recs" :key="r.no">
          <td class="mono">{{ r.station }}</td>
          <td class="mono">{{ r.no }}</td>
          <td class="mono">{{ t('JOB {job} · 程序组 {batch}', { job: r.job, batch: r.batch }) }}</td>
          <td class="mono">
            <template v-if="r.tmin > 0 || r.tmax > 0">{{ fmtNum(r.tmin) }} – {{ fmtNum(r.tmax) }}</template>
            <span v-else class="ng">{{ t('0 / 0（规格缺失）') }}</span>
          </td>
          <td class="mono" :class="{ ng: !r.ok }">{{ fmtNum(r.torque) }}</td>
          <td class="mono">
            <template v-if="r.amin > 0 || r.amax > 0">{{ fmtNum(r.amin) }} – {{ fmtNum(r.amax) }}</template>
            <span v-else class="ng">{{ t('0 / 0（规格缺失）') }}</span>
          </td>
          <td class="mono" :class="{ ng: !r.ok }">{{ fmtNum(r.angle) }}°</td>
          <td>
            <span v-if="r.ok" class="ok">{{ t('合格') }}</span>
            <span v-else class="ng">{{ t('超规 / 待判定') }}</span>
          </td>
        </tr>
      </tbody>
    </table>
    <div class="rec-note">
      {{ t('数据源：拧紧JMES数据.xlsx（原始行，未改动）；扭矩单位 N·m，角度单位 °；「程序组」即源表“批次号”字段（取值 11 / 12）。') }}
    </div>
  </div>
</template>

<script setup>
import { useLocale } from '@/i18n';
import { fmtNum } from './traceSampleData';

defineProps({
  recs: { type: Array, default: () => [] },
});

const { t } = useLocale();
</script>

<style scoped>
.rec-detail { overflow-x: auto; }
.rec-tbl { width: 100%; border-collapse: collapse; font-size: var(--fs-aux); min-width: 640px; }
.rec-tbl th {
  text-align: left; font-weight: 500; color: var(--c-text-2);
  padding: 8px 12px; background: var(--c-primary-05); border-bottom: 1px solid var(--c-line);
  white-space: nowrap;
}
.rec-tbl td {
  padding: 8px 12px; border-bottom: 1px solid var(--c-line);
  color: var(--c-text-2); vertical-align: top; line-height: var(--lh-aux);
}
.rec-tbl tr:last-child td { border-bottom: 0; }
.mono { font-family: var(--font-num); font-size: var(--fs-aux); }
.ng { color: var(--c-danger); font-weight: 700; }
.ok { color: var(--c-success); font-weight: 700; }
.rec-note { margin-top: 8px; font-size: var(--fs-aux); line-height: var(--lh-aux); color: var(--c-text-3); }
</style>
