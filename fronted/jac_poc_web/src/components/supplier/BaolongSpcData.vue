<template>
  <div class="bspc">
    <div class="bspc-head">
      <div>
        <h3>保隆（HW0005）月度 SPC / Cpk 明细</h3>
        <p>附件《保隆_月度SPC_CPK明细.xlsx》全部 8 个工作表：月度总览、月度特性明细、Cpk / 判异 / 超差月度矩阵、跨月汇总、工序族月度汇总与口径说明。</p>
      </div>
      <span class="bspc-badge">2025-12 ~ 2026-12 · 154 特性 · 1,850,085 测点</span>
    </div>

    <div class="bspc-tabs" role="tablist">
      <button
        v-for="t in TABS" :key="t.key" type="button" role="tab"
        class="bspc-tab" :class="{ 'is-active': tab === t.key }"
        :aria-selected="tab === t.key"
        @click="switchTab(t.key)"
      >{{ t.label }}<small v-if="t.hint">{{ t.hint }}</small></button>
    </div>

    <!-- 01_说明 -->
    <div v-if="tab === 'notes'" class="bspc-notes">
      <template v-for="(b, i) in noteBlocks" :key="i">
        <h4 v-if="b.type === 'h'" class="bspc-note-h">{{ b.text }}</h4>
        <p v-else-if="b.type === 'p'" class="bspc-note-p" :class="{ strong: b.strong }">{{ b.text }}</p>
        <div v-else-if="b.type === 'tbl'" class="bspc-table-wrap">
          <table class="bspc-table">
            <thead><tr><th v-for="(h, hi) in b.headers" :key="hi">{{ h }}</th></tr></thead>
            <tbody>
              <tr v-for="(row, ri) in b.rows" :key="ri">
                <td v-for="(v, ci) in row" :key="ci" :class="{ num: typeof v === 'number' }">{{ formatCell(v) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </div>

    <template v-else>
      <!-- 月度总览图表 + 表格 -->
      <template v-if="tab === 'overview'">
        <div class="bspc-chart-grid">
          <div class="bspc-chart-card">
            <div class="bspc-chart-title">Cpk 达标率（%）与最小 Cpk · 按月</div>
            <div class="bspc-bars">
              <div v-for="r in monthRows" :key="r[0]" class="bspc-bar-col" :title="`${r[0]} 达标率 ${r[11]}% · 最小Cpk ${r[9]}`">
                <div class="bspc-bar-track">
                  <div class="bspc-bar-fill" :style="{ height: Math.max(2, Math.min(100, Number(r[11]) || 0)) + '%' }"></div>
                </div>
                <div class="bspc-bar-label">{{ String(r[0]).slice(2) }}</div>
                <div class="bspc-bar-val">{{ r[11] }}%</div>
              </div>
            </div>
            <p class="bspc-chart-note">柱高为 Cpk ≥ 1.33 特性占比；2026-06~08、2026-10 虽有完整自然月但实际采集天数仅 1~3 天，横向比较需结合「有数据天数」。</p>
          </div>
          <div class="bspc-chart-card">
            <div class="bspc-chart-title">SPC 判异事件 · 按月</div>
            <div class="bspc-bars">
              <div v-for="r in monthRows" :key="r[0]" class="bspc-bar-col" :title="`${r[0]} 判异事件 ${r[17]} · 日点 ${r[16]}`">
                <div class="bspc-bar-track alt">
                  <div class="bspc-bar-fill alt" :style="{ height: Math.max(2, (Number(r[17]) || 0) / maxJudgeEvents * 100) + '%' }"></div>
                </div>
                <div class="bspc-bar-label">{{ String(r[0]).slice(2) }}</div>
                <div class="bspc-bar-val">{{ r[17] }}</div>
              </div>
            </div>
            <p class="bspc-chart-note">判异事件按起始日归月，跨月连续异常只计入起始月；月度事件数加总 = 全年 476 次。</p>
          </div>
        </div>
        <div class="bspc-kpis">
          <div v-for="k in overviewKpis" :key="k.label" class="bspc-kpi">
            <div class="b-k-label">{{ k.label }}</div>
            <div class="b-k-val">{{ k.val }}</div>
            <div class="b-k-sub">{{ k.sub }}</div>
          </div>
        </div>
      </template>

      <!-- 筛选条 -->
      <div v-if="tab !== 'overview'" class="bspc-filters">
        <template v-if="filterCfg.month">
          <label>月份
            <select v-model="filters.month">
              <option value="">全部</option>
              <option v-for="m in monthOptions" :key="m" :value="m">{{ m }}</option>
            </select>
          </label>
        </template>
        <template v-if="filterCfg.family">
          <label>工序族
            <select v-model="filters.family">
              <option value="">全部</option>
              <option v-for="f in familyOptions" :key="f" :value="f">{{ f }}</option>
            </select>
          </label>
        </template>
        <template v-if="filterCfg.rating">
          <label>能力评级
            <select v-model="filters.rating">
              <option value="">全部</option>
              <option v-for="x in ratingOptions" :key="x" :value="x">{{ x }}</option>
            </select>
          </label>
        </template>
        <template v-if="filterCfg.trend">
          <label>趋势判断
            <select v-model="filters.trend">
              <option value="">全部</option>
              <option v-for="x in trendOptions" :key="x" :value="x">{{ x }}</option>
            </select>
          </label>
        </template>
        <label v-if="filterCfg.keyword" class="bspc-search">搜索
          <input v-model.trim="filters.keyword" type="search" placeholder="物料图号 / 名称 / 工序 / 检验项" />
        </label>
        <button type="button" class="bspc-reset" @click="resetFilters">重置</button>
        <span v-if="tab !== 'overview'" class="bspc-count">{{ filteredRows.length }} 行</span>
      </div>

      <div class="bspc-table-wrap">
        <table class="bspc-table">
          <thead>
            <tr>
              <th v-for="(h, hi) in headers" :key="hi" :class="{ num: isNumericCol(hi) }">{{ h }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, ri) in pagedRows" :key="rowKey(row, ri)" :class="{ 'is-total': isTotalRow(row) }">
              <td
                v-for="(v, ci) in row" :key="ci"
                :class="cellClass(v, headers[ci], ci)"
              >{{ formatCell(v) }}</td>
            </tr>
          </tbody>
        </table>
        <div v-if="!pagedRows.length" class="bspc-empty">没有符合筛选条件的记录</div>
      </div>

      <div v-if="pageCount > 1" class="bspc-pager">
        <button type="button" :disabled="page <= 1" @click="page = 1">首页</button>
        <button type="button" :disabled="page <= 1" @click="page--">上一页</button>
        <span>第 {{ page }} / {{ pageCount }} 页</span>
        <button type="button" :disabled="page >= pageCount" @click="page++">下一页</button>
        <button type="button" :disabled="page >= pageCount" @click="page = pageCount">末页</button>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch } from 'vue';
import {
  monthlyOverview, monthlyDetail, cpkMatrix, spcMatrix,
  oocMatrix, crossMonth, familyMonthly, notes,
} from '@/data/baolong';

const TABS = [
  { key: 'overview', label: '月度总览', hint: '13 月 + 全窗口' },
  { key: 'detail', label: '月度特性明细', hint: '1,535 行' },
  { key: 'cpk', label: '特性 Cpk 月度矩阵', hint: '154 × 13' },
  { key: 'spc', label: 'SPC 判异月度矩阵', hint: '154 × 13' },
  { key: 'ooc', label: '特性超差月度矩阵', hint: '154 × 13' },
  { key: 'cross', label: '特性跨月汇总', hint: '154 特性' },
  { key: 'family', label: '工序族月度汇总', hint: '46 行' },
  { key: 'notes', label: '口径与校验说明', hint: '01_说明' },
];

const TABLES = {
  overview: { data: monthlyOverview, pageSize: 14 },
  detail: { data: monthlyDetail, pageSize: 20 },
  cpk: { data: cpkMatrix, pageSize: 20 },
  spc: { data: spcMatrix, pageSize: 20 },
  ooc: { data: oocMatrix, pageSize: 20 },
  cross: { data: crossMonth, pageSize: 15 },
  family: { data: familyMonthly, pageSize: 20 },
};

const tab = ref('overview');
const page = ref(1);
const filters = reactive({ month: '', family: '', rating: '', trend: '', keyword: '' });

function switchTab(key) {
  tab.value = key;
  resetFilters();
}

function resetFilters() {
  filters.month = '';
  filters.family = '';
  filters.rating = '';
  filters.trend = '';
  filters.keyword = '';
  page.value = 1;
}

const current = computed(() => TABLES[tab.value]);

const headers = computed(() => {
  if (tab.value === 'overview') return monthlyOverview.headers;
  return current.value ? current.value.data.headers : [];
});

const monthRows = computed(() => monthlyOverview.rows.filter((r) => /^\d{4}-\d{2}$/.test(String(r[0]))));

const monthOptions = computed(() => [...new Set(monthlyDetail.rows.map((r) => r[0]).filter(Boolean))]);

const familyOptions = computed(() => {
  const col = tab.value === 'family' ? 1 : 3;
  const src = current.value ? current.value.data.rows : [];
  return [...new Set(src.map((r) => r[col]).filter(Boolean))];
});

const ratingOptions = computed(() => {
  const src = tab.value === 'detail' ? monthlyDetail.rows : crossMonth.rows;
  const col = tab.value === 'detail' ? 17 : 10;
  const order = ['严重不足', '不足', '临界', '达标', '良好', '优秀'];
  const set = new Set(src.map((r) => r[col]).filter(Boolean));
  return order.filter((x) => set.has(x)).concat([...set].filter((x) => !order.includes(x)));
});

const trendOptions = computed(() => [...new Set(crossMonth.rows.map((r) => r[25]).filter(Boolean))]);

const filterCfg = computed(() => {
  switch (tab.value) {
    case 'detail': return { month: true, family: true, rating: true, keyword: true };
    case 'cpk': return { family: true, keyword: true };
    case 'spc': return { family: true, keyword: true };
    case 'ooc': return { family: true, keyword: true };
    case 'cross': return { family: true, rating: true, trend: true, keyword: true };
    case 'family': return { month: true, family: true };
    default: return {};
  }
});

function matchKeyword(row, cols) {
  const kw = filters.keyword.toLowerCase();
  if (!kw) return true;
  return cols.some((ci) => String(row[ci] ?? '').toLowerCase().includes(kw));
}

const filteredRows = computed(() => {
  if (!current.value) return [];
  let rows = current.value.data.rows;
  if (tab.value === 'detail') {
    rows = rows.filter((r) => (
      (!filters.month || r[0] === filters.month)
      && (!filters.family || r[5] === filters.family)
      && (!filters.rating || r[17] === filters.rating)
      && matchKeyword(r, [2, 3, 4, 6])
    ));
  } else if (tab.value === 'cpk' || tab.value === 'spc' || tab.value === 'ooc') {
    rows = rows.filter((r) => (
      (!filters.family || r[3] === filters.family)
      && matchKeyword(r, [0, 1, 2, 4])
    ));
  } else if (tab.value === 'cross') {
    rows = rows.filter((r) => (
      (!filters.family || r[3] === filters.family)
      && (!filters.rating || r[10] === filters.rating)
      && (!filters.trend || r[25] === filters.trend)
      && matchKeyword(r, [0, 1, 2, 4])
    ));
  } else if (tab.value === 'family') {
    rows = rows.filter((r) => (
      (!filters.month || r[0] === filters.month)
      && (!filters.family || r[1] === filters.family)
    ));
  }
  return rows;
});

const pageSize = computed(() => current.value ? current.value.pageSize : 20);
const pageCount = computed(() => Math.max(1, Math.ceil(filteredRows.value.length / pageSize.value)));
const pagedRows = computed(() => {
  if (tab.value === 'overview' || tab.value === 'notes') return filteredRows.value;
  const start = (page.value - 1) * pageSize.value;
  return filteredRows.value.slice(start, start + pageSize.value);
});

watch(filteredRows, () => {
  if (page.value > pageCount.value) page.value = pageCount.value;
});
watch(filters, () => { page.value = 1; });

const maxJudgeEvents = computed(() => Math.max(...monthRows.value.map((r) => Number(r[17]) || 0), 1));

const overviewKpis = computed(() => {
  const total = monthlyOverview.rows.find((r) => String(r[0]).includes('全窗口'));
  const last = monthRows.value[monthRows.value.length - 1];
  if (!total) return [];
  return [
    { label: '全窗口有效测点数', val: formatCell(total[4]), sub: `${total[2]} 个有数据日 · ${total[5]} 个有数据特性` },
    { label: '全年 Cpk 中位数 / 最小', val: `${total[8]} / ${total[9]}`, sub: `Cpk ≥ 1.33 共 ${total[10]} / ${total[6]} 个特性（${total[11]}%）` },
    { label: '全年超差测点', val: formatCell(total[13]), sub: `超差率 ${total[14]}%` },
    { label: '全年 SPC 判异', val: `${total[17]} 次`, sub: `判异日点 ${total[16]} 个（R1 ${total[18]} / R2 ${total[19]} / R3 ${total[20]} / R4 ${total[21]} / R5 ${total[22]}）` },
    { label: '最新月份', val: String(last ? last[0] : '—'), sub: last ? `有数据 ${last[2]} 天 · Cpk 中位 ${last[8]} · 达标率 ${last[11]}%` : '' },
  ];
});

function isNumericCol(ci) {
  if (tab.value === 'overview') return ci >= 1;
  return [8, 9, 10, 11, 12, 13, 14, 15, 16, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33].includes(ci)
    && ['detail', 'overview'].includes(tab.value);
}

function formatCell(v) {
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v === 'number') {
    if (Number.isInteger(v)) return v.toLocaleString('en-US');
    if (Math.abs(v) < 0.0001 && v !== 0) return v.toExponential(2);
    return v.toLocaleString('en-US', { maximumFractionDigits: 4 });
  }
  return String(v);
}

function isTotalRow(row) {
  return String(row[0] ?? '').includes('全窗口') || String(row[0] ?? '') === '合计';
}

function cellClass(v, h, ci) {
  const cls = [];
  if (typeof v === 'number' && /Cpk/i.test(h)) {
    if (v < 1) cls.push('cpk-bad');
    else if (v < 1.33) cls.push('cpk-mid');
    else cls.push('cpk-good');
  }
  if (typeof v === 'number' && /超差测点数|超差率/.test(h) && v > 0) cls.push('ooc-hit');
  if (typeof v === 'number' && /判异日点数|判异事件/.test(h) && v > 0) cls.push('spc-hit');
  if (/能力评级/.test(h)) {
    if (v === '严重不足' || v === '不足') cls.push('cpk-bad');
    else if (v === '临界') cls.push('cpk-mid');
    else cls.push('cpk-good');
  }
  if (/趋势判断/.test(h)) {
    if (v === '恶化') cls.push('cpk-bad');
    else if (v === '改善') cls.push('cpk-good');
  }
  if (typeof v === 'number' && /率%|%/.test(h)) cls.push('num');
  return cls;
}

function rowKey(row, ri) {
  return `${tab.value}-${ri}-${row[0] ?? ''}-${row[2] ?? ''}-${row[6] ?? ''}`;
}

/* 把 01_说明 的稀疏行解析成标题 / 段落 / 表格块 */
const noteBlocks = computed(() => {
  const rows = notes.rows;
  const blocks = [];
  let i = 0;
  while (i < rows.length) {
    const row = rows[i];
    const first = String(row[0] ?? '').trim();
    if (!first) { i++; continue; }
    if (i < 2) {
      blocks.push({ type: 'p', text: first, strong: i === 0 });
      i++;
      continue;
    }
    if (/^[一二三四五]、/.test(first)) {
      blocks.push({ type: 'h', text: first });
      i++;
      continue;
    }
    const next = rows[i + 1];
    const isHeader = ['项目', '校验指标', '工作表'].includes(first) && next;
    if (isHeader) {
      const headers = row.filter((v) => v !== '' && v !== null && v !== undefined);
      const tblRows = [];
      i++;
      while (i < rows.length && String(rows[i][0] ?? '').trim()) {
        const r = rows[i];
        const vals = r.slice(0, headers.length).map((v) => (v === '' ? null : v));
        while (vals.length < headers.length) vals.push(null);
        tblRows.push(vals);
        i++;
      }
      blocks.push({ type: 'tbl', headers, rows: tblRows });
      continue;
    }
    blocks.push({ type: 'p', text: row.filter((v) => v !== '' && v !== null).join('　') });
    i++;
  }
  return blocks;
});
</script>

<style scoped>
.bspc{background:#fff;border:1px solid #E2E8F0;border-radius:14px;padding:18px 18px 14px;color:#334155;font-size:12px;line-height:1.6;font-family:"Microsoft YaHei UI","Microsoft YaHei","PingFang SC","Segoe UI",system-ui,sans-serif}
.bspc *{box-sizing:border-box}
.bspc-head{display:flex;gap:16px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap;margin-bottom:14px}
.bspc-head h3{margin:0;font-size:var(--fs-subtitle);line-height:var(--lh-subtitle);font-weight:var(--fw-medium);color:#0B2545}
.bspc-head p{margin:4px 0 0;font-size:12px;color:#64748B}
.bspc-badge{font-size:12px;font-weight:700;color:#1D4ED8;background:#EFF6FF;border:1px solid #BFDBFE;border-radius:999px;padding:5px 12px;white-space:nowrap}
.bspc-tabs{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px;border-bottom:1px solid #E2E8F0;padding-bottom:10px}
.bspc-tab{appearance:none;border:1px solid #E2E8F0;background:#F8FAFC;color:#475569;border-radius:9px;padding:6px 11px;font-size:12px;font-weight:700;cursor:pointer;display:inline-flex;align-items:center;gap:6px;transition:.15s}
.bspc-tab small{font-size:12px;font-weight:500;color:#94A3B8}
.bspc-tab:hover{border-color:#BFDBFE;color:#1D4ED8}
.bspc-tab.is-active{background:linear-gradient(135deg,#1D4ED8,#0B2545);border-color:transparent;color:#fff;box-shadow:0 8px 16px -10px rgba(29,78,216,.6)}
.bspc-tab.is-active small{color:#BFDBFE}
.bspc-chart-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:12px}
.bspc-chart-card{border:1px solid #E2E8F0;border-radius:12px;padding:12px 14px;background:#FCFDFF}
.bspc-chart-title{font-size:12px;font-weight:700;color:#0F172A;margin-bottom:8px}
.bspc-bars{display:flex;align-items:flex-end;gap:6px;height:136px;padding-top:6px}
.bspc-bar-col{flex:1;display:flex;flex-direction:column;align-items:center;gap:4px;min-width:0}
.bspc-bar-track{width:100%;max-width:26px;height:86px;display:flex;align-items:flex-end;background:#F1F5F9;border-radius:5px;overflow:hidden}
.bspc-bar-track.alt{background:#FEF3C7}
.bspc-bar-fill{width:100%;background:linear-gradient(180deg,#3B82F6,#1D4ED8);border-radius:5px 5px 0 0}
.bspc-bar-fill.alt{background:linear-gradient(180deg,#F59E0B,#B45309)}
.bspc-bar-label{font-size:10px;color:#64748B;white-space:nowrap}
.bspc-bar-val{font-size:10px;color:#94A3B8;white-space:nowrap}
.bspc-chart-note{margin:8px 0 0;font-size:12px;color:#94A3B8;line-height:1.5}
.bspc-kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin-bottom:12px}
.bspc-kpi{border:1px solid #E2E8F0;border-radius:11px;padding:10px 12px;background:#F8FAFC}
.b-k-label{font-size:12px;color:#64748B}
.b-k-val{font-size:var(--fs-subtitle);line-height:var(--lh-subtitle);font-weight:var(--fw-bold);color:#0B2545;margin:2px 0;font-variant-numeric:tabular-nums}
.b-k-sub{font-size:12px;color:#94A3B8;line-height:1.45}
.bspc-filters{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin-bottom:10px;padding:10px 12px;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;font-size:12px;color:#475569}
.bspc-filters label{display:inline-flex;align-items:center;gap:6px;font-weight:500}
.bspc-filters select,.bspc-filters input{border:1px solid #CED5E1;border-radius:7px;padding:4px 8px;font-size:12px;background:#fff;color:#0F172A;height:28px}
.bspc-search input{width:210px}
.bspc-reset{border:1px solid #CED5E1;background:#fff;border-radius:7px;padding:4px 10px;height:28px;font-size:12px;color:#475569;cursor:pointer}
.bspc-reset:hover{border-color:#1D4ED8;color:#1D4ED8}
.bspc-count{margin-left:auto;color:#64748B;font-weight:500;font-variant-numeric:tabular-nums}
.bspc-table-wrap{border:1px solid #E2E8F0;border-radius:10px;overflow:auto;max-height:560px;background:#fff}
.bspc-table{border-collapse:separate;border-spacing:0;width:100%;font-size:12px;white-space:nowrap}
.bspc-table th{position:sticky;top:0;z-index:2;background:#F1F5F9;color:#334155;font-weight:700;text-align:left;padding:8px 9px;border-bottom:1px solid #CBD5E1;font-size:12px}
.bspc-table td{padding:7px 9px;border-bottom:1px solid #EEF2F7;vertical-align:middle;font-variant-numeric:tabular-nums}
.bspc-table tbody tr:last-child td{border-bottom:none}
.bspc-table tbody tr:hover td{background:#F8FAFC}
.bspc-table tr.is-total td{background:#EFF6FF;font-weight:700;color:#0B2545}
.bspc-table td:nth-child(1){font-weight:500;color:#0F172A}
.bspc-table td.num,.bspc-table th.num{text-align:right}
.cpk-bad{color:#DC2626 !important;font-weight:700}
.cpk-mid{color:#D97706 !important;font-weight:700}
.cpk-good{color:#15803D !important;font-weight:700}
.ooc-hit{color:#B45309 !important;font-weight:700}
.spc-hit{color:#1D4ED8 !important;font-weight:700}
.bspc-empty{padding:22px;text-align:center;color:#94A3B8;font-size:12px}
.bspc-pager{display:flex;align-items:center;justify-content:flex-end;gap:8px;margin-top:10px;font-size:12px;color:#64748B}
.bspc-pager button{border:1px solid #CED5E1;background:#fff;border-radius:7px;padding:4px 10px;font-size:12px;color:#475569;cursor:pointer}
.bspc-pager button:disabled{opacity:.45;cursor:not-allowed}
.bspc-pager button:not(:disabled):hover{border-color:#1D4ED8;color:#1D4ED8}
.bspc-notes{padding:2px 2px 8px}
.bspc-note-h{margin:16px 0 8px;font-size:var(--fs-body);line-height:var(--lh-body);font-weight:var(--fw-medium);color:#0B2545;padding-left:9px;border-left:3px solid #1D4ED8}
.bspc-note-p{margin:5px 0;font-size:12px;color:#475569;line-height:1.7}
.bspc-note-p.strong{font-size:var(--fs-body);line-height:var(--lh-body);font-weight:var(--fw-bold);color:#0B2545;margin-bottom:4px}
.bspc-notes .bspc-table-wrap{margin:8px 0 12px;max-height:none}
@media (max-width:900px){
  .bspc-chart-grid{grid-template-columns:1fr}
  .bspc-kpis{grid-template-columns:repeat(2,1fr)}
}
</style>
