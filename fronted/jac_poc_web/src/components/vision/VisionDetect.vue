<template>
  <div class="vision-page">
    <div class="panel mb14">
      <div class="panel-title">{{ t('批量视觉检测') }}</div>
      <div class="vision-sub">{{ t('上传图片调用外部视觉检测接口，自动生成 NG/OK 判定、标注图与检测报告。') }}</div>
      <div class="vision-upload-grid">
        <div
          class="vision-drop"
          :class="{ 'is-over': dragOver }"
          @dragover.prevent="dragOver = true"
          @dragleave.prevent="dragOver = false"
          @drop.prevent="onDrop"
        >
          <input
            ref="fileInput"
            class="vision-file-input"
            type="file"
            multiple
            :accept="acceptImages"
            @change="onPickFiles"
          />
          <button class="btn btn-sm" type="button" @click="fileInput && fileInput.click()">
            {{ t('选择图片') }}
          </button>
          <span class="vision-drop-tip">{{ t('或将图片拖拽到此处') }}</span>
          <div v-if="limits.allowedImageExts && limits.allowedImageExts.length" class="vision-limit-tip">
            {{ t('支持格式：{types}', { types: limits.allowedImageExts.join(' / ') }) }}
            · {{ t('单张不超过 {n} MB，单次最多 {m} 张', { n: limits.maxImageMb, m: limits.maxDetectFiles }) }}
          </div>
        </div>
        <div class="vision-upload-side">
          <label class="vision-field">
            <span>{{ t('置信度阈值') }}</span>
            <input
              v-model="threshold"
              class="inp"
              type="number"
              min="0"
              max="1"
              step="0.01"
              :disabled="submitting"
            />
          </label>
          <div class="vision-actions">
            <button
              class="btn btn-primary btn-sm"
              type="button"
              :disabled="submitting || !selectedFiles.length"
              @click="submitTask"
            >
              {{ submitting ? t('上传检测中…') : t('开始检测') }}
            </button>
            <button
              class="btn btn-sm"
              type="button"
              :disabled="submitting || !selectedFiles.length"
              @click="clearSelected"
            >
              {{ t('清空') }}
            </button>
            <button class="btn btn-sm" type="button" :disabled="loading" @click="loadTasks">
              {{ t('刷新') }}
            </button>
          </div>
        </div>
      </div>

      <div v-if="uploadError" class="vision-alert vision-alert--error">{{ uploadError }}</div>
      <div v-if="uploadProgress > 0 && uploadProgress < 1 && submitting" class="vision-progress">
        <div class="vision-progress-bar" :style="{ width: Math.round(uploadProgress * 100) + '%' }"></div>
        <span>{{ t('上传进度 {n}%', { n: Math.round(uploadProgress * 100) }) }}</span>
      </div>
      <div v-if="uploadResult" class="vision-alert vision-alert--info">
        <div>
          {{ t('任务 {id} 已创建：接收 {accepted} 张，拒绝 {failed} 张', {
            id: uploadResult.taskId,
            accepted: uploadResult.accepted || 0,
            failed: uploadResult.failed || 0,
          }) }}
        </div>
        <div v-if="uploadResult.rejected && uploadResult.rejected.length" class="vision-reject-list">
          <div v-for="(r, idx) in uploadResult.rejected" :key="idx">
            {{ r.name }}：{{ r.reason }}
          </div>
        </div>
      </div>

      <div v-if="selectedFiles.length" class="vision-selected">
        <div class="vision-selected-head">
          {{ t('已选择 {n} 张图片', { n: selectedFiles.length }) }}
        </div>
        <div class="vision-chip-list">
          <span v-for="(f, idx) in selectedFiles" :key="f.key" class="vision-chip">
            {{ f.file.name }}
            <button type="button" :aria-label="t('移除')" @click="removeSelected(idx)">×</button>
          </span>
        </div>
        <div v-if="selectedRejected.length" class="vision-reject-list">
          <div v-for="(r, idx) in selectedRejected" :key="idx">{{ r.name }}：{{ r.reason }}</div>
        </div>
      </div>
    </div>

    <div class="panel mb14">
      <div class="panel-title">{{ t('检测任务列表') }}</div>
      <FilterBar @submit="search">
        <select v-model="filters.status" class="inp">
          <option value="">{{ t('全部状态') }}</option>
          <option value="queued">{{ t('排队中') }}</option>
          <option value="running">{{ t('检测中') }}</option>
          <option value="completed">{{ t('已完成') }}</option>
          <option value="partial">{{ t('部分成功') }}</option>
          <option value="failed">{{ t('失败') }}</option>
          <option value="cancelled">{{ t('已取消') }}</option>
        </select>
        <input v-model.trim="filters.keyword" class="inp" :placeholder="t('任务编号 / 操作人')" />
        <input v-model="filters.start" class="inp" type="date" :aria-label="t('开始日期')" />
        <input v-model="filters.end" class="inp" type="date" :aria-label="t('结束日期')" />
        <template #actions>
          <button class="btn btn-primary btn-sm" type="submit">{{ t('查询') }}</button>
          <button class="btn btn-sm" type="button" @click="resetFilters">{{ t('重置') }}</button>
        </template>
      </FilterBar>

      <PageState
        :loading="loading && !tasks.length"
        :error="listError"
        :empty="!loading && !tasks.length"
        :description="t('暂无检测任务')"
        @retry="loadTasks"
      >
        <div class="vision-table-wrap">
          <table class="tbl">
            <thead>
              <tr>
                <th>{{ t('任务编号') }}</th>
                <th>{{ t('状态') }}</th>
                <th>{{ t('进度') }}</th>
                <th>{{ t('OK / NG / 失败') }}</th>
                <th>{{ t('阈值') }}</th>
                <th>{{ t('操作人') }}</th>
                <th>{{ t('创建时间') }}</th>
                <th>{{ t('操作') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in tasks" :key="row.taskId">
                <td>
                  <button class="link-btn" type="button" @click="openDetail(row.taskId)">{{ row.taskId }}</button>
                </td>
                <td><StatusTag :tone="statusTone(row.status)" :label="statusLabel(row.status)" /></td>
                <td>
                  <div class="vision-cell-progress">
                    <div class="vision-mini-bar">
                      <div :style="{ width: Math.round((row.progress || 0) * 100) + '%' }"></div>
                    </div>
                    <span>{{ row.done || 0 }}/{{ row.total || 0 }}</span>
                  </div>
                </td>
                <td>{{ row.okCount || 0 }} / {{ row.ngCount || 0 }} / {{ row.failedCount || 0 }}</td>
                <td>{{ row.threshold }}</td>
                <td>{{ row.operator || '-' }}</td>
                <td>{{ row.createdAt || '-' }}</td>
                <td class="vision-row-actions">
                  <button class="btn btn-sm" type="button" @click="openDetail(row.taskId)">{{ t('详情') }}</button>
                  <button
                    v-if="['queued', 'running'].includes(row.status)"
                    class="btn btn-sm"
                    type="button"
                    :disabled="busyId === row.taskId"
                    @click="cancelTask(row)"
                  >
                    {{ t('取消') }}
                  </button>
                  <button
                    class="btn btn-sm btn-alarm"
                    type="button"
                    :disabled="busyId === row.taskId"
                    @click="removeTask(row)"
                  >
                    {{ t('删除') }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <AppPager
          :page="page"
          :pages="pages"
          :total="total"
          :total-label="t('共 {n} 条', { n: total })"
          :aria-label="t('检测任务分页')"
          @change="onPageChange"
        />
      </PageState>
    </div>

    <AppModal :open="detailOpen" :title="detail ? t('检测任务 {id}', { id: detail.taskId }) : t('检测详情')" body-class="vision-modal-body" @close="closeDetail">
      <PageState
        v-if="detailLoading && !detail"
        :loading="true"
      />
      <div v-else-if="detailError" class="vision-alert vision-alert--error">{{ detailError }}</div>
      <div v-else-if="detail">
        <div class="vision-detail-meta">
          <span>{{ t('状态') }}：<StatusTag :tone="statusTone(detail.status)" :label="statusLabel(detail.status)" /></span>
          <span>{{ t('阈值') }}：{{ detail.threshold }}</span>
          <span>{{ t('总数') }}：{{ detail.total }}</span>
          <span>{{ t('OK') }}：{{ detail.okCount }}</span>
          <span>{{ t('NG') }}：{{ detail.ngCount }}</span>
          <span>{{ t('失败') }}：{{ detail.failedCount }}</span>
          <span>{{ t('创建时间') }}：{{ detail.createdAt || '-' }}</span>
          <span>{{ t('完成时间') }}：{{ detail.finishedAt || '-' }}</span>
        </div>
        <div v-if="detail.error" class="vision-alert vision-alert--error">{{ detail.error }}</div>

        <div class="vision-export-bar">
          <span class="vision-export-label">{{ t('导出下载') }}：</span>
          <button
            v-for="fmt in meta.exportFormats || []"
            :key="fmt.value"
            class="btn btn-sm"
            type="button"
            :disabled="exporting === fmt.value || (fmt.value === 'annotated_zip' && !hasAnyAnnotated)"
            :title="fmt.value === 'annotated_zip' && !hasAnyAnnotated ? t('当前任务暂无可导出的标注图，请先重建标注图') : ''"
            @click="exportTask(fmt.value)"
          >
            {{ exporting === fmt.value ? t('导出中…') : fmt.label }}
          </button>
        </div>
        <div v-if="!hasAnyAnnotated" class="vision-export-hint">
          {{ t('当前任务暂无可导出的标注图，请先重建标注图') }}
        </div>
        <div v-if="exportError" class="vision-alert vision-alert--error">{{ exportError }}</div>

        <div class="vision-items">
          <div v-for="item in detail.items || []" :key="item.imageId" class="vision-item-card">
            <div class="vision-item-head">
              <strong>{{ item.seq }}. {{ item.filename }}</strong>
              <StatusTag :tone="verdictTone(item)" :label="verdictLabel(item)" />
            </div>
            <div class="vision-item-body">
              <div class="vision-thumb-box is-clickable" @click="openLightboxFor(item)">
                <img
                  v-if="previewSrc(item)"
                  :src="previewSrc(item)"
                  :alt="item.filename"
                  loading="lazy"
                  @error="onPreviewError(item)"
                />
                <span v-else class="vision-thumb-tip">
                  {{ previewError[item.imageId] ? t('图片加载失败') : t('加载中…') }}
                </span>
                <span class="vision-thumb-tip">{{ t('查看大图') }}</span>
              </div>
              <div class="vision-item-info">
                <div>{{ t('尺寸') }}：{{ item.width || '?' }} × {{ item.height || '?' }}</div>
                <div>{{ t('框数量') }}：{{ item.boxCount || 0 }}</div>
                <div>{{ t('最大置信度') }}：{{ item.maxScore == null ? '-' : item.maxScore }}</div>
                <div>{{ t('标签') }}：{{ item.labels || '-' }}</div>
                <div>{{ t('耗时') }}：{{ item.costMs == null ? '-' : item.costMs + ' ms' }}</div>
                <div v-if="item.error" class="vision-inline-error">{{ t('错误') }}：{{ item.error }}</div>
                <div v-if="item.annotatedError" class="vision-inline-error">
                  {{ t('标注图生成失败：{msg}', { msg: item.annotatedError }) }}
                </div>
                <div v-if="previewError[item.imageId]" class="vision-inline-error">
                  {{ previewError[item.imageId] }}
                </div>
                <div v-if="itemActionError[item.imageId]" class="vision-inline-error">
                  {{ itemActionError[item.imageId] }}
                </div>
                <div class="vision-toggle">
                  <button
                    class="btn btn-sm"
                    type="button"
                    @click="setPreview(item.imageId, 'original')"
                    :disabled="!item.hasAnnotated || effectiveMode(item) === 'original'"
                  >
                    {{ t('原图') }}
                  </button>
                  <button
                    class="btn btn-sm"
                    type="button"
                    @click="setPreview(item.imageId, 'annotated')"
                    :disabled="!item.hasAnnotated || effectiveMode(item) === 'annotated'"
                  >
                    {{ t('标注图') }}
                  </button>
                  <button class="btn btn-sm" type="button" @click="openLightboxFor(item)">
                    {{ t('查看大图') }}
                  </button>
                  <button
                    class="btn btn-sm"
                    type="button"
                    :disabled="!item.hasAnnotated || !!itemBusy[item.imageId]"
                    @click="downloadImage(item, 'annotated')"
                  >
                    {{ itemBusy[item.imageId] === 'annotated' ? t('下载中…') : t('下载标注图') }}
                  </button>
                  <button
                    class="btn btn-sm"
                    type="button"
                    :disabled="!!itemBusy[item.imageId]"
                    @click="downloadImage(item, 'original')"
                  >
                    {{ itemBusy[item.imageId] === 'original' ? t('下载中…') : t('下载原图') }}
                  </button>
                  <button
                    v-if="canRebuild(item)"
                    class="btn btn-sm"
                    type="button"
                    :disabled="!!itemBusy[item.imageId]"
                    @click="rebuildAnnotated(item)"
                  >
                    {{ itemBusy[item.imageId] === 'rebuild' ? t('重建中…') : t('重新生成标注图') }}
                  </button>
                </div>
                <div v-if="item.boxes && item.boxes.length" class="vision-box-list">
                  <div v-for="(b, bi) in item.boxes" :key="bi">
                    {{ t('框 {i}', { i: bi + 1 }) }}：{{ boxLabel(b) }}
                    ({{ boxVal(b, 'x', 'X') }}, {{ boxVal(b, 'y', 'Y') }},
                    {{ boxVal(b, 'width', 'Width') }} × {{ boxVal(b, 'height', 'Height') }})
                  </div>
                </div>
              </div>
            </div>
          </div>
          <div v-if="!(detail.items || []).length" class="vision-empty">{{ t('任务暂无图片明细') }}</div>
        </div>
      </div>
    </AppModal>

    <Teleport to="body">
      <div
        v-if="lightbox.open && lightbox.item"
        class="vision-lightbox"
        role="dialog"
        aria-modal="true"
        :aria-label="t('大图预览')"
        @click.self="closeLightbox"
      >
        <div class="vision-lightbox-panel">
          <div class="vision-lightbox-head">
            <strong>{{ lightbox.item.seq }}. {{ lightbox.item.filename }}</strong>
            <span class="vision-lightbox-mode">
              {{ lightbox.mode === 'annotated' ? t('标注图') : t('原图') }}
            </span>
            <button class="btn btn-sm" type="button" @click="closeLightbox">{{ t('关闭') }}</button>
          </div>
          <div v-if="lightboxError" class="vision-alert vision-alert--error">{{ lightboxError }}</div>
          <div class="vision-lightbox-body">
            <img v-if="lightboxSrc" :src="lightboxSrc" :alt="lightbox.item.filename" @error="onLightboxError" />
            <span v-else class="vision-thumb-tip">{{ lightboxError ? t('图片加载失败') : t('加载中…') }}</span>
          </div>
          <div class="vision-lightbox-actions">
            <button
              class="btn btn-sm"
              type="button"
              :disabled="!lightbox.item.hasAnnotated || lightbox.mode !== 'annotated'"
              @click="setLightboxMode('original')"
            >
              {{ t('原图') }}
            </button>
            <button
              class="btn btn-sm"
              type="button"
              :disabled="!lightbox.item.hasAnnotated || lightbox.mode === 'annotated'"
              @click="setLightboxMode('annotated')"
            >
              {{ t('标注图') }}
            </button>
            <button
              class="btn btn-sm"
              type="button"
              :disabled="!!itemBusy[lightbox.item.imageId]"
              @click="downloadImage(lightbox.item, lightboxDownloadKind)"
            >
              {{ t('下载当前图片') }}
            </button>
            <button
              v-if="canRebuild(lightbox.item)"
              class="btn btn-sm"
              type="button"
              :disabled="!!itemBusy[lightbox.item.imageId]"
              @click="rebuildAnnotated(lightbox.item)"
            >
              {{ itemBusy[lightbox.item.imageId] === 'rebuild' ? t('重建中…') : t('重新生成标注图') }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import { useLocale } from '@/i18n';
import PageState from '@/components/ui/PageState.vue';
import FilterBar from '@/components/ui/FilterBar.vue';
import AppPager from '@/components/ui/AppPager.vue';
import AppModal from '@/components/ui/AppModal.vue';
import StatusTag from '@/components/ui/StatusTag.vue';
import {
  pageMeta,
  getVisionMeta,
  createVisionTask,
  getVisionTasks,
  getVisionTask,
  cancelVisionTask,
  deleteVisionTask,
  downloadVisionTaskExport,
  downloadVisionTaskImage,
  rebuildVisionTaskAnnotated,
  fetchVisionTaskImage,
} from '@/api';
import { useAuthedMedia } from '@/composables/useAuthedMedia';

const { t } = useLocale();

const meta = ref({ config: {}, limits: {}, exportFormats: [] });
const limits = computed(() => meta.value.limits || {});
const acceptImages = computed(() => {
  const exts = limits.value.allowedImageExts || [];
  return exts.map((e) => '.' + e).join(',');
});

const fileInput = ref(null);
const dragOver = ref(false);
const selectedFiles = ref([]);
const selectedRejected = ref([]);
const threshold = ref(0.5);
const submitting = ref(false);
const uploadProgress = ref(0);
const uploadError = ref('');
const uploadResult = ref(null);

const tasks = ref([]);
const total = ref(0);
const page = ref(1);
const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));
const pageSize = 20;
const loading = ref(false);
const listError = ref('');
const busyId = ref('');
const filters = reactive({ status: '', keyword: '', start: '', end: '' });

const detailOpen = ref(false);
const detailLoading = ref(false);
const detailError = ref('');
const detail = ref(null);
const previewMode = reactive({});
const previewVersion = reactive({});
const previewError = reactive({});
const itemBusy = reactive({});
const itemActionError = reactive({});
const exporting = ref('');
const exportError = ref('');
const lightbox = reactive({ open: false, item: null, mode: 'annotated' });
const lightboxError = ref('');
const hasAnyAnnotated = computed(() => (detail.value?.items || []).some((item) => item.hasAnnotated));
const media = useAuthedMedia();

function mediaKey(taskId, imageId, kind, version) {
  return `${taskId}|${imageId}|${kind === 'annotated' ? 'annotated' : 'original'}|${kind === 'annotated' ? (version || 0) : 0}`;
}

let pollTimer = null;
let fileSeq = 0;

function allowedExt(name) {
  const exts = (limits.value.allowedImageExts || []).map((x) => String(x).toLowerCase());
  const ext = String(name || '').split('.').pop().toLowerCase();
  return !exts.length || exts.includes(ext);
}

function addFiles(fileList) {
  const rejected = [];
  const list = Array.from(fileList || []);
  for (const file of list) {
    if (selectedFiles.value.length + list.length > (limits.value.maxDetectFiles || 50)) {
      if (selectedFiles.value.length >= (limits.value.maxDetectFiles || 50)) {
        rejected.push({ name: file.name, reason: t('超过单次最大检测数量') });
        continue;
      }
    }
    if (!allowedExt(file.name)) {
      rejected.push({ name: file.name, reason: t('不支持的图片格式') });
      continue;
    }
    const maxMb = Number(limits.value.maxImageMb || 10);
    if (file.size > maxMb * 1024 * 1024) {
      rejected.push({ name: file.name, reason: t('文件超过 {n} MB 限制', { n: maxMb }) });
      continue;
    }
    if (selectedFiles.value.some((f) => f.file.name === file.name && f.file.size === file.size)) continue;
    if (selectedFiles.value.length >= (limits.value.maxDetectFiles || 50)) {
      rejected.push({ name: file.name, reason: t('超过单次最大检测数量') });
      continue;
    }
    selectedFiles.value.push({ key: ++fileSeq, file });
  }
  selectedRejected.value = rejected;
  if (fileInput.value) fileInput.value.value = '';
}

function onPickFiles(ev) {
  addFiles(ev.target.files);
}
function onDrop(ev) {
  dragOver.value = false;
  addFiles(ev.dataTransfer ? ev.dataTransfer.files : []);
}
function removeSelected(idx) {
  selectedFiles.value.splice(idx, 1);
}
function clearSelected() {
  selectedFiles.value = [];
  selectedRejected.value = [];
  uploadError.value = '';
  uploadResult.value = null;
  uploadProgress.value = 0;
}
function search() {
  page.value = 1;
  loadTasks();
}
function resetFilters() {
  filters.status = '';
  filters.keyword = '';
  filters.start = '';
  filters.end = '';
  page.value = 1;
  loadTasks();
}
function onPageChange(p) {
  page.value = p;
  loadTasks();
}

function statusLabel(status) {
  return {
    queued: t('排队中'),
    running: t('检测中'),
    completed: t('已完成'),
    partial: t('部分成功'),
    failed: t('失败'),
    cancelled: t('已取消'),
  }[status] || status || '-';
}
function statusTone(status) {
  return {
    queued: 'blue',
    running: 'blue',
    completed: 'green',
    partial: 'yellow',
    failed: 'red',
    cancelled: 'gray',
  }[status] || 'gray';
}
function verdictLabel(item) {
  if (item.status === 'failed') return t('失败');
  if (item.status === 'queued' || item.status === 'running') return statusLabel(item.status);
  return item.verdict === 'NG' ? t('异常') : t('正常');
}
function verdictTone(item) {
  if (item.status === 'failed') return 'red';
  if (item.status === 'queued' || item.status === 'running') return 'blue';
  return item.verdict === 'NG' ? 'red' : 'green';
}
function boxVal(box, lower, upper) {
  if (!box || typeof box !== 'object') return '-';
  const val = box[lower] != null ? box[lower] : box[upper];
  return val == null ? '-' : val;
}
function boxLabel(box) {
  if (!box || typeof box !== 'object') return '-';
  const label = box.label || box.Label || '-';
  const score = box.score != null ? box.score : box.Score;
  return score == null ? label : `${label} (${Number(score).toFixed(3)})`;
}
function effectiveMode(item) {
  const mode = previewMode[item.imageId];
  if (mode === 'original') return 'original';
  return item.hasAnnotated ? 'annotated' : 'original';
}
function previewKey(item) {
  const mode = effectiveMode(item);
  const kind = mode === 'annotated' && item.hasAnnotated ? 'annotated' : 'original';
  const version = kind === 'annotated' ? (previewVersion[item.imageId] || 0) : 0;
  return mediaKey(item.taskId, item.imageId, kind, version);
}
function previewSrc(item) {
  return media.url(previewKey(item));
}
async function loadPreview(item, mode = effectiveMode(item), { force = false } = {}) {
  if (!item) return '';
  const kind = mode === 'annotated' && item.hasAnnotated ? 'annotated' : 'original';
  const version = kind === 'annotated' ? (previewVersion[item.imageId] || 0) : 0;
  const key = mediaKey(item.taskId, item.imageId, kind, version);
  if (!force && media.has(key) && !media.url(key) && media.error(key)) return '';
  return media.load(
    key,
    () => fetchVisionTaskImage(item.taskId, item.imageId, kind, { version: version || undefined }),
    { force },
  );
}
async function ensurePreview(item, mode = effectiveMode(item), opts = {}) {
  if (!item) return '';
  let url = await loadPreview(item, mode, opts);
  if (!url && mode === 'annotated' && item.hasAnnotated) {
    previewMode[item.imageId] = 'original';
    previewError[item.imageId] = t('标注图加载失败，已回退显示原图');
    url = await loadPreview(item, 'original', opts);
    if (!url) previewError[item.imageId] = t('原图加载失败');
  } else if (!url && !(mode === 'annotated' && item.hasAnnotated)) {
    previewError[item.imageId] = t('原图加载失败');
  }
  return url;
}
function preloadDetailImages(items) {
  for (const item of items || []) ensurePreview(item);
}
function setPreview(imageId, mode) {
  previewMode[imageId] = mode;
  previewError[imageId] = '';
  const item = (detail.value?.items || []).find((row) => row.imageId === imageId);
  if (item) ensurePreview(item, mode, { force: true });
}
function onPreviewError(item) {
  const id = item.imageId;
  if (effectiveMode(item) === 'annotated') {
    previewMode[id] = 'original';
    previewError[id] = t('标注图加载失败，已回退显示原图');
    ensurePreview(item, 'original', { force: true });
  } else {
    previewError[id] = t('原图加载失败');
  }
}
function canRebuild(item) {
  if (!item || item.status !== 'success') return false;
  return item.canRebuildAnnotated !== false;
}

const lightboxKey = computed(() => {
  const item = lightbox.item;
  if (!item) return '';
  const mode = lightbox.mode === 'annotated' && item.hasAnnotated ? 'annotated' : 'original';
  const version = mode === 'annotated' ? (previewVersion[item.imageId] || 0) : 0;
  return mediaKey(item.taskId, item.imageId, mode, version);
});
const lightboxSrc = computed(() => media.url(lightboxKey.value));
const lightboxDownloadKind = computed(() => (
  lightbox.mode === 'annotated' && lightbox.item?.hasAnnotated ? 'annotated' : 'original'
));
async function ensureLightboxImage(item = lightbox.item, mode = lightbox.mode, { force = false } = {}) {
  if (!item) return '';
  const kind = mode === 'annotated' && item.hasAnnotated ? 'annotated' : 'original';
  const version = kind === 'annotated' ? (previewVersion[item.imageId] || 0) : 0;
  const key = mediaKey(item.taskId, item.imageId, kind, version);
  if (!force && media.has(key) && !media.url(key) && media.error(key)) {
    if (kind === 'annotated') {
      lightbox.mode = 'original';
      lightboxError.value = t('标注图加载失败，已回退显示原图');
      return ensureLightboxImage(item, 'original', { force });
    }
    lightboxError.value = t('原图加载失败');
    return '';
  }
  const url = await media.load(
    key,
    () => fetchVisionTaskImage(item.taskId, item.imageId, kind, { version: version || undefined }),
    { force },
  );
  if (!url) {
    if (kind === 'annotated') {
      lightbox.mode = 'original';
      lightboxError.value = t('标注图加载失败，已回退显示原图');
      return ensureLightboxImage(item, 'original', { force });
    }
    lightboxError.value = t('原图加载失败');
  }
  return url;
}
function openLightboxFor(item) {
  lightbox.open = true;
  lightbox.item = item;
  lightbox.mode = effectiveMode(item);
  lightboxError.value = '';
  ensureLightboxImage(item, lightbox.mode);
}
function closeLightbox() {
  lightbox.open = false;
  lightbox.item = null;
  lightboxError.value = '';
}
function setLightboxMode(mode) {
  lightbox.mode = mode;
  lightboxError.value = '';
  if (lightbox.item) ensureLightboxImage(lightbox.item, mode, { force: true });
}
function onLightboxError() {
  if (lightbox.mode === 'annotated' && lightbox.item?.hasAnnotated) {
    lightbox.mode = 'original';
    lightboxError.value = t('标注图加载失败，已回退显示原图');
    ensureLightboxImage(lightbox.item, 'original', { force: true });
  } else {
    lightboxError.value = t('原图加载失败');
  }
}
function closeDetail() {
  detailOpen.value = false;
  closeLightbox();
  media.clear();
}

async function downloadImage(item, kind) {
  if (!item) return;
  const id = item.imageId;
  if (itemBusy[id]) return;
  itemBusy[id] = kind;
  itemActionError[id] = '';
  try {
    await downloadVisionTaskImage(item.taskId, id, kind, {
      filename: item.filename,
      version: kind === 'annotated' ? previewVersion[id] : null,
    });
  } catch (e) {
    itemActionError[id] = t('图片下载失败：{msg}', { msg: e.message || e });
  } finally {
    if (itemBusy[id] === kind) itemBusy[id] = '';
  }
}

async function rebuildAnnotated(item) {
  const id = item.imageId;
  if (!item || itemBusy[id]) return;
  itemBusy[id] = 'rebuild';
  itemActionError[id] = '';
  previewError[id] = '';
  try {
    const data = await rebuildVisionTaskAnnotated(item.taskId, id);
    if (detail.value && Array.isArray(detail.value.items)) {
      detail.value = {
        ...detail.value,
        items: detail.value.items.map((row) => (
          row.imageId === id ? { ...row, ...data } : row
        )),
      };
    }
    if (lightbox.open && lightbox.item && lightbox.item.imageId === id) {
      lightbox.item = { ...lightbox.item, ...data };
      lightbox.mode = 'annotated';
      lightboxError.value = '';
    }
    previewMode[id] = 'annotated';
    previewVersion[id] = Date.now();
    const fresh = (detail.value?.items || []).find((row) => row.imageId === id);
    if (fresh) {
      previewError[id] = '';
      ensurePreview(fresh, 'annotated', { force: true });
    }
    if (lightbox.open && lightbox.item && lightbox.item.imageId === id) {
      lightboxError.value = '';
      ensureLightboxImage(lightbox.item, 'annotated', { force: true });
    }
  } catch (e) {
    itemActionError[id] = t('标注图重建失败：{msg}', { msg: e.message || e });
  } finally {
    if (itemBusy[id] === 'rebuild') itemBusy[id] = '';
  }
}

async function loadMeta() {
  try {
    const data = await getVisionMeta();
    meta.value = data || { config: {}, limits: {}, exportFormats: [] };
    if (threshold.value == null || threshold.value === '') {
      threshold.value = meta.value.config?.threshold ?? 0.5;
    }
  } catch (e) {
    uploadError.value = t('视觉检测配置加载失败：{msg}', { msg: e.message || e });
  }
}

async function loadTasks({ silent = false } = {}) {
  if (!silent) {
    loading.value = true;
    listError.value = '';
  }
  try {
    const data = await getVisionTasks({
      ...filters,
      page: page.value,
      page_size: pageSize,
    });
    tasks.value = Array.isArray(data) ? data : [];
    const m = pageMeta(data);
    total.value = Number(m?.total ?? tasks.value.length);
  } catch (e) {
    if (!silent) listError.value = e.message || String(e);
  } finally {
    if (!silent) loading.value = false;
  }
}

function runningExists() {
  return tasks.value.some((r) => ['queued', 'running'].includes(r.status));
}

async function pollTick() {
  const hadRunning = runningExists();
  const detailRunning = detailOpen.value && detail.value
    && ['queued', 'running'].includes(detail.value.status);
  if (!hadRunning && !detailRunning) return;
  await loadTasks({ silent: true });
  if (detailOpen.value && detail.value && detailRunning) {
    try {
      const data = await getVisionTask(detail.value.taskId);
      detail.value = data;
      for (const item of data.items || []) {
        if (!previewVersion[item.imageId]) previewVersion[item.imageId] = Date.now();
        if (!previewMode[item.imageId]) previewMode[item.imageId] = item.hasAnnotated ? 'annotated' : 'original';
      }
      preloadDetailImages(data.items || []);
      if (lightbox.open && lightbox.item) {
        const fresh = (data.items || []).find((row) => row.imageId === lightbox.item.imageId);
        if (fresh) lightbox.item = fresh;
      }
    } catch { /* 轮询失败保留当前详情 */ }
  }
}

function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(() => { pollTick(); }, 1500);
}

function onWindowKeydown(ev) {
  if (ev.key === 'Escape' && lightbox.open) closeLightbox();
}

onMounted(async () => {
  window.addEventListener('keydown', onWindowKeydown);
  await loadMeta();
  await loadTasks();
  startPolling();
});
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onWindowKeydown);
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = null;
  media.clear();
});

async function submitTask() {
  uploadError.value = '';
  uploadResult.value = null;
  if (!selectedFiles.value.length) {
    uploadError.value = t('请先选择图片');
    return;
  }
  const th = Number(threshold.value);
  if (!Number.isFinite(th) || th < 0 || th > 1) {
    uploadError.value = t('置信度阈值必须在 0 到 1 之间');
    return;
  }
  const fd = new FormData();
  for (const item of selectedFiles.value) fd.append('files', item.file, item.file.name);
  fd.append('threshold', String(th));
  submitting.value = true;
  uploadProgress.value = 0;
  try {
    const data = await createVisionTask(fd, {
      onProgress: (ratio) => { uploadProgress.value = ratio; },
    });
    uploadResult.value = data;
    uploadProgress.value = 1;
    selectedFiles.value = [];
    page.value = 1;
    await loadTasks();
    if (data && data.taskId) previewMode[data.taskId] = 'annotated';
  } catch (e) {
    uploadProgress.value = 0;
    const detailRejected = e.detail && e.detail.rejected;
    uploadError.value = e.message || String(e);
    if (Array.isArray(detailRejected) && detailRejected.length) {
      uploadResult.value = { taskId: '-', accepted: 0, failed: detailRejected.length, rejected: detailRejected };
    }
  } finally {
    submitting.value = false;
  }
}

async function cancelTask(row) {
  busyId.value = row.taskId;
  try {
    await cancelVisionTask(row.taskId);
    await loadTasks();
  } catch (e) {
    listError.value = e.message || String(e);
  } finally {
    busyId.value = '';
  }
}

async function removeTask(row) {
  if (!window.confirm(t('确认删除检测任务 {id} 及其图片记录？', { id: row.taskId }))) return;
  busyId.value = row.taskId;
  try {
    await deleteVisionTask(row.taskId);
    if (detailOpen.value && detail.value && detail.value.taskId === row.taskId) detailOpen.value = false;
    await loadTasks();
  } catch (e) {
    listError.value = e.message || String(e);
  } finally {
    busyId.value = '';
  }
}

async function openDetail(taskId) {
  detailOpen.value = true;
  detailLoading.value = true;
  detailError.value = '';
  try {
    const data = await getVisionTask(taskId);
    detail.value = data;
    media.clear();
    for (const item of data.items || []) {
      previewMode[item.imageId] = item.hasAnnotated ? 'annotated' : 'original';
      previewVersion[item.imageId] = Date.now();
      previewError[item.imageId] = '';
      itemActionError[item.imageId] = '';
    }
    preloadDetailImages(data.items || []);
  } catch (e) {
    detail.value = null;
    detailError.value = e.message || String(e);
  } finally {
    detailLoading.value = false;
  }
}

async function exportTask(format) {
  if (!detail.value) return;
  exporting.value = format;
  exportError.value = '';
  try {
    await downloadVisionTaskExport(detail.value.taskId, format, {
      fallbackName: `${detail.value.taskId}.${format === 'report_pdf' ? 'pdf' : (format === 'json' ? 'json' : 'zip')}`,
    });
  } catch (e) {
    exportError.value = e.message || String(e);
  } finally {
    exporting.value = '';
  }
}

</script>

<style scoped>
.vision-page { display: grid; gap: 14px; }
.vision-sub { color: var(--c-text-2); font-size: var(--fs-body); margin-bottom: 12px; }
.vision-upload-grid { display: grid; grid-template-columns: minmax(0, 1fr) 240px; gap: 16px; align-items: start; }
.vision-drop {
  border: 1px dashed var(--c-line-strong, #b9c2cc);
  border-radius: var(--r-small);
  padding: 16px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  background: var(--c-primary-05, rgba(82, 119, 158, 0.04));
  transition: border-color 0.15s ease, background 0.15s ease;
}
.vision-drop.is-over { border-color: var(--c-primary, #52779e); background: rgba(82, 119, 158, 0.1); }
.vision-file-input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.vision-drop-tip { color: var(--c-text-2); font-size: 12px; }
.vision-limit-tip { width: 100%; color: var(--c-text-3, var(--c-text-2)); font-size: 12px; }
.vision-upload-side { display: grid; gap: 10px; }
.vision-field { display: grid; gap: 4px; font-size: 12px; color: var(--c-text-2); }
.vision-field .inp { width: 100%; }
.vision-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.vision-alert { margin-top: 10px; padding: 8px 10px; border-radius: var(--r-small); font-size: 12px; line-height: 1.6; }
.vision-alert--error { background: rgba(204, 0, 12, 0.08); color: #a40009; border: 1px solid rgba(204, 0, 12, 0.25); }
.vision-alert--info { background: rgba(27, 168, 110, 0.08); color: #126b46; border: 1px solid rgba(27, 168, 110, 0.25); }
.vision-progress { margin-top: 10px; display: flex; align-items: center; gap: 10px; font-size: 12px; color: var(--c-text-2); }
.vision-progress-bar { height: 6px; background: var(--c-primary, #52779e); border-radius: 3px; transition: width 0.2s ease; min-width: 2px; }
.vision-reject-list { margin-top: 6px; font-size: 12px; color: #8a0007; max-height: 120px; overflow: auto; }
.vision-selected { margin-top: 12px; border-top: 1px solid var(--c-line); padding-top: 10px; }
.vision-selected-head { font-size: 12px; margin-bottom: 8px; color: var(--c-text-2); }
.vision-chip-list { display: flex; flex-wrap: wrap; gap: 6px; max-height: 120px; overflow: auto; }
.vision-chip {
  display: inline-flex; align-items: center; gap: 6px;
  padding: 2px 8px; border-radius: 12px; background: var(--c-primary-05, rgba(82, 119, 158, 0.08));
  font-size: 12px; max-width: 260px;
}
.vision-chip span, .vision-chip { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.vision-chip button { border: 0; background: transparent; cursor: pointer; color: var(--c-text-2); font-size: 14px; line-height: 1; }
.vision-table-wrap { overflow-x: auto; margin-top: 10px; }
.vision-cell-progress { display: flex; align-items: center; gap: 6px; min-width: 110px; }
.vision-mini-bar { flex: 1; height: 6px; background: var(--c-line); border-radius: 3px; overflow: hidden; }
.vision-mini-bar > div { height: 100%; background: var(--c-primary, #52779e); }
.vision-row-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.link-btn { border: 0; background: transparent; color: var(--c-primary, #52779e); cursor: pointer; padding: 2px 4px; border-radius: var(--r-small); font: inherit; font-weight: var(--fw-medium); text-decoration: underline; text-underline-offset: 2px; }
.link-btn:hover { background: var(--c-primary-10); color: var(--c-text-1); }
.vision-detail-meta { display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center; font-size: 12px; margin-bottom: 10px; }
.vision-export-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 10px 0; border-top: 1px solid var(--c-line); border-bottom: 1px solid var(--c-line); margin: 10px 0; }
.vision-export-label { font-size: 12px; color: var(--c-text-2); }
.vision-export-hint { font-size: 12px; color: var(--c-text-2); margin: -4px 0 8px; }
.vision-items { display: grid; gap: 12px; margin-top: 10px; }
.vision-item-card { border: 1px solid var(--c-line); border-radius: var(--r-small); padding: 10px; }
.vision-item-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 8px; }
.vision-item-body { display: grid; grid-template-columns: 260px minmax(0, 1fr); gap: 12px; }
.vision-thumb-box { position: relative; background: #f4f6f8; border-radius: var(--r-small); overflow: hidden; display: flex; align-items: center; justify-content: center; min-height: 140px; }
.vision-thumb-box.is-clickable { cursor: zoom-in; }
.vision-thumb-box img { display: block; max-width: 100%; max-height: 260px; object-fit: contain; }
.vision-thumb-tip {
  position: absolute; right: 8px; bottom: 8px; padding: 2px 7px; border-radius: 10px;
  background: rgba(0, 0, 0, 0.58); color: #fff; font-size: 12px; opacity: 0; transition: opacity 0.15s ease;
}
.vision-thumb-box:hover .vision-thumb-tip { opacity: 1; }
.vision-item-info { display: grid; gap: 4px; font-size: 12px; color: var(--c-text-2); align-content: start; }
.vision-toggle { display: flex; gap: 6px; margin: 4px 0; }
.vision-box-list { font-size: 12px; max-height: 120px; overflow: auto; color: var(--c-text-2); }
.vision-inline-error { color: #a40009; }
.vision-empty { color: var(--c-text-2); text-align: center; padding: 20px 0; }
.vision-lightbox {
  position: fixed; inset: 0; z-index: 5000; background: rgba(0, 0, 0, 0.72);
  display: flex; align-items: center; justify-content: center; padding: 16px;
}
.vision-lightbox-panel {
  width: min(1100px, 96vw); max-height: 94vh; display: flex; flex-direction: column; gap: 10px;
  background: #fff; border-radius: var(--r-small); padding: 12px; box-shadow: 0 12px 40px rgba(0, 0, 0, 0.35);
}
.vision-lightbox-head { display: flex; align-items: center; gap: 10px; }
.vision-lightbox-head strong { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.vision-lightbox-mode { font-size: 12px; color: var(--c-text-2); }
.vision-lightbox-body {
  flex: 1; min-height: 0; overflow: auto; background: #f4f6f8; border-radius: var(--r-small);
  display: flex; align-items: center; justify-content: center;
}
.vision-lightbox-body img { display: block; max-width: 100%; max-height: 75vh; object-fit: contain; }
.vision-lightbox-actions { display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-start; }
@media (max-width: 760px) {
  .vision-upload-grid, .vision-item-body { grid-template-columns: 1fr; }
}
</style>
