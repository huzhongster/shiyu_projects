<template>
  <div class="evidence-ledger">
    <!-- 区块链存证看板 -->
    <div class="grid grid-3 mb14" v-if="stats">
      <div class="panel kpi-card">
        <div class="kpi-label">{{ t('存证总量') }}</div>
        <div class="kpi-value">{{ stats.total }}</div>
      </div>
      <div class="panel kpi-card kpi-ok">
        <div class="kpi-label">{{ t('已上链 / 已核验') }}</div>
        <div class="kpi-value">{{ stats.chainedCount }}</div>
      </div>
      <div class="panel kpi-card" :class="stats.failedCount || stats.mismatchCount ? 'kpi-warn' : ''">
        <div class="kpi-label">{{ t('失败 / 不一致') }}</div>
        <div class="kpi-value">{{ stats.failedCount }} / {{ stats.mismatchCount }}</div>
      </div>
    </div>

    <div class="panel mb14" v-if="stats">
      <div class="panel-title panel-title--bar">{{ t('链配置与上链状态') }}</div>
      <div class="kv-grid">
        <div><span class="k">Mode：</span><span class="v">{{ chain.mode || '—' }}</span></div>
        <div><span class="k">Node：</span><span class="v">{{ chain.nodeId || '—' }}</span></div>
        <div><span class="k">Chain ID：</span><span class="v">{{ chain.chainId ?? '—' }}</span></div>
        <div><span class="k">{{ t('凭据就绪') }}：</span><span class="v">{{ chain.credentialsReady ? t('是') : t('否') }}</span></div>
        <div><span class="k">{{ t('上链成功率') }}：</span><span class="v">{{ stats.successRate }}%</span></div>
        <div><span class="k">{{ t('最近上链时间') }}：</span><span class="v">{{ stats.lastChainTime || '—' }}</span></div>
        <div><span class="k">{{ t('待补链（仅本地哈希）') }}：</span><span class="v">{{ stats.pendingCount }}</span></div>
        <div><span class="k">Base URL：</span><span class="v">{{ chain.baseUrl || '—' }}</span></div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-title panel-title--bar">{{ t('区块链存证历史记录') }}</div>
      <div class="search-bar" style="flex-wrap:wrap;gap:8px">
        <select v-model="filters.kind" class="search-input" style="width:170px" :aria-label="t('存证类型')" @change="search">
          <option value="">{{ t('全部类型') }}</option>
          <option v-for="opt in types" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
        </select>
        <select v-model="filters.status" class="search-input" style="width:150px" :aria-label="t('存证状态')" @change="search">
          <option value="">{{ t('全部状态') }}</option>
          <option v-for="s in statusOptions" :key="s" :value="s">{{ statusLabel(s) }}</option>
        </select>
        <input v-model.trim="filters.keyword" class="search-input" style="width:240px"
               :placeholder="t('搜索对象ID / 摘要 / dataId / 哈希')"
               :aria-label="t('搜索存证记录')" @keyup.enter="search" />
        <input v-model="filters.start" type="date" class="search-input" style="width:150px" :aria-label="t('开始日期')" />
        <input v-model="filters.end" type="date" class="search-input" style="width:150px" :aria-label="t('结束日期')" />
        <button class="btn btn-sm btn-primary" type="button" :disabled="loading" @click="search">{{ t('common.query') }}</button>
        <button class="btn btn-sm" type="button" :disabled="loading" @click="reset">{{ t('common.reset') }}</button>
        <button class="btn btn-sm" type="button" :disabled="loading" @click="refreshAll">{{ t('刷新') }}</button>
      </div>

      <div v-if="actionMsg" class="desc-box mb14" style="margin-top:8px">{{ actionMsg }}</div>

      <div v-if="err" class="desc-box mb14" style="color:var(--alarm)">{{ err }}</div>

      <div style="overflow-x:auto">
        <table class="tbl">
          <thead>
            <tr>
              <th>{{ t('类型') }}</th>
              <th>{{ t('对象ID') }}</th>
              <th>{{ t('摘要') }}</th>
              <th>{{ t('状态') }}</th>
              <th>dataId</th>
              <th>{{ t('区块号') }}</th>
              <th>{{ t('交易哈希') }}</th>
              <th>{{ t('上链时间') }}</th>
              <th>{{ t('操作') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in rows" :key="r.kind + ':' + r.refId"
                :class="{ 'row-alarm': r.status === 'failed' || r.status === 'mismatch' }">
              <td><span class="tag tag-blue">{{ r.kindLabel || r.kind }}</span></td>
              <td style="font-weight:700;font-family:var(--font-num)">{{ r.refId }}</td>
              <td style="max-width:260px">{{ r.summary || '—' }}</td>
              <td>
                <span class="tag" :class="statusClass(r.status)">{{ statusLabel(r.status) }}</span>
                <div v-if="r.lastError" style="font-size:var(--fs-sm);color:var(--alarm);max-width:180px">{{ r.lastError }}</div>
              </td>
              <td style="font-family:var(--font-num);font-size:var(--fs-sm)" :title="r.dataId || ''">{{ short(r.dataId) }}</td>
              <td style="font-family:var(--font-num)">{{ r.blockNumber ?? '—' }}</td>
              <td style="font-family:var(--font-num);font-size:var(--fs-sm)" :title="r.chainHash || ''">{{ short(r.chainHash) }}</td>
              <td style="font-size:var(--fs-sm)">{{ r.chainTime || r.chainedAt || r.occurredAt || '—' }}</td>
              <td style="white-space:nowrap">
                <button class="btn btn-sm" type="button" @click="openDetail(r)">{{ t('详情') }}</button>
                <button class="btn btn-sm" type="button" :disabled="busyKey === keyOf(r)" @click="doVerify(r)">{{ t('校验') }}</button>
                <button class="btn btn-sm" type="button"
                        v-if="r.status === 'failed' || r.status === 'local_hash'"
                        :disabled="busyKey === keyOf(r)" @click="doRetry(r)">{{ t('补链') }}</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="!loading && !rows.length" class="muted" style="margin-top:8px">{{ t('暂无存证记录') }}</div>
      <div v-if="loading" class="muted" style="margin-top:8px">{{ t('存证记录加载中…') }}</div>

      <AppPager
        :page="page"
        :pages="pages"
        :total="total"
        :total-label="t('common.total', { n: total })"
        :aria-label="t('区块链存证历史记录')"
        @change="loadList"
      />
    </div>

    <AppModal :open="detailOpen" :title="t('存证详情')" @close="detailOpen = false">
      <div v-if="detail">
        <div class="kv-grid mb14">
          <div><span class="k">{{ t('类型') }}：</span><span class="v">{{ detail.kindLabel || detail.kind }}</span></div>
          <div><span class="k">{{ t('对象ID') }}：</span><span class="v" style="font-family:var(--font-num)">{{ detail.refId }}</span></div>
          <div><span class="k">{{ t('状态') }}：</span><span class="v"><span class="tag" :class="statusClass(detail.status)">{{ statusLabel(detail.status) }}</span></span></div>
          <div><span class="k">Mode：</span><span class="v">{{ detail.mode || '—' }}</span></div>
          <div><span class="k">dataId：</span><span class="v" style="font-family:var(--font-num)">{{ detail.dataId || '—' }}</span></div>
          <div><span class="k">{{ t('区块号') }}：</span><span class="v">{{ detail.blockNumber ?? '—' }}</span></div>
          <div><span class="k">{{ t('上链账号') }}：</span><span class="v">{{ detail.account || '—' }}</span></div>
          <div><span class="k">{{ t('链上时间') }}：</span><span class="v">{{ detail.chainTime || '—' }}</span></div>
          <div><span class="k">{{ t('交易哈希') }}：</span><span class="v" style="word-break:break-all">{{ detail.chainHash || '—' }}</span></div>
          <div><span class="k">{{ t('存证哈希') }}：</span><span class="v" style="word-break:break-all">{{ detail.sha256 || '—' }}</span></div>
          <div><span class="k">{{ t('摘要') }}：</span><span class="v">{{ detail.summary || '—' }}</span></div>
          <div><span class="k">{{ t('发生时间') }}：</span><span class="v">{{ detail.occurredAt || '—' }}</span></div>
          <div><span class="k">{{ t('校验结果') }}：</span><span class="v">{{ detail.verifyResult || '—' }}</span></div>
          <div><span class="k">{{ t('校验时间') }}：</span><span class="v">{{ detail.verifiedAt || '—' }}</span></div>
          <div><span class="k">{{ t('尝试次数') }}：</span><span class="v">{{ detail.attempts ?? 0 }}</span></div>
          <div><span class="k">{{ t('失败原因') }}：</span><span class="v" style="color:var(--alarm)">{{ detail.lastError || '—' }}</span></div>
        </div>
        <div class="desc-box mb14">
          <div><span class="k">{{ t('复算哈希') }}：</span><span style="font-family:var(--font-num);word-break:break-all">{{ detail.recomputedSha256 || '—' }}</span></div>
          <div style="margin-top:4px">
            <span class="tag" :class="detail.hashConsistent ? 'tag-green' : (detail.hashConsistent === false ? 'tag-red' : 'tag-gray')">
              {{ detail.hashConsistent === true ? t('哈希一致') : (detail.hashConsistent === false ? t('哈希不一致') : t('无法复算')) }}
            </span>
          </div>
        </div>
        <div class="panel-title">{{ t('存证内容快照') }}</div>
        <pre class="evidence-payload">{{ payloadText }}</pre>
      </div>
      <div v-else class="muted">{{ t('详情加载中…') }}</div>
      <template #footer>
        <button v-if="detail && (detail.status === 'failed' || detail.status === 'local_hash')" class="btn btn-sm" type="button" @click="doRetry(detail)">{{ t('补链') }}</button>
        <button v-if="detail" class="btn btn-sm btn-primary" type="button" @click="doVerify(detail)">{{ t('回链校验') }}</button>
        <button class="btn btn-sm" type="button" @click="detailOpen = false">{{ t('common.close') }}</button>
      </template>
    </AppModal>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue';
import {
  getEvidenceTypes,
  getEvidenceList,
  getEvidenceDetail,
  getEvidenceStats,
  verifyEvidence,
  retryEvidence,
} from '@/api';
import { pageMeta } from '@/api/http';
import { useLocale } from '@/i18n';
import AppPager from '@/components/ui/AppPager.vue';
import AppModal from '@/components/ui/AppModal.vue';

const { t } = useLocale();

const types = ref([]);
const stats = ref(null);
const rows = ref([]);
const total = ref(0);
const page = ref(1);
const pageSize = 20;
const loading = ref(false);
const err = ref('');
const actionMsg = ref('');
const busyKey = ref('');
const detailOpen = ref(false);
const detail = ref(null);

const filters = reactive({ kind: '', status: '', keyword: '', start: '', end: '' });
const statusOptions = ['local_hash', 'pending', 'chained', 'failed', 'verified', 'mismatch'];

const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));
const chain = computed(() => (stats.value && stats.value.chain) || {});

function keyOf(r) {
  return `${r.kind}:${r.refId}`;
}

function short(v) {
  if (!v) return '—';
  const s = String(v);
  return s.length > 18 ? `${s.slice(0, 10)}…${s.slice(-6)}` : s;
}

function statusLabel(s) {
  const map = {
    local_hash: t('仅本地哈希'),
    pending: t('上链中'),
    chained: t('已上链'),
    failed: t('上链失败'),
    verified: t('已核验'),
    mismatch: t('核验不一致'),
  };
  return map[s] || s || '—';
}

function statusClass(s) {
  if (s === 'chained' || s === 'verified') return 'tag-green';
  if (s === 'failed' || s === 'mismatch') return 'tag-red';
  if (s === 'pending') return 'tag-yellow';
  return 'tag-gray';
}

const payloadText = computed(() => {
  if (!detail.value) return '';
  const p = detail.value.payload;
  if (typeof p === 'string') return p;
  try {
    return JSON.stringify(p, null, 2);
  } catch {
    return String(p ?? '');
  }
});

async function loadTypes() {
  try {
    const res = await getEvidenceTypes();
    types.value = res?.items || [];
  } catch {
    types.value = [];
  }
}

async function loadStats() {
  try {
    stats.value = await getEvidenceStats({ days: 7 });
  } catch {
    stats.value = null;
  }
}

async function loadList(nextPage) {
  if (nextPage) page.value = nextPage;
  loading.value = true;
  err.value = '';
  try {
    const params = { page: page.value, page_size: pageSize };
    if (filters.kind) params.kind = filters.kind;
    if (filters.status) params.status = filters.status;
    if (filters.keyword) params.keyword = filters.keyword;
    if (filters.start) params.start = filters.start;
    if (filters.end) params.end = filters.end;
    const res = await getEvidenceList(params);
    // 分页接口 httpGet 直接返回 data 数组，total 在不可枚举的 __meta 上
    const items = Array.isArray(res) ? res : (res?.items || []);
    const meta = pageMeta(res) || {};
    rows.value = items;
    total.value = Number(meta.total ?? res?.total ?? items.length) || 0;
  } catch (e) {
    err.value = e?.message || String(e);
    rows.value = [];
    total.value = 0;
  } finally {
    loading.value = false;
  }
}

function search() {
  page.value = 1;
  loadList();
}

function reset() {
  filters.kind = '';
  filters.status = '';
  filters.keyword = '';
  filters.start = '';
  filters.end = '';
  page.value = 1;
  loadList();
}

async function refreshAll() {
  actionMsg.value = '';
  await Promise.all([loadStats(), loadList()]);
}

async function openDetail(r) {
  detail.value = null;
  detailOpen.value = true;
  try {
    detail.value = await getEvidenceDetail(r.kind, r.refId);
  } catch (e) {
    actionMsg.value = `${t('详情加载失败')}：${e?.message || e}`;
    detailOpen.value = false;
  }
}

async function doVerify(r) {
  busyKey.value = keyOf(r);
  actionMsg.value = '';
  try {
    const res = await verifyEvidence({ kind: r.kind, ref_id: r.refId });
    const ok = res?.verified ?? 0;
    const bad = res?.mismatch ?? 0;
    const miss = res?.missing ?? 0;
    const checked = res?.checked ?? 0;
    actionMsg.value = t('校验完成：检查 {c} 条，一致 {o} 条，不一致 {b} 条，缺失 {m} 条', {
      c: checked, o: ok, b: bad, m: miss,
    });
    await refreshAll();
    if (detail.value && detail.value.kind === r.kind && detail.value.refId === r.refId) {
      detail.value = await getEvidenceDetail(r.kind, r.refId);
    }
  } catch (e) {
    actionMsg.value = `${t('校验失败')}：${e?.message || e}`;
  } finally {
    busyKey.value = '';
  }
}

async function doRetry(r) {
  busyKey.value = keyOf(r);
  actionMsg.value = '';
  try {
    const res = await retryEvidence({ kind: r.kind, ref_id: r.refId });
    actionMsg.value = res?.chained ? t('补链成功') : t('补链已提交（结果以最新状态为准）');
    await refreshAll();
    if (detail.value && detail.value.kind === r.kind && detail.value.refId === r.refId) {
      detail.value = await getEvidenceDetail(r.kind, r.refId);
    }
  } catch (e) {
    actionMsg.value = `${t('补链失败')}：${e?.message || e}`;
  } finally {
    busyKey.value = '';
  }
}

onMounted(async () => {
  await Promise.all([loadTypes(), loadStats(), loadList()]);
});

defineExpose({ refreshAll });
</script>

<style scoped>
.evidence-payload {
  max-height: 360px;
  overflow: auto;
  padding: 10px 12px;
  margin: 8px 0 0;
  border: 1px solid var(--c-line);
  border-radius: 6px;
  background: rgba(17, 17, 17, 0.03);
  font-family: var(--font-num);
  font-size: var(--fs-sm);
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
