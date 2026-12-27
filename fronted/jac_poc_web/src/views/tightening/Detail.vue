<template>
  <div>
    <div class="panel mb14">
      <div class="panel-title panel-title--bar">
        <span>{{ t('拧紧结果明细与超差标记') }}</span>
        <span v-if="data" class="tag tag-gray" style="min-height:26px">
          {{ t('共 {n} 条结果，当前第 {p} / {pages} 页', { n: data.total, p: data.page, pages: data.pages }) }}
        </span>
        <span v-if="data && data.dataSource" class="tag" :class="data.dataSource === 'snapshot' ? 'tag-blue' : 'tag-gray'" style="min-height:26px">
          {{ data.dataSource === 'snapshot' ? t('本地快照') : t('实时源库') }} · {{ data.dataAsOf || '—' }}
        </span>
        <span v-if="data && data.limits" class="tag tag-blue" style="min-height:26px" :title="decisionRuleText">
          {{ decisionHeaderText }}
        </span>
        <span v-if="data" class="tag tag-gray" style="min-height:26px" :title="statusRuleText">
          {{ t('状态依据：LanguageConstant 白名单') }}
        </span>
      </div>

      <div class="search-bar">
        <input v-model.trim="toolKeyword" class="search-input" style="width:170px" :placeholder="t('搜索 IP / Job / SN')" :aria-label="t('搜索 IP / Job / SN')" />
        <select v-model="serial" class="search-input" style="width:360px" :aria-label="t('选择拧紧枪')" @change="resetAndReload">
          <option v-for="x in visibleTools" :key="x.serial" :value="x.serial"
                  :title="[x.ip || 'IP 未绑定', x.unitName, x.secondaryLabel || ('SN ' + x.serial), x.latestJobNo ? ('Job ' + x.latestJobNo) : ''].filter(Boolean).join(' · ')">
            {{ x.primaryLabel || x.serial }}{{ x.secondaryLabel ? ' · ' + x.secondaryLabel : '' }}（{{ x.n }} 条）
          </option>
        </select>
        <select v-model="metric" class="search-input" style="width:180px" :aria-label="t('选择指标')" @change="resetAndReload">
          <option v-for="m in metrics" :key="m.key" :value="m.key">{{ m.label }}（{{ m.unit }}）</option>
        </select>
        <label style="display:flex;align-items:center;gap:6px;font-size:var(--fs-body);color:var(--text-dim)">
          {{ t('每页') }}
          <select v-model.number="pageSize" class="search-input" style="width:96px" @change="resetAndReload">
            <option :value="20">20</option>
            <option :value="50">50</option>
            <option :value="100">100</option>
            <option :value="200">200</option>
          </select>
        </label>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="reload">{{ t('刷新') }}</button>
      </div>

      <div v-if="currentTool" class="ti-identity" :title="t('SN 保留为副标识；历史上报按结果行展示当时 IP/控制器/Job')">
        <span class="tag tag-blue">{{ t('当前枪') }} {{ currentTool.primaryLabel || currentTool.serial }}</span>
        <span class="tag tag-gray">{{ currentTool.secondaryLabel || ('SN ' + currentTool.serial) }}</span>
        <span v-if="currentTool.ip" class="tag tag-gray">IP {{ currentTool.ip }}</span>
        <span v-else class="tag tag-gray">{{ t('IP 未绑定（使用 SN）') }}</span>
        <span v-if="currentTool.unitName" class="tag tag-gray">{{ currentTool.unitName }}</span>
        <span v-if="currentTool.latestJobNo" class="tag tag-gray">{{ t('最新 Job') }} {{ currentTool.latestJobNo }}</span>
      </div>

      <TightRangeBar
        :data-window="dataWindow"
        :loading="busy"
        :range-text="rangeText"
        :show-bucket="false"
        @change="onRange"
      />
    </div>

    <div v-if="error" class="panel mb14">
      <div class="panel-title">{{ t('明细加载失败') }}</div>
      <div style="color:var(--text-dim)">{{ error }}</div>
      <button class="btn btn-sm" style="margin-top:12px" type="button" @click="reload">{{ t('重新加载') }}</button>
    </div>

    <div v-else class="panel">
      <div v-if="data" class="td-basis">
        <div class="td-basis__row">
          <span class="td-basis__label">{{ t('判定依据') }}</span>
          <div class="td-basis__text">{{ decisionRuleText }}</div>
        </div>
        <div class="td-basis__row">
          <span class="td-basis__label td-basis__label--status">{{ t('状态依据') }}</span>
          <div class="td-basis__text">
            <div>{{ statusRuleText }}</div>
            <div v-if="statusBasis" class="td-basis__lists">
              <span><b>{{ t('OK 白名单') }}：</b>{{ okListText }}</span>
              <span><b>{{ t('NOK 白名单') }}：</b>{{ nokListText }}</span>
            </div>
          </div>
        </div>
      </div>

      <table class="tbl">
        <thead>
          <tr>
            <th>{{ t('结果ID') }}</th>
            <th>{{ t('时间') }}</th>
            <th>{{ t('IP / 控制器') }}</th>
            <th>{{ t('Job 号') }}</th>
            <th>{{ t('程序') }}</th>
            <th>{{ t('台位 / 工位') }}</th>
            <th>{{ t('扭矩 (Nm)') }}</th>
            <th>{{ t('角度 (°)') }}</th>
            <th>{{ t('旋入角 (°)') }}</th>
            <th>{{ t('判定') }}</th>
            <th>{{ t('状态') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="it in items" :key="it.id" :class="{ 'row-alarm': !it.inSpec }">
            <td style="font-family:var(--font-num)">{{ it.id }}</td>
            <td style="font-family:var(--font-num)">{{ it.ts }}</td>
            <td style="font-size:var(--fs-sm)"><span class="mono">{{ it.ip || '—' }}</span><div style="color:var(--text-dim)">{{ it.unitName || '—' }}</div></td>
            <td style="font-family:var(--font-num)" :title="it.programIdentifier || ''">{{ it.jobNo || '—' }}</td>
            <td style="font-size:var(--fs-sm)">{{ it.programName || '—' }}</td>
            <td style="font-size:var(--fs-sm)">{{ it.unitName || '—' }} / {{ it.positionName || '—' }}</td>
            <td style="font-family:var(--font-num)" :style="cellStyle(it, 'torque')">{{ fmtValue(it.torque, 2) }}</td>
            <td style="font-family:var(--font-num)" :style="cellStyle(it, 'angle')">{{ fmtValue(it.angle, 2) }}</td>
            <td style="font-family:var(--font-num)" :style="cellStyle(it, 'rundown')">{{ fmtValue(it.rundown, 1) }}</td>
            <td class="td-basis-cell">
              <span class="tag" :class="verdictClass(it)" :title="verdictTitle(it)">
                {{ verdictLabel(it) }}
              </span>
              <div class="td-basis-note">{{ verdictNote(it) }}</div>
            </td>
            <td class="td-basis-cell">
              <span class="tag" :class="statusTag(it.statusClass)" :title="statusTitle(it)">
                {{ it.statusConstant || '—' }}
              </span>
              <div class="td-basis-note">{{ statusGroupLabel(it.statusClass) }}</div>
            </td>
          </tr>
          <tr v-if="!items.length">
            <td colspan="11" style="color:var(--text-dim)">{{ busy ? t('加载中…') : t('该区间没有拧紧结果') }}</td>
          </tr>
        </tbody>
      </table>

      <div style="display:flex;justify-content:flex-end;margin-top:12px">
        <AppPager
          :page="page"
          :pages="data ? data.pages : 0"
          :total="data ? data.total : 0"
          :total-label="t('共 {n} 条', { n: data ? data.total : 0 })"
          :aria-label="t('明细分页')"
          @change="goPage"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 拧紧结果明细页：唯一能看到"单条结果"的地方，也是超差取证的入口。
 *
 * `inSpec` 由后端按**该枪该指标的生效规格限**判定（不是页面上的统一基准），
 * 所以同一屏里不同枪的红行含义是一致的。分页由后端 OFFSET/FETCH 完成，
 * `page_size` 上限 200（`MAX_PAGE`），超了后端 400。
 */
import { computed, onMounted, ref } from 'vue';
import { useRoute } from 'vue-router';
import { getTighteningDetail } from '@/api';
import { fmtValue } from '@/utils/tighteningChart';
import { useLocale } from '@/i18n';
import { useTighteningFilters } from '@/composables/useTighteningFilters';
import TightRangeBar from '@/components/tightening/TightRangeBar.vue';
import AppPager from '@/components/ui/AppPager.vue';

const { t } = useLocale();
const route = useRoute();

const {
  error, busy, serial, metric, query, rangeText, tools, visibleTools, toolKeyword, metrics, dataWindow, metricMeta, loadFilters, setRange,
} = useTighteningFilters({ defaultMetric: 'torque' });

const currentTool = computed(() => tools.value.find((x) => x.serial === serial.value) || null);
const data = ref(null);
const page = ref(1);
const pageSize = ref(20);
let seq = 0;

const items = computed(() => (data.value && data.value.items) || []);
const decimals = computed(() => Number((metricMeta.value[metric.value] || {}).decimals ?? 2));
const statusBasis = computed(() => (data.value && data.value.statusBasis) || null);
const metricLabel = computed(() => (data.value && data.value.metricMeta && data.value.metricMeta.label) || t('实测值'));
const metricUnit = computed(() => (data.value && data.value.metricMeta && data.value.metricMeta.unit) || '');
const okListText = computed(() => ((statusBasis.value && statusBasis.value.okConstants) || []).join(' / ') || '—');
const nokListText = computed(() => ((statusBasis.value && statusBasis.value.nokConstants) || []).join(' / ') || '—');

function limitText(v) {
  return fmtValue(v, decimals.value);
}

/** 把可能单边缺失的 LSL/USL 拼成人能直接读的区间 */
function limitsRange(lim) {
  if (!lim) return '—';
  const lsl = lim.lsl;
  const usl = lim.usl;
  if (lsl != null && usl != null) return `${limitText(lsl)} ~ ${limitText(usl)}`;
  if (lsl != null) return `≥ ${limitText(lsl)}`;
  if (usl != null) return `≤ ${limitText(usl)}`;
  return '—';
}

const decisionHeaderText = computed(() => {
  const lim = data.value && data.value.limits;
  if (!lim) return '';
  return t('判定依据：配置限 {range} {unit}', {
    range: limitsRange(lim),
    unit: metricUnit.value,
  });
});

const decisionRuleText = computed(() => {
  const lim = data.value && data.value.limits;
  return t(
    '按当前指标「{metric}」的指标级配置规格限 {range} {unit} 逐行比对（来源 conf/tightening_limits.json，不使用 ProgramParameter 限值）：实测值在区间内判为合格，低于下限或高于上限判为超差；与 ToolsNet 状态码相互独立。',
    { metric: metricLabel.value, range: limitsRange(lim), unit: metricUnit.value },
  );
});

const statusRuleText = computed(() => t(
  '状态码取自 ToolsNet ACDC.ResultStatusType.LanguageConstant（不按状态 ID 判定），颜色按配置白名单归类：绿色=OK 组，红色=NOK 组，灰色=其他过程状态（不参与良品率统计）。',
));

const statusTag = (cls) => (cls === 'ok' ? 'tag-green' : cls === 'nok' ? 'tag-red' : 'tag-gray');

function statusGroupLabel(cls) {
  if (cls === 'ok') return t('OK 白名单');
  if (cls === 'nok') return t('NOK 白名单');
  return t('非拧紧/其他状态');
}

function statusTitle(it) {
  const code = String(it.statusConstant || '').trim();
  if (!code) return t('状态依据：无状态码，归为其他状态');
  if (it.statusClass === 'ok') {
    return t('状态依据：{code} 命中 OK 白名单（按 LanguageConstant 匹配）', { code });
  }
  if (it.statusClass === 'nok') {
    return t('状态依据：{code} 命中 NOK 白名单（按 LanguageConstant 匹配）', { code });
  }
  return t('状态依据：{code} 不在 OK/NOK 白名单，归为其他状态（不计入良品率）', { code });
}

/** 判定三态：合格 / 超差 / 未判定（实测值或规格限缺失时不误判为超差） */
function verdictClass(it) {
  if (it.inSpec === true) return 'tag-green';
  if (it.inSpec === false) return 'tag-red';
  return 'tag-gray';
}

function verdictLabel(it) {
  if (it.inSpec === true) return t('合格');
  if (it.inSpec === false) return t('超差');
  return t('未判定');
}

/** 行内直接展示与规格限的比对结果，超差写清低于下限还是高于上限 */
function verdictNote(it) {
  const lim = data.value && data.value.limits;
  if (!lim || it.value == null) return t('无实测值/规格限');
  const v = limitText(it.value);
  const lsl = lim.lsl;
  const usl = lim.usl;
  if (lsl != null && it.value < lsl) return t('{v} < 下限 {limit}', { v, limit: limitText(lsl) });
  if (usl != null && it.value > usl) return t('{v} > 上限 {limit}', { v, limit: limitText(usl) });
  if (lsl != null && usl != null) return t('{v} 在 {range} 内', { v, range: limitsRange(lim) });
  if (lsl != null) return t('{v} ≥ 下限 {limit}', { v, limit: limitText(lsl) });
  if (usl != null) return t('{v} ≤ 上限 {limit}', { v, limit: limitText(usl) });
  return '—';
}

function verdictTitle(it) {
  const lim = data.value && data.value.limits;
  const range = limitsRange(lim);
  const unit = metricUnit.value;
  const value = it.value == null
    ? t('无实测值')
    : `${limitText(it.value)}${unit ? ' ' + unit : ''}`;
  if (it.inSpec === true) {
    return t('判定依据：{metric} 实测值 {value} 在配置规格限 {range} {unit} 内', {
      metric: metricLabel.value, value, range, unit,
    });
  }
  if (it.inSpec === false) {
    return t('判定依据：{metric} 实测值 {value} 超出配置规格限 {range} {unit}', {
      metric: metricLabel.value, value, range, unit,
    });
  }
  return t('判定依据：缺少实测值或规格限，无法判定');
}

/** 当前指标那一格用底色强调，避免用户在一堆数字里找不到判据 */
function cellStyle(it, key) {
  if (key !== data.value?.metric) return {};
  return it.inSpec
    ? { fontWeight: 600 }
    : { fontWeight: 600, color: 'var(--c-danger, #cc000c)' };
}

async function reload() {
  if (!serial.value) return;
  const my = ++seq;
  busy.value = true;
  error.value = '';
  try {
    const { start, end, hours, status } = query.value;
    const r = await getTighteningDetail({
      serial: serial.value, metric: metric.value, start, end, hours, status,
      page: page.value, page_size: pageSize.value,
    });
    if (my !== seq) return;
    data.value = r;
    setRange(r && r.range);
    // 后端会把 page 夹到有效范围，回写以免 pager 与数据错位
    if (r && r.page && r.page !== page.value) page.value = r.page;
  } catch (e) {
    if (my !== seq) return;
    data.value = null;
    error.value = (e && e.message) || String(e);
  } finally {
    if (my === seq) busy.value = false;
  }
}

function resetAndReload() {
  page.value = 1;
  reload();
}

function onRange(q) {
  query.value = q;
  page.value = 1;
  reload();
}

function goPage(p) {
  page.value = Number(p) || 1;
  reload();
}

onMounted(async () => {
  await loadFilters();
  // 从汇总页跳过来时带 ?serial=…&metric=…，先尊重它再取数
  const qs = route.query.serial;
  if (qs && tools.value.some((x) => x.serial === String(qs))) serial.value = String(qs);
  const qm = route.query.metric;
  if (qm && metrics.value.some((m) => m.key === qm)) metric.value = String(qm);
  await reload();
});
</script>

<style scoped>
.ti-identity { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 4px; }

.td-basis {
  display: grid;
  gap: 8px;
  margin-bottom: 12px;
  padding: 10px 12px;
  border: 1px solid rgba(82, 119, 158, 0.18);
  border-radius: 8px;
  background: rgba(82, 119, 158, 0.05);
  font-size: var(--fs-sm);
  color: var(--text-dim);
  line-height: 1.55;
}
.td-basis__row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}
.td-basis__label {
  flex: 0 0 auto;
  padding: 1px 8px;
  border-radius: 4px;
  background: var(--c-primary, #52779e);
  color: #ffffff;
  font-size: var(--fs-xs);
  font-weight: var(--fw-medium);
  line-height: 1.7;
}
.td-basis__label--status {
  background: #666666;
}
.td-basis__text {
  min-width: 0;
  color: var(--c-text-2, #666666);
}
.td-basis__lists {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 18px;
  margin-top: 4px;
  font-size: var(--fs-xs);
  color: var(--text-dim);
  word-break: break-word;
}
.td-basis__lists b {
  color: var(--c-text-1, #111111);
  font-weight: var(--fw-medium);
}
.td-basis-cell {
  vertical-align: top;
}
.td-basis-note {
  margin-top: 4px;
  font-size: var(--fs-xs);
  line-height: 1.35;
  color: var(--text-dim);
  white-space: nowrap;
}
</style>
