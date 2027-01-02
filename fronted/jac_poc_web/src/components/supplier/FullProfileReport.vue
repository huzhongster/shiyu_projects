<template>
  <article v-if="profile" class="fp-report">
    <div class="fp-page">
      <header class="hero">
        <div class="hero-inner">
          <div class="hero-main">
            <div class="eyebrow">{{ t('Supplier Quality Profile · 全量供应商画像') }}</div>
            <h1>{{ profile.name || '—' }}</h1>
            <div class="hero-sub">
              {{ t('供应商代码') }} <b class="mono">{{ profile.code || '—' }}</b>
              <span class="hero-sep">·</span>
              {{ t('画像窗口') }} <b>{{ windowStart }} ~ {{ windowEnd }}</b>
            </div>
            <div class="hero-chips">
              <span class="chip">{{ t('快照日期') }} <b>{{ profile.snapshotDate || '—' }}</b></span>
              <span class="chip">{{ t('已评维度') }} <b>{{ scoredDimCount }} / {{ dims.length }}</b></span>
              <span class="chip">{{ t('综合得分') }} <b>{{ fmtScore(profile.totalScore, 2) }}</b></span>
              <span class="chip">{{ t('风险等级') }} <b>{{ profile.riskLevel || '—' }}</b></span>
              <span v-if="profile.weightsVersion" class="chip">{{ t('口径版本') }} <b>{{ profile.weightsVersion }}</b></span>
              <span v-if="warnings.length" class="chip">{{ t('数据告警') }} <b>{{ warnings.length }}</b></span>
            </div>
          </div>
          <div class="hero-score">
            <svg viewBox="0 0 160 160" class="ring" role="img"
                 :aria-label="t('综合得分 {n}', { n: fmtScore(profile.totalScore, 1) })">
              <circle cx="80" cy="80" r="56" fill="none" stroke="rgba(255,255,255,.16)" stroke-width="11" />
              <circle cx="80" cy="80" r="56" fill="none" :stroke="ringColor" stroke-width="11" stroke-linecap="round"
                      :stroke-dasharray="ringDash" transform="rotate(-90 80 80)" />
              <text x="80" y="78" text-anchor="middle" font-size="38" font-weight="700" fill="#fff"
                    font-family="Microsoft YaHei, sans-serif">{{ fmtScore(profile.totalScore, 1) }}</text>
              <text x="80" y="98" text-anchor="middle" font-size="12" fill="rgba(255,255,255,.72)"
                    font-family="Microsoft YaHei, sans-serif">/ 100</text>
              <rect x="46" y="114" width="68" height="22" rx="11" fill="rgba(255,255,255,.12)"
                    stroke="rgba(255,255,255,.35)" />
              <text x="80" y="129" text-anchor="middle" font-size="11" font-weight="700" fill="#FDE68A"
                    font-family="Microsoft YaHei, sans-serif">{{ gradeShort }}</text>
            </svg>
            <div class="cap">
              <b>{{ t('五维加权综合得分') }}</b><br>
              {{ t('维度覆盖 {a} / {b}', { a: scoredDimCount, b: dims.length }) }}<br>
              {{ t('风险等级') }}：{{ profile.riskLevel || '—' }}
            </div>
          </div>
        </div>
      </header>

      <div class="kpis">
        <div v-for="dim in dims" :key="dim.code" class="kpi" :class="scoreTone(dim.score)">
          <div class="k-label">{{ dimName(dim) }}</div>
          <div class="k-val">{{ fmtScore(dim.score, 1) }}<small>{{ t('分') }}</small></div>
          <div class="k-sub">{{ t('权重') }} {{ weightText(dim.weight) }} · {{ t('贡献') }} {{ fmtScore(dim.contribution, 2) }}</div>
        </div>
      </div>

      <section class="fp-section">
        <div class="sec-head">
          <div class="sec-title">
            <div class="sec-no">00</div>
            <div>
              <h2>{{ t('五维评分总览') }}</h2>
              <p>{{ t('按既定权重展开；维度缺失时按中性分 80 记分，指标值与得分来自数据库画像快照。') }}</p>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th style="width:15%">{{ t('维度') }}</th>
                  <th style="width:9%" class="num">{{ t('权重') }}</th>
                  <th style="width:10%" class="center">{{ t('维度得分') }}</th>
                  <th style="width:9%" class="num">{{ t('贡献分') }}</th>
                  <th>{{ t('指标') }}</th>
                  <th style="width:13%">{{ t('状态') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="dim in dims" :key="dim.code" :class="{ 'dim-missing': dim.missing }">
                  <td class="strong">{{ dimName(dim) }}</td>
                  <td class="num">{{ weightText(dim.weight) }}</td>
                  <td class="center">
                    <span class="dim-score" :style="{ color: scoreColor(dim.score) }">
                      {{ fmtScore(dim.score, 1) }}
                    </span>
                  </td>
                  <td class="num">{{ fmtScore(dim.contribution, 2) }}</td>
                  <td class="inds">{{ indicatorNames(dim) }}</td>
                  <td><span class="status" :class="dimStatus(dim).cls">{{ dimStatus(dim).label }}</span></td>
                </tr>
                <tr v-if="!dims.length"><td colspan="6" class="muted">{{ t('暂无维度数据') }}</td></tr>
              </tbody>
            </table>
          </div>
          <div class="judgement">
            <div class="jcard" :class="riskCardClass(profile.riskLevel)">
              <div class="jt">{{ t('综合评级') }}</div>
              <div class="jh">{{ gradeText }}</div>
              <div class="jd">
                {{ t('综合得分 {s} / 100，风险等级 {r}。', {
                  s: fmtScore(profile.totalScore, 2), r: profile.riskLevel || '—',
                }) }}
              </div>
            </div>
            <div class="jcard blue">
              <div class="jt">{{ t('数据完整性') }}</div>
              <div class="jh">{{ t('已评 {a} / {b} 个维度', { a: scoredDimCount, b: dims.length }) }}</div>
              <div class="jd">{{ missingSummary }}</div>
            </div>
            <div class="jcard amber">
              <div class="jt">{{ t('关注重点') }}</div>
              <div class="jh">{{ weakestDim ? dimName(weakestDim) : t('暂无可用维度数据') }}</div>
              <div class="jd">{{ weakestSummary }}</div>
            </div>
          </div>
        </div>
      </section>

      <details v-for="(dim, idx) in dims" :key="dim.code" class="fold-section" :open="idx === 0">
        <summary class="sec-head fold-summary">
          <div class="sec-title">
            <div class="sec-no">{{ twoDigits(idx + 1) }}</div>
            <div>
              <h2>{{ dimName(dim) }}</h2>
              <p>{{ t('权重 {w} · 贡献 {c} 分', { w: weightText(dim.weight), c: fmtScore(dim.contribution, 2) }) }}</p>
            </div>
          </div>
          <div class="sec-score">
            <div class="dot" :style="{ background: scoreColor(dim.score) }">{{ twoDigits(idx + 1) }}</div>
            <div class="txt">
              {{ t('维度得分') }} <b>{{ fmtScore(dim.score, 1) }}</b> / 100 · {{ t('权重') }} {{ weightText(dim.weight) }}
            </div>
          </div>
          <span class="fold-toggle" aria-hidden="true"></span>
        </summary>
        <div class="fold-body">
          <div v-if="drillDefaultMetric(dim)" class="drill-banner">
            <div class="drill-banner-text">
              <b>{{ t('{dim}指标支持实时明细钻取', { dim: dimName(dim) }) }}</b>
              <span>{{ t('点击任一指标旁的「实时查明细」，实时查询业务库原始表并展示全部字段；支持按数据集、指标、关键字筛选并导出 CSV。') }}</span>
            </div>
            <button type="button" class="drill-btn solid" @click="openDrill(dim, null, drillDefaultMetric(dim))">
              {{ t('实时查询{dim}明细', { dim: dimName(dim) }) }}
            </button>
          </div>
          <div v-if="dim.missing" class="callout warn">
            <div class="ct">{{ t('该维度数据缺失') }}</div>
            {{ t('统计窗口内没有可用于该维度的有效指标，系统按中性分 80 记分；请核对上游数据是否已采集。') }}
          </div>
          <div v-if="(dim.missingParts || []).length" class="callout warn">
            <div class="ct">{{ t('部分来源维度缺失') }}</div>
            {{ t('缺失来源：{list}', { list: missingPartsText(dim) }) }}
          </div>
          <div class="card mt14">
            <div class="card-h">
              <h3>{{ t('指标得分明细') }}</h3>
              <span class="h-note">{{ t('指标得分 = 锚点插值 · 维度得分按指标权重汇总') }}</span>
            </div>
            <div class="table-wrap">
              <table class="ind-table">
                <thead>
                  <tr>
                    <th>{{ t('指标') }}</th>
                    <th>{{ t('实测值') }}</th>
                    <th class="num">{{ t('指标得分') }}</th>
                    <th class="num">{{ t('权重') }}</th>
                    <th>{{ t('得分条') }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="ind in dim.indicators || []" :key="`${dim.code}-${ind.key}`">
                    <td>
                      <span class="strong">{{ indName(ind) }}</span>
                      <span v-if="ind.sourceDim" class="src-tag">{{ sourceDimLabel(ind.sourceDim) }}</span>
                      <button
                        v-if="drillMetricKey(dim, ind)"
                        type="button"
                        class="drill-btn"
                        @click.stop="openDrill(dim, ind)"
                      >
                        {{ t('实时查明细') }}
                      </button>
                    </td>
                    <td class="mono">{{ indicatorText(ind) }}</td>
                    <td class="num">
                      <span class="pill" :style="scorePillStyle(ind.score)">{{ fmtScore(ind.score, 1) }}</span>
                    </td>
                    <td class="num">{{ weightText(ind.weight) }}</td>
                    <td>
                      <div class="score-line">
                        <div class="score-track lg">
                          <div class="score-fill" :style="{ width: barWidth(ind.score), background: scoreColor(ind.score) }"></div>
                        </div>
                        <span>{{ fmtScore(ind.score, 0) }}</span>
                      </div>
                    </td>
                  </tr>
                  <tr v-if="!(dim.indicators || []).length">
                    <td colspan="5" class="muted">{{ t('该维度暂无指标明细') }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </details>

      <details class="fold-section">
        <summary class="sec-head fold-summary">
          <div class="sec-title">
            <div class="sec-no">{{ twoDigits(dims.length + 1) }}</div>
            <div>
              <h2>{{ t('数据口径与附录') }}</h2>
              <p>{{ t('画像窗口、数据源行数、权重版本与告警') }}</p>
            </div>
          </div>
          <span class="fold-toggle" aria-hidden="true"></span>
        </summary>
        <div class="fold-body">
          <div class="appendix">
            <div class="def-grid">
              <div class="def-row"><span class="dk">{{ t('快照日期') }}</span><span class="dv">{{ profile.snapshotDate || '—' }}</span></div>
              <div class="def-row"><span class="dk">{{ t('画像窗口') }}</span><span class="dv">{{ windowStart }} ~ {{ windowEnd }}</span></div>
              <div class="def-row"><span class="dk">{{ t('计算时间') }}</span><span class="dv">{{ profile.computedAt || '—' }}</span></div>
              <div class="def-row"><span class="dk">{{ t('权重版本') }}</span><span class="dv">{{ profile.weightsVersion || '—' }}</span></div>
            </div>
            <template v-if="sourceEntries.length">
              <div class="sub-h mt18">{{ t('数据源行数') }}</div>
              <div class="def-grid">
                <div v-for="[k, v] in sourceEntries" :key="k" class="def-row">
                  <span class="dk">{{ sourceLabel(k) }}</span>
                  <span class="dv">{{ fmtCount(v) }}</span>
                </div>
              </div>
            </template>
            <template v-if="warnings.length">
              <div class="sub-h mt18">{{ t('画像告警') }}</div>
              <ul class="dq-list">
                <li v-for="(w, i) in warnings" :key="i">
                  <b>{{ w.code || 'warning' }}</b>：{{ w.message || '' }}
                </li>
              </ul>
            </template>
            <div v-if="!sourceEntries.length && !warnings.length" class="muted mt14">
              {{ t('暂无附加数据口径信息') }}
            </div>
          </div>
        </div>
      </details>
    </div>
    <MetricDrilldownDrawer
      v-model="drill.open"
      :code="drill.code"
      :supplier-name="drill.name"
      :metric-key="drill.metricKey"
      :start="drill.start"
      :end="drill.end"
      :snapshot-date="drill.snapshotDate"
      :dimension="drill.dimension"
      source="profile"
    />
  </article>
</template>

<script setup>
import { computed, reactive, watch } from 'vue';
import { useLocale } from '@/i18n';
import { fmtCount, fmtScore } from '@/utils/supplierProfile';
import MetricDrilldownDrawer from './MetricDrilldownDrawer.vue';

const props = defineProps({
  profile: { type: Object, required: true },
});
const { t } = useLocale();

const DIM_NAMES = {
  incoming: '来料合格率',
  process: '过程能力',
  delivery: '交付履约',
  rectify: '整改及时率',
  change_claim: '变更与索赔',
};
const SOURCE_LABELS = {
  inspections: '来料检验',
  badness: '来料不良明细',
  process_params: 'SRM 过程参数',
  process_details: '过程参数明细',
  quality_issues: 'SRM 质量问题',
  reject_dispositions: '不合格品处置',
  delivery: 'MES 交付记录',
};
const DIM_ORDER = ['incoming', 'process', 'delivery', 'rectify', 'change_claim'];
const DRILL_METRIC_KEYS = {
  iqc_pass_rate: { dimension: 'incoming', metric: 'iqc_pass_rate' },
  iqc_ppm: { dimension: 'incoming', metric: 'iqc_ppm' },
  iqc_critical_cnt: { dimension: 'incoming', metric: 'iqc_critical_cnt' },
  iqc_repeat_rate: { dimension: 'incoming', metric: 'iqc_repeat_rate' },
  cpk_min: { dimension: 'process', metric: 'cpk_min' },
  spc_red: { dimension: 'process', metric: 'spc_red' },
  spc_judge: { dimension: 'process', metric: 'spc_judge' },
  cpk_ok_pct: { dimension: 'process', metric: 'cpk_ok_pct' },
  otd_rate: { dimension: 'delivery', metric: 'otd_rate' },
  avg_delay_days: { dimension: 'delivery', metric: 'avg_delay_days' },
  shortage_rate: { dimension: 'delivery', metric: 'shortage_rate' },
  rw_close_rate: { dimension: 'rectify', metric: 'rw_close_rate' },
  rw_overdue: { dimension: 'rectify', metric: 'rw_overdue' },
  rw_8d_ontime_rate: { dimension: 'rectify', metric: 'rw_8d_ontime_rate' },
  rw_recurrence: { dimension: 'rectify', metric: 'rw_recurrence' },
  chg_cnt: { dimension: 'change_claim', metric: 'chg_cnt' },
  chg_material_cnt: { dimension: 'change_claim', metric: 'chg_material_cnt' },
  claim_cnt: { dimension: 'change_claim', metric: 'claim_cnt' },
  claim_amount: { dimension: 'change_claim', metric: 'claim_amount' },
};
const DRILL_DEFAULT_METRIC = {
  incoming: 'iqc_pass_rate',
  process: 'cpk_min',
  delivery: 'otd_rate',
  rectify: 'rw_close_rate',
  change_claim: 'chg_cnt',
};
const RING_R = 56;
const RING_C = 2 * Math.PI * RING_R;
const drill = reactive({
  open: false,
  code: '',
  name: '',
  metricKey: 'iqc_pass_rate',
  dimension: 'incoming',
  start: '',
  end: '',
  snapshotDate: '',
});
watch(() => props.profile?.code, () => { drill.open = false; });

function drillDefaultMetric(dim) {
  const code = String(dim?.code || '').trim();
  return DRILL_DEFAULT_METRIC[code] || '';
}
function drillMetricKey(dim, ind) {
  const key = String(ind?.key || '').trim();
  const cfg = DRILL_METRIC_KEYS[key];
  if (!cfg) return '';
  const dimCode = String(dim?.code || '').trim();
  if (dimCode && cfg.dimension !== dimCode) return '';
  return cfg.metric;
}
function openDrill(dim, ind, explicitKey) {
  const key = explicitKey || drillMetricKey(dim, ind) || drillDefaultMetric(dim);
  if (!key) return;
  const cfg = DRILL_METRIC_KEYS[key] || {};
  drill.open = true;
  drill.code = props.profile?.code || '';
  drill.name = props.profile?.name || '';
  drill.metricKey = key;
  drill.dimension = cfg.dimension || dim?.code || 'incoming';
  drill.start = props.profile?.window?.start || '';
  drill.end = props.profile?.window?.end || '';
  drill.snapshotDate = props.profile?.snapshotDate || '';
}

const dims = computed(() => {
  const list = Array.isArray(props.profile?.dims) ? props.profile.dims : [];
  return list.slice().sort((a, b) => {
    const ia = DIM_ORDER.indexOf(a?.code);
    const ib = DIM_ORDER.indexOf(b?.code);
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
  });
});
const warnings = computed(() => (Array.isArray(props.profile?.warnings) ? props.profile.warnings : []));
const sourceEntries = computed(() => Object.entries(props.profile?.sourceCounts || {}));
const windowStart = computed(() => props.profile?.window?.start || '—');
const windowEnd = computed(() => props.profile?.window?.end || '—');
const scoredDimCount = computed(() => dims.value.filter((d) => !d.missing).length);
const scoredDims = computed(() => dims.value.filter((d) => !d.missing && Number.isFinite(Number(d.score))));
const weakestDim = computed(() => {
  const list = scoredDims.value;
  if (!list.length) return null;
  return list.slice().sort((a, b) => Number(a.score) - Number(b.score))[0];
});
const strongestDim = computed(() => {
  const list = scoredDims.value;
  if (!list.length) return null;
  return list.slice().sort((a, b) => Number(b.score) - Number(a.score))[0];
});
const missingDims = computed(() => dims.value.filter((d) => d.missing));
const missingSummary = computed(() => {
  if (!missingDims.value.length) return t('五个维度均有有效画像数据。');
  return t('数据缺失维度：{list}。缺失维度按中性分 80 记分。', {
    list: missingDims.value.map((d) => dimName(d)).join('、'),
  });
});
const weakestSummary = computed(() => {
  const w = weakestDim.value;
  const s = strongestDim.value;
  if (!w) return t('当前快照没有可比较的已评维度。');
  const weak = t('当前得分最低维度为「{name}」（{score} 分，权重 {weight}）。', {
    name: dimName(w), score: fmtScore(w.score, 1), weight: weightText(w.weight),
  });
  if (!s || s.code === w.code) return weak;
  return `${weak} ${t('相对较好维度为「{name}」（{score} 分）。', {
    name: dimName(s), score: fmtScore(s.score, 1),
  })}`;
});

const totalScoreValue = computed(() => {
  const n = Number(props.profile?.totalScore);
  return Number.isFinite(n) ? Math.min(100, Math.max(0, n)) : 0;
});
const ringDash = computed(() => {
  const arc = (RING_C * totalScoreValue.value) / 100;
  return `${arc.toFixed(1)} ${RING_C.toFixed(1)}`;
});
const ringColor = computed(() => scoreColor(props.profile?.totalScore));
const gradeShort = computed(() => {
  const grade = String(props.profile?.grade || '').trim();
  const label = String(props.profile?.gradeLabel || '').trim();
  if (grade && label) return `${grade} ${label}`;
  return grade || label || '—';
});
const gradeText = computed(() => {
  if (!props.profile?.grade && !props.profile?.gradeLabel) return '—';
  return [props.profile?.grade, props.profile?.gradeLabel].filter(Boolean).join(' ');
});

function twoDigits(n) {
  return String(n).padStart(2, '0');
}

function dimName(dim) {
  const code = String(dim?.code || '');
  return t(DIM_NAMES[code] || dim?.name || code || '—');
}

function indName(ind) {
  return t(ind?.name || ind?.key || '—');
}

function sourceDimLabel(code) {
  if (code === 'change') return t('变更');
  if (code === 'claim') return t('索赔');
  return t(DIM_NAMES[code] || code);
}

function sourceLabel(key) {
  return t(SOURCE_LABELS[key] || key);
}

function missingPartsText(dim) {
  return (dim?.missingParts || []).map((c) => sourceDimLabel(c)).join('、');
}

function indicatorNames(dim) {
  const list = (dim?.indicators || []).map((i) => indName(i));
  return list.length ? list.join(' · ') : '—';
}

function weightText(weight) {
  if (weight === null || weight === undefined || weight === '') return '—';
  const n = Number(weight);
  if (!Number.isFinite(n)) return '—';
  return `${Number.isInteger(n) ? n : String(Number(n.toFixed(2)))}%`;
}

function scoreValue(score) {
  if (score === null || score === undefined || score === '') return null;
  const n = Number(score);
  return Number.isFinite(n) ? n : null;
}

function scoreColor(score) {
  const n = scoreValue(score);
  if (n === null) return '#94A3B8';
  if (n >= 90) return '#16A34A';
  if (n >= 75) return '#D97706';
  return '#DC2626';
}

function scoreTone(score) {
  const n = scoreValue(score);
  if (n === null) return 'slate';
  if (n >= 90) return 'good';
  if (n >= 75) return 'mid';
  return 'bad';
}

function scorePillStyle(score) {
  const color = scoreColor(score);
  return { color, background: `${color}14` };
}

function barWidth(score) {
  const n = scoreValue(score);
  if (n === null) return '0%';
  return `${Math.min(100, Math.max(0, n))}%`;
}

function dimStatus(dim) {
  if (dim?.missing) return { key: 'missing', label: t('数据缺失'), cls: 'missing' };
  if ((dim?.missingParts || []).length) return { key: 'partial', label: t('部分缺失'), cls: 'partial' };
  return { key: 'scored', label: t('已评分'), cls: 'scored' };
}

function riskCardClass(risk) {
  const r = String(risk || '').trim();
  if (r === '高') return 'red';
  if (r === '中') return 'amber';
  return 'blue';
}

function indicatorText(ind) {
  const value = ind?.value;
  if (value === null || value === undefined || value === '') return '—';
  const unit = String(ind?.unit || '').trim();
  if (typeof value === 'number' || (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value)))) {
    const n = Number(value);
    const text = Number.isInteger(n) ? String(n) : String(Number(n.toFixed(2)));
    if (!unit) return text;
    if (unit === '%') return `${text}%`;
    return `${text} ${unit}`;
  }
  return unit ? `${value} ${unit}` : String(value);
}
</script>

<style scoped>
.fp-report {
  --navy: #0B2545;
  --navy2: #13315C;
  --ink: #0F172A;
  --body: #334155;
  --muted: #64748B;
  --line: #E2E8F0;
  --line2: #EEF2F7;
  --bg: #F1F5F9;
  --card: #FFFFFF;
  --blue: #2563EB;
  --green: #16A34A;
  --amber: #D97706;
  --red: #DC2626;
  --radius: 16px;
  margin: 0;
  background: var(--bg);
  color: var(--body);
  font-family: "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI", system-ui, sans-serif;
  font-size: 14px;
  line-height: 1.65;
  width: 100%;
  box-sizing: border-box;
}
.fp-report * { box-sizing: border-box; }
.fp-page { max-width: 1240px; margin: 0 auto; padding: 0 0 28px; }
.drill-banner {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px 16px;
  margin: 0 0 14px; padding: 10px 14px; border-radius: 12px;
  background: #EFF6FF; border: 1px solid #BFDBFE; color: #1E3A8A;
}
.drill-banner-text { display: flex; flex-direction: column; gap: 2px; font-size: 12px; line-height: 1.55; min-width: 240px; flex: 1; }
.drill-banner-text b { font-size: 13px; }
.drill-btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 4px;
  margin-left: 8px; padding: 2px 9px; border-radius: 999px;
  border: 1px solid #FCA5A5; background: #FEF2F2; color: #B91C1C;
  font-size: 12px; font-weight: 600; line-height: 1.5; cursor: pointer; white-space: nowrap;
}
.drill-btn:hover { background: #FEE2E2; border-color: #F87171; }
.drill-btn.solid { margin-left: 0; padding: 6px 12px; border-color: #B91C1C; background: #B91C1C; color: #fff; }
.drill-btn.solid:hover { background: #991B1B; border-color: #991B1B; }
.mono { font-family: "Cascadia Code", "Consolas", "SFMono-Regular", monospace; }
.muted { color: var(--muted); }
.strong { font-weight: 700; color: var(--ink); }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.center { text-align: center; }

.hero {
  position: relative;
  overflow: hidden;
  border-radius: 24px;
  background:
    radial-gradient(1100px 500px at 88% -10%, rgba(37, 99, 235, .42), transparent 60%),
    linear-gradient(135deg, #081A33 0%, #0B2545 46%, #13315C 100%);
  color: #fff;
  padding: 34px 38px 30px;
  box-shadow: 0 24px 60px -28px rgba(11, 37, 69, .6);
}
.hero::before {
  content: "";
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(rgba(255, 255, 255, .045) 1px, transparent 1px),
    linear-gradient(90deg, rgba(255, 255, 255, .045) 1px, transparent 1px);
  background-size: 44px 44px;
  mask-image: linear-gradient(to bottom, rgba(0, 0, 0, .8), transparent 78%);
  pointer-events: none;
}
.hero-inner { position: relative; display: flex; gap: 30px; align-items: flex-start; justify-content: space-between; }
.hero-main { min-width: 0; }
.eyebrow { font-size: 12px; letter-spacing: .2em; text-transform: uppercase; color: #93C5FD; font-weight: 700; }
.hero h1 { font-size: 28px; line-height: 1.35; margin: 10px 0 8px; font-weight: 500; letter-spacing: .01em; word-break: break-word; }
.hero-sub { font-size: 14px; color: #CBD5E1; margin-bottom: 14px; }
.hero-sub b { color: #fff; }
.hero-sep { margin: 0 6px; color: #64748B; }
.hero-chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
.chip {
  display: inline-flex; align-items: center; gap: 6px;
  border: 1px solid rgba(255, 255, 255, .16);
  background: rgba(255, 255, 255, .07);
  padding: 5px 11px; border-radius: 999px; font-size: 12px; color: #E2E8F0;
}
.chip b { color: #fff; font-weight: 700; }
.hero-score { flex: 0 0 190px; text-align: center; padding-top: 4px; }
.hero-score .ring { width: 168px; height: 168px; display: block; margin: 0 auto; }
.hero-score .cap { font-size: 12px; color: #CBD5E1; margin-top: 8px; line-height: 1.55; }
.hero-score .cap b { color: #fff; }

.kpis { display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; margin: 16px 0 8px; }
.kpi {
  background: var(--card); border: 1px solid var(--line); border-radius: 14px;
  padding: 14px 14px 12px; position: relative; overflow: hidden;
  box-shadow: 0 6px 18px -14px rgba(15, 23, 42, .25);
}
.kpi::before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 3px; background: var(--k, #2563EB); }
.kpi .k-label { font-size: 12px; color: var(--muted); letter-spacing: .02em; }
.kpi .k-val { font-size: 24px; font-weight: 700; color: var(--ink); line-height: 1.3; margin: 3px 0 2px; font-variant-numeric: tabular-nums; }
.kpi .k-val small { font-size: 12px; font-weight: 500; color: var(--muted); margin-left: 2px; }
.kpi .k-sub { font-size: 12px; color: var(--muted); line-height: 1.45; }
.kpi.bad { --k: #DC2626; }
.kpi.mid { --k: #D97706; }
.kpi.good { --k: #16A34A; }
.kpi.slate { --k: #64748B; }
.kpi.bad .k-val { color: #B91C1C; }
.kpi.mid .k-val { color: #B45309; }
.kpi.good .k-val { color: #15803D; }

.fp-section { margin-top: 26px; }
.sec-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; margin-bottom: 14px; flex-wrap: wrap; }
.sec-title { display: flex; gap: 13px; align-items: flex-start; }
.sec-no {
  flex: 0 0 38px; height: 38px; border-radius: 11px;
  background: linear-gradient(135deg, #1D4ED8, #0B2545);
  color: #fff; font-weight: 700; font-size: 12px;
  display: flex; align-items: center; justify-content: center;
  box-shadow: 0 8px 16px -8px rgba(29, 78, 216, .55);
}
.sec-title h2 { margin: 0; font-size: 18px; line-height: 1.4; color: var(--navy); font-weight: 700; }
.sec-title p { margin: 3px 0 0; font-size: 12px; color: var(--muted); }
.sec-score {
  display: flex; align-items: center; gap: 10px;
  background: #fff; border: 1px solid var(--line); border-radius: 999px;
  padding: 5px 14px 5px 6px; box-shadow: 0 6px 16px -12px rgba(15, 23, 42, .3);
}
.sec-score .dot {
  width: 30px; height: 30px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  color: #fff; font-weight: 700; font-size: 12px;
}
.sec-score .txt { font-size: 12px; color: var(--muted); }
.sec-score .txt b { font-size: 14px; color: var(--ink); }

.card {
  background: var(--card); border: 1px solid var(--line); border-radius: var(--radius);
  padding: 20px 22px; box-shadow: 0 10px 28px -22px rgba(15, 23, 42, .28);
}
.card-h { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
.card-h h3 { margin: 0; font-size: 15px; line-height: 1.4; color: var(--ink); font-weight: 600; }
.card-h .h-note { font-size: 12px; color: var(--muted); }
.mt14 { margin-top: 14px; }
.mt18 { margin-top: 18px; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 12px; }
th {
  font-size: 12px; color: #475569; font-weight: 700; text-align: left;
  padding: 10px; background: #F8FAFC; border-bottom: 1px solid var(--line); white-space: nowrap;
}
td { padding: 10px; border-bottom: 1px solid var(--line2); vertical-align: middle; }
tr:last-child td { border-bottom: none; }
tbody tr:hover td { background: #F8FAFC; }
td.inds { color: var(--body); font-size: 12px; line-height: 1.55; }
.dim-score { font-size: 18px; line-height: 1.3; font-weight: 700; font-variant-numeric: tabular-nums; }
.dim-missing td { background: #FFFBF5; }
.status { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; font-weight: 700; white-space: nowrap; }
.status.scored { background: #DCFCE7; color: #15803D; }
.status.missing { background: #FEE2E2; color: #B91C1C; }
.status.partial { background: #FEF3C7; color: #B45309; }

.judgement { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-top: 14px; }
.jcard { border-radius: 14px; padding: 16px 17px; border: 1px solid var(--line); background: #fff; min-width: 0; }
.jcard .jt { font-size: 12px; font-weight: 700; letter-spacing: .04em; margin-bottom: 5px; }
.jcard .jh { font-size: 15px; font-weight: 600; color: var(--ink); margin-bottom: 4px; line-height: 1.45; word-break: break-word; }
.jcard .jd { font-size: 12px; color: var(--muted); line-height: 1.6; }
.jcard.red { background: linear-gradient(180deg, #FFF7F7, #fff); border-color: #FECACA; }
.jcard.red .jt { color: #B91C1C; }
.jcard.amber { background: linear-gradient(180deg, #FFFBEB, #fff); border-color: #FDE68A; }
.jcard.amber .jt { color: #B45309; }
.jcard.blue { background: linear-gradient(180deg, #EFF6FF, #fff); border-color: #BFDBFE; }
.jcard.blue .jt { color: #1D4ED8; }

.ind-table td { padding: 11px 8px; font-size: 12px; }
.src-tag {
  display: inline-block; margin-left: 6px; padding: 0 6px; border-radius: 5px;
  background: #EFF6FF; border: 1px solid #BFDBFE; color: #1D4ED8; font-size: 11px; font-weight: 600;
}
.score-line { display: flex; align-items: center; gap: 9px; font-weight: 700; font-size: 12px; font-variant-numeric: tabular-nums; }
.score-track { flex: 1; height: 7px; border-radius: 99px; background: #EEF2F7; overflow: hidden; min-width: 52px; }
.score-track.lg { height: 9px; }
.score-fill { height: 100%; border-radius: 99px; }
.pill { display: inline-block; padding: 2px 8px; border-radius: 7px; font-weight: 700; font-size: 12px; font-variant-numeric: tabular-nums; }

.callout {
  border-radius: 14px; padding: 13px 16px; background: #F8FAFC;
  border: 1px solid var(--line); border-left: 4px solid var(--blue);
  font-size: 12px; color: #334155; line-height: 1.7;
}
.callout.warn { background: #FFFBEB; border-color: #FDE68A; border-left-color: #D97706; }
.callout .ct { font-weight: 600; font-size: 13px; margin-bottom: 3px; color: var(--ink); }

.fold-section { margin-top: 18px; }
.fold-section[open] { margin-top: 24px; }
.fold-summary {
  list-style: none; cursor: pointer; margin-bottom: 0; padding: 14px 18px;
  background: #fff; border: 1px solid var(--line); border-radius: 16px;
  box-shadow: 0 8px 22px -20px rgba(15, 23, 42, .28); transition: .16s;
  align-items: center;
}
.fold-summary::-webkit-details-marker { display: none; }
.fold-summary:hover { border-color: #BFDBFE; box-shadow: 0 10px 24px -18px rgba(29, 78, 216, .35); }
.fold-section[open] > .fold-summary {
  border-radius: 16px 16px 0 0; border-bottom-color: transparent; background: #F8FAFC;
}
.fold-summary .sec-title { align-items: center; }
.fold-toggle {
  flex: 0 0 auto; margin-left: auto; font-size: 12px; font-weight: 700;
  color: #1D4ED8; background: #EFF6FF; border: 1px solid #BFDBFE;
  border-radius: 999px; padding: 5px 12px; white-space: nowrap;
}
.fold-toggle::before { content: "展开 ▾"; }
.fold-section[open] > .fold-summary .fold-toggle::before { content: "收起 ▴"; }
.fold-body { padding-top: 14px; }
.fold-section[open] > .fold-body { border-top: 1px dashed var(--line); padding-top: 16px; }

.appendix { background: #fff; border: 1px solid var(--line); border-radius: var(--radius); padding: 20px 22px; }
.def-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 28px; }
.def-row { display: flex; gap: 12px; padding: 7px 0; border-bottom: 1px dashed var(--line); font-size: 12px; }
.def-row .dk { flex: 0 0 118px; font-weight: 700; color: var(--ink); }
.def-row .dv { color: var(--muted); line-height: 1.65; word-break: break-word; }
.sub-h {
  font-size: 14px; font-weight: 600; color: var(--ink); margin-bottom: 8px;
  padding-left: 9px; border-left: 3px solid var(--blue);
}
.dq-list { margin: 0; padding: 0; list-style: none; }
.dq-list li {
  position: relative; padding: 7px 0 7px 15px; font-size: 12px;
  color: #475569; line-height: 1.65; border-bottom: 1px dashed var(--line2);
}
.dq-list li:last-child { border-bottom: none; }
.dq-list li::before {
  content: ""; position: absolute; left: 0; top: 15px;
  width: 5px; height: 5px; border-radius: 50%; background: #94A3B8;
}
.dq-list li b { color: var(--ink); }

@media (max-width: 1060px) {
  .kpis { grid-template-columns: repeat(3, 1fr); }
  .judgement { grid-template-columns: 1fr; }
  .hero-inner { flex-direction: column-reverse; }
  .hero-score { flex-basis: auto; width: 100%; }
  .def-grid { grid-template-columns: 1fr; }
}
@media (max-width: 640px) {
  .hero { padding: 24px 20px; }
  .hero h1 { font-size: 22px; }
  .kpis { grid-template-columns: repeat(2, 1fr); }
  .card, .appendix { padding: 15px 14px; }
  .fold-summary { padding: 12px 14px; }
  .fold-toggle { display: none; }
}
</style>
