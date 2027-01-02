<template>
  <Teleport to="body">
    <div v-if="open" class="md-mask" @click.self="close">
      <aside
        ref="drawerEl"
        class="md-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="md-title"
        tabindex="-1"
        @keydown.esc.stop="close"
      >
        <header class="md-head">
          <div class="md-head-main">
            <div class="md-eyebrow">{{ t('实时数据库钻取 · ODS 原始明细') }}</div>
            <h2 id="md-title" class="md-title">
              {{ t('指标实时明细') }}
              <span class="md-title-chip">{{ activeMetricLabel }}</span>
            </h2>
            <div class="md-supplier">
              <span>{{ t('供应商') }} <b>{{ supplierName || '—' }}</b></span>
              <span class="md-code mono">{{ code }}</span>
              <span v-if="activeWindow.start || activeWindow.end" class="md-window">
                {{ activeWindow.start || '—' }} ~ {{ activeWindow.end || '—' }}
              </span>
            </div>
            <div class="md-badges">
              <span class="md-badge live">{{ t('实时查询数据库') }}</span>
              <span v-if="summaryData" class="md-badge">
                {{ t('数据截至') }} {{ summaryData.freshness?.dataAsOf || '—' }}
              </span>
              <span v-if="snapshotBadge" class="md-badge" :class="snapshotBadge.tone">
                {{ snapshotBadge.text }}
              </span>
            </div>
          </div>
          <div class="md-head-actions">
            <button type="button" class="md-btn ghost" :disabled="summaryLoading || recordsLoading" @click="refresh">
              {{ t('刷新') }}
            </button>
            <button type="button" class="md-icon-btn" :aria-label="t('关闭')" :title="t('关闭')" @click="close">
              ✕
            </button>
          </div>
        </header>

        <div class="md-body">
          <div class="md-note">
            <b>{{ t('实时口径说明') }}</b>
            <span v-if="source === 'report'">
              {{ t('本报告页面数值为离线计算快照；此处实时读取数据库重算，同一统计窗口下也可能与报告数值不同。') }}
            </span>
            <span v-else>
              {{ t('画像快照值为已落库预计算结果；此处实时读取 ODS 业务表重算并展示原始明细，统计窗口可调整。') }}
            </span>
          </div>

          <!-- 统计窗口 -->
          <section class="md-section md-window-bar">
            <div class="md-field">
              <label for="md-start">{{ t('开始日期') }}</label>
              <input id="md-start" v-model="draft.start" type="date" class="md-input" />
            </div>
            <div class="md-field">
              <label for="md-end">{{ t('结束日期') }}</label>
              <input id="md-end" v-model="draft.end" type="date" class="md-input" />
            </div>
            <div class="md-field md-field-btn">
              <button type="button" class="md-btn primary" :disabled="summaryLoading || recordsLoading" @click="applyWindow">
                {{ t('应用统计窗口') }}
              </button>
              <button type="button" class="md-btn ghost" :disabled="summaryLoading || recordsLoading" @click="resetWindow">
                {{ t('重置为画像窗口') }}
              </button>
            </div>
            <div v-if="windowError" class="md-inline-error">{{ windowError }}</div>
          </section>

          <!-- 汇总指标卡片 -->
          <section class="md-section">
            <div class="md-sec-head">
              <h3>{{ t('实时重算结果') }}</h3>
              <span class="md-muted">{{ t('点击指标卡片可直接筛选对应明细') }}</span>
            </div>

            <div v-if="summaryError" class="md-alert error">
              <span>{{ t('查询汇总失败') }}：{{ summaryError }}</span>
              <button type="button" class="md-btn small" @click="loadSummary">{{ t('重试') }}</button>
            </div>
            <div v-else-if="summaryLoading && !summaryCards.length" class="md-loading">
              {{ t('正在查询数据库…') }}
            </div>
            <div v-else-if="summaryCards.length" class="md-cards">
              <article
                v-for="card in summaryCards"
                :key="card.key"
                class="md-card"
                :class="{ active: isCardActive(card) }"
                role="button"
                tabindex="0"
                @click="selectMetricCard(card)"
                @keyup.enter="selectMetricCard(card)"
              >
                <div class="md-card-name">{{ t(card.name || card.key) }}</div>
                <div class="md-card-value">{{ metricValueText(card) }}</div>
                <div class="md-card-frac">
                  <template v-if="card.denominator !== null && card.denominator !== undefined">
                    {{ fmtNum(card.numerator, 0) }} {{ labelText(card.numeratorLabel) }} /
                    {{ fmtNum(card.denominator, 0) }} {{ labelText(card.denominatorLabel) }}
                  </template>
                  <template v-else>
                    {{ fmtNum(card.numerator, 0) }} {{ labelText(card.numeratorLabel) }}
                  </template>
                </div>
                <div v-if="card.available === false" class="md-card-note">
                  {{ cardNote(card) }}
                </div>
                <div class="md-card-action">{{ t('查看明细') }} →</div>
              </article>
            </div>

            <div v-if="summaryData" class="md-fresh">
              <span>{{ t('实时查询时间') }}：<b>{{ summaryData.freshness?.queryAt || summaryData.queryAt || '—' }}</b></span>
              <span>{{ t('数据截至') }}：<b>{{ summaryData.freshness?.dataAsOf || '—' }}</b></span>
              <span>{{ t('最近同步时间') }}：<b>{{ summaryData.freshness?.latestSyncTime || '—' }}</b></span>
              <span>{{ t('同步水位时间') }}：<b>{{ summaryData.freshness?.watermarkTime || '—' }}</b></span>
            </div>
          </section>

          <!-- 快照对比 -->
          <details v-if="summaryData" class="md-section md-details">
            <summary>{{ t('与画像快照对比') }}</summary>
            <div v-if="!snapshot || !snapshot.available" class="md-muted md-details-body">
              {{ t('未找到可用画像快照') }}
              <span v-if="snapshot?.reason">（{{ snapshot.reason }}）</span>
            </div>
            <div v-else class="md-details-body">
              <div class="md-compare-meta">
                <span>{{ t('快照日期') }}：<b>{{ snapshot.snapshotDate || '—' }}</b></span>
                <span>{{ t('快照窗口') }}：{{ snapshot.window?.start || '—' }} ~ {{ snapshot.window?.end || '—' }}</span>
                <span>{{ snapshot.sameWindow ? t('窗口一致') : t('窗口不同') }}</span>
                <span>{{ snapshot.matchesLive ? t('指标值一致') : t('指标值存在差异') }}</span>
              </div>
              <table class="md-compare-table">
                <thead>
                  <tr>
                    <th>{{ t('指标') }}</th>
                    <th>{{ t('实时值') }}</th>
                    <th>{{ t('快照值') }}</th>
                    <th>{{ t('差异') }}</th>
                    <th>{{ t('对比结果') }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in snapshot.comparison || []" :key="item.key">
                    <td>{{ t(item.name || item.key) }}</td>
                    <td class="mono">{{ fmtRawMetric(item.liveValue, item.unit) }}</td>
                    <td class="mono">{{ fmtRawMetric(item.snapshotValue, item.unit) }}</td>
                    <td class="mono">{{ fmtDiff(item.diff, item.unit) }}</td>
                    <td>
                      <span class="md-tag" :class="item.equal ? 'ok' : 'bad'">
                        {{ item.equal ? t('一致') : t('不同') }}
                      </span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>

          <!-- 口径定义 -->
          <details v-if="definitions" class="md-section md-details">
            <summary>
              {{ t('口径与规则（来自权重配置）') }}
              <span v-if="definitions.weightsVersion" class="md-muted">v{{ definitions.weightsVersion }}</span>
            </summary>
            <div class="md-details-body">
              <div class="md-def-grid">
                <div v-for="(field, idx) in definitionFields" :key="`${field.label}-${idx}`">
                  <span>{{ t(field.label) }}</span><b>{{ field.value }}</b>
                </div>
                <div v-if="definitions.defectLevelMap && Object.keys(definitions.defectLevelMap).length">
                  <span>{{ t('缺陷等级映射') }}</span>
                  <b>
                    {{ Object.entries(definitions.defectLevelMap || {}).map(([k, v]) => `${k}→${v}`).join(' / ') || '—' }}
                  </b>
                </div>
              </div>
              <div v-for="f in definitions.formulas || []" :key="f.key" class="md-formula">
                <div class="md-formula-name">{{ t(f.name || f.key) }}</div>
                <div>{{ t(f.formula || '') }}</div>
                <div class="md-muted">{{ t(f.rule || '') }}</div>
              </div>
            </div>
          </details>

          <!-- 告警 -->
          <div v-if="activeWarnings.length" class="md-alert warn">
            <div class="md-alert-title">
              {{ t('数据告警') }}（{{ activeWarnings.length }}）
            </div>
            <div v-if="incompleteWarning" class="md-alert-sub">
              {{ t('部分数据源查询失败或达到扫描上限，结果可能不完整，请查看告警信息。') }}
            </div>
            <ul>
              <li v-for="(w, i) in activeWarnings" :key="`${w.code || 'warn'}-${i}`">
                <code v-if="w.code">{{ w.code }}</code>
                <span>{{ w.message || '' }}</span>
              </li>
            </ul>
          </div>

          <!-- 数据集与筛选 -->
          <section class="md-section">
            <div class="md-tabs" role="tablist" :aria-label="t('原始数据集')">
              <button
                v-for="ds in datasets"
                :key="ds.key"
                type="button"
                role="tab"
                class="md-tab"
                :class="{ active: dataset === ds.key }"
                :aria-selected="dataset === ds.key"
                @click="selectDataset(ds.key)"
              >
                <span>{{ t(ds.label || datasetLabelOf(ds.key)) }}</span>
                <small class="mono">{{ ds.table || '' }}</small>
                <em v-if="ds.rowCount !== null && ds.rowCount !== undefined">{{ fmtNum(ds.rowCount, 0) }}</em>
              </button>
            </div>

            <div class="md-filters">
              <div class="md-filter-row">
                <span class="md-filter-label">{{ t('指标筛选') }}</span>
                <div class="md-chips">
                  <button
                    v-for="opt in metricOptions"
                    :key="opt.key"
                    type="button"
                    class="md-chip"
                    :class="{ active: metric === opt.key }"
                    @click="selectMetric(opt.key)"
                  >
                    {{ opt.label }}
                  </button>
                </div>
              </div>

              <div class="md-filter-row md-filter-wrap">
                <div class="md-search">
                  <input
                    v-model="qDraft"
                    type="search"
                    class="md-input"
                    :placeholder="t('关键字搜索（全字段）')"
                    :aria-label="t('关键字搜索（全字段）')"
                    @keyup.enter="applySearch"
                  />
                  <button type="button" class="md-btn" @click="applySearch">{{ t('搜索') }}</button>
                  <button v-if="qDraft || qApplied" type="button" class="md-btn ghost" @click="clearSearch">
                    {{ t('清除') }}
                  </button>
                </div>

                <label class="md-select-wrap">
                  <span>{{ t('缺陷等级') }}</span>
                  <select
                    v-model="level"
                    class="md-select"
                    :disabled="levelDisabled"
                    :title="levelDisabled ? t('该数据集不支持缺陷等级筛选') : ''"
                    @change="applyFilterChange"
                  >
                    <option value="">{{ t('全部等级') }}</option>
                    <option v-for="lv in levelOptions" :key="lv" :value="lv">{{ t(lv) }}</option>
                  </select>
                </label>

                <label class="md-check" :class="{ disabled: ngDisabled }" :title="ngDisabled ? t('仅来料检验与不良明细支持按批次不合格筛选') : ''">
                  <input
                    v-model="ngOnly"
                    type="checkbox"
                    :disabled="ngDisabled"
                    @change="applyFilterChange"
                  />
                  <span>{{ t('仅不合格批次/明细') }}</span>
                </label>

                <label class="md-select-wrap">
                  <span>{{ t('排序') }}</span>
                  <select v-model="order" class="md-select" @change="applyFilterChange">
                    <option value="desc">{{ t('倒序（最新在前）') }}</option>
                    <option value="asc">{{ t('正序（最早在前）') }}</option>
                  </select>
                </label>

                <button type="button" class="md-btn primary md-export" :disabled="exportLoading" @click="exportCsv">
                  {{ exportLoading ? t('导出中…') : t('导出当前筛选 CSV') }}
                </button>
              </div>
              <div v-if="exportMsg" class="md-inline-ok">{{ exportMsg }}</div>
              <div v-if="exportError" class="md-inline-error">{{ t('导出失败') }}：{{ exportError }}</div>
            </div>
          </section>

          <!-- 明细表 -->
          <section class="md-section md-table-section">
            <div class="md-table-bar">
              <div class="md-table-title">
                <b>{{ t(datasetLabel) }}</b>
                <span class="mono md-table-name">{{ datasetTable }}</span>
                <span class="md-muted">{{ t('共 {total} 条', { total: fmtNum(total, 0) }) }}</span>
                <span v-if="recordsLoading" class="md-muted">{{ t('加载中…') }}</span>
              </div>
              <div class="md-pager">
                <label class="md-select-wrap md-page-size">
                  <span>{{ t('每页') }}</span>
                  <select v-model.number="pageSize" class="md-select" @change="changePageSize">
                    <option v-for="n in PAGE_SIZES" :key="n" :value="n">{{ n }}</option>
                  </select>
                  <span>{{ t('条') }}</span>
                </label>
                <button type="button" class="md-btn small" :disabled="page <= 1 || recordsLoading" @click="goPage(1)">
                  {{ t('首页') }}
                </button>
                <button type="button" class="md-btn small" :disabled="page <= 1 || recordsLoading" @click="goPage(page - 1)">
                  {{ t('上一页') }}
                </button>
                <span class="md-page-info">
                  {{ t('第 {page} / {pages} 页', { page: page, pages: totalPages || 1 }) }}
                </span>
                <button type="button" class="md-btn small" :disabled="page >= totalPages || recordsLoading" @click="goPage(page + 1)">
                  {{ t('下一页') }}
                </button>
                <button type="button" class="md-btn small" :disabled="page >= totalPages || recordsLoading" @click="goPage(totalPages)">
                  {{ t('末页') }}
                </button>
              </div>
            </div>

            <div v-if="recordsError" class="md-alert error">
              <span>{{ t('查询明细失败') }}：{{ recordsError }}</span>
              <button type="button" class="md-btn small" @click="loadRecords">{{ t('重试') }}</button>
            </div>

            <div v-if="recordsLoading && !rows.length" class="md-loading">
              {{ t('正在查询数据库…') }}
            </div>
            <div v-else-if="!rows.length && !recordsError" class="md-empty">
              <div>{{ t('当前筛选条件下暂无明细数据') }}</div>
              <button type="button" class="md-btn small" @click="loadRecords">{{ t('重试') }}</button>
            </div>
            <div v-else class="md-table-wrap">
              <table class="md-table">
                <thead>
                  <tr>
                    <th class="md-col-expand"></th>
                    <th v-for="col in columns" :key="col">{{ col }}</th>
                  </tr>
                </thead>
                <tbody>
                  <template v-for="(row, idx) in rows" :key="rowKey(row, idx)">
                    <tr class="md-data-row" :class="{ expanded: !!expanded[idx] }">
                      <td class="md-col-expand">
                        <button
                          type="button"
                          class="md-expand-btn"
                          :aria-expanded="!!expanded[idx]"
                          :aria-label="expanded[idx] ? t('收起') : t('展开')"
                          :title="expanded[idx] ? t('收起') : t('展开')"
                          @click="toggleExpand(idx)"
                        >
                          {{ expanded[idx] ? '▾' : '▸' }}
                        </button>
                      </td>
                      <td v-for="col in columns" :key="col" :title="cellText(row[col])">
                        <span class="md-cell" :class="{ 'is-null': isBlank(row[col]) }">{{ cellText(row[col]) }}</span>
                      </td>
                    </tr>
                    <tr v-if="expanded[idx]" class="md-expand-row">
                      <td :colspan="columns.length + 1">
                        <div class="md-expand-grid">
                          <div class="md-expand-block">
                            <div class="md-expand-title">{{ t('原始记录字段') }}（{{ datasetTable }}）</div>
                            <dl class="md-kv">
                              <template v-for="[k, v] in rawEntries(row)" :key="k">
                                <dt>{{ k }}</dt>
                                <dd>
                                  <pre v-if="typeof v === 'object' && v !== null">{{ prettyValue(v) }}</pre>
                                  <span v-else :class="{ 'is-null': isBlank(v) }">{{ prettyValue(v) }}</span>
                                </dd>
                              </template>
                            </dl>
                          </div>
                          <div class="md-expand-block">
                            <div class="md-expand-title">{{ t('指标关联上下文') }}</div>
                            <dl v-if="row._drilldown && Object.keys(row._drilldown).length" class="md-kv">
                              <template v-for="[k, v] in Object.entries(row._drilldown)" :key="k">
                                <dt>{{ k }}</dt>
                                <dd>
                                  <pre v-if="typeof v === 'object' && v !== null">{{ prettyValue(v) }}</pre>
                                  <span v-else :class="{ 'is-null': isBlank(v) }">{{ prettyValue(v) }}</span>
                                </dd>
                              </template>
                            </dl>
                            <div v-else class="md-muted">—</div>
                          </div>
                        </div>
                      </td>
                    </tr>
                  </template>
                </tbody>
              </table>
            </div>

            <div v-if="badnessDiagnostics && datasetUsesBadness" class="md-diag">
              <span>{{ t('不良明细匹配诊断') }}：</span>
              <span>{{ t('原始行') }} {{ badnessDiagnostics.rows ?? '—' }}</span>
              <span>{{ t('已匹配供应商') }} {{ badnessDiagnostics.matched ?? '—' }}</span>
              <span>{{ t('未匹配') }} {{ badnessDiagnostics.unmatched ?? '—' }}</span>
              <span v-if="badnessDiagnostics.unmatchedWarning" class="md-warn-text">{{ t('存在未关联检验主表的异常记录') }}</span>
            </div>
          </section>
        </div>
      </aside>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue';
import { useLocale } from '@/i18n';
import { pageMeta } from '@/api/http';
import {
  getFullSupplierProfileDrilldownSummary,
  getFullSupplierProfileDrilldownRecords,
  downloadFullSupplierProfileDrilldown,
} from '@/api';

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  code: { type: String, default: '' },
  supplierName: { type: String, default: '' },
  metricKey: { type: String, default: 'iqc_pass_rate' },
  start: { type: String, default: '' },
  end: { type: String, default: '' },
  snapshotDate: { type: String, default: '' },
  dimension: { type: String, default: 'incoming' },
  source: { type: String, default: 'profile' },
});
const emit = defineEmits(['update:modelValue']);
const { t } = useLocale();

const PAGE_SIZES = [20, 50, 100, 200];
const DIMENSION_CONFIG = {
  incoming: {
    label: '来料合格率',
    defaultDataset: 'inspection',
    datasets: [
      { key: 'inspection', label: '来料检验主表', table: 'ods_qms_incoming_inspection', supportedMetrics: ['all', 'pass_rate', 'ppm', 'critical', 'repeat'], supportsLevel: true, supportsNg: true, rowCount: null },
      { key: 'badness', label: '来料不良明细', table: 'ods_qms_incoming_badness', supportedMetrics: ['all', 'pass_rate', 'ppm', 'critical', 'repeat'], supportsLevel: true, supportsNg: true, rowCount: null },
      { key: 'reject', label: '不合格品处置单', table: 'ods_qms_reject_disposition', supportedMetrics: ['all', 'critical', 'repeat', 'chg_cnt', 'chg_material_cnt', 'claim_cnt', 'claim_amount'], supportsLevel: true, supportsNg: false, rowCount: null },
      { key: 'quality_issue', label: '质量改进问题单', table: 'ods_srm_quality_issue', supportedMetrics: ['all', 'rw_close_rate', 'rw_overdue', 'rw_8d_ontime_rate', 'rw_recurrence', 'claim_amount'], supportsLevel: false, supportsNg: false, rowCount: null },
    ],
    metricLabels: {
      all: '全部', pass_rate: '批次合格率', ppm: '不合格 PPM', critical: '致命缺陷数', repeat: '重复不合格率',
    },
    metricAliases: {
      iqc_pass_rate: 'pass_rate', iqc_ppm: 'ppm', iqc_critical_cnt: 'critical', iqc_repeat_rate: 'repeat',
      pass_rate: 'pass_rate', ppm: 'ppm', critical: 'critical', repeat: 'repeat', all: 'all',
    },
  },
  process: {
    label: '过程能力',
    defaultDataset: 'process_detail',
    datasets: [
      { key: 'process_detail', label: '过程参数明细', table: 'ods_srm_process_param_detail', supportedMetrics: ['all', 'cpk_min', 'spc_red', 'spc_judge', 'cpk_ok_pct'], supportsLevel: false, supportsNg: false, rowCount: null },
      { key: 'process_param', label: '过程参数主表', table: 'ods_srm_process_param', supportedMetrics: ['all'], supportsLevel: false, supportsNg: false, rowCount: null },
    ],
    metricLabels: {
      all: '全部', cpk_min: '最小 Cpk', spc_red: 'SPC 红灯数', spc_judge: '判异次数', cpk_ok_pct: 'Cpk 达标特性占比',
    },
    metricAliases: {
      cpk_min: 'cpk_min', spc_red: 'spc_red', spc_judge: 'spc_judge', cpk_ok_pct: 'cpk_ok_pct', all: 'all',
    },
  },
  delivery: {
    label: '交付履约',
    defaultDataset: 'delivery',
    datasets: [
      { key: 'delivery', label: '交付履约记录', table: 'mes_supplier_delivery', supportedMetrics: ['all', 'otd_rate', 'avg_delay_days', 'shortage_rate'], supportsLevel: false, supportsNg: false, rowCount: null },
    ],
    metricLabels: {
      all: '全部', otd_rate: '准时交付率', avg_delay_days: '平均延迟天数', shortage_rate: '缺件率',
    },
    metricAliases: {
      otd_rate: 'otd_rate', avg_delay_days: 'avg_delay_days', shortage_rate: 'shortage_rate', all: 'all',
    },
  },
  rectify: {
    label: '整改及时率',
    defaultDataset: 'quality_issue',
    datasets: [
      { key: 'quality_issue', label: '质量改进问题单', table: 'ods_srm_quality_issue', supportedMetrics: ['all', 'rw_close_rate', 'rw_overdue', 'rw_8d_ontime_rate', 'rw_recurrence', 'claim_amount'], supportsLevel: false, supportsNg: false, rowCount: null },
    ],
    metricLabels: {
      all: '全部', rw_close_rate: '闭环率', rw_overdue: '超期工单数', rw_8d_ontime_rate: '8D 及时率', rw_recurrence: '复发次数', claim_amount: '质量损失金额',
    },
    metricAliases: {
      rw_close_rate: 'rw_close_rate', rw_overdue: 'rw_overdue', rw_8d_ontime_rate: 'rw_8d_ontime_rate', rw_recurrence: 'rw_recurrence', all: 'all',
    },
  },
  change_claim: {
    label: '变更与索赔',
    defaultDataset: 'reject',
    datasets: [
      { key: 'reject', label: '不合格品处置单', table: 'ods_qms_reject_disposition', supportedMetrics: ['all', 'chg_cnt', 'chg_material_cnt', 'claim_cnt', 'claim_amount'], supportsLevel: true, supportsNg: false, rowCount: null },
      { key: 'quality_issue', label: '质量改进问题单（SRM 参考）', table: 'ods_srm_quality_issue', supportedMetrics: ['all', 'claim_amount'], supportsLevel: false, supportsNg: false, rowCount: null },
    ],
    metricLabels: {
      all: '全部', chg_cnt: '变更/让步接收批次', chg_material_cnt: '涉及物料种类', claim_cnt: '退货批次', claim_amount: '质量损失金额',
    },
    metricAliases: {
      chg_cnt: 'chg_cnt', chg_material_cnt: 'chg_material_cnt', claim_cnt: 'claim_cnt', claim_amount: 'claim_amount', all: 'all',
    },
  },
};
const DIMENSION_ALIASES = { change: 'change_claim', claim: 'change_claim', 'change-claim': 'change_claim' };
const open = computed(() => !!props.modelValue);
const drawerEl = ref(null);
const summaryData = ref(null);
const recordsMeta = ref(null);
const rows = ref([]);
const summaryLoading = ref(false);
const recordsLoading = ref(false);
const summaryError = ref('');
const recordsError = ref('');
const exportLoading = ref(false);
const exportMsg = ref('');
const exportError = ref('');
const windowError = ref('');

const draft = reactive({ start: '', end: '' });
const applied = reactive({ start: '', end: '', snapshotDate: '' });
const dataset = ref('inspection');
const metric = ref('all');
const qDraft = ref('');
const qApplied = ref('');
const level = ref('');
const ngOnly = ref(false);
const order = ref('desc');
const page = ref(1);
const pageSize = ref(50);
const expanded = ref({});

let summaryReqId = 0;
let recordsReqId = 0;
let prevBodyOverflow = '';
let wasOpen = false;

const dimensionKey = computed(() => {
  const raw = String(props.dimension || 'incoming').trim().toLowerCase();
  const normalized = DIMENSION_ALIASES[raw] || raw;
  return DIMENSION_CONFIG[normalized] ? normalized : 'incoming';
});
const dimConfig = computed(() => DIMENSION_CONFIG[dimensionKey.value] || DIMENSION_CONFIG.incoming);
function datasetLabelOf(key) {
  const found = (dimConfig.value.datasets || []).find((d) => d.key === key);
  return found?.label || key;
}
function canonicalMetric(value) {
  const aliases = dimConfig.value.metricAliases || {};
  return aliases[String(value || '').trim()] || 'all';
}
function defaultDatasetForMetric(metricValue) {
  if (dimensionKey.value === 'incoming' && metricValue === 'critical') return 'badness';
  return dimConfig.value.defaultDataset || 'inspection';
}
function normalizeValue(v) {
  return v === undefined || v === null ? '' : String(v);
}
function cleanParams(obj) {
  const out = {};
  for (const [k, v] of Object.entries(obj || {})) {
    if (v === undefined || v === null || v === '') continue;
    out[k] = v;
  }
  return out;
}

const activeMetricLabel = computed(() => t((dimConfig.value.metricLabels || {})[metric.value] || metric.value));
const activeWindow = computed(() => {
  const w = recordsMeta.value?.window || summaryData.value?.window;
  if (w && (w.start || w.end)) return { start: w.start || '—', end: w.end || '—' };
  return { start: applied.start || '—', end: applied.end || '—' };
});
const summaryCards = computed(() => (Array.isArray(summaryData.value?.cards) ? summaryData.value.cards : []));
const snapshot = computed(() => summaryData.value?.snapshot || null);
const definitions = computed(() => summaryData.value?.definitions || null);
const definitionFields = computed(() => {
  const defs = definitions.value || {};
  if (Array.isArray(defs.fields) && defs.fields.length) {
    return defs.fields.map((f) => ({ label: f.label || '', value: f.value ?? '—' }));
  }
  return [
    { label: '合格判定关键字', value: (defs.okKeywords || []).join(' / ') || '—' },
    { label: '不合格判定关键字', value: (defs.ngKeywords || []).join(' / ') || '—' },
    { label: '致命等级', value: defs.criticalLevel || '—' },
    { label: '重复阈值（批）', value: defs.repeatMinLots ?? '—' },
    { label: '无检验数量时使用 AOG', value: defs.useAogWhenZero ? '是' : '否' },
  ];
});
const snapshotBadge = computed(() => {
  const s = snapshot.value;
  if (!s || !s.available) return null;
  const date = s.snapshotDate ? ` · ${s.snapshotDate}` : '';
  if (s.matchesLive) return { tone: 'ok', text: t('与画像快照一致') + date };
  if (!s.sameWindow) return { tone: 'warn', text: t('快照窗口与当前窗口不同') + date };
  return { tone: 'bad', text: t('与画像快照存在差异') + date };
});
const datasets = computed(() => {
  const list = recordsMeta.value?.datasets;
  if (Array.isArray(list) && list.length) return list;
  const sm = summaryData.value?.datasets;
  if (Array.isArray(sm) && sm.length) return sm;
  return dimConfig.value.datasets || [];
});
const currentDatasetMeta = computed(() => {
  const found = datasets.value.find((d) => d.key === dataset.value);
  if (found) return found;
  return (dimConfig.value.datasets || []).find((d) => d.key === dataset.value) || (dimConfig.value.datasets || [])[0] || {};
});
const datasetLabel = computed(() => currentDatasetMeta.value?.label || datasetLabelOf(dataset.value));
const datasetTable = computed(() => currentDatasetMeta.value?.table || '');
const metricOptions = computed(() => {
  const allowed = Array.isArray(currentDatasetMeta.value?.supportedMetrics) && currentDatasetMeta.value.supportedMetrics.length
    ? currentDatasetMeta.value.supportedMetrics
    : ['all'];
  return allowed.map((key) => ({ key, label: t((dimConfig.value.metricLabels || {})[key] || key) }));
});
const levelDisabled = computed(() => {
  if (typeof currentDatasetMeta.value?.supportsLevel === 'boolean') return !currentDatasetMeta.value.supportsLevel;
  return dataset.value === 'quality_issue';
});
const ngDisabled = computed(() => {
  if (typeof currentDatasetMeta.value?.supportsNg === 'boolean') return !currentDatasetMeta.value.supportsNg;
  return !['inspection', 'badness'].includes(dataset.value);
});
const levelOptions = computed(() => {
  const map = definitions.value?.defectLevelMap || {};
  const out = [];
  for (const v of Object.values(map)) {
    const s = String(v || '').trim();
    if (s && !out.includes(s)) out.push(s);
  }
  if (!out.length) return ['致命', '严重', '轻微'];
  return out;
});
const activeWarnings = computed(() => {
  const out = [];
  const seen = new Set();
  const all = [
    ...(Array.isArray(summaryData.value?.warnings) ? summaryData.value.warnings : []),
    ...(Array.isArray(recordsMeta.value?.warnings) ? recordsMeta.value.warnings : []),
  ];
  for (const w of all) {
    if (!w) continue;
    const key = `${w.code || ''}|${w.message || ''}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(w);
  }
  return out;
});
const incompleteWarning = computed(() => activeWarnings.value.some((w) => /truncat|fail|unavail|missing|error/i.test(String(w.code || ''))));
const columns = computed(() => {
  const cols = recordsMeta.value?.columns;
  if (Array.isArray(cols) && cols.length) return cols;
  const seen = new Set();
  for (const row of rows.value) {
    for (const k of Object.keys(row || {})) {
      if (k !== '_drilldown') seen.add(k);
    }
  }
  return [...seen];
});
const total = computed(() => {
  const n = Number(recordsMeta.value?.total);
  return Number.isFinite(n) ? n : rows.value.length;
});
const totalPages = computed(() => {
  const pages = Number(recordsMeta.value?.totalPages);
  if (Number.isFinite(pages) && pages > 0) return pages;
  const tpages = Math.ceil(total.value / Math.max(1, pageSize.value));
  return Math.max(1, tpages);
});
const badnessDiagnostics = computed(() => recordsMeta.value?.badnessDiagnostics || summaryData.value?.badnessDiagnostics || null);
const datasetUsesBadness = computed(() => ['inspection', 'badness'].includes(dataset.value));

function formatWithUnit(n, unit) {
  const u = String(unit || '').trim();
  if (!u) return fmtNum(n, 2);
  if (u === '%') return `${trimNumber(n, 2)}%`;
  if (u.toUpperCase() === 'PPM') return `${fmtNum(n, 2)} PPM`;
  if (u === '项') return `${fmtNum(n, 0)} ${t('项')}`;
  if (u === '万元') return `${fmtNum(n, 2)} ${t('万元')}`;
  if (['天', '批', '种', '次', '张', '件'].includes(u)) return `${fmtNum(n, 2)} ${t(u)}`;
  return `${fmtNum(n, 2)} ${u}`;
}
function metricValueText(card) {
  if (!card) return '—';
  if (card.value === null || card.value === undefined || card.value === '') return '—';
  const n = Number(card.value);
  if (!Number.isFinite(n)) return String(card.value);
  return formatWithUnit(n, card.unit);
}
function fmtRawMetric(value, unit) {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  return formatWithUnit(n, unit);
}
function fmtDiff(value, unit) {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  const sign = n > 0 ? '+' : '';
  return `${sign}${fmtRawMetric(n, unit)}`;
}
function trimNumber(n, digits = 2) {
  if (!Number.isFinite(Number(n))) return '—';
  const fixed = Number(n).toFixed(digits);
  return fixed.includes('.') ? fixed.replace(/\.?0+$/, '') : fixed;
}
function fmtNum(value, digits = 2) {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  const text = trimNumber(n, digits);
  const neg = text.startsWith('-');
  const body = neg ? text.slice(1) : text;
  const [intPart, decPart] = body.split('.');
  const withSep = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return `${neg ? '-' : ''}${withSep}${decPart ? '.' + decPart : ''}`;
}
function labelText(label) {
  if (!label) return '';
  return t(label);
}
function cardNote(card) {
  if (card && card.note) return t(card.note);
  if (card?.key === 'iqc_critical_cnt' && card.extra && card.extra.badnessPresent === false) {
    return t('窗口内无不良明细，指标为空');
  }
  return t('暂不可用');
}
function isCardActive(card) {
  return card && (card.dataset === dataset.value) && (card.metric === metric.value);
}
function isBlank(v) {
  return v === null || v === undefined || v === '';
}
function cellText(value) {
  if (isBlank(value)) return '—';
  if (typeof value === 'boolean') return value ? t('是') : t('否');
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}
function prettyValue(value) {
  if (isBlank(value)) return '—';
  if (typeof value === 'boolean') return value ? t('是') : t('否');
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value, null, 2);
    } catch {
      return String(value);
    }
  }
  return String(value);
}
function rawEntries(row) {
  return Object.entries(row || {}).filter(([k]) => k !== '_drilldown');
}
function rowKey(row, idx) {
  const id = row?.id ?? row?.fb_id ?? row?.apply_no ?? row?.inspection_id ?? row?.delivery_no ?? row?.process_param_id ?? row?.process_param_no;
  return `${id ?? 'row'}-${idx}`;
}

function buildRecordParams(includePage) {
  const params = {
    dimension: dimensionKey.value,
    dataset: dataset.value,
    metric: metric.value,
    start: applied.start || undefined,
    end: applied.end || undefined,
    snapshot_date: applied.snapshotDate || undefined,
    q: qApplied.value || undefined,
    level: levelDisabled.value ? undefined : (level.value || undefined),
    ng_only: ngOnly.value && !ngDisabled.value ? 1 : 0,
    order: order.value,
  };
  if (includePage) {
    params.page = page.value;
    params.page_size = pageSize.value;
  }
  return cleanParams(params);
}

async function loadSummary() {
  if (!props.code) return;
  const reqId = ++summaryReqId;
  summaryLoading.value = true;
  summaryError.value = '';
  try {
    const data = await getFullSupplierProfileDrilldownSummary(
      props.code,
      cleanParams({
        dimension: dimensionKey.value,
        start: applied.start || undefined,
        end: applied.end || undefined,
        snapshot_date: applied.snapshotDate || undefined,
      }),
    );
    if (reqId !== summaryReqId) return;
    summaryData.value = data || null;
  } catch (err) {
    if (reqId !== summaryReqId) return;
    summaryData.value = null;
    summaryError.value = err?.message || t('查询汇总失败');
  } finally {
    if (reqId === summaryReqId) summaryLoading.value = false;
  }
}

async function loadRecords() {
  if (!props.code) return;
  const reqId = ++recordsReqId;
  recordsLoading.value = true;
  recordsError.value = '';
  expanded.value = {};
  try {
    const data = await getFullSupplierProfileDrilldownRecords(props.code, buildRecordParams(true));
    if (reqId !== recordsReqId) return;
    rows.value = Array.isArray(data) ? data : [];
    recordsMeta.value = pageMeta(data) || null;
  } catch (err) {
    if (reqId !== recordsReqId) return;
    rows.value = [];
    recordsMeta.value = null;
    recordsError.value = err?.message || t('查询明细失败');
  } finally {
    if (reqId === recordsReqId) recordsLoading.value = false;
  }
}

function loadAll() {
  loadSummary();
  loadRecords();
}
function refresh() {
  loadSummary();
  loadRecords();
}

function initialize() {
  const canonical = canonicalMetric(props.metricKey);
  dataset.value = defaultDatasetForMetric(canonical);
  metric.value = canonical;
  draft.start = normalizeValue(props.start);
  draft.end = normalizeValue(props.end);
  applied.start = draft.start;
  applied.end = draft.end;
  applied.snapshotDate = normalizeValue(props.snapshotDate);
  qDraft.value = '';
  qApplied.value = '';
  level.value = '';
  ngOnly.value = false;
  order.value = 'desc';
  page.value = 1;
  pageSize.value = 50;
  expanded.value = {};
  windowError.value = '';
  summaryError.value = '';
  recordsError.value = '';
  exportError.value = '';
  exportMsg.value = '';
  summaryData.value = null;
  recordsMeta.value = null;
  rows.value = [];
  summaryReqId += 1;
  recordsReqId += 1;
  loadAll();
}

function applyWindow() {
  windowError.value = '';
  if (draft.start && draft.end && draft.start > draft.end) {
    windowError.value = t('开始日期不能晚于结束日期');
    return;
  }
  applied.start = normalizeValue(draft.start);
  applied.end = normalizeValue(draft.end);
  page.value = 1;
  loadAll();
}
function resetWindow() {
  draft.start = normalizeValue(props.start);
  draft.end = normalizeValue(props.end);
  applyWindow();
}

function selectMetricCard(card) {
  if (!card) return;
  if (card.dataset) dataset.value = card.dataset;
  if (card.metric) metric.value = card.metric;
  if (levelDisabled.value) level.value = '';
  if (ngDisabled.value) ngOnly.value = false;
  page.value = 1;
  expanded.value = {};
  loadRecords();
}
function selectDataset(key) {
  if (!key || dataset.value === key) return;
  dataset.value = key;
  if (levelDisabled.value) level.value = '';
  if (ngDisabled.value) ngOnly.value = false;
  const allowed = metricOptions.value.map((o) => o.key);
  if (!allowed.includes(metric.value)) metric.value = 'all';
  page.value = 1;
  expanded.value = {};
  loadRecords();
}
function selectMetric(key) {
  if (!key || metric.value === key) return;
  metric.value = key;
  page.value = 1;
  expanded.value = {};
  loadRecords();
}
function applySearch() {
  qApplied.value = String(qDraft.value || '').trim();
  page.value = 1;
  loadRecords();
}
function clearSearch() {
  qDraft.value = '';
  qApplied.value = '';
  page.value = 1;
  loadRecords();
}
function applyFilterChange() {
  page.value = 1;
  loadRecords();
}
function changePageSize() {
  page.value = 1;
  loadRecords();
}
function goPage(target) {
  const next = Math.min(Math.max(1, Number(target) || 1), totalPages.value);
  if (next === page.value) return;
  page.value = next;
  loadRecords();
}
function toggleExpand(idx) {
  expanded.value = { ...expanded.value, [idx]: !expanded.value[idx] };
}

async function exportCsv() {
  if (exportLoading.value) return;
  exportLoading.value = true;
  exportMsg.value = '';
  exportError.value = '';
  try {
    const res = await downloadFullSupplierProfileDrilldown(props.code, buildRecordParams(false));
    exportMsg.value = t('已开始下载：{name}', { name: res?.filename || 'CSV' });
  } catch (err) {
    exportError.value = err?.message || t('导出失败');
  } finally {
    exportLoading.value = false;
  }
}

function close() {
  emit('update:modelValue', false);
}
function onKeydown(e) {
  if (e.key === 'Escape') {
    e.preventDefault();
    close();
  }
}
function attach() {
  if (typeof document === 'undefined') return;
  prevBodyOverflow = document.body.style.overflow;
  document.body.style.overflow = 'hidden';
  document.addEventListener('keydown', onKeydown);
}
function detach() {
  if (typeof document === 'undefined') return;
  document.body.style.overflow = prevBodyOverflow;
  document.removeEventListener('keydown', onKeydown);
}

watch(
  () => [props.modelValue, props.code, props.metricKey, props.start, props.end, props.snapshotDate, props.dimension],
  (vals) => {
    const isOpen = !!vals[0];
    if (isOpen) {
      if (!wasOpen) attach();
      wasOpen = true;
      initialize();
    } else {
      if (wasOpen) {
        detach();
        summaryReqId += 1;
        recordsReqId += 1;
        summaryLoading.value = false;
        recordsLoading.value = false;
      }
      wasOpen = false;
    }
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  if (wasOpen) detach();
  summaryReqId += 1;
  recordsReqId += 1;
});
</script>

<style scoped>
.md-mask {
  position: fixed;
  inset: 0;
  z-index: 3000;
  display: flex;
  justify-content: flex-end;
  background: rgba(15, 23, 42, 0.55);
  backdrop-filter: blur(2px);
}
.md-drawer {
  display: flex;
  flex-direction: column;
  width: min(1160px, 96vw);
  height: 100vh;
  background: #f8fafc;
  color: #0f172a;
  box-shadow: -18px 0 48px rgba(15, 23, 42, 0.25);
  outline: none;
}
.md-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 16px 22px 14px;
  background: linear-gradient(135deg, #991b1b 0%, #b91c1c 55%, #7f1d1d 100%);
  color: #fff;
}
.md-eyebrow {
  font-size: 12px;
  letter-spacing: 0.06em;
  opacity: 0.82;
}
.md-title {
  margin: 4px 0 6px;
  font-size: 20px;
  font-weight: 700;
  display: flex;
  align-items: center;
  gap: 10px;
}
.md-title-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 10px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.16);
  border: 1px solid rgba(255, 255, 255, 0.32);
  font-size: 12px;
  font-weight: 600;
}
.md-supplier {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-size: 13px;
  opacity: 0.95;
}
.md-code {
  padding: 1px 7px;
  border-radius: 5px;
  background: rgba(255, 255, 255, 0.14);
}
.md-window {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.md-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.md-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11px;
  background: rgba(255, 255, 255, 0.14);
  border: 1px solid rgba(255, 255, 255, 0.24);
}
.md-badge.live {
  background: #dcfce7;
  color: #166534;
  border-color: #86efac;
  font-weight: 700;
}
.md-badge.ok {
  background: #dcfce7;
  color: #166534;
  border-color: #86efac;
}
.md-badge.warn {
  background: #fef3c7;
  color: #92400e;
  border-color: #fcd34d;
}
.md-badge.bad {
  background: #fee2e2;
  color: #991b1b;
  border-color: #fca5a5;
}
.md-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.md-icon-btn {
  width: 32px;
  height: 32px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.35);
  background: rgba(255, 255, 255, 0.14);
  color: #fff;
  cursor: pointer;
  font-size: 15px;
  line-height: 1;
}
.md-icon-btn:hover {
  background: rgba(255, 255, 255, 0.25);
}
.md-body {
  flex: 1;
  overflow-y: auto;
  padding: 14px 22px 28px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.md-note {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  color: #1e3a8a;
  font-size: 12px;
  line-height: 1.55;
}
.md-section {
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 12px 14px;
}
.md-sec-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
}
.md-sec-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
}
.md-muted {
  color: #64748b;
  font-size: 12px;
}
.md-window-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px;
}
.md-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #475569;
}
.md-field label {
  font-weight: 600;
}
.md-field-btn {
  flex-direction: row;
  align-items: center;
  gap: 8px;
}
.md-input,
.md-select {
  height: 32px;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  background: #fff;
  color: #0f172a;
  padding: 0 8px;
  font-size: 13px;
  outline: none;
}
.md-input:focus,
.md-select:focus {
  border-color: #dc2626;
  box-shadow: 0 0 0 2px rgba(220, 38, 38, 0.14);
}
.md-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 32px;
  padding: 0 12px;
  border-radius: 8px;
  border: 1px solid #cbd5e1;
  background: #fff;
  color: #334155;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.md-btn:hover:not(:disabled) {
  border-color: #94a3b8;
  background: #f8fafc;
}
.md-btn.primary {
  border-color: #b91c1c;
  background: #b91c1c;
  color: #fff;
}
.md-btn.primary:hover:not(:disabled) {
  background: #991b1b;
  border-color: #991b1b;
}
.md-btn.ghost {
  background: transparent;
}
.md-head .md-btn.ghost {
  border-color: rgba(255, 255, 255, 0.35);
  color: #fff;
}
.md-head .md-btn.ghost:hover:not(:disabled) {
  background: rgba(255, 255, 255, 0.16);
}
.md-btn.small {
  height: 28px;
  padding: 0 9px;
  font-size: 12px;
}
.md-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.md-inline-error,
.md-inline-ok {
  width: 100%;
  font-size: 12px;
  padding: 6px 9px;
  border-radius: 8px;
}
.md-inline-error {
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #991b1b;
}
.md-inline-ok {
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  color: #166534;
}
.md-alert {
  border-radius: 10px;
  padding: 9px 12px;
  font-size: 12px;
  line-height: 1.55;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.md-alert.error {
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #991b1b;
}
.md-alert.warn {
  background: #fffbeb;
  border: 1px solid #fde68a;
  color: #92400e;
  display: block;
}
.md-alert-title {
  font-weight: 700;
  margin-bottom: 2px;
}
.md-alert-sub {
  margin-bottom: 4px;
}
.md-alert ul {
  margin: 4px 0 0;
  padding-left: 18px;
}
.md-alert code {
  margin-right: 6px;
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(146, 64, 14, 0.12);
  font-size: 11px;
}
.md-loading,
.md-empty {
  padding: 22px 12px;
  text-align: center;
  color: #64748b;
  font-size: 13px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}
.md-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 10px;
}
.md-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: linear-gradient(180deg, #fff 0%, #f8fafc 100%);
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s, transform 0.15s;
  outline: none;
}
.md-card:hover,
.md-card:focus-visible {
  border-color: #fca5a5;
  box-shadow: 0 4px 14px rgba(185, 28, 28, 0.1);
  transform: translateY(-1px);
}
.md-card.active {
  border-color: #b91c1c;
  box-shadow: 0 0 0 2px rgba(185, 28, 28, 0.14);
}
.md-card-name {
  font-size: 12px;
  color: #475569;
  font-weight: 600;
}
.md-card-value {
  font-size: 22px;
  font-weight: 800;
  color: #0f172a;
  line-height: 1.25;
  font-variant-numeric: tabular-nums;
}
.md-card-frac {
  font-size: 11px;
  color: #64748b;
  line-height: 1.45;
}
.md-card-note {
  font-size: 11px;
  color: #b45309;
}
.md-card-action {
  margin-top: 2px;
  font-size: 11px;
  color: #b91c1c;
  font-weight: 700;
}
.md-fresh {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed #e2e8f0;
  font-size: 11px;
  color: #64748b;
}
.md-fresh b {
  color: #334155;
  font-weight: 600;
}
.md-details > summary {
  cursor: pointer;
  font-size: 13px;
  font-weight: 700;
  color: #0f172a;
  list-style-position: inside;
}
.md-details-body {
  margin-top: 10px;
  font-size: 12px;
}
.md-compare-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  margin-bottom: 8px;
  color: #475569;
}
.md-compare-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.md-compare-table th,
.md-compare-table td {
  padding: 6px 8px;
  border-bottom: 1px solid #e2e8f0;
  text-align: left;
}
.md-compare-table th {
  background: #f8fafc;
  color: #475569;
  font-weight: 600;
}
.md-tag {
  display: inline-block;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}
.md-tag.ok {
  background: #dcfce7;
  color: #166534;
}
.md-tag.bad {
  background: #fee2e2;
  color: #991b1b;
}
.md-def-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 8px 14px;
  margin-bottom: 10px;
}
.md-def-grid > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: 8px;
  background: #f8fafc;
}
.md-def-grid span {
  color: #64748b;
  font-size: 11px;
}
.md-def-grid b {
  color: #0f172a;
  font-size: 12px;
  word-break: break-word;
}
.md-formula {
  padding: 7px 0;
  border-top: 1px dashed #e2e8f0;
  line-height: 1.55;
}
.md-formula-name {
  font-weight: 700;
  margin-bottom: 2px;
}
.md-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
}
.md-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.md-tab small {
  font-weight: 400;
  font-size: 10px;
  opacity: 0.75;
}
.md-tab em {
  font-style: normal;
  padding: 0 5px;
  border-radius: 999px;
  background: #e2e8f0;
  color: #334155;
  font-size: 10px;
}
.md-tab.active {
  border-color: #b91c1c;
  background: #fef2f2;
  color: #991b1b;
}
.md-tab.active em {
  background: #fecaca;
  color: #991b1b;
}
.md-filters {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.md-filter-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.md-filter-label {
  font-size: 12px;
  color: #475569;
  font-weight: 600;
}
.md-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.md-chip {
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid #cbd5e1;
  background: #fff;
  color: #475569;
  font-size: 12px;
  cursor: pointer;
}
.md-chip.active {
  border-color: #b91c1c;
  background: #b91c1c;
  color: #fff;
  font-weight: 600;
}
.md-search {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1 1 260px;
}
.md-search .md-input {
  flex: 1;
  min-width: 120px;
}
.md-select-wrap {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: #475569;
}
.md-check {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: #334155;
  cursor: pointer;
}
.md-check.disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.md-export {
  margin-left: auto;
}
.md-table-section {
  padding: 0;
  overflow: hidden;
}
.md-table-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  padding: 10px 12px;
  background: #fff;
  border-bottom: 1px solid #e2e8f0;
}
.md-table-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  font-size: 13px;
}
.md-table-name {
  padding: 1px 6px;
  border-radius: 5px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
}
.md-pager {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}
.md-page-size .md-select {
  height: 28px;
  padding: 0 4px;
}
.md-page-info {
  color: #475569;
  font-variant-numeric: tabular-nums;
}
.md-table-wrap {
  overflow: auto;
  max-height: 52vh;
  background: #fff;
}
.md-table {
  border-collapse: separate;
  border-spacing: 0;
  width: max-content;
  min-width: 100%;
  font-size: 12px;
}
.md-table th,
.md-table td {
  padding: 6px 8px;
  border-bottom: 1px solid #eef2f7;
  border-right: 1px solid #f1f5f9;
  text-align: left;
  vertical-align: top;
}
.md-table thead th {
  position: sticky;
  top: 0;
  z-index: 2;
  background: #f8fafc;
  color: #475569;
  font-weight: 700;
  white-space: nowrap;
}
.md-col-expand {
  width: 34px;
  min-width: 34px;
  position: sticky;
  left: 0;
  z-index: 3;
  background: #fff;
  text-align: center !important;
}
.md-table thead .md-col-expand {
  z-index: 4;
  background: #f8fafc;
}
.md-data-row:hover td {
  background: #fefce8;
}
.md-data-row.expanded td {
  background: #fff7ed;
}
.md-expand-btn {
  width: 22px;
  height: 22px;
  border-radius: 5px;
  border: 1px solid #cbd5e1;
  background: #fff;
  color: #475569;
  cursor: pointer;
  line-height: 1;
  font-size: 12px;
}
.md-cell {
  display: inline-block;
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
}
.md-cell.is-null,
.is-null {
  color: #94a3b8;
}
.md-expand-row td {
  background: #f8fafc;
  padding: 10px 12px;
}
.md-expand-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 12px;
}
.md-expand-block {
  min-width: 0;
}
.md-expand-title {
  font-size: 12px;
  font-weight: 700;
  color: #334155;
  margin-bottom: 6px;
}
.md-kv {
  display: grid;
  grid-template-columns: minmax(140px, 220px) minmax(0, 1fr);
  gap: 0;
  margin: 0;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  overflow: hidden;
  background: #fff;
}
.md-kv dt,
.md-kv dd {
  margin: 0;
  padding: 4px 7px;
  border-bottom: 1px solid #eef2f7;
  font-size: 11px;
  line-height: 1.5;
  word-break: break-word;
}
.md-kv dt {
  background: #f8fafc;
  color: #475569;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.md-kv dd {
  color: #0f172a;
  white-space: pre-wrap;
}
.md-kv pre {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.md-diag {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  padding: 8px 12px;
  border-top: 1px solid #e2e8f0;
  background: #f8fafc;
  font-size: 11px;
  color: #475569;
}
.md-warn-text {
  color: #b45309;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
@media (max-width: 760px) {
  .md-drawer {
    width: 100vw;
  }
  .md-head {
    padding: 12px 14px;
  }
  .md-body {
    padding: 10px 12px 24px;
  }
  .md-export {
    margin-left: 0;
  }
  .md-table-wrap {
    max-height: 46vh;
  }
}
</style>
