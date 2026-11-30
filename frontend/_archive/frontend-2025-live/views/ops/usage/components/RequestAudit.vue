<template>
  <div class="ua">
    <div class="ua__bar">
      <el-select v-model="kind" size="small" style="width: 160px" @change="search(1)">
        <el-option :label="tr('全部入口', 'All entrypoints')" value="" />
        <el-option v-for="k in entrypoints" :key="k" :label="k" :value="k" />
      </el-select>

      <el-select v-model="status" size="small" style="width: 140px" @change="search(1)">
        <el-option :label="tr('全部状态', 'All statuses')" value="" />
        <el-option :label="tr('成功', 'OK')" value="ok" />
        <el-option :label="tr('失败', 'Failed')" value="failed" />
      </el-select>

      <el-date-picker
        v-model="range"
        type="daterange"
        size="small"
        value-format="YYYY-MM-DD"
        :start-placeholder="tr('开始日期', 'Start date')"
        :end-placeholder="tr('结束日期', 'End date')"
        :range-separator="tr('至', 'to')"
        :clearable="false"
        style="width: 260px"
      />

      <el-input
        v-model="keyword"
        size="small"
        clearable
        style="width: 180px"
        :placeholder="tr('模型 / 请求 ID / 错误', 'Model / request id / error')"
        @keyup.enter="search(1)"
      />

      <el-button size="small" type="primary" :loading="loading" @click="search(1)">
        {{ tr('查询', 'Search') }}
      </el-button>
      <el-button size="small" :loading="loading" @click="reset">{{ tr('重置', 'Reset') }}</el-button>
    </div>

    <div v-if="err" class="ua__err">{{ err }}</div>

    <div class="ua__card">
      <el-table
        :data="rows"
        size="small"
        border
        stripe
        v-loading="loading"
        :empty-text="tr('暂无数据', 'No data')"
        max-height="540"
      >
        <el-table-column type="index" :label="tr('序号', '#')" width="56" align="center" />
        <el-table-column :label="tr('时间', 'Time')" prop="created_at" min-width="150" fixed />
        <el-table-column :label="tr('入口', 'Entrypoint')" min-width="120">
          <template #default="{ row }">{{ row.endpoint || row.kind || '—' }}</template>
        </el-table-column>
        <el-table-column :label="tr('状态', 'Status')" width="86" align="center">
          <template #default="{ row }">
            <el-tag :type="row.ok ? 'success' : 'danger'" size="small" effect="light">
              {{ row.ok ? tr('成功', 'OK') : tr('失败', 'Failed') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="tr('模型', 'Model')" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.model || '—' }}</template>
        </el-table-column>
        <el-table-column :label="tr('意图', 'Intent')" min-width="110">
          <template #default="{ row }">{{ row.intent || '—' }}</template>
        </el-table-column>
        <el-table-column :label="tr('会话', 'Thread')" min-width="120" show-overflow-tooltip>
          <template #default="{ row }">{{ row.thread_id || '—' }}</template>
        </el-table-column>
        <el-table-column :label="tr('请求 ID', 'Request id')" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.request_id || '—' }}</template>
        </el-table-column>
        <el-table-column :label="tr('输入 Token', 'Prompt')" align="right" min-width="100">
          <template #default="{ row }">{{ fmtInt(row.prompt_tokens) }}</template>
        </el-table-column>
        <el-table-column :label="tr('输出 Token', 'Completion')" align="right" min-width="100">
          <template #default="{ row }">{{ fmtInt(row.completion_tokens) }}</template>
        </el-table-column>
        <el-table-column :label="tr('总 Token', 'Total')" align="right" min-width="100">
          <template #default="{ row }">{{ fmtInt(row.total_tokens) }}</template>
        </el-table-column>
        <el-table-column :label="tr('耗时', 'Elapsed')" align="right" min-width="96">
          <template #default="{ row }">{{ fmtMs(row.elapsed_ms) }}</template>
        </el-table-column>
        <el-table-column :label="`${tr('费用', 'Cost')} (${currency})`" align="right" min-width="110">
          <template #default="{ row }">¥ {{ Number(row.cost || 0).toFixed(4) }}</template>
        </el-table-column>
      </el-table>

      <div class="ua__pager">
        <span class="ua__hint">
          {{ tr('共', 'Total') }} {{ fmtInt(total) }} {{ tr('条记录', 'records') }}
          <template v-if="failedNote">· {{ failedNote }}</template>
        </span>
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :total="total"
          :page-sizes="[20, 50, 100, 200]"
          layout="sizes, prev, pager, next, jumper"
          background
          size="small"
          @current-change="search()"
          @size-change="search(1)"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 请求审计（长城「Agent 用量 / 请求审计」）。
 *
 * 与长城的差异：这里补了 `keyword` 输入框（后端已支持），因为失败请求往往要靠
 * 错误文本定位；行内「失败」标签仍保留 `error` 悬浮提示。
 */
import { computed, onMounted, ref } from 'vue';
import { getUsageRequests } from '@/api/usageV2';
import { tr } from '@/i18n/translate';

const loading = ref(false);
const err = ref('');
const rows = ref([]);
const entrypoints = ref([]);
const currency = ref('CNY');
const total = ref(0);
const page = ref(1);
const pageSize = ref(20);
const kind = ref('');
const status = ref('');
const keyword = ref('');
const range = ref(defaultRange());

const failedNote = computed(() => {
  const failed = rows.value.filter((row) => !row.ok).length;
  return failed ? `${tr('本页失败', 'failed on page')} ${failed}` : '';
});

function defaultRange() {
  const end = new Date();
  const start = new Date(end.getTime() - 29 * 86400000);
  const pad = (n) => String(n).padStart(2, '0');
  const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return [iso(start), iso(end)];
}

function fmtInt(value) {
  return Number(value || 0).toLocaleString('zh-CN');
}

function fmtMs(value) {
  const ms = Number(value || 0);
  if (!ms) return '—';
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`;
}

async function search(nextPage) {
  if (nextPage) page.value = nextPage;
  loading.value = true;
  err.value = '';
  try {
    const body = await getUsageRequests({
      start_date: range.value?.[0],
      end_date: range.value?.[1],
      page: page.value,
      page_size: pageSize.value,
      kind: kind.value || undefined,
      status: status.value || undefined,
      keyword: keyword.value || undefined,
    });
    rows.value = Array.isArray(body.data) ? body.data : [];
    total.value = Number(body.total || 0);
    currency.value = body.currency || 'CNY';
    if (Array.isArray(body.entrypoints) && body.entrypoints.length) {
      entrypoints.value = body.entrypoints;
    }
  } catch (error) {
    err.value = error?.message || tr('获取数据失败', 'Failed to load data');
    rows.value = [];
    total.value = 0;
  } finally {
    loading.value = false;
  }
}

function reset() {
  kind.value = '';
  status.value = '';
  keyword.value = '';
  range.value = defaultRange();
  search(1);
}

onMounted(() => search(1));

defineExpose({ refresh: () => search() });
</script>

<style scoped>
.ua__bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
  padding: 12px 16px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.ua__err {
  margin-bottom: 12px;
  padding: 8px 12px;
  background: var(--c-danger-bg);
  border: 1px solid #F3B5AF;
  border-radius: var(--r-md);
  color: var(--c-danger);
  font-size: 13px;
}

.ua__card {
  padding: 12px 16px 8px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  min-height: 300px;
}

.ua__pager {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 0 6px;
}

.ua__hint {
  font-size: 12px;
  color: var(--c-text-2);
}

@media (max-width: 900px) {
  .ua__bar {
    gap: 8px;
  }
}
</style>
