<template>
  <div class="all-supplier">
    <section class="asp-search">
      <div class="asp-search__head">
        <div class="asp-search__intro">
          <div class="asp-eyebrow">{{ t('FULL SUPPLIER QUALITY PROFILE') }}</div>
          <h1>{{ t('全量供应商画像') }}</h1>
          <p>{{ t('从数据库画像快照中按公司名称或供应商编码搜索，查看供应商五维质量评分与指标明细。') }}</p>
        </div>
        <div class="asp-meta">
          <span class="asp-chip">
            {{ t('最新快照') }} <b>{{ meta.snapshotDate || '—' }}</b>
          </span>
          <span class="asp-chip">
            {{ t('供应商') }} <b>{{ listTotal }}</b> {{ t('家') }}
          </span>
          <span v-if="meta.computedAt" class="asp-chip">
            {{ t('更新时间') }} <b>{{ meta.computedAt }}</b>
          </span>
        </div>
      </div>

      <form class="asp-search__form" role="search" @submit.prevent="submitSearch">
        <div class="asp-search__field">
          <span class="asp-search__icon" aria-hidden="true">⌕</span>
          <input
            v-model="keyword"
            type="search"
            class="asp-input"
            :placeholder="t('输入供应商名称 / 编码，例如：保隆 / HW0005')"
            :aria-label="t('搜索供应商名称或编码')"
            autocomplete="off"
            @input="onInput"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
          />
          <button
            v-if="keyword"
            class="asp-clear"
            type="button"
            :aria-label="t('清空搜索')"
            @click="clearKeyword"
          >×</button>
        </div>
        <button class="btn btn-sm btn-primary" type="submit" :disabled="listLoading">
          {{ listLoading ? t('查询中…') : t('查询') }}
        </button>
        <button class="btn btn-sm" type="button" :disabled="listLoading || (!keyword && !appliedKeyword)" @click="resetSearch">
          {{ t('重置') }}
        </button>
      </form>

      <div v-if="meta.tableReady === false" class="asp-hint asp-hint--warn">
        {{ t('画像快照表尚未初始化或暂无数据，请先执行上游画像刷新（profile-refresh）。') }}
      </div>
      <div v-else class="asp-hint">
        {{ t('支持按公司名称、供应商名称或编码模糊搜索；维度口径：来料合格率 / 过程能力 / 交付履约 / 整改及时率 / 变更与索赔。') }}
      </div>
    </section>

    <section class="asp-panel asp-results">
      <div class="asp-panel__head">
        <div class="asp-panel__title">{{ appliedKeyword ? t('搜索结果') : t('最新快照供应商') }}</div>
        <span class="asp-muted">{{ t('共 {n} 家', { n: listTotal }) }}</span>
      </div>

      <PageState
        :loading="listLoading"
        :error="listError"
        :empty="!listLoading && !listError && !rows.length"
        :description="emptyDescription"
        :loading-text="t('供应商画像列表加载中…')"
        :retry-text="t('重新加载')"
        @retry="loadList({ autoSelect: !selectedCode })"
      >
        <div class="asp-table-wrap">
          <table class="tbl asp-table">
            <thead>
              <tr>
                <th style="width:26%">{{ t('供应商名称') }}</th>
                <th style="width:11%">{{ t('编码') }}</th>
                <th style="width:9%" class="num">{{ t('综合得分') }}</th>
                <th style="width:14%">{{ t('等级 / 风险') }}</th>
                <th>{{ t('五维得分') }}</th>
                <th style="width:10%">{{ t('操作') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in rows"
                :key="r.code"
                class="asp-row"
                :class="{ 'is-selected': selectedCode === r.code }"
                tabindex="0"
                role="button"
                :aria-current="selectedCode === r.code ? 'true' : undefined"
                @click="selectSupplier(r)"
                @keydown.enter.prevent="selectSupplier(r)"
              >
                <td>
                  <div class="asp-name">{{ r.name || '—' }}</div>
                  <div v-if="r.missingDims && r.missingDims.length" class="asp-missing-tag">
                    {{ t('缺失维度：{list}', { list: r.missingDims.map(dimLabel).join('、') }) }}
                  </div>
                </td>
                <td class="mono">{{ r.code || '—' }}</td>
                <td class="num">
                  <span class="asp-score" :class="scoreTone(r.totalScore)">{{ fmtScore(r.totalScore, 2) }}</span>
                </td>
                <td>
                  <div class="asp-tags">
                    <span class="asp-grade">{{ [r.grade, r.gradeLabel].filter(Boolean).join(' ') || '—' }}</span>
                    <span class="asp-risk" :class="riskTone(r.riskLevel)">{{ r.riskLevel || '—' }}</span>
                  </div>
                </td>
                <td>
                  <div class="asp-dims">
                    <span>{{ t('来料') }} <b>{{ fmtScore(r.incomingScore, 1) }}</b></span>
                    <span>{{ t('过程') }} <b>{{ fmtScore(r.processScore, 1) }}</b></span>
                    <span>{{ t('交付') }} <b>{{ fmtScore(r.deliveryScore, 1) }}</b></span>
                    <span>{{ t('整改') }} <b>{{ fmtScore(r.rectifyScore, 1) }}</b></span>
                    <span>{{ t('变更与索赔') }} <b>{{ fmtScore(r.changeClaimScore, 1) }}</b></span>
                  </div>
                </td>
                <td>
                  <button class="btn btn-sm asp-view-btn" type="button" @click.stop="selectSupplier(r)">
                    {{ selectedCode === r.code ? t('查看中') : t('查看画像') }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <AppPager
          v-if="listTotal > 0"
          :page="page"
          :pages="pages"
          :total="listTotal"
          :total-label="t('common.total', { n: listTotal })"
          :aria-label="t('全量供应商画像')"
          @change="onPage"
        />
      </PageState>
    </section>

    <section class="asp-detail">
      <div v-if="detailLoading" class="asp-panel asp-state-card">
        <div class="asp-spinner" aria-hidden="true"></div>
        <div>{{ t('供应商画像加载中…') }}</div>
      </div>
      <div v-else-if="detailError" class="asp-panel asp-state-card asp-state-card--error" role="alert">
        <div class="asp-panel__title">{{ t('供应商画像加载失败') }}</div>
        <p>{{ detailError }}</p>
        <button class="btn btn-sm" type="button" @click="retryDetail">{{ t('重试') }}</button>
      </div>
      <FullProfileReport v-else-if="detail" :profile="detail" />
      <div v-else class="asp-panel asp-state-card asp-placeholder">
        <div class="asp-placeholder__icon" aria-hidden="true">⌕</div>
        <div class="asp-panel__title">{{ t('请选择供应商') }}</div>
        <p>{{ t('在上方结果列表中选择一家供应商，查看其五维质量画像。') }}</p>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { getFullSupplierProfile, getFullSupplierProfiles } from '@/api';
import { pageMeta } from '@/api/http';
import AppPager from '@/components/ui/AppPager.vue';
import PageState from '@/components/ui/PageState.vue';
import FullProfileReport from '@/components/supplier/FullProfileReport.vue';
import { useLocale } from '@/i18n';
import { fmtScore } from '@/utils/supplierProfile';
import { errMsg } from '@/utils/warningWorkflow';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const pageSize = 20;
const DIM_LABELS = {
  incoming: '来料合格率',
  process: '过程能力',
  delivery: '交付履约',
  rectify: '整改及时率',
  change_claim: '变更与索赔',
};

const initialQ = typeof route.query.q === 'string' ? route.query.q.trim() : '';
const initialCode = typeof route.query.code === 'string' ? route.query.code.trim() : '';

const keyword = ref(initialQ);
const appliedKeyword = ref(initialQ);
const rows = ref([]);
const listTotal = ref(0);
const page = ref(1);
const pages = computed(() => Math.max(1, Math.ceil(listTotal.value / pageSize)));
const meta = ref({ snapshotDate: null, computedAt: null, tableReady: true });
const listLoading = ref(false);
const listError = ref('');
const selectedCode = ref(initialCode);
const detail = ref(null);
const detailLoading = ref(false);
const detailError = ref('');

let listSeq = 0;
let detailSeq = 0;
let searchTimer = null;
let composing = false;

const emptyDescription = computed(() => {
  if (meta.value.tableReady === false) {
    return t('暂无画像快照数据，请先执行上游画像刷新（profile-refresh）。');
  }
  if (appliedKeyword.value) {
    return t('未找到匹配的供应商，请检查公司名称或供应商编码。');
  }
  return t('当前快照暂无供应商画像数据。');
});

function dimLabel(code) {
  return t(DIM_LABELS[code] || code);
}

function scoreTone(score) {
  if (score === null || score === undefined || score === '') return 'is-slate';
  const n = Number(score);
  if (!Number.isFinite(n)) return 'is-slate';
  if (n >= 90) return 'is-good';
  if (n >= 75) return 'is-mid';
  return 'is-bad';
}

function riskTone(risk) {
  const r = String(risk || '').trim();
  if (r === '高') return 'is-high';
  if (r === '中') return 'is-mid';
  return 'is-low';
}

function syncQuery({ code = selectedCode.value, q = appliedKeyword.value } = {}) {
  const query = {};
  if (q) query.q = q;
  if (code) query.code = code;
  router.replace({ path: route.path, query }).catch(() => {});
}

async function loadList({ autoSelect = false } = {}) {
  const seq = ++listSeq;
  listLoading.value = true;
  listError.value = '';
  try {
    const data = await getFullSupplierProfiles({
      ...(appliedKeyword.value ? { keyword: appliedKeyword.value } : {}),
      page: page.value,
      page_size: pageSize,
    });
    if (seq !== listSeq) return;
    const pm = pageMeta(data) || {};
    rows.value = Array.isArray(data) ? data : [];
    listTotal.value = Number(pm.total ?? rows.value.length);
    meta.value = {
      snapshotDate: pm.snapshotDate || rows.value[0]?.snapshotDate || null,
      computedAt: pm.computedAt || rows.value[0]?.computedAt || null,
      tableReady: pm.tableReady !== false,
    };
    if (!rows.value.length) {
      selectedCode.value = '';
      detail.value = null;
      detailError.value = '';
      syncQuery({ code: '' });
      return;
    }
    if (autoSelect || !selectedCode.value) {
      await selectSupplier(rows.value[0]);
    }
  } catch (e) {
    if (seq !== listSeq) return;
    rows.value = [];
    listTotal.value = 0;
    listError.value = errMsg(e);
    meta.value = { snapshotDate: null, computedAt: null, tableReady: true };
    selectedCode.value = '';
    detail.value = null;
    detailError.value = '';
  } finally {
    if (seq === listSeq) listLoading.value = false;
  }
}

async function loadDetail(code) {
  const key = String(code || '').trim();
  if (!key) return;
  const seq = ++detailSeq;
  detailLoading.value = true;
  detailError.value = '';
  try {
    const data = await getFullSupplierProfile(key);
    if (seq !== detailSeq) return;
    detail.value = data;
  } catch (e) {
    if (seq !== detailSeq) return;
    detail.value = null;
    detailError.value = errMsg(e);
  } finally {
    if (seq === detailSeq) detailLoading.value = false;
  }
}

async function selectSupplier(row, { sync = true } = {}) {
  const code = String(row?.code || '').trim();
  if (!code) return;
  selectedCode.value = code;
  if (sync) syncQuery({ code });
  await loadDetail(code);
}

async function runSearch({ autoSelect = true } = {}) {
  clearTimeout(searchTimer);
  appliedKeyword.value = keyword.value.trim();
  page.value = 1;
  selectedCode.value = '';
  detail.value = null;
  detailError.value = '';
  syncQuery({ code: '' });
  await loadList({ autoSelect });
}

function submitSearch() {
  clearTimeout(searchTimer);
  runSearch({ autoSelect: true });
}

function resetSearch() {
  clearTimeout(searchTimer);
  keyword.value = '';
  appliedKeyword.value = '';
  page.value = 1;
  selectedCode.value = '';
  detail.value = null;
  detailError.value = '';
  syncQuery({ code: '' });
  loadList({ autoSelect: true });
}

function clearKeyword() {
  clearTimeout(searchTimer);
  keyword.value = '';
  if (appliedKeyword.value) runSearch({ autoSelect: true });
}

function onInput() {
  if (composing) return;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    if (keyword.value.trim() !== appliedKeyword.value) runSearch({ autoSelect: true });
  }, 350);
}

function onCompositionStart() {
  composing = true;
  clearTimeout(searchTimer);
}

function onCompositionEnd() {
  composing = false;
  onInput();
}

async function onPage(next) {
  if (next === page.value) return;
  page.value = next;
  await loadList({ autoSelect: !selectedCode.value });
}

function retryDetail() {
  if (selectedCode.value) loadDetail(selectedCode.value);
}

onMounted(async () => {
  const explicitCode = selectedCode.value;
  await loadList({ autoSelect: !explicitCode });
  if (explicitCode && (!detail.value || detail.value.code !== explicitCode)) {
    await loadDetail(explicitCode);
  }
});

onBeforeUnmount(() => {
  clearTimeout(searchTimer);
  listSeq += 1;
  detailSeq += 1;
});
</script>

<style scoped>
.all-supplier {
  --navy: #0B2545;
  --ink: #0F172A;
  --body: #334155;
  --muted: #64748B;
  --line: #E2E8F0;
  --bg: #F1F5F9;
  --card: #FFFFFF;
  --blue: #2563EB;
  --green: #16A34A;
  --amber: #D97706;
  --red: #DC2626;
  display: flex;
  flex-direction: column;
  gap: 14px;
  color: var(--body);
  font-family: "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI", system-ui, sans-serif;
}
.all-supplier * { box-sizing: border-box; }
.mono { font-family: "Cascadia Code", "Consolas", "SFMono-Regular", monospace; }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.asp-muted { color: var(--muted); font-size: 12px; }

.asp-search {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 18px;
  padding: 20px 22px 18px;
  box-shadow: 0 10px 28px -24px rgba(15, 23, 42, .32);
}
.asp-search__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.asp-eyebrow {
  font-size: 11px;
  letter-spacing: .18em;
  color: #1D4ED8;
  font-weight: 700;
}
.asp-search h1 {
  margin: 4px 0 5px;
  font-size: 22px;
  line-height: 1.35;
  font-weight: 700;
  color: var(--navy);
}
.asp-search p {
  margin: 0;
  font-size: 12px;
  color: var(--muted);
  line-height: 1.6;
}
.asp-meta { display: flex; gap: 8px; flex-wrap: wrap; }
.asp-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 11px;
  border-radius: 999px;
  background: #F8FAFC;
  border: 1px solid var(--line);
  color: var(--muted);
  font-size: 12px;
  white-space: nowrap;
}
.asp-chip b { color: var(--ink); font-weight: 700; }
.asp-search__form {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 16px;
  flex-wrap: wrap;
}
.asp-search__field {
  position: relative;
  flex: 1 1 360px;
  min-width: 240px;
}
.asp-search__icon {
  position: absolute;
  left: 12px;
  top: 50%;
  transform: translateY(-50%);
  color: #94A3B8;
  font-size: 18px;
  line-height: 1;
  pointer-events: none;
}
.asp-input {
  width: 100%;
  height: 38px;
  border: 1px solid #CBD5E1;
  border-radius: 10px;
  padding: 0 34px 0 36px;
  font-size: 14px;
  color: var(--ink);
  background: #fff;
  outline: none;
  transition: border-color .16s, box-shadow .16s;
}
.asp-input:focus {
  border-color: var(--blue);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, .12);
}
.asp-input::placeholder { color: #94A3B8; }
.asp-clear {
  position: absolute;
  right: 8px;
  top: 50%;
  transform: translateY(-50%);
  border: none;
  background: transparent;
  color: #94A3B8;
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
  padding: 2px 4px;
}
.asp-clear:hover { color: var(--ink); }
.asp-hint {
  margin-top: 11px;
  font-size: 12px;
  color: var(--muted);
  line-height: 1.6;
}
.asp-hint--warn {
  padding: 8px 10px;
  border-radius: 8px;
  background: #FFFBEB;
  border: 1px solid #FDE68A;
  color: #B45309;
}

.asp-panel {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 16px;
  padding: 16px 18px;
  box-shadow: 0 10px 28px -24px rgba(15, 23, 42, .28);
}
.asp-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}
.asp-panel__title { font-size: 14px; font-weight: 700; color: var(--ink); }
.asp-results { padding-bottom: 14px; }
.asp-table-wrap { overflow-x: auto; }
.asp-table { width: 100%; border-collapse: collapse; font-size: 12px; min-width: 920px; }
.asp-table th {
  text-align: left;
  padding: 9px 8px;
  background: #F8FAFC;
  color: #475569;
  font-weight: 700;
  border-bottom: 1px solid var(--line);
  white-space: nowrap;
}
.asp-table td {
  padding: 9px 8px;
  border-bottom: 1px solid #EEF2F7;
  vertical-align: middle;
}
.asp-row { cursor: pointer; transition: background .12s; }
.asp-row:hover td { background: #F8FAFC; }
.asp-row:focus-visible { outline: 2px solid var(--blue); outline-offset: -2px; }
.asp-row.is-selected td { background: #EFF6FF; }
.asp-name { font-size: 13px; color: var(--ink); font-weight: 600; line-height: 1.45; }
.asp-missing-tag { margin-top: 2px; font-size: 11px; color: #B45309; }
.asp-score { font-size: 15px; font-weight: 700; }
.asp-score.is-good { color: #15803D; }
.asp-score.is-mid { color: #B45309; }
.asp-score.is-bad { color: #B91C1C; }
.asp-score.is-slate { color: #64748B; }
.asp-tags { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.asp-grade {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 6px;
  background: #F1F5F9;
  color: #334155;
  font-weight: 700;
  font-size: 11px;
  white-space: nowrap;
}
.asp-risk {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  white-space: nowrap;
}
.asp-risk.is-high { background: #FEE2E2; color: #B91C1C; }
.asp-risk.is-mid { background: #FEF3C7; color: #B45309; }
.asp-risk.is-low { background: #DCFCE7; color: #15803D; }
.asp-dims { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; color: var(--muted); font-size: 11px; }
.asp-dims span { white-space: nowrap; }
.asp-dims b { color: var(--ink); font-size: 12px; margin-left: 2px; }
.asp-view-btn { white-space: nowrap; }
.asp-results :deep(.pager) { margin-top: 10px; }

.asp-detail { min-height: 160px; }
.asp-state-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 180px;
  text-align: center;
  color: var(--muted);
  font-size: 13px;
}
.asp-state-card p { margin: 0; }
.asp-state-card--error { color: var(--red); }
.asp-state-card--error .asp-panel__title { color: var(--red); }
.asp-placeholder__icon {
  width: 42px;
  height: 42px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #EFF6FF;
  color: #1D4ED8;
  font-size: 22px;
}
.asp-spinner {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  border: 3px solid #DBEAFE;
  border-top-color: var(--blue);
  animation: asp-spin .8s linear infinite;
}
@keyframes asp-spin { to { transform: rotate(360deg); } }

@media (max-width: 760px) {
  .asp-search { padding: 16px 14px; }
  .asp-panel { padding: 13px 12px; }
  .asp-search__form :deep(.btn) { flex: 1 1 auto; }
}
</style>
