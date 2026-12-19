<template>
  <div class="panel mb14">
    <div class="panel-title">{{ t('正向追溯（批次 → 受影响车辆清单）') }}</div>

    <div class="search-bar fw-filter">
      <select
        v-model="curBatchId"
        class="search-input fw-batch"
        :aria-label="t('选择批次')"
        @change="onBatchChange"
      >
        <option v-for="b in BATCHES" :key="b.id" :value="b.id">{{ b.label }}</option>
      </select>
      <span class="tag" :class="tagClass(curBatch.tag.cls)">{{ curBatch.tag.text }}</span>
      <span v-for="(p, i) in curBatch.pills" :key="i" class="tag tag-blue fw-pill">
        <TraceRich :parts="p" />
      </span>
    </div>

    <div class="fw-rows">
      <div v-for="(r, i) in curBatch.rows" :key="i" class="fw-row">
        <span class="fw-badge" :class="r.badge === '批' ? 'fw-badge--lot' : 'fw-badge--sup'">{{ r.badge }}</span>
        <span class="fw-k">{{ r.k }}</span>
        <span class="fw-seg"><TraceRich :parts="r.segs" /></span>
      </div>
    </div>

    <div class="fw-toolbar">
      <input
        v-model="keyword"
        class="search-input fw-search"
        :placeholder="t('筛选 VIN / 车身号')"
        :aria-label="t('筛选 VIN / 车身号')"
      />
      <span class="fw-count">{{ t('共 {n} 台', { n: rows.length }) }}</span>
    </div>

    <div class="fw-table-wrap">
      <table class="tbl fw-tbl">
        <thead>
          <tr>
            <th style="width: 26%">VIN</th>
            <th style="width: 18%">{{ t('配置') }}</th>
            <th style="width: 14%">{{ t('生产日期') }}</th>
            <th style="width: 8%">{{ t('班次') }}</th>
            <th style="width: 15%">{{ t('NOK / 总点') }}</th>
            <th style="width: 19%">{{ t('状态') }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="r in rows" :key="r.key">
            <tr class="fw-main" :class="{ 'r-ng': r.nok > 0 }" @click="toggle(r.key)">
              <td>
                <div class="fw-vin">{{ r.vin }}</div>
                <div class="fw-sub">{{ t('车身号 {k}', { k: r.key }) }}</div>
              </td>
              <td>M 车型 X6M</td>
              <td class="fw-dim">—</td>
              <td class="fw-dim">—</td>
              <td><b class="fw-nok">{{ r.nok }} / {{ r.scopeRecs.length }}</b></td>
              <td>
                <span class="tag tag-red">{{ t('有 NOK 记录') }}</span>
                <span class="fw-toggle">{{ expanded === r.key ? t('收起') : t('展开') }}</span>
              </td>
            </tr>
            <tr v-if="expanded === r.key" class="fw-detail-row">
              <td colspan="6">
                <TraceRecTable :recs="r.recs" />
              </td>
            </tr>
          </template>
          <tr v-if="!rows.length">
            <td colspan="6" class="fw-empty">{{ t('当前条件下没有 NOK 车辆') }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="fw-foot">
      <p>
        <b>{{ t('样例说明：') }}</b>
        {{
          t(
            '本页为「质量数据存证与追溯 — 正向追溯」交互样例，数据取自紧固/拧紧演示数据集（左前门限位器 6109100X8V010A / 左前门上·下铰链总成 6106100X8V0100、6106300X8V0100）。切换批次口径可查看该批次「批次 → 物料层级 → T1/二级/三级 → 设备 → 影响范围」的追溯链路及受影响的 NOK 车辆清单；点击任一行可展开该车全部拧紧记录（含工位、拧紧号、JOB/程序组、扭矩/角度规格与实测值、判定）。',
          )
        }}
      </p>
      <p>
        <b>{{ t('数据边界：') }}</b>
        {{
          t(
            'JMES 数据无 VIN 时间戳与班次字段（生产日期 / 班次显示为 —）；车辆配置为样例固定值；源表「批次号」字段实为程序组号（11 / 12），物料批次以台账批次号（261C0000 / 26C72713）为准，VIN 与物料批次的绑定待 MES 扫码落地；T2 / T3 与紧固件台账无系统字段，标注为「待穿透 / 待补」，不做推断。',
          )
        }}
      </p>
      <p>
        <b>{{ t('交互：') }}</b>
        {{
          t(
            '顶部下拉切换批次口径（ALL / 261C0000 / 26C72713）；搜索框按 VIN 或车身号即时过滤；点击 NOK 车辆行展开 / 收起明细；表格仅列有 NOK 记录的车辆。',
          )
        }}
      </p>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue';
import { useLocale } from '@/i18n';
import TraceRich from './TraceRich.vue';
import TraceRecTable from './TraceRecTable.vue';
import { BATCHES, VIN_DATA } from './traceSampleData';

const { t } = useLocale();

const curBatchId = ref(BATCHES[0].id);
const keyword = ref('');
const expanded = ref(null);

const curBatch = computed(() => BATCHES.find((b) => b.id === curBatchId.value) || BATCHES[0]);

const rows = computed(() => {
  const b = curBatch.value;
  const out = [];
  for (const key of Object.keys(VIN_DATA)) {
    const d = VIN_DATA[key];
    if (b.station && !d.recs.some((r) => r.station === b.station)) continue;
    const scopeRecs = b.station ? d.recs.filter((r) => r.station === b.station) : d.recs;
    const nok = scopeRecs.filter((r) => !r.ok).length;
    if (!nok) continue;
    out.push({ key, vin: d.vin, recs: d.recs, scopeRecs, nok });
  }
  const kw = keyword.value.trim().toUpperCase().replace(/\s+/g, '');
  const list = kw
    ? out.filter((r) => r.key.toUpperCase().includes(kw) || r.vin.toUpperCase().includes(kw))
    : out;
  return list.sort((a, b2) => b2.nok - a.nok || a.key.localeCompare(b2.key));
});

const tagClass = (cls) => (cls === 'ng' ? 'tag-red' : cls === 'ok' ? 'tag-green' : 'tag-blue');

function toggle(key) {
  expanded.value = expanded.value === key ? null : key;
}

function onBatchChange() {
  keyword.value = '';
  expanded.value = null;
}

watch(keyword, () => {
  expanded.value = null;
});
</script>

<style scoped>
.fw-filter { align-items: center; }
.fw-batch { width: 480px; max-width: 100%; min-height: 40px; }
.fw-pill { min-height: 32px; font-weight: 400; }
.fw-rows {
  border: 1px solid var(--c-line);
  border-radius: var(--r-card);
  padding: 8px 16px;
  margin-bottom: 16px;
}
.fw-row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 8px 0;
  border-bottom: 1px dashed var(--c-line);
  font-size: var(--fs-body);
  line-height: 22px;
}
.fw-row:last-child { border-bottom: 0; }
.fw-badge {
  flex: 0 0 24px;
  width: 24px;
  height: 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  font-size: var(--fs-aux);
  font-weight: 500;
  background: var(--c-primary-100);
  border: 1px solid var(--c-primary-light);
  color: var(--c-primary-dark);
}
.fw-badge--sup { background: var(--c-primary-050); }
.fw-k {
  flex: 0 0 96px;
  color: var(--c-text-2);
  font-size: var(--fs-aux);
  line-height: 24px;
}
.fw-seg { flex: 1; min-width: 0; }
.fw-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}
.fw-search { width: 280px; }
.fw-count {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 0 12px;
  border-radius: 4px;
  background: var(--c-primary-050);
  border: 1px solid var(--c-primary-20);
  color: var(--c-primary-dark);
  font-size: var(--fs-aux);
  font-weight: 500;
}
.fw-table-wrap { overflow-x: auto; }
.fw-tbl { min-width: 760px; }
.fw-main { cursor: pointer; }
.fw-main.r-ng { background: var(--c-danger-bg); }
.fw-vin { font-family: var(--font-num); font-size: var(--fs-body); color: var(--c-text-1); }
.fw-sub { font-size: var(--fs-aux); color: var(--c-text-3); margin-top: 2px; }
.fw-dim { color: var(--c-text-3); }
.fw-nok { color: var(--c-danger); font-family: var(--font-num); font-weight: 700; }
.fw-toggle { margin-left: 8px; font-size: var(--fs-aux); color: var(--c-primary); }
.fw-detail-row > td { padding: 12px 16px !important; background: var(--c-surface); height: auto !important; }
.fw-empty { text-align: center; color: var(--c-text-3); }
.fw-foot {
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--c-line);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--c-text-2);
}
.fw-foot p { margin-bottom: 6px; }
.fw-foot p:last-child { margin-bottom: 0; }
.fw-foot b { color: var(--c-text-1); font-weight: 500; }
</style>
