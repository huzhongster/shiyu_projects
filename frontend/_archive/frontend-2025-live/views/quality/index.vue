<template>
  <div class="q">
    <!-- ══ 质量总览 ══════════════════════════════════════════ -->
    <template v-if="sub === 'overview'">
      <div class="q__kpis">
        <HxKpi :label="t('数值列')" :value="overview.spec?.numeric_columns" :tip="t('可做过程能力的数值列总数')" :loading="loading.overview" />
        <HxKpi :label="t('已配限值')" :value="overview.spec?.covered" :foot="t('覆盖率 {p}', { p: pct(overview.spec?.ratio) })" :loading="loading.overview" />
        <HxKpi :label="t('能力快照')" :value="overview.capability?.snapshots" :foot="t('跟踪 {n} 列', { n: overview.capability?.columns_tracked ?? 0 })" :loading="loading.overview" />
        <HxKpi
          :label="t('能力达标列')"
          :value="overview.capability?.columns_ok"
          :tone="overview.capability?.columns_ok ? 'good' : ''"
          :loading="loading.overview"
        />
      </div>

      <div v-if="overview.spec && overview.spec.covered === 0" class="q__notice">
        <b>{{ t('还没有配任何规格限。') }}</b>
        {{ t('过程能力（Cp/Cpk）和控制图都需要 LSL/USL 才能判断「好不好」，没有限值时本页只会显示「未配规格限」，而不是 0 分。') }}
        <el-button size="small" type="primary" @click="gotoSpecs('')">{{ t('去配规格限') }}</el-button>
      </div>

      <div class="q__panel">
        <div class="q__panel-head">
          <div class="q__panel-title">{{ t('规格限缺口（按缺口列数排序）') }}</div>
          <div class="q__panel-sub">{{ t('共 {n} 张表有未覆盖的数值列', { n: (overview.uncovered_tables || []).length }) }}</div>
        </div>
        <HxEmpty v-if="!loading.overview && !(overview.uncovered_tables || []).length" icon="doc" :text="t('所有数值列都已配上限值')" />
        <table v-else class="q__tbl">
          <thead>
            <tr>
              <th>{{ t('表') }}</th>
              <th>{{ t('注释') }}</th>
              <th class="q__num">{{ t('数值列') }}</th>
              <th class="q__num">{{ t('已覆盖') }}</th>
              <th>{{ t('缺口示例') }}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in overview.uncovered_tables || []" :key="row.table">
              <td class="mono">{{ row.table }}</td>
              <td class="q__cmt">{{ row.comment }}</td>
              <td class="q__num">{{ row.numeric_columns }}</td>
              <td class="q__num">{{ row.covered }}</td>
              <td class="mono q__gap">{{ (row.missing_columns || []).slice(0, 3).join(', ') }}</td>
              <td class="q__act">
                <el-button size="small" text @click="gotoSpecs(row.table)">{{ t('配规格') }}</el-button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- ══ 规格限账本 ═══════════════════════════════════════ -->
    <template v-else-if="sub === 'specs'">
      <div class="q__kpis">
        <HxKpi :label="t('规格条数')" :value="specs.length" :loading="loading.specs" />
        <HxKpi
          :label="t('覆盖率')"
          :value="pct(coverage.ratio)"
          :foot="t('{c} / {n} 数值列', { c: coverage.covered ?? 0, n: coverage.numeric_columns ?? 0 })"
          :loading="loading.specs"
        />
        <HxKpi :label="t('修订号')" :value="coverage.revision ?? '—'" :tip="t('每次增删改都会 +1，并写入变更历史')" :loading="loading.specs" />
      </div>

      <div class="q__panel">
        <div class="q__panel-head">
          <div class="q__panel-title">{{ t('规范限（LSL / USL）') }}</div>
          <div class="q__ops">
            <input v-model="specFilter.table" class="q__in mono" :placeholder="t('按表名过滤')" @keyup.enter="loadSpecs" />
            <input v-model="specFilter.keyword" class="q__in" :placeholder="t('按表/列/备注关键词')" @keyup.enter="loadSpecs" />
            <el-button size="small" @click="loadSpecs">{{ t('查询') }}</el-button>
            <el-button size="small" type="primary" @click="openSpecDialog(null)">{{ t('新增规格') }}</el-button>
          </div>
        </div>

        <HxEmpty
          v-if="!loading.specs && !specs.length"
          icon="doc"
          :text="t('还没有规格限')"
          :desc="t('限值来自工艺卡 / 图纸 / 客户要求，必须人工给定；系统不会替你猜一个。')"
        >
          <template #action>
            <el-button size="small" type="primary" @click="openSpecDialog(null)">{{ t('新增规格') }}</el-button>
          </template>
        </HxEmpty>

        <table v-else class="q__tbl">
          <thead>
            <tr>
              <th>{{ t('表') }}</th>
              <th>{{ t('列') }}</th>
              <th class="q__num">LSL</th>
              <th class="q__num">USL</th>
              <th class="q__num">{{ t('目标') }}</th>
              <th>{{ t('单位') }}</th>
              <th>{{ t('出处') }}</th>
              <th class="q__num">{{ t('修订') }}</th>
              <th>{{ t('更新时间') }}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in specs" :key="s.table + '.' + s.column">
              <td class="mono">{{ s.table }}</td>
              <td class="mono">{{ s.column }}</td>
              <td class="q__num">{{ num(s.lsl) }}</td>
              <td class="q__num">{{ num(s.usl) }}</td>
              <td class="q__num">{{ num(s.target) }}</td>
              <td>{{ s.unit || '—' }}</td>
              <td class="q__cmt">{{ s.note || '—' }}</td>
              <td class="q__num">{{ s.revision }}</td>
              <td class="q__time">{{ fmtTime(s.updated_at) }}</td>
              <td class="q__act">
                <el-button size="small" text @click="openSpecDialog(s)">{{ t('编辑') }}</el-button>
                <el-button size="small" text type="danger" @click="removeSpec(s)">{{ t('删除') }}</el-button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <el-dialog v-model="dialog.open" :title="dialog.edit ? t('编辑规格限') : t('新增规格限')" width="520px">
        <div class="q__form">
          <label class="q__field">
            <span>{{ t('表名（真实表）') }}</span>
            <input v-model="dialog.form.table" class="q__in mono" :disabled="dialog.edit" placeholder="Pack_BatteryScrew" />
          </label>
          <label class="q__field">
            <span>{{ t('列名（数值列）') }}</span>
            <input v-model="dialog.form.column" class="q__in mono" :disabled="dialog.edit" placeholder="Torque" />
          </label>
          <div class="q__field-row">
            <label class="q__field"><span>LSL</span><input v-model="dialog.form.lsl" class="q__in" type="number" step="any" /></label>
            <label class="q__field"><span>USL</span><input v-model="dialog.form.usl" class="q__in" type="number" step="any" /></label>
            <label class="q__field"><span>{{ t('目标') }}</span><input v-model="dialog.form.target" class="q__in" type="number" step="any" /></label>
          </div>
          <div class="q__field-row">
            <label class="q__field"><span>{{ t('单位') }}</span><input v-model="dialog.form.unit" class="q__in" placeholder="N·m" /></label>
            <label class="q__field q__field--grow"><span>{{ t('出处（备注）') }}</span><input v-model="dialog.form.note" class="q__in" :placeholder="t('工艺卡 QG-2026-11')" /></label>
          </div>
          <div class="q__hint">{{ t('单侧规格可以只填一个：只给 USL 表示「越小越好」。') }}</div>
        </div>
        <template #footer>
          <el-button @click="dialog.open = false">{{ t('取消') }}</el-button>
          <el-button type="primary" :loading="dialog.saving" @click="saveSpec">{{ t('保存') }}</el-button>
        </template>
      </el-dialog>
    </template>

    <!-- ══ 过程能力 ═════════════════════════════════════════ -->
    <template v-else-if="sub === 'capability'">
      <div class="q__split">
        <aside class="q__panel q__panel--side">
          <div class="q__panel-title">{{ t('算一列的能力') }}</div>
          <label class="q__field">
            <span>{{ t('表名') }}</span>
            <input v-model="capForm.table" class="q__in mono" list="q-tables" placeholder="Pack_BatteryScrew" />
            <datalist id="q-tables"><option v-for="tb in tableNames" :key="tb" :value="tb" /></datalist>
          </label>
          <label class="q__field">
            <span>{{ t('列名') }}</span>
            <input v-model="capForm.column" class="q__in mono" placeholder="Torque" />
          </label>
          <div class="q__field-row">
            <label class="q__field"><span>LSL</span><input v-model="capForm.lsl" class="q__in" type="number" step="any" :placeholder="t('留空用账本')" /></label>
            <label class="q__field"><span>USL</span><input v-model="capForm.usl" class="q__in" type="number" step="any" :placeholder="t('留空用账本')" /></label>
          </div>
          <label class="q__field">
            <span>{{ t('分组列（可选，逗号分隔）') }}</span>
            <input v-model="capForm.groupBy" class="q__in mono" placeholder="StationCode,EquipmentCode" />
          </label>
          <el-button type="primary" :loading="loading.cap" :disabled="!capForm.table || !capForm.column" @click="runCapability">
            {{ t('计算并写快照') }}
          </el-button>
          <div class="q__hint">{{ t('限值留空时读规范限账本；都没配就会返回「未配规格限」，这是状态不是报错。') }}</div>
        </aside>

        <section class="q__main">
          <div v-if="capErr" class="q__err">{{ capErr }}</div>

          <div v-else-if="cap" class="q__panel">
            <div class="q__panel-head">
              <div>
                <div class="q__panel-title mono">{{ cap.table }}.{{ cap.column }}</div>
                <div class="q__panel-sub">{{ t('样本 {n} 行 · 截断 {tr}', { n: cap.row_count, tr: cap.truncated ? t('是') : t('否') }) }}</div>
              </div>
              <span class="tag" :class="statusTag(cap.status)">{{ statusText(cap.status) }}</span>
            </div>

            <div v-if="cap.status !== 'ok'" class="q__notice q__notice--soft">
              <b>{{ statusText(cap.status) }}：</b>{{ statusWhy(cap.status) }}
              <el-button size="small" text type="primary" @click="gotoSpecs(cap.table)">{{ t('去配规格限') }}</el-button>
            </div>

            <div class="q__grid">
              <div v-for="cell in capCells" :key="cell.k" class="q__cell">
                <div class="q__cell-l">{{ cell.k }}</div>
                <div class="q__cell-v" :class="cell.tone">{{ cell.v }}</div>
              </div>
            </div>

            <div v-if="cap.overall?.advice" class="q__advice">{{ cap.overall.advice }}</div>
            <div v-if="(cap.overall?.warnings || []).length" class="q__warns">
              <div v-for="w in cap.overall.warnings" :key="w">{{ w }}</div>
            </div>
          </div>

          <div class="q__panel">
            <div class="q__panel-head">
              <div class="q__panel-title">{{ t('能力看板（每列最新快照，Cpk 升序）') }}</div>
              <el-button size="small" text @click="loadDashboard">{{ t('刷新') }}</el-button>
            </div>
            <HxEmpty
              v-if="!loading.board && !board.length"
              icon="doc"
              :text="t('还没有能力快照')"
              :desc="t('先在左侧算一列，写快照后这里会按 Cpk 从差到好排列。')"
            />
            <table v-else class="q__tbl">
              <thead>
                <tr>
                  <th>{{ t('表') }}</th>
                  <th>{{ t('列') }}</th>
                  <th class="q__num">n</th>
                  <th class="q__num">Cpk</th>
                  <th class="q__num">Ppk</th>
                  <th>{{ t('等级') }}</th>
                  <th>{{ t('时间') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(r, i) in board" :key="r.table + r.column + i" @click="pickFromBoard(r)">
                  <td class="mono">{{ r.table }}</td>
                  <td class="mono">{{ r.column }}</td>
                  <td class="q__num">{{ r.n }}</td>
                  <td class="q__num" :class="cpkTone(r.cpk)">{{ num(r.cpk, 2) }}</td>
                  <td class="q__num">{{ num(r.ppk, 2) }}</td>
                  <td>{{ r.grade || '—' }}</td>
                  <td class="q__time">{{ fmtTime(r.ts) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </template>

    <!-- ══ 控制图 ═══════════════════════════════════════════ -->
    <template v-else-if="sub === 'spc'">
      <div class="q__panel">
        <div class="q__panel-head">
          <div class="q__panel-title">{{ t('I-MR 控制图') }}</div>
          <div class="q__ops">
            <input v-model="spcForm.table" class="q__in mono" list="q-tables2" :placeholder="t('表名')" />
            <datalist id="q-tables2"><option v-for="tb in tableNames" :key="tb" :value="tb" /></datalist>
            <input v-model="spcForm.column" class="q__in mono" :placeholder="t('列名')" />
            <label class="q__rows"><span>{{ t('取数行数') }}</span><input v-model.number="spcForm.maxRows" class="q__in q__in--mini" type="number" min="10" max="5000" /></label>
            <el-button size="small" type="primary" :loading="loading.spc" :disabled="!spcForm.table || !spcForm.column" @click="runSpc">
              {{ t('画图') }}
            </el-button>
          </div>
        </div>

        <div v-if="spcErr" class="q__err">{{ spcErr }}</div>
        <div v-else-if="!spc" class="q__hint">{{ t('给一张表和数值列，按时间顺序取点画控制图；越界点会列在下方。') }}</div>

        <template v-else>
          <div class="q__spc-head">
            <span class="tag" :class="statusTag(spc.status)">{{ statusText(spc.status) }}</span>
            <span class="q__panel-sub mono">{{ spc.table }}.{{ spc.column }}</span>
            <span class="q__panel-sub">{{ spc.chart }} · n={{ spc.n }} · {{ t('判异 {n} 点', { n: spc.violation_count }) }}</span>
          </div>

          <div v-if="spc.status !== 'ok'" class="q__notice q__notice--soft">{{ statusWhy(spc.status) }}</div>

          <div class="q__stats">
            <div v-for="s in spcStats" :key="s.k" class="q__cell">
              <div class="q__cell-l">{{ s.k }}</div>
              <div class="q__cell-v">{{ s.v }}</div>
            </div>
          </div>

          <HxChart :option="iChart" :height="240" />
          <HxChart :option="mrChart" :height="200" />

          <div v-if="(spc.violations || []).length" class="q__viol">
            <div class="q__viol-title">{{ t('判异点') }}</div>
            <div v-for="(v, i) in spc.violations" :key="i" class="q__viol-row">
              <span class="mono">#{{ v.index }}</span>
              <span class="mono">{{ num(v.value, 3) }}</span>
              <span>{{ v.rule || v.reason || '' }}</span>
              <span class="q__time">{{ fmtTime(v.ts) }}</span>
            </div>
          </div>
        </template>
      </div>
    </template>
  </div>
</template>

<script setup>
/**
 * 质量中心：总览 / 规格限账本 / 过程能力 / I-MR 控制图。
 *
 * 一条贯穿全页的原则：**指数算不出来时显示「状态 + 原因 + 下一步」，不显示 0**。
 * 后端用 `status`（spec_missing / insufficient_samples / constant_column /
 * not_analyzable）表达「不知道」，页面照抄成徽标 + 一句人话，既不是红色报错，
 * 也不会把「没配限值」误读成「能力为 0」。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ElMessage, ElMessageBox } from 'element-plus';
import HxKpi from '@/components/ui/HxKpi.vue';
import HxChart from '@/components/ui/HxChart.vue';
import HxEmpty from '@/components/ui/HxEmpty.vue';
import {
  computeCapability,
  createSpec,
  deleteSpec,
  getCapabilityDashboard,
  getQualityOverview,
  getSpecCoverage,
  getSpc,
  listSpecs,
  updateSpec,
} from '@/api/quality';
import { listTables } from '@/api/catalog';
import { useLocale } from '@/i18n';

const props = defineProps({ sub: { type: String, default: 'overview' } });
const { t } = useLocale();
const router = useRouter();
const route = useRoute();

const sub = computed(() => ['overview', 'specs', 'capability', 'spc'].includes(props.sub) ? props.sub : 'overview');

const loading = reactive({ overview: false, specs: false, cap: false, board: false, spc: false });

const overview = ref({});
const specs = ref([]);
const coverage = ref({});
const board = ref([]);
const tableNames = ref([]);

const specFilter = reactive({ table: '', keyword: '' });
const dialog = reactive({ open: false, edit: false, saving: false, form: blankSpec() });

const capForm = reactive({ table: '', column: '', lsl: '', usl: '', groupBy: '' });
const cap = ref(null);
const capErr = ref('');

const spcForm = reactive({ table: '', column: '', maxRows: 200 });
const spc = ref(null);
const spcErr = ref('');

function blankSpec() {
  return { table: '', column: '', lsl: '', usl: '', target: '', unit: '', note: '' };
}

const STATUS_TEXT = {
  ok: '正常',
  spec_missing: '未配规格限',
  insufficient_samples: '样本不足',
  constant_column: '整列为常量',
  not_analyzable: '没有可用数值',
  insufficient_history: '历史快照不足',
};
const statusText = (s) => (s && STATUS_TEXT[s] ? t(STATUS_TEXT[s]) : (s || '—'));
const statusTag = (s) => (s === 'ok' ? 'tag-green' : s ? 'tag-yellow' : 'tag-gray');
const statusWhy = (s) => ({
  spec_missing: t('这一列没有 LSL/USL：先去「规格限」配置限值，再回来算能力。'),
  insufficient_samples: t('样本太少（n < 2 算不了；n < 30 会给 warning，结论仅供参考）。'),
  constant_column: t('整列同值，标准差为 0，Cp/Cpk 没有数学定义。'),
  not_analyzable: t('这一列没有数值（全空或全是文本），换一个数值列。'),
  insufficient_history: t('历史快照不足以画趋势，多算几次或换更长的时间范围。'),
}[s] || t('后端没有给出原因。'));

const pct = (r) => (r === null || r === undefined ? '—' : `${(Number(r) * 100).toFixed(1)}%`);
const num = (v, d = 3) => (v === null || v === undefined || v === '' ? '—' : Number(v).toFixed(d));
const fmtTime = (s) => (s ? String(s).replace('T', ' ').slice(0, 16) : '—');
const cpkTone = (v) => {
  const n = Number(v);
  if (v === null || v === undefined || Number.isNaN(n)) return '';
  if (n < 1) return 'is-bad';
  if (n < 1.33) return 'is-warn';
  return 'is-good';
};

const capCells = computed(() => {
  const o = cap.value?.overall || {};
  return [
    { k: 'n', v: o.n ?? '—' },
    { k: t('均值'), v: num(o.mean, 4) },
    { k: t('标准差'), v: num(o.stdev, 4) },
    { k: 'Cp', v: num(o.cp, 3) },
    { k: 'Cpk', v: num(o.cpk, 3), tone: cpkTone(o.cpk) },
    { k: 'Pp', v: num(o.pp, 3) },
    { k: 'Ppk', v: num(o.ppk, 3) },
    { k: t('超差数'), v: o.ooc ?? '—' },
    { k: t('不良率(ppm)'), v: num(o.ooc_ppm, 0) },
    { k: t('等级'), v: o.grade || '—' },
  ];
});

const spcStats = computed(() => {
  const s = spc.value || {};
  return [
    { k: t('中心线'), v: num(s.center, 4) },
    { k: 'σ', v: num(s.sigma, 4) },
    { k: t('移动极差均值'), v: num(s.mr_bar, 4) },
    { k: 'UCL', v: num(s.ucl, 4) },
    { k: 'LCL', v: num(s.lcl, 4) },
    { k: t('判异点数'), v: s.violation_count ?? 0 },
  ];
});

const axisStyle = { axisLine: { lineStyle: { color: '#E8EBEF' } }, axisLabel: { color: '#6B7280', fontSize: 10 } };

const iChart = computed(() => {
  const s = spc.value || {};
  const xs = (s.points || []).map((p) => p.index + 1);
  const ys = (s.points || []).map((p) => p.value);
  return {
    grid: { left: 48, right: 16, top: 24, bottom: 28 },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: xs, ...axisStyle },
    yAxis: { type: 'value', scale: true, ...axisStyle, splitLine: { lineStyle: { color: '#f0f0f0' } } },
    series: [{
      name: 'I',
      type: 'line',
      data: ys,
      symbolSize: 4,
      lineStyle: { width: 1 },
      itemStyle: { color: '#409EFF' },
      markLine: {
        silent: true,
        symbol: 'none',
        label: { fontSize: 10, color: '#8a8a8a' },
        data: [
          { yAxis: s.ucl, name: 'UCL', lineStyle: { color: '#F56C6C', type: 'dashed' } },
          { yAxis: s.center, name: 'CL', lineStyle: { color: '#67C23A' } },
          { yAxis: s.lcl, name: 'LCL', lineStyle: { color: '#F56C6C', type: 'dashed' } },
        ].filter((d) => d.yAxis !== null && d.yAxis !== undefined),
      },
    }],
  };
});

const mrChart = computed(() => {
  const s = spc.value || {};
  const pts = (s.points || []).filter((p) => p.mr !== null && p.mr !== undefined);
  return {
    grid: { left: 48, right: 16, top: 24, bottom: 28 },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: pts.map((p) => p.index + 1), ...axisStyle },
    yAxis: { type: 'value', scale: true, ...axisStyle, splitLine: { lineStyle: { color: '#f0f0f0' } } },
    series: [{
      name: 'MR',
      type: 'line',
      data: pts.map((p) => p.mr),
      symbolSize: 3,
      lineStyle: { width: 1 },
      itemStyle: { color: '#E6A23C' },
      markLine: {
        silent: true,
        symbol: 'none',
        label: { fontSize: 10, color: '#8a8a8a' },
        data: [{ yAxis: s.mr_bar, name: 'MR̄', lineStyle: { color: '#67C23A' } }].filter((d) => d.yAxis !== null && d.yAxis !== undefined),
      },
    }],
  };
});

function gotoSpecs(table) {
  router.push({ path: '/quality/specs', query: table ? { table } : {} });
}

async function loadOverview() {
  loading.overview = true;
  try {
    overview.value = (await getQualityOverview()) || {};
  } catch (e) {
    ElMessage.error(t('质量总览读取失败：') + (e.message || e));
  } finally {
    loading.overview = false;
  }
}

async function loadSpecs() {
  loading.specs = true;
  try {
    const [items, cov] = await Promise.all([
      listSpecs({ table: specFilter.table.trim(), keyword: specFilter.keyword.trim() }),
      getSpecCoverage(specFilter.table.trim()),
    ]);
    specs.value = Array.isArray(items) ? items : [];
    coverage.value = cov || {};
  } catch (e) {
    ElMessage.error(t('规格限读取失败：') + (e.message || e));
  } finally {
    loading.specs = false;
  }
}

function openSpecDialog(row) {
  dialog.edit = !!row;
  dialog.form = row
    ? { table: row.table, column: row.column, lsl: row.lsl ?? '', usl: row.usl ?? '', target: row.target ?? '', unit: row.unit || '', note: row.note || '' }
    : blankSpec();
  dialog.open = true;
}

const numOrNull = (v) => (v === '' || v === null || v === undefined ? null : Number(v));

async function saveSpec() {
  const f = dialog.form;
  if (!f.table.trim() || !f.column.trim()) {
    ElMessage.warning(t('表名和列名都要填'));
    return;
  }
  dialog.saving = true;
  try {
    const body = {
      lsl: numOrNull(f.lsl),
      usl: numOrNull(f.usl),
      target: numOrNull(f.target),
      unit: f.unit.trim(),
      note: f.note.trim(),
    };
    if (dialog.edit) await updateSpec(f.table.trim(), f.column.trim(), body);
    else await createSpec({ table: f.table.trim(), column: f.column.trim(), ...body });
    ElMessage.success(dialog.edit ? t('已更新，修订号 +1') : t('已新增'));
    dialog.open = false;
    await loadSpecs();
  } catch (e) {
    ElMessage.error(t('保存失败：') + (e.message || e));
  } finally {
    dialog.saving = false;
  }
}

async function removeSpec(row) {
  try {
    await ElMessageBox.confirm(
      t('删除 {table}.{column} 的规格限？变更会写入历史。', { table: row.table, column: row.column }),
      t('删除规格限'),
      { type: 'warning', confirmButtonText: t('删除'), cancelButtonText: t('取消') },
    );
  } catch {
    return;
  }
  try {
    await deleteSpec(row.table, row.column);
    ElMessage.success(t('已删除'));
    await loadSpecs();
  } catch (e) {
    ElMessage.error(t('删除失败：') + (e.message || e));
  }
}

async function loadDashboard() {
  loading.board = true;
  try {
    const rows = await getCapabilityDashboard(50);
    board.value = Array.isArray(rows) ? rows : [];
  } catch {
    board.value = [];
  } finally {
    loading.board = false;
  }
}

async function runCapability() {
  capErr.value = '';
  cap.value = null;
  loading.cap = true;
  try {
    const res = await computeCapability({
      table: capForm.table.trim(),
      column: capForm.column.trim(),
      lsl: numOrNull(capForm.lsl),
      usl: numOrNull(capForm.usl),
      groupBy: capForm.groupBy.trim(),
      persist: true,
    });
    cap.value = res;
    await loadDashboard();
  } catch (e) {
    capErr.value = t('计算失败：') + (e.message || e);
  } finally {
    loading.cap = false;
  }
}

function pickFromBoard(r) {
  capForm.table = r.table;
  capForm.column = r.column;
  capForm.lsl = '';
  capForm.usl = '';
  runCapability();
}

async function runSpc() {
  spcErr.value = '';
  spc.value = null;
  loading.spc = true;
  try {
    spc.value = await getSpc(spcForm.table.trim(), spcForm.column.trim(), { maxRows: Number(spcForm.maxRows) || 200 });
  } catch (e) {
    spcErr.value = t('控制图取数失败：') + (e.message || e);
  } finally {
    loading.spc = false;
  }
}

function loadForSub() {
  if (sub.value === 'overview') return loadOverview();
  if (sub.value === 'specs') return loadSpecs();
  if (sub.value === 'capability') return loadDashboard();
  return Promise.resolve();
}

// 路由参数变化时组件会被复用，必须自己重新取数。
watch(sub, () => loadForSub());

onMounted(async () => {
  try {
    const rows = await listTables();
    tableNames.value = (rows || []).map((r) => r.table);
  } catch {
    /* 候选表只是便利功能 */
  }
  const qTable = String(route.query.table || '').trim();
  if (qTable) {
    specFilter.table = qTable;
    capForm.table = qTable;
    spcForm.table = qTable;
  }
  await loadForSub();
});
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.q {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
}

.q__kpis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 10px;
}

.q__panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  padding: 12px 14px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  background: var(--c-bg);
}

.q__panel--side {
  gap: 8px;
}

.q__panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.q__panel-title {
  font-size: var(--fs-md);
  font-weight: 600;
  color: var(--c-text-1);
}

.q__panel-sub {
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.q__split {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 12px;
  min-height: 0;

  @include down($bp-md) {
    grid-template-columns: 1fr;
  }
}

.q__main {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
}

.q__ops {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.q__in {
  height: 28px;
  padding: 0 8px;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-sm);
  background: var(--c-bg);
  font-size: var(--fs-sm);
  color: var(--c-text-1);
  outline: none;
  min-width: 110px;

  &:focus {
    border-color: var(--c-primary);
    box-shadow: 0 0 0 2px var(--c-primary-100);
  }
}

.q__in--mini {
  width: 70px;
  min-width: 0;
}

.q__rows {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.q__field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.q__field--grow {
  flex: 1;
}

.q__field-row {
  display: flex;
  gap: 8px;
}

.q__form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.q__hint {
  padding: 12px;
  font-size: var(--fs-xs);
  line-height: 18px;
  color: var(--c-text-3);
}

.q__notice {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 10px 12px;
  border: 1px solid var(--c-warning);
  border-radius: var(--r-md);
  background: var(--c-warning-bg);
  font-size: var(--fs-sm);
  color: var(--c-text-1);
}

.q__notice--soft {
  border-color: var(--c-line);
  background: var(--c-bg-fill);
  font-size: var(--fs-xs);
  color: var(--c-text-2);
}

.q__err {
  padding: 10px 12px;
  border: 1px solid var(--c-danger);
  border-radius: var(--r-md);
  background: var(--c-danger-bg);
  font-size: var(--fs-sm);
  color: var(--c-danger);
}

.q__tbl {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-sm);

  th,
  td {
    padding: 6px 10px;
    border-bottom: 1px solid var(--c-line);
    text-align: left;
  }

  th {
    font-weight: 500;
    font-size: var(--fs-xs);
    color: var(--c-text-3);
  }

  tbody tr:hover {
    background: var(--c-primary-050);
  }
}

.q__num {
  text-align: right;
  white-space: nowrap;
}

.q__cmt,
.q__gap {
  color: var(--c-text-2);

  @include ellipsis;
}

.q__time {
  white-space: nowrap;
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.q__act {
  text-align: right;
  white-space: nowrap;
}

.q__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 8px;
}

.q__stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 8px;
}

.q__cell {
  padding: 8px 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-sm);
  background: var(--c-bg-fill);
}

.q__cell-l {
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.q__cell-v {
  margin-top: 2px;
  font-size: var(--fs-lg);
  font-weight: 600;
  color: var(--c-text-1);

  &.is-good {
    color: var(--c-success);
  }

  &.is-warn {
    color: var(--c-warning);
  }

  &.is-bad {
    color: var(--c-danger);
  }
}

.q__advice {
  padding: 8px 10px;
  border-left: 3px solid var(--c-primary);
  border-radius: var(--r-sm);
  background: var(--c-primary-050);
  font-size: var(--fs-sm);
  color: var(--c-text-1);
}

.q__warns {
  font-size: var(--fs-xs);
  color: var(--c-warning);
}

.q__spc-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.q__viol {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.q__viol-title {
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--c-danger);
}

.q__viol-row {
  display: flex;
  gap: 12px;
  font-size: var(--fs-xs);
  color: var(--c-text-2);
}
</style>
