<template>
  <div class="vision-page">
    <div class="panel mb14">
      <div class="vision-head">
        <div>
          <div class="panel-title">{{ t('训练样本维护') }}</div>
          <div class="vision-sub">{{ t('上传带标注的正常 / 异常样本，支持批次筛选、详情预览、编辑、软删与恢复。') }}</div>
        </div>
        <div class="vision-head-actions">
          <button class="btn btn-primary btn-sm" type="button" @click="openUpload">{{ t('批量上传样本') }}</button>
          <button class="btn btn-sm" type="button" :disabled="loading" @click="loadSamples">{{ t('刷新') }}</button>
        </div>
      </div>
      <FilterBar @submit="search">
        <select v-model="filters.sample_type" class="inp">
          <option value="">{{ t('全部类型') }}</option>
          <option value="normal">{{ t('正常样本') }}</option>
          <option value="abnormal">{{ t('异常样本') }}</option>
        </select>
        <input v-model.trim="filters.label" class="inp" :placeholder="t('标签')" />
        <input v-model.trim="filters.batch_id" class="inp" :placeholder="t('批次号')" />
        <input v-model.trim="filters.keyword" class="inp" :placeholder="t('文件名 / 标签 / 编号 / 备注')" />
        <input v-model="filters.start" class="inp" type="date" :aria-label="t('开始日期')" />
        <input v-model="filters.end" class="inp" type="date" :aria-label="t('结束日期')" />
        <label class="vision-check">
          <input v-model="filters.include_deleted" type="checkbox" :true-value="1" :false-value="0" />
          {{ t('包含已删除') }}
        </label>
        <template #actions>
          <button class="btn btn-primary btn-sm" type="submit">{{ t('查询') }}</button>
          <button class="btn btn-sm" type="button" @click="resetFilters">{{ t('重置') }}</button>
        </template>
      </FilterBar>

      <PageState
        :loading="loading && !samples.length"
        :error="listError"
        :empty="!loading && !samples.length"
        :description="t('暂无训练样本')"
        @retry="loadSamples"
      >
        <div class="vision-table-wrap">
          <table class="tbl">
            <thead>
              <tr>
                <th>{{ t('图片') }}</th>
                <th>{{ t('样本编号 / 文件名') }}</th>
                <th>{{ t('类型') }}</th>
                <th>{{ t('标签') }}</th>
                <th>{{ t('标注框') }}</th>
                <th>{{ t('批次') }}</th>
                <th>{{ t('操作人') }}</th>
                <th>{{ t('创建时间') }}</th>
                <th>{{ t('操作') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in samples" :key="row.sampleId" :class="{ 'is-deleted-row': row.isDeleted }">
                <td>
                  <img
                    v-if="sampleImageUrl(row.sampleId)"
                    class="vision-list-thumb"
                    :src="sampleImageUrl(row.sampleId)"
                    :alt="row.filename"
                    loading="lazy"
                  />
                  <span v-else class="vision-list-thumb vision-list-thumb--empty">{{ t('加载中…') }}</span>
                </td>
                <td>
                  <button class="link-btn" type="button" @click="openDetail(row.sampleId)">{{ row.sampleId }}</button>
                  <div class="vision-filename">{{ row.filename }}</div>
                </td>
                <td>
                  <StatusTag :tone="row.sampleType === 'abnormal' ? 'red' : 'green'" :label="sampleTypeLabel(row.sampleType)" />
                  <StatusTag v-if="row.isDeleted" tone="gray" :label="t('已删除')" />
                </td>
                <td>{{ row.label || '-' }}</td>
                <td>{{ row.boxCount || 0 }}<span v-if="row.labels" class="vision-labels"> · {{ row.labels }}</span></td>
                <td>{{ row.batchId || '-' }}</td>
                <td>{{ row.createdBy || '-' }}</td>
                <td>{{ row.createdAt || '-' }}</td>
                <td class="vision-row-actions">
                  <button class="btn btn-sm" type="button" @click="openDetail(row.sampleId)">{{ t('详情') }}</button>
                  <button v-if="!row.isDeleted" class="btn btn-sm" type="button" @click="openEdit(row)">{{ t('编辑') }}</button>
                  <button v-if="!row.isDeleted" class="btn btn-sm btn-alarm" type="button" :disabled="busyId === row.sampleId" @click="removeSample(row)">{{ t('删除') }}</button>
                  <button v-if="row.isDeleted" class="btn btn-sm" type="button" :disabled="busyId === row.sampleId" @click="restoreSample(row)">{{ t('恢复') }}</button>
                  <button v-if="row.isDeleted && isAdmin" class="btn btn-sm btn-alarm" type="button" :disabled="busyId === row.sampleId" @click="purgeSample(row)">{{ t('彻底删除') }}</button>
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
          :aria-label="t('训练样本分页')"
          @change="onPageChange"
        />
      </PageState>
    </div>

    <AppModal :open="uploadOpen" :title="t('批量上传训练样本')" body-class="vision-modal-body" @close="closeUpload">
      <div class="vision-form">
        <div class="vision-field">
          <span>{{ t('样本类型') }}</span>
          <div class="vision-radio-row">
            <label class="vision-radio">
              <input v-model="uploadForm.sampleType" type="radio" value="normal" />
              {{ t('正常样本') }}
            </label>
            <label class="vision-radio">
              <input v-model="uploadForm.sampleType" type="radio" value="abnormal" />
              {{ t('异常样本') }}
            </label>
          </div>
        </div>
        <div class="vision-form-grid">
          <label class="vision-field">
            <span>{{ t('标签（可选）') }}</span>
            <input v-model.trim="uploadForm.label" class="inp" :placeholder="t('如 scratches')" />
          </label>
          <label class="vision-field">
            <span>{{ t('备注（可选）') }}</span>
            <input v-model.trim="uploadForm.remark" class="inp" :placeholder="t('批次说明')" />
          </label>
        </div>
        <label class="vision-field">
          <span>{{ t('批次号（可选，留空自动生成）') }}</span>
          <input v-model.trim="uploadForm.batchId" class="inp" :placeholder="t('如 SB-20260101-0001')" />
        </label>
        <label class="vision-field">
          <span>{{ t('样本图片（可多选）') }}</span>
          <input type="file" multiple :accept="acceptImages" @change="onPickUploadImages" />
          <span class="vision-limit-tip">
            {{ t('支持格式：{types}', { types: (limits.allowedImageExts || []).join(' / ') || '-' }) }}
            · {{ t('单张不超过 {n} MB，单次最多 {m} 张', { n: limits.maxImageMb, m: limits.maxSampleFiles }) }}
          </span>
        </label>
        <label class="vision-field">
          <span>{{ t('标注文件（可选，VOC XML / JSON，与图片同名配对）') }}</span>
          <input type="file" multiple :accept="acceptAnnotations" @change="onPickUploadAnnotations" />
          <span class="vision-limit-tip">
            {{ t('支持格式：{types}', { types: (limits.allowedAnnotationExts || []).join(' / ') || '-' }) }}
            · {{ t('每个不超过 {n} MB', { n: limits.maxAnnotationMb }) }}
          </span>
        </label>
        <div v-if="uploadImages.length || uploadAnnotations.length" class="vision-selected">
          <div v-if="uploadImages.length" class="vision-selected-head">{{ t('已选图片 {n} 张', { n: uploadImages.length }) }}</div>
          <div v-if="uploadImages.length" class="vision-chip-list">
            <span v-for="(f, idx) in uploadImages" :key="'i' + idx" class="vision-chip">
              {{ f.name }}
              <button type="button" :aria-label="t('移除')" @click="uploadImages.splice(idx, 1)">×</button>
            </span>
          </div>
          <div v-if="uploadAnnotations.length" class="vision-selected-head">{{ t('已选标注 {n} 个', { n: uploadAnnotations.length }) }}</div>
          <div v-if="uploadAnnotations.length" class="vision-chip-list">
            <span v-for="(f, idx) in uploadAnnotations" :key="'a' + idx" class="vision-chip">
              {{ f.name }}
              <button type="button" :aria-label="t('移除')" @click="uploadAnnotations.splice(idx, 1)">×</button>
            </span>
          </div>
        </div>
        <div v-if="uploadError" class="vision-alert vision-alert--error">{{ uploadError }}</div>
        <div v-if="uploadProgress > 0 && uploadProgress < 1 && uploading" class="vision-progress">
          <div class="vision-progress-bar" :style="{ width: Math.round(uploadProgress * 100) + '%' }"></div>
          <span>{{ t('上传进度 {n}%', { n: Math.round(uploadProgress * 100) }) }}</span>
        </div>
        <div v-if="uploadResult" class="vision-alert vision-alert--info">
          <div>
            {{ t('批次 {id} 上传完成：成功 {accepted}，重复 {duplicated}，失败 {failed}', {
              id: uploadResult.batchId,
              accepted: uploadResult.accepted || 0,
              duplicated: uploadResult.duplicated || 0,
              failed: uploadResult.failed || 0,
            }) }}
          </div>
          <div v-if="uploadResult.duplicatedItems && uploadResult.duplicatedItems.length" class="vision-reject-list">
            <div v-for="(r, idx) in uploadResult.duplicatedItems" :key="'d' + idx">{{ r.name }}：{{ r.reason }}</div>
          </div>
          <div v-if="uploadResult.rejected && uploadResult.rejected.length" class="vision-reject-list">
            <div v-for="(r, idx) in uploadResult.rejected" :key="'r' + idx">{{ r.name }}：{{ r.reason }}</div>
          </div>
        </div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="uploading" @click="closeUpload">{{ t('关闭') }}</button>
        <button class="btn btn-primary btn-sm" type="button" :disabled="uploading || !uploadImages.length" @click="submitUpload">
          {{ uploading ? t('上传中…') : t('开始上传') }}
        </button>
      </template>
    </AppModal>

    <AppModal :open="detailOpen" :title="detail ? t('样本详情 {id}', { id: detail.sampleId }) : t('样本详情')" body-class="vision-modal-body" @close="detailOpen = false">
      <PageState v-if="detailLoading && !detail" :loading="true" />
      <div v-else-if="detailError" class="vision-alert vision-alert--error">{{ detailError }}</div>
      <div v-else-if="detail" class="vision-detail">
        <div class="vision-detail-meta">
          <span>{{ t('批次') }}：{{ detail.batchId || '-' }}</span>
          <span>{{ t('类型') }}：<StatusTag :tone="detail.sampleType === 'abnormal' ? 'red' : 'green'" :label="sampleTypeLabel(detail.sampleType)" /></span>
          <span>{{ t('标签') }}：{{ detail.label || '-' }}</span>
          <span>{{ t('来源') }}：{{ detail.source || '-' }}</span>
          <span>{{ t('版本') }}：{{ detail.version }}</span>
          <span>{{ t('创建时间') }}：{{ detail.createdAt || '-' }}</span>
          <span>{{ t('更新时间') }}：{{ detail.updatedAt || '-' }}</span>
          <span v-if="detail.isDeleted">{{ t('已删除') }} · {{ detail.deletedBy || '-' }} · {{ detail.deletedAt || '-' }}</span>
        </div>
        <div v-if="detail.remark" class="vision-detail-remark">{{ t('备注') }}：{{ detail.remark }}</div>
        <div class="vision-annotation-view">
          <div class="vision-thumb-box vision-thumb-box--lg">
            <img v-if="sampleImageUrl(detail.sampleId)" :src="sampleImageUrl(detail.sampleId)" :alt="detail.filename" />
            <span v-else class="vision-thumb-tip">{{ t('加载中…') }}</span>
            <svg
              v-if="detailBoxes.length && detail.width && detail.height"
              class="vision-overlay"
              :viewBox="`0 0 ${detail.width} ${detail.height}`"
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              <rect
                v-for="(b, idx) in detailBoxes"
                :key="idx"
                :x="boxVal(b, 'x', 'X')"
                :y="boxVal(b, 'y', 'Y')"
                :width="boxVal(b, 'width', 'Width')"
                :height="boxVal(b, 'height', 'Height')"
                fill="none"
                :stroke="detail.sampleType === 'abnormal' ? '#CC000C' : '#1BA86E'"
                stroke-width="3"
              />
            </svg>
          </div>
          <div class="vision-item-info">
            <div>{{ t('文件名') }}：{{ detail.filename }}</div>
            <div>{{ t('尺寸') }}：{{ detail.width || '?' }} × {{ detail.height || '?' }}</div>
            <div>{{ t('标注框数量') }}：{{ detail.boxCount || 0 }}</div>
            <div>{{ t('标签') }}：{{ detail.labels || '-' }}</div>
            <div v-if="detailBoxes.length" class="vision-box-list">
              <div v-for="(b, idx) in detailBoxes" :key="idx">
                {{ t('框 {i}', { i: idx + 1 }) }}：{{ boxLabel(b) }}
                ({{ boxVal(b, 'x', 'X') }}, {{ boxVal(b, 'y', 'Y') }},
                {{ boxVal(b, 'width', 'Width') }} × {{ boxVal(b, 'height', 'Height') }})
              </div>
            </div>
            <div class="vision-actions">
              <button v-if="detail.hasAnnotation" class="btn btn-sm" type="button" @click="downloadAnnotation(detail)">
                {{ t('下载标注文件') }}
              </button>
              <button v-if="!detail.isDeleted" class="btn btn-sm" type="button" @click="openEdit(detail)">{{ t('编辑') }}</button>
            </div>
          </div>
        </div>
      </div>
    </AppModal>

    <AppModal :open="editOpen" :title="editForm.sampleId ? t('编辑样本 {id}', { id: editForm.sampleId }) : t('编辑样本')" body-class="vision-modal-body" @close="editOpen = false">
      <div class="vision-form">
        <div class="vision-field">
          <span>{{ t('样本类型') }}</span>
          <div class="vision-radio-row">
            <label class="vision-radio">
              <input v-model="editForm.sampleType" type="radio" value="normal" />
              {{ t('正常样本') }}
            </label>
            <label class="vision-radio">
              <input v-model="editForm.sampleType" type="radio" value="abnormal" />
              {{ t('异常样本') }}
            </label>
          </div>
        </div>
        <div class="vision-form-grid">
          <label class="vision-field">
            <span>{{ t('标签') }}</span>
            <input v-model.trim="editForm.label" class="inp" />
          </label>
          <label class="vision-field">
            <span>{{ t('备注') }}</span>
            <input v-model.trim="editForm.remark" class="inp" />
          </label>
        </div>
        <label class="vision-field">
          <span>{{ t('标注 JSON（数组，可选）') }}</span>
          <textarea v-model="editForm.annotationJson" class="inp vision-textarea" rows="8" spellcheck="false"></textarea>
        </label>
        <div v-if="editError" class="vision-alert vision-alert--error">{{ editError }}</div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="editing" @click="editOpen = false">{{ t('取消') }}</button>
        <button class="btn btn-primary btn-sm" type="button" :disabled="editing" @click="submitEdit">
          {{ editing ? t('保存中…') : t('保存') }}
        </button>
      </template>
    </AppModal>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue';
import { useLocale } from '@/i18n';
import { currentRole } from '@/store/auth';
import PageState from '@/components/ui/PageState.vue';
import FilterBar from '@/components/ui/FilterBar.vue';
import AppPager from '@/components/ui/AppPager.vue';
import AppModal from '@/components/ui/AppModal.vue';
import StatusTag from '@/components/ui/StatusTag.vue';
import {
  pageMeta,
  getVisionMeta,
  getVisionSamples,
  getVisionSample,
  uploadVisionSamples,
  updateVisionSample,
  deleteVisionSample,
  restoreVisionSample,
  downloadVisionSampleAnnotation,
  fetchVisionSampleImage,
} from '@/api';
import { useAuthedMedia } from '@/composables/useAuthedMedia';

const { t } = useLocale();

const meta = ref({ limits: {} });
const limits = computed(() => meta.value.limits || {});
const acceptImages = computed(() => (limits.value.allowedImageExts || []).map((e) => '.' + e).join(','));
const acceptAnnotations = computed(() => (limits.value.allowedAnnotationExts || []).map((e) => '.' + e).join(','));
const isAdmin = ref(false);
try {
  isAdmin.value = ['sysadmin', 'admin'].includes(currentRole());
} catch { isAdmin.value = false; }

const samples = ref([]);
const total = ref(0);
const page = ref(1);
const pageSize = 20;
const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));
const loading = ref(false);
const listError = ref('');
const busyId = ref('');
const filters = reactive({
  sample_type: '',
  label: '',
  batch_id: '',
  keyword: '',
  start: '',
  end: '',
  include_deleted: 0,
});

const uploadOpen = ref(false);
const uploadImages = ref([]);
const uploadAnnotations = ref([]);
const uploadForm = reactive({ sampleType: 'normal', label: '', remark: '', batchId: '' });
const uploading = ref(false);
const uploadProgress = ref(0);
const uploadError = ref('');
const uploadResult = ref(null);

const detailOpen = ref(false);
const detailLoading = ref(false);
const detailError = ref('');
const detail = ref(null);
const detailBoxes = computed(() => normalizeBoxes(detail.value?.annotation));
const media = useAuthedMedia();

function sampleMediaKey(id) {
  return 'sample:' + String(id || '');
}
function ensureSampleImage(id, { force = false } = {}) {
  const sid = String(id || '').trim();
  if (!sid) return Promise.resolve('');
  const key = sampleMediaKey(sid);
  if (!force && media.has(key) && !media.url(key) && media.error(key)) return Promise.resolve('');
  return media.load(key, () => fetchVisionSampleImage(sid), { force });
}

const editOpen = ref(false);
const editError = ref('');
const editing = ref(false);
const editForm = reactive({
  sampleId: '',
  version: 1,
  sampleType: 'normal',
  label: '',
  remark: '',
  annotationJson: '[]',
});

function normalizeBoxes(raw) {
  let val = raw;
  if (typeof val === 'string') {
    try { val = JSON.parse(val); } catch { val = []; }
  }
  if (val && !Array.isArray(val) && typeof val === 'object') {
    val = val.boxes || val.Boxes || val.items || [];
  }
  return Array.isArray(val) ? val : [];
}
function boxVal(box, lower, upper) {
  if (!box || typeof box !== 'object') return 0;
  const val = box[lower] != null ? box[lower] : box[upper];
  return val == null ? 0 : Number(val) || 0;
}
function boxLabel(box) {
  if (!box || typeof box !== 'object') return '-';
  const label = box.label || box.Label || '-';
  const score = box.score != null ? box.score : box.Score;
  return score == null ? label : `${label} (${Number(score).toFixed(3)})`;
}
function sampleTypeLabel(type) {
  return type === 'abnormal' ? t('异常样本') : t('正常样本');
}
function sampleImageUrl(id) {
  return media.url(sampleMediaKey(id));
}

function search() {
  page.value = 1;
  loadSamples();
}
function resetFilters() {
  filters.sample_type = '';
  filters.label = '';
  filters.batch_id = '';
  filters.keyword = '';
  filters.start = '';
  filters.end = '';
  filters.include_deleted = 0;
  page.value = 1;
  loadSamples();
}
function onPageChange(p) {
  page.value = p;
  loadSamples();
}

async function loadMeta() {
  try {
    meta.value = await getVisionMeta();
  } catch (e) {
    listError.value = e.message || String(e);
  }
}

async function loadSamples() {
  loading.value = true;
  listError.value = '';
  try {
    const data = await getVisionSamples({
      ...filters,
      page: page.value,
      page_size: pageSize,
    });
    samples.value = Array.isArray(data) ? data : [];
    const m = pageMeta(data);
    total.value = Number(m?.total ?? samples.value.length);
    for (const row of samples.value) ensureSampleImage(row.sampleId);
  } catch (e) {
    listError.value = e.message || String(e);
  } finally {
    loading.value = false;
  }
}

onMounted(async () => {
  await loadMeta();
  await loadSamples();
});

function openUpload() {
  uploadOpen.value = true;
  uploadError.value = '';
  uploadResult.value = null;
  uploadProgress.value = 0;
  uploadImages.value = [];
  uploadAnnotations.value = [];
  uploadForm.sampleType = 'normal';
  uploadForm.label = '';
  uploadForm.remark = '';
  uploadForm.batchId = '';
}
function closeUpload() {
  if (uploading.value) return;
  uploadOpen.value = false;
}
function onPickUploadImages(ev) {
  uploadImages.value = Array.from(ev.target.files || []);
}
function onPickUploadAnnotations(ev) {
  uploadAnnotations.value = Array.from(ev.target.files || []);
}

function validateUpload() {
  if (!uploadForm.sampleType) return t('请选择样本类型');
  if (!uploadImages.value.length) return t('请选择样本图片');
  const maxFiles = Number(limits.value.maxSampleFiles || 200);
  if (uploadImages.value.length > maxFiles) return t('单次最多上传 {n} 张图片', { n: maxFiles });
  const allowedImg = (limits.value.allowedImageExts || []).map((x) => x.toLowerCase());
  const maxMb = Number(limits.value.maxImageMb || 10);
  for (const f of uploadImages.value) {
    const ext = String(f.name || '').split('.').pop().toLowerCase();
    if (allowedImg.length && !allowedImg.includes(ext)) return t('不支持的图片格式：{name}', { name: f.name });
    if (f.size > maxMb * 1024 * 1024) return t('图片 {name} 超过 {n} MB 限制', { name: f.name, n: maxMb });
  }
  const allowedAnn = (limits.value.allowedAnnotationExts || []).map((x) => x.toLowerCase());
  const maxAnnMb = Number(limits.value.maxAnnotationMb || 2);
  for (const f of uploadAnnotations.value) {
    const ext = String(f.name || '').split('.').pop().toLowerCase();
    if (allowedAnn.length && !allowedAnn.includes(ext)) return t('不支持的标注格式：{name}', { name: f.name });
    if (f.size > maxAnnMb * 1024 * 1024) return t('标注 {name} 超过 {n} MB 限制', { name: f.name, n: maxAnnMb });
  }
  return '';
}

async function submitUpload() {
  uploadError.value = validateUpload();
  uploadResult.value = null;
  if (uploadError.value) return;
  const fd = new FormData();
  for (const f of uploadImages.value) fd.append('images', f, f.name);
  for (const f of uploadAnnotations.value) fd.append('annotations', f, f.name);
  fd.append('sample_type', uploadForm.sampleType);
  if (uploadForm.label) fd.append('label', uploadForm.label);
  if (uploadForm.remark) fd.append('remark', uploadForm.remark);
  if (uploadForm.batchId) fd.append('batch_id', uploadForm.batchId);
  uploading.value = true;
  uploadProgress.value = 0;
  try {
    const data = await uploadVisionSamples(fd, {
      onProgress: (ratio) => { uploadProgress.value = ratio; },
    });
    uploadResult.value = data;
    uploadProgress.value = 1;
    uploadImages.value = [];
    uploadAnnotations.value = [];
    page.value = 1;
    await loadSamples();
  } catch (e) {
    uploadProgress.value = 0;
    uploadError.value = e.message || String(e);
  } finally {
    uploading.value = false;
  }
}

async function openDetail(sampleId) {
  detailOpen.value = true;
  detailLoading.value = true;
  detailError.value = '';
  try {
    detail.value = await getVisionSample(sampleId);
    ensureSampleImage(sampleId);
  } catch (e) {
    detail.value = null;
    detailError.value = e.message || String(e);
  } finally {
    detailLoading.value = false;
  }
}

function openEdit(row) {
  editError.value = '';
  editForm.sampleId = row.sampleId;
  editForm.version = row.version || 1;
  editForm.sampleType = row.sampleType || 'normal';
  editForm.label = row.label || '';
  editForm.remark = row.remark || '';
  let ann = row.annotation;
  if (ann == null && row.annotationJson != null) ann = row.annotationJson;
  try {
    editForm.annotationJson = JSON.stringify(normalizeBoxes(ann), null, 2);
  } catch {
    editForm.annotationJson = '[]';
  }
  editOpen.value = true;
}

async function submitEdit() {
  editError.value = '';
  let parsed;
  const raw = String(editForm.annotationJson || '').trim();
  if (raw) {
    try {
      parsed = JSON.parse(raw);
    } catch (e) {
      editError.value = t('标注 JSON 不是合法格式：{msg}', { msg: e.message });
      return;
    }
    if (!Array.isArray(parsed)) {
      editError.value = t('标注 JSON 必须是数组');
      return;
    }
  } else {
    parsed = [];
  }
  editing.value = true;
  try {
    const updated = await updateVisionSample(editForm.sampleId, {
      version: editForm.version,
      sampleType: editForm.sampleType,
      label: editForm.label,
      remark: editForm.remark,
      annotationJson: parsed,
    });
    if (detail.value && detail.value.sampleId === updated.sampleId) detail.value = updated;
    editOpen.value = false;
    await loadSamples();
  } catch (e) {
    editError.value = e.message || String(e);
  } finally {
    editing.value = false;
  }
}

async function removeSample(row) {
  if (!window.confirm(t('确认删除样本 {id}？', { id: row.sampleId }))) return;
  busyId.value = row.sampleId;
  try {
    await deleteVisionSample(row.sampleId, false);
    await loadSamples();
  } catch (e) {
    listError.value = e.message || String(e);
  } finally {
    busyId.value = '';
  }
}
async function restoreSample(row) {
  busyId.value = row.sampleId;
  try {
    await restoreVisionSample(row.sampleId);
    await loadSamples();
  } catch (e) {
    listError.value = e.message || String(e);
  } finally {
    busyId.value = '';
  }
}
async function purgeSample(row) {
  if (!window.confirm(t('确认彻底删除样本 {id}？该操作不可恢复。', { id: row.sampleId }))) return;
  busyId.value = row.sampleId;
  try {
    await deleteVisionSample(row.sampleId, true);
    await loadSamples();
  } catch (e) {
    listError.value = e.message || String(e);
  } finally {
    busyId.value = '';
  }
}
async function downloadAnnotation(row) {
  try {
    await downloadVisionSampleAnnotation(row.sampleId, `${row.sampleId}.xml`);
  } catch (e) {
    listError.value = e.message || String(e);
  }
}
</script>

<style scoped>
.vision-page { display: grid; gap: 14px; }
.vision-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.vision-head-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.vision-sub { color: var(--c-text-2); font-size: var(--fs-body); margin-bottom: 12px; }
.vision-check { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; color: var(--c-text-2); white-space: nowrap; }
.vision-table-wrap { overflow-x: auto; margin-top: 10px; }
.vision-list-thumb { width: 56px; height: 42px; object-fit: cover; border-radius: 4px; background: #f4f6f8; display: block; }
.vision-list-thumb--empty { display: inline-flex; align-items: center; justify-content: center; font-size: 10px; color: var(--c-text-3, var(--c-text-2)); text-align: center; line-height: 1.2; }
.vision-filename { font-size: 12px; color: var(--c-text-2); max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.vision-labels { color: var(--c-text-2); font-size: 12px; }
.is-deleted-row { opacity: 0.62; }
.vision-row-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.link-btn { border: 0; background: transparent; color: var(--c-primary, #52779e); cursor: pointer; padding: 2px 4px; border-radius: var(--r-small); font: inherit; font-weight: var(--fw-medium); text-decoration: underline; text-underline-offset: 2px; }
.link-btn:hover { background: var(--c-primary-10); color: var(--c-text-1); }
.vision-form { display: grid; gap: 12px; }
.vision-form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.vision-field { display: grid; gap: 4px; font-size: 12px; color: var(--c-text-2); }
.vision-field .inp { width: 100%; }
.vision-radio-row { display: flex; flex-wrap: wrap; gap: 16px; }
.vision-radio { display: inline-flex; align-items: center; gap: 5px; color: var(--c-text); }
.vision-textarea { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; resize: vertical; }
.vision-limit-tip { color: var(--c-text-3, var(--c-text-2)); font-size: 12px; }
.vision-selected { border-top: 1px solid var(--c-line); padding-top: 10px; }
.vision-selected-head { font-size: 12px; margin-bottom: 6px; color: var(--c-text-2); }
.vision-chip-list { display: flex; flex-wrap: wrap; gap: 6px; max-height: 100px; overflow: auto; margin-bottom: 6px; }
.vision-chip {
  display: inline-flex; align-items: center; gap: 6px;
  padding: 2px 8px; border-radius: 12px; background: var(--c-primary-05, rgba(82, 119, 158, 0.08));
  font-size: 12px; max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.vision-chip button { border: 0; background: transparent; cursor: pointer; color: var(--c-text-2); font-size: 14px; line-height: 1; }
.vision-alert { padding: 8px 10px; border-radius: var(--r-small); font-size: 12px; line-height: 1.6; }
.vision-alert--error { background: rgba(204, 0, 12, 0.08); color: #a40009; border: 1px solid rgba(204, 0, 12, 0.25); }
.vision-alert--info { background: rgba(27, 168, 110, 0.08); color: #126b46; border: 1px solid rgba(27, 168, 110, 0.25); }
.vision-reject-list { margin-top: 6px; font-size: 12px; color: #8a0007; max-height: 120px; overflow: auto; }
.vision-progress { display: flex; align-items: center; gap: 10px; font-size: 12px; color: var(--c-text-2); }
.vision-progress-bar { height: 6px; background: var(--c-primary, #52779e); border-radius: 3px; transition: width 0.2s ease; min-width: 2px; }
.vision-detail { display: grid; gap: 10px; }
.vision-detail-meta { display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center; font-size: 12px; }
.vision-detail-remark { font-size: 12px; color: var(--c-text-2); }
.vision-annotation-view { display: grid; grid-template-columns: minmax(0, 360px) minmax(0, 1fr); gap: 14px; align-items: start; }
.vision-thumb-box { position: relative; background: #f4f6f8; border-radius: var(--r-small); overflow: hidden; display: flex; align-items: center; justify-content: center; min-height: 140px; }
.vision-thumb-box--lg img { display: block; width: 100%; height: auto; }
.vision-overlay { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
.vision-item-info { display: grid; gap: 4px; font-size: 12px; color: var(--c-text-2); align-content: start; }
.vision-box-list { font-size: 12px; max-height: 160px; overflow: auto; }
.vision-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
@media (max-width: 760px) {
  .vision-form-grid, .vision-annotation-view { grid-template-columns: 1fr; }
  .vision-head { flex-direction: column; }
}
</style>
