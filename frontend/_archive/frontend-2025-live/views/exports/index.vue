<template>
  <div class="exp">
    <!-- 顶部：两个入口 + 刷新。数据全部来自真实接口，没有就显示空态，不编造。 -->
    <header class="exp__bar">
      <div class="exp__tabs" role="tablist">
        <button
          v-for="tab in TABS"
          :key="tab.id"
          class="exp__tab"
          :class="{ 'is-on': tab.id === active }"
          type="button"
          role="tab"
          :aria-selected="tab.id === active"
          @click="switchTab(tab.id)"
        >
          <el-icon><component :is="tab.icon" /></el-icon>
          <span>{{ t(tab.label) }}</span>
          <span v-if="tabCount(tab.id) != null" class="exp__tab-n">{{ tabCount(tab.id) }}</span>
        </button>
      </div>

      <div class="exp__tools">
        <span class="exp__quota">{{ quotaLine }}</span>
        <el-button text :loading="loading" @click="refresh">
          <el-icon><RefreshRight /></el-icon>
          <span>{{ t('刷新') }}</span>
        </el-button>
      </div>
    </header>

    <HxErrorState v-if="error" :error="error" :title="t('数据没有取到')" retryable @retry="refresh" />

    <!-- ① 导出批次：左列表 + 右明细 -->
    <div v-else-if="active === 'batches'" class="exp__body">
      <aside class="exp__list">
        <div v-if="loading && !batches.length" class="exp__hint">{{ t('加载中…') }}</div>
        <HxEmpty
          v-else-if="!batches.length"
          :text="t('还没有导出批次')"
          :desc="t('调用取数导出接口（POST /api/v1/data/export）生成的 CSV 批次会出现在这里')"
        />
        <button
          v-for="b in batches"
          :key="b.batch"
          class="exp__row"
          :class="{ 'is-on': b.batch === activeBatch }"
          type="button"
          @click="openBatch(b.batch)"
        >
          <div class="exp__row-top">
            <span class="exp__row-title mono">{{ b.batch }}</span>
            <span v-if="b.tag" class="tag tag-blue">{{ b.tag }}</span>
          </div>
          <div class="exp__row-sub">
            <span>{{ fmtTime(b.created_at) }}</span>
            <span v-if="b.legacy && !b.file_count" class="tag tag-gray">{{ t('旧目录') }}</span>
            <template v-else>
              <span>{{ t('{n} 份', { n: b.file_count }) }}</span>
              <span>{{ t('{n} 行', { n: fmtInt(b.total_rows) }) }}</span>
              <span>{{ formatBytes(b.total_bytes) }}</span>
            </template>
          </div>
        </button>
      </aside>

      <section class="exp__detail">
        <div v-if="!activeBatch" class="exp__hint">{{ t('选择左侧的批次查看文件清单') }}</div>
        <div v-else-if="detailLoading" class="exp__hint">{{ t('读取清单中…') }}</div>
        <template v-else-if="detail">
          <div class="exp__detail-head">
            <div>
              <div class="exp__detail-title mono">{{ detail.batch }}</div>
              <div class="exp__detail-sub">
                <span>{{ fmtTime(detail.created_at) }}</span>
                <span>{{ t('{n} 份文件', { n: detail.file_count }) }}</span>
                <span>{{ t('{n} 行', { n: fmtInt(detail.total_rows) }) }}</span>
                <span>{{ formatBytes(detail.total_bytes) }}</span>
              </div>
            </div>
            <el-button type="danger" plain @click="removeBatch(detail)">
              <el-icon><Delete /></el-icon>
              <span>{{ t('删除批次') }}</span>
            </el-button>
          </div>

          <HxEmpty
            v-if="!detail.files || !detail.files.length"
            icon="doc"
            :text="t('这个批次里没有 CSV')"
            :desc="detail.legacy
              ? t('旧版本留下的空目录，只有目录没有清单，可以删除')
              : t('批次创建成功但文件都被删了，可以删除该批次')"
          />
          <table v-else class="exp__tbl">
            <thead>
              <tr>
                <th>{{ t('文件') }}</th>
                <th class="exp__num">{{ t('行数') }}</th>
                <th class="exp__num">{{ t('列数') }}</th>
                <th class="exp__num">{{ t('大小') }}</th>
                <th>{{ t('表 / 生成时间') }}</th>
                <th class="exp__ops"></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="f in detail.files" :key="f.csv || f.name">
                <td>
                  <div class="mono">{{ f.csv || f.name }}</div>
                  <div v-if="f.column_names && f.column_names.length" class="exp__cols">
                    {{ f.column_names.slice(0, 6).join(' · ')
                    }}{{ f.column_names.length > 6 ? ' …' : '' }}
                  </div>
                </td>
                <td class="exp__num mono">
                  {{ fmtInt(f.rows) }}
                  <span v-if="f.truncated" class="tag tag-yellow">{{ t('截断') }}</span>
                </td>
                <td class="exp__num mono">{{ f.columns }}</td>
                <td class="exp__num mono">{{ formatBytes(f.bytes) }}</td>
                <td>
                  <div class="mono">{{ f.table || '—' }}</div>
                  <div class="exp__cols">{{ fmtTime(f.generated_at) }}</div>
                </td>
                <td class="exp__ops">
                  <el-button
                    text
                    :loading="busy === f.csv"
                    @click="saveFile(detail.batch, f)"
                  >
                    <el-icon><Download /></el-icon>
                    <span>{{ t('下载') }}</span>
                  </el-button>
                </td>
              </tr>
            </tbody>
          </table>

          <div class="exp__foot">
            <span class="exp__foot-k">{{ t('校验（sha256 前 8 位）') }}</span>
            <span class="exp__foot-v mono">
              {{ detail.files.map((f) => (f.sha256 || '').slice(0, 8) || '—').join(' · ') }}
            </span>
          </div>
        </template>
      </section>
    </div>

    <!-- ② 上传附件：所有会话的附件，可下载 / 删除 / 清理过期 -->
    <div v-else class="exp__body exp__body--wide">
      <section class="exp__detail">
        <div class="exp__detail-head">
          <div>
            <div class="exp__detail-title">{{ t('上传附件（全部会话）') }}</div>
            <div class="exp__detail-sub">
              <span>{{ t('{n} 个文件', { n: files.length }) }}</span>
              <span>{{ t('合计 {s}', { s: formatBytes(totalFileBytes) }) }}</span>
              <span>{{ t('保留 {n} 天', { n: limits.retention_days || 14 }) }}</span>
            </div>
          </div>
          <el-button plain :loading="busy === 'prune'" @click="prune">
            <el-icon><Delete /></el-icon>
            <span>{{ t('清理过期附件') }}</span>
          </el-button>
        </div>

        <HxEmpty
          v-if="!loading && !files.length"
          :text="t('还没有上传过附件')"
          :desc="t('在智能问答的输入框里点回形针上传 CSV / TXT / JSON，解析后这里可以管理')"
        />
        <table v-else class="exp__tbl">
          <thead>
            <tr>
              <th>{{ t('文件') }}</th>
              <th>{{ t('会话') }}</th>
              <th class="exp__num">{{ t('大小') }}</th>
              <th>{{ t('上传时间') }}</th>
              <th class="exp__ops"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="f in files" :key="f.thread_id + '/' + f.stored_name">
              <td>
                <div class="mono">{{ f.name || f.stored_name }}</div>
                <div class="exp__cols mono">{{ f.stored_name }}</div>
              </td>
              <td>
                <div class="exp__cols mono" :title="f.thread_id">{{ shortThread(f.thread_id) }}</div>
                <el-button text size="small" @click="gotoThread(f.thread_id)">
                  {{ t('打开会话') }}
                </el-button>
              </td>
              <td class="exp__num mono">{{ formatBytes(f.bytes) }}</td>
              <td class="mono">{{ fmtTime(f.created_at) }}</td>
              <td class="exp__ops">
                <el-button text :loading="busy === f.stored_name" @click="saveAttachment(f)">
                  <el-icon><Download /></el-icon>
                  <span>{{ t('下载') }}</span>
                </el-button>
                <el-button text type="danger" @click="removeAttachment(f)">
                  <el-icon><Delete /></el-icon>
                  <span>{{ t('删除') }}</span>
                </el-button>
              </td>
            </tr>
          </tbody>
        </table>
      </section>
    </div>
  </div>
</template>

<script setup>
/**
 * 附件与导出：把「问答用过的文件」和「取数导出的 CSV」集中到一页里管。
 *
 * 两条链路在后端是分开的，页面也**不合并**它们：
 *   导出批次 `/api/v1/exports`      —— 有 manifest（行数 / 列 / sha256），可整批删
 *   上传附件 `/api/v1/portal/files`  —— 扁平文件，按会话归类，可单个删
 *
 * 两个列表接口都把数组直接放在 `data` 里（`ok(items)`），不是 `{items}` ——
 * 这一层不做兼容包装，读错就是空列表，已经在 `store/chat.js` 上踩过一次。
 *
 * 空态分三种，不要混：
 *   1. 还没导出过 / 还没上传过 → 告诉用户去哪儿产生数据
 *   2. 批次是旧版本留下的空目录 → 说明「只有目录没有清单」，可以删
 *   3. 接口失败 → 红色重试块（HxErrorState），不是空态
 */
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { ElMessage, ElMessageBox } from 'element-plus';
import { Delete, Download, Files, FolderOpened, RefreshRight } from '@/components/ui/icons';
import HxEmpty from '@/components/ui/HxEmpty.vue';
import HxErrorState from '@/components/ui/HxErrorState.vue';
import {
  deleteExportBatch,
  downloadExportFile,
  getExportBatch,
  listExportBatches,
} from '@/api/exports';
import {
  deleteAttachment,
  downloadAttachment,
  getPortalLimits,
  listAttachments,
  pruneAttachments,
} from '@/api/portal';
import { formatBytes } from '@/utils/attachment';
import { useLocale } from '@/i18n';

const { t } = useLocale();
const router = useRouter();

const TABS = [
  { id: 'batches', label: '导出批次', icon: FolderOpened },
  { id: 'files', label: '上传附件', icon: Files },
];

const active = ref('batches');
const loading = ref(false);
const error = ref('');
/** 正在下载 / 删除的条目 key，用来只转该行的圈 */
const busy = ref('');

const batches = ref([]);
const files = ref([]);
const limits = ref({});

const activeBatch = ref('');
const detail = ref(null);
const detailLoading = ref(false);

const totalFileBytes = computed(() => files.value.reduce((s, f) => s + (Number(f.bytes) || 0), 0));

const quotaLine = computed(() => {
  const mb = Number(limits.value.max_file_bytes) || 0;
  const n = Number(limits.value.max_files_per_request) || 0;
  if (!mb && !n) return '';
  return t('单文件上限 {s} · 每次最多 {n} 个', { s: formatBytes(mb), n });
});

const tabCount = (id) => (id === 'batches'
  ? (batches.value.length || null)
  : (files.value.length || null));

const fmtInt = (n) => (Number(n) || 0).toLocaleString('zh-CN');

/** 后端时间是本地时间字符串 `2026-11-24T15:43:15`，直接展示比转 Date 更稳 */
const fmtTime = (s) => String(s || '').replace('T', ' ').slice(0, 16);

/** 会话 id 太长：保留头尾（`ask-e782c9a7…935c`），完整值挂在 title 上 */
const shortThread = (id) => {
  const s = String(id || '');
  if (!s) return '—';
  return s.length > 20 ? `${s.slice(0, 12)}…${s.slice(-4)}` : s;
};

async function loadBatches() {
  // `listExportBatches` 返回 data 本身（数组），不是 `{items}`
  batches.value = (await listExportBatches(50)) || [];
}

async function loadFiles() {
  files.value = (await listAttachments({ limit: 500 })) || [];
}

async function loadLimits() {
  try {
    limits.value = (await getPortalLimits()) || {};
  } catch {
    limits.value = {};   // 限额只是提示信息，拿不到不影响主流程
  }
}

async function refresh() {
  loading.value = true;
  error.value = '';
  try {
    await Promise.all([loadBatches(), loadFiles(), loadLimits()]);
    // 详情跟着刷新，避免删完文件列表还是旧的
    if (activeBatch.value && batches.value.some((b) => b.batch === activeBatch.value)) {
      await openBatch(activeBatch.value, { quiet: true });
    } else {
      activeBatch.value = '';
      detail.value = null;
    }
  } catch (e) {
    error.value = e;
  } finally {
    loading.value = false;
  }
}

function switchTab(id) {
  active.value = id;
  // 首次切到附件页时补一次，避免用户看到「没上传过」的假空态
  if (id === 'files' && !files.value.length && !loading.value) {
    loadFiles().catch((e) => { error.value = e; });
  }
}

async function openBatch(batch, { quiet = false } = {}) {
  activeBatch.value = batch;
  detailLoading.value = !quiet;
  try {
    detail.value = await getExportBatch(batch);
  } catch (e) {
    detail.value = null;
    if (!quiet) ElMessage.error(t('清单读取失败：') + (e.message || e));
  } finally {
    detailLoading.value = false;
  }
}

async function saveFile(batch, file) {
  busy.value = file.csv || file.name;
  try {
    await downloadExportFile(batch, file.csv || file.name);
  } catch (e) {
    ElMessage.error(t('下载失败：') + (e.message || e));
  } finally {
    busy.value = '';
  }
}

async function removeBatch(b) {
  try {
    await ElMessageBox.confirm(
      t('删除后 CSV 文件和清单都会消失，已导出的数据无法恢复。'),
      t('删除批次 {b}？', { b: b.batch }),
      { type: 'warning', confirmButtonText: t('删除'), cancelButtonText: t('取消') },
    );
  } catch {
    return;   // 用户取消
  }
  try {
    await deleteExportBatch(b.batch);
    ElMessage.success(t('已删除'));
    activeBatch.value = '';
    detail.value = null;
    await refresh();
  } catch (e) {
    ElMessage.error(t('删除失败：') + (e.message || e));
  }
}

async function saveAttachment(f) {
  busy.value = f.stored_name;
  try {
    await downloadAttachment(f.thread_id, f.stored_name, f.name || f.stored_name);
  } catch (e) {
    ElMessage.error(t('下载失败：') + (e.message || e));
  } finally {
    busy.value = '';
  }
}

async function removeAttachment(f) {
  try {
    await ElMessageBox.confirm(
      t('删除后该会话再提问时就不会自动带上这个文件了。'),
      t('删除附件 {n}？', { n: f.name || f.stored_name }),
      { type: 'warning', confirmButtonText: t('删除'), cancelButtonText: t('取消') },
    );
  } catch {
    return;
  }
  try {
    await deleteAttachment(f.thread_id, f.stored_name);
    ElMessage.success(t('已删除'));
    await loadFiles();
  } catch (e) {
    ElMessage.error(t('删除失败：') + (e.message || e));
  }
}

/** 清理保留期外的附件：先 dry-run 报数，再让用户确认，绝不静默删文件 */
async function prune() {
  busy.value = 'prune';
  try {
    const plan = await pruneAttachments({ days: 0, dryRun: true });
    const n = Number(plan.candidates) || 0;
    if (!n) {
      ElMessage.success(t('没有超过 {d} 天保留期的附件', { d: plan.keep_days || 14 }));
      return;
    }
    try {
      await ElMessageBox.confirm(
        t('这些文件超过保留期，删除后无法恢复。'),
        t('清理 {n} 个附件（{s}）？', { n, s: formatBytes(plan.freed_bytes || 0) }),
        { type: 'warning', confirmButtonText: t('清理'), cancelButtonText: t('取消') },
      );
    } catch {
      return;
    }
    const done = await pruneAttachments({ days: 0, dryRun: false });
    ElMessage.success(t('已清理 {n} 个附件', { n: Number(done.deleted) || 0 }));
    await loadFiles();
  } catch (e) {
    ElMessage.error(t('清理失败：') + (e.message || e));
  } finally {
    busy.value = '';
  }
}

const gotoThread = (id) => router.push('/ask/' + id);

onMounted(refresh);
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.exp {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
}

.exp__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.exp__tabs {
  display: inline-flex;
  padding: 3px;
  border-radius: var(--r-md);
  background: rgb(17 17 17 / 4%);
}

.exp__tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border: 0;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--c-text-2);
  font-size: var(--fs-sm);
  cursor: pointer;

  &.is-on {
    background: var(--c-bg);
    color: var(--c-primary);
    box-shadow: 0 1px 3px rgb(17 17 17 / 8%);
  }

  @include focus-ring;
}

.exp__tab-n {
  padding: 0 6px;
  border-radius: 999px;
  background: rgb(17 17 17 / 6%);
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.exp__tools {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.exp__quota {
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.exp__body {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 12px;
  min-height: 0;

  @include down($bp-md) {
    grid-template-columns: 1fr;
  }
}

.exp__body--wide {
  grid-template-columns: minmax(0, 1fr);
}

.exp__list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: calc(100vh - 240px);
  overflow-y: auto;
  padding: 8px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  background: var(--c-bg);

  @include scroll-thin;
}

.exp__row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: var(--r-sm);
  background: transparent;
  text-align: left;
  cursor: pointer;

  &:hover {
    background: var(--c-primary-050);
  }

  &.is-on {
    border-color: var(--c-primary);
    background: var(--c-primary-050);
  }

  @include focus-ring;
}

.exp__row-top {
  display: flex;
  align-items: center;
  gap: 6px;
}

.exp__row-title {
  font-size: var(--fs-sm);
  color: var(--c-text-1);

  @include ellipsis;
}

.exp__row-sub {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.exp__detail {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
  padding: 12px 14px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  background: var(--c-bg);
  overflow-y: auto;

  @include scroll-thin;
}

.exp__detail-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.exp__detail-title {
  font-size: var(--fs-lg);
  color: var(--c-text-1);
}

.exp__detail-sub {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 4px;
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.exp__tbl {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-sm);

  th,
  td {
    padding: 8px 10px;
    border-bottom: 1px solid var(--c-line);
    text-align: left;
    vertical-align: top;
  }

  th {
    font-weight: 500;
    font-size: var(--fs-xs);
    color: var(--c-text-3);
    background: rgb(17 17 17 / 2%);
  }

  tbody tr:hover {
    background: var(--c-primary-050);
  }
}

.exp__num {
  text-align: right;
  white-space: nowrap;
}

.exp__ops {
  width: 1%;
  white-space: nowrap;
  text-align: right;
}

.exp__cols {
  margin-top: 2px;
  font-size: var(--fs-xs);
  color: var(--c-text-3);

  @include ellipsis;
}

.exp__foot {
  display: flex;
  gap: 8px;
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.exp__foot-k {
  flex: none;
}

.exp__foot-v {
  @include ellipsis;
}

.exp__hint {
  padding: 24px 12px;
  text-align: center;
  font-size: var(--fs-sm);
  color: var(--c-text-3);
}
</style>
