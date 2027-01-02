<template>
  <div class="vision-page">
    <div class="vision-kpi-grid">
      <div v-for="card in kpiCards" :key="card.key" class="vision-kpi" :class="'vision-kpi--' + card.tone">
        <span class="vision-kpi__label">{{ card.label }}</span>
        <strong class="vision-kpi__value">{{ card.value }}</strong>
        <span v-if="card.hint" class="vision-kpi__hint">{{ card.hint }}</span>
      </div>
    </div>

    <div class="panel mb14">
      <div class="vision-head">
        <div>
          <div class="panel-title">{{ t('训练样本维护') }}</div>
          <div class="vision-sub">{{ t('上传带标注的正常 / 异常样本，支持批次筛选、详情预览、编辑、软删与恢复。') }}</div>
        </div>
        <div class="vision-head-actions">
          <button v-if="canWrite" class="btn btn-primary btn-sm" type="button" @click="openUpload">
            {{ t('批量上传样本') }}
          </button>
          <button class="btn btn-sm" type="button" :disabled="loading" @click="refreshAll">{{ t('刷新') }}</button>
        </div>
      </div>

      <div v-if="feedback.text" class="vision-feedback" :class="'vision-feedback--' + feedback.type" role="status">
        <span>{{ feedback.text }}</span>
        <button type="button" class="vision-feedback__close" :aria-label="t('关闭')" @click="clearFeedback">×</button>
      </div>

      <FilterBar @submit="applyFilters">
        <label class="filter-field">
          <span>{{ t('样本类型') }}</span>
          <select v-model="draftFilters.sample_type" class="filter-select">
            <option value="">{{ t('全部类型') }}</option>
            <option value="normal">{{ t('正常样本') }}</option>
            <option value="abnormal">{{ t('异常样本') }}</option>
          </select>
        </label>
        <label class="filter-field">
          <span>{{ t('标签') }}</span>
          <select v-model="draftFilters.label" class="filter-select">
            <option value="">{{ t('全部标签') }}</option>
            <option v-for="item in labelOptions" :key="item" :value="item">{{ item }}</option>
          </select>
        </label>
        <label class="filter-field">
          <span>{{ t('批次号') }}</span>
          <select v-model="draftFilters.batch_id" class="filter-select">
            <option value="">{{ t('全部批次') }}</option>
            <option v-for="item in batchOptions" :key="item" :value="item">{{ item }}</option>
          </select>
        </label>
        <label class="filter-field vision-filter-keyword">
          <span>{{ t('关键词') }}</span>
          <input
            v-model.trim="draftFilters.keyword"
            class="search-input"
            :placeholder="t('文件名 / 标签 / 编号 / 备注 / 框标签')"
          />
        </label>
        <label class="filter-field">
          <span>{{ t('开始日期') }}</span>
          <input v-model="draftFilters.start" class="search-input" type="date" />
        </label>
        <label class="filter-field">
          <span>{{ t('结束日期') }}</span>
          <input v-model="draftFilters.end" class="search-input" type="date" />
        </label>
        <label class="filter-field">
          <span>{{ t('状态') }}</span>
          <select v-model="draftFilters.deleted" class="filter-select">
            <option value="active">{{ t('未删除') }}</option>
            <option value="all">{{ t('全部（含已删除）') }}</option>
            <option value="deleted">{{ t('仅已删除') }}</option>
          </select>
        </label>
        <template #actions>
          <button class="btn btn-primary btn-sm" type="submit">{{ t('查询') }}</button>
          <button class="btn btn-sm" type="button" @click="resetFilters">{{ t('重置') }}</button>
        </template>
      </FilterBar>

      <div v-if="activeChips.length" class="vision-chips">
        <span class="vision-chips__label">{{ t('当前筛选') }}：</span>
        <button
          v-for="chip in activeChips"
          :key="chip.key"
          type="button"
          class="vision-filter-chip"
          @click="removeFilter(chip.key)"
        >
          {{ chip.label }}：{{ chip.value }}
          <span aria-hidden="true">×</span>
        </button>
      </div>

      <div v-if="selectedIds.length" class="vision-batch-bar">
        <span>{{ t('已选择 {n} 条样本', { n: selectedIds.length }) }}</span>
        <div class="vision-batch-actions">
          <button v-if="canWrite" class="btn btn-sm" type="button" @click="openBatch('update')">{{ t('批量修改') }}</button>
          <button v-if="canWrite" class="btn btn-sm" type="button" @click="openBatch('restore')">{{ t('批量恢复') }}</button>
          <button v-if="canWrite" class="btn btn-sm btn-alarm" type="button" @click="openBatch('delete')">{{ t('批量删除') }}</button>
          <button class="btn btn-sm" type="button" @click="selectedIds = []">{{ t('取消选择') }}</button>
        </div>
      </div>

      <div class="vision-list-shell">
        <div v-if="loading && samples.length" class="vision-list-loading" aria-hidden="true">
          <span>{{ t('加载中…') }}</span>
        </div>
        <PageState
          v-if="loading && !samples.length"
          :loading="true"
          :loading-text="t('样本加载中…')"
        />
        <PageState
          v-else-if="listError"
          :error="listError"
          @retry="loadSamples"
        />
        <PageState
          v-else-if="!samples.length"
          :empty="true"
          :description="t('暂无训练样本')"
        >
          <template #empty-action>
            <button v-if="canWrite" class="btn btn-primary btn-sm" type="button" @click="openUpload">
              {{ t('上传第一批样本') }}
            </button>
          </template>
        </PageState>
        <template v-else>
          <div class="vision-table-wrap">
            <table class="tbl vision-table">
              <thead>
                <tr>
                  <th class="vision-col-check">
                    <input
                      type="checkbox"
                      :checked="allSelected"
                      :indeterminate.prop="someSelected"
                      :aria-label="t('全选当前页')"
                      @change="toggleAll"
                    />
                  </th>
                  <th>{{ t('图片') }}</th>
                  <th>{{ t('样本编号 / 文件名') }}</th>
                  <th>{{ t('类型 / 状态') }}</th>
                  <th>{{ t('标签') }}</th>
                  <th>{{ t('标注框') }}</th>
                  <th>{{ t('批次') }}</th>
                  <th>{{ t('创建信息') }}</th>
                  <th>{{ t('操作') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in samples"
                  :key="row.sampleId"
                  :class="{ 'is-deleted-row': row.isDeleted, 'is-selected-row': selectedSet.has(row.sampleId) }"
                >
                  <td class="vision-col-check" data-label="">
                    <input
                      type="checkbox"
                      :checked="selectedSet.has(row.sampleId)"
                      :aria-label="t('选择样本 {id}', { id: row.sampleId })"
                      @change="toggleSelect(row.sampleId)"
                    />
                  </td>
                  <td data-label="">
                    <button
                      type="button"
                      class="vision-thumb"
                      :title="t('查看大图')"
                      @click="openDetail(row.sampleId)"
                    >
                      <img
                        v-if="sampleImageUrl(row.sampleId)"
                        class="vision-list-thumb"
                        :src="sampleImageUrl(row.sampleId)"
                        :alt="row.filename"
                        loading="lazy"
                      />
                      <span
                        v-else-if="sampleImageError(row.sampleId)"
                        class="vision-list-thumb vision-list-thumb--error"
                        @click.stop="retrySampleImage(row.sampleId)"
                      >{{ t('加载失败') }}<br />{{ t('重试') }}</span>
                      <span v-else class="vision-list-thumb vision-list-thumb--empty">{{ t('加载中…') }}</span>
                    </button>
                  </td>
                  <td data-label="">
                    <button class="link-btn" type="button" @click="openDetail(row.sampleId)">{{ row.sampleId }}</button>
                    <div class="vision-filename" :title="row.filename">{{ row.filename }}</div>
                  </td>
                  <td data-label="">
                    <div class="vision-tag-stack">
                      <StatusTag :tone="row.sampleType === 'abnormal' ? 'red' : 'green'" :label="sampleTypeLabel(row.sampleType)" />
                      <StatusTag v-if="row.isDeleted" tone="gray" :label="t('已删除')" />
                    </div>
                  </td>
                  <td data-label="">
                    <span v-if="row.label" class="vision-label-chip">{{ row.label }}</span>
                    <span v-else class="vision-muted">-</span>
                  </td>
                  <td data-label="">
                    <span class="vision-box-count">{{ row.boxCount || 0 }}</span>
                    <span v-if="row.labels" class="vision-labels">{{ row.labels }}</span>
                  </td>
                  <td data-label="">
                    <span class="mono">{{ row.batchId || '-' }}</span>
                  </td>
                  <td data-label="">
                    <div>{{ row.createdAt || '-' }}</div>
                    <div class="vision-muted vision-small">{{ row.createdBy || '-' }}</div>
                  </td>
                  <td class="vision-row-actions" data-label="">
                    <button class="btn btn-sm" type="button" @click="openDetail(row.sampleId)">{{ t('详情') }}</button>
                    <button v-if="!row.isDeleted && canWrite" class="btn btn-sm" type="button" @click="openEdit(row)">{{ t('编辑') }}</button>
                    <button
                      v-if="!row.isDeleted && canWrite"
                      class="btn btn-sm btn-alarm"
                      type="button"
                      :disabled="busyId === row.sampleId"
                      @click="askDelete(row)"
                    >{{ t('删除') }}</button>
                    <button
                      v-if="row.isDeleted && canWrite"
                      class="btn btn-sm"
                      type="button"
                      :disabled="busyId === row.sampleId"
                      @click="doRestore(row)"
                    >{{ t('恢复') }}</button>
                    <button
                      v-if="row.isDeleted && canPurge"
                      class="btn btn-sm btn-alarm"
                      type="button"
                      :disabled="busyId === row.sampleId"
                      @click="askPurge(row)"
                    >{{ t('彻底删除') }}</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="vision-pager-row">
            <label class="vision-page-size">
              <span>{{ t('每页') }}</span>
              <select v-model.number="pageSize" class="filter-select" @change="changePageSize">
                <option :value="20">20</option>
                <option :value="50">50</option>
                <option :value="100">100</option>
              </select>
              <span>{{ t('条') }}</span>
            </label>
            <AppPager
              :page="page"
              :pages="pages"
              :total="total"
              :total-label="t('共 {n} 条', { n: total })"
              :aria-label="t('训练样本分页')"
              @change="onPageChange"
            />
          </div>
        </template>
      </div>
    </div>

    <!-- 上传 -->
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
            <input v-model.trim="uploadForm.label" class="search-input" :placeholder="t('如 scratches')" />
          </label>
          <label class="vision-field">
            <span>{{ t('备注（可选）') }}</span>
            <input v-model.trim="uploadForm.remark" class="search-input" :placeholder="t('批次说明')" />
          </label>
        </div>
        <label class="vision-field">
          <span>{{ t('批次号（可选，留空自动生成）') }}</span>
          <input v-model.trim="uploadForm.batchId" class="search-input" :placeholder="t('如 SB-20260101-0001')" />
        </label>

        <div class="vision-upload-grid">
          <div class="vision-upload-panel">
            <div class="vision-upload-title">{{ t('样本图片（可多选、追加）') }}</div>
            <div
              class="vision-dropzone"
              :class="{ 'is-dragging': uploadDragging }"
              role="button"
              tabindex="0"
              @click="imageInput?.click()"
              @keydown.enter.prevent="imageInput?.click()"
              @dragover.prevent="uploadDragging = true"
              @dragleave.prevent="uploadDragging = false"
              @drop.prevent="onDropImages"
            >
              <strong>{{ t('点击选择或拖拽图片到此处') }}</strong>
              <span>{{ t('支持格式：{types}', { types: (limits.allowedImageExts || []).join(' / ') || '-' }) }}</span>
              <span>{{ t('单张不超过 {n} MB，单次最多 {m} 张', { n: limits.maxImageMb, m: limits.maxSampleFiles }) }}</span>
            </div>
            <input ref="imageInput" class="vision-hidden-input" type="file" multiple :accept="acceptImages" @change="onPickUploadImages" />
            <div v-if="uploadImages.length" class="vision-upload-grid-list">
              <div v-for="(item, idx) in uploadImages" :key="item.key" class="vision-upload-card">
                <div class="vision-upload-card__thumb">
                  <img v-if="item.previewUrl" :src="item.previewUrl" :alt="item.name" />
                  <span v-else>{{ t('无预览') }}</span>
                </div>
                <div class="vision-upload-card__body">
                  <div class="vision-upload-card__name" :title="item.name">{{ item.name }}</div>
                  <div class="vision-upload-card__meta">{{ formatBytes(item.size) }}</div>
                  <div class="vision-upload-card__pair">
                    <template v-if="pairedAnnotation(item)">
                      <span v-if="pairedAnnotation(item).status === 'ok'" class="vision-pair vision-pair--ok">
                        {{ t('已配对标注') }} · {{ t('{n} 个框', { n: pairedAnnotation(item).boxCount }) }}
                      </span>
                      <span v-else-if="pairedAnnotation(item).status === 'checking'" class="vision-pair">
                        {{ t('标注解析中…') }}
                      </span>
                      <span v-else class="vision-pair vision-pair--error">
                        {{ pairedAnnotation(item).error || t('标注解析失败') }}
                      </span>
                    </template>
                    <span v-else class="vision-pair vision-pair--none">{{ t('无配对标注') }}</span>
                  </div>
                </div>
                <button type="button" class="vision-icon-btn" :aria-label="t('移除')" @click="removeUploadImage(idx)">×</button>
              </div>
            </div>
          </div>

          <div class="vision-upload-panel">
            <div class="vision-upload-title">{{ t('标注文件（可选，VOC XML / JSON，与图片同名配对）') }}</div>
            <div
              class="vision-dropzone vision-dropzone--sm"
              :class="{ 'is-dragging': annotationDragging }"
              role="button"
              tabindex="0"
              @click="annotationInput?.click()"
              @keydown.enter.prevent="annotationInput?.click()"
              @dragover.prevent="annotationDragging = true"
              @dragleave.prevent="annotationDragging = false"
              @drop.prevent="onDropAnnotations"
            >
              <strong>{{ t('点击选择或拖拽标注') }}</strong>
              <span>{{ t('支持格式：{types}', { types: (limits.allowedAnnotationExts || []).join(' / ') || '-' }) }}</span>
              <span>{{ t('每个不超过 {n} MB', { n: limits.maxAnnotationMb }) }}</span>
            </div>
            <input ref="annotationInput" class="vision-hidden-input" type="file" multiple :accept="acceptAnnotations" @change="onPickUploadAnnotations" />
            <div v-if="uploadAnnotations.length" class="vision-annotation-list">
              <div
                v-for="(item, idx) in uploadAnnotations"
                :key="item.key"
                class="vision-annotation-item"
                :class="{ 'is-unmatched': !isAnnotationMatched(item), 'is-error': item.status === 'error' }"
              >
                <div class="vision-annotation-item__main">
                  <span :title="item.name">{{ item.name }}</span>
                  <small>
                    <template v-if="item.status === 'checking'">{{ t('解析中…') }}</template>
                    <template v-else-if="item.status === 'error'">{{ item.error || t('解析失败') }}</template>
                    <template v-else>{{ t('{n} 个框', { n: item.boxCount }) }}<template v-if="item.labels"> · {{ item.labels }}</template></template>
                  </small>
                </div>
                <span v-if="!isAnnotationMatched(item)" class="vision-pair vision-pair--error">{{ t('未找到同名图片') }}</span>
                <button type="button" class="vision-icon-btn" :aria-label="t('移除')" @click="removeUploadAnnotation(idx)">×</button>
              </div>
            </div>
          </div>
        </div>

        <div v-if="uploadErrors.length" class="vision-alert vision-alert--error">
          <div v-for="(err, idx) in uploadErrors" :key="idx">{{ err }}</div>
        </div>
        <div v-if="uploading || uploadProgress > 0" class="vision-progress">
          <div class="vision-progress__bar">
            <div class="vision-progress-bar" :style="{ width: Math.round(uploadProgress * 100) + '%' }"></div>
          </div>
          <span>{{ uploading ? t('上传中…') : t('上传完成') }} {{ Math.round(uploadProgress * 100) }}%</span>
        </div>
        <div v-if="uploadResult" class="vision-upload-result">
          <div class="vision-alert vision-alert--info">
            {{ t('批次 {id} 上传完成：成功 {accepted}，重复 {duplicated}，失败 {failed}', {
              id: uploadResult.batchId,
              accepted: uploadResult.accepted || 0,
              duplicated: uploadResult.duplicated || 0,
              failed: uploadResult.failed || 0,
            }) }}
          </div>
          <div class="vision-result-tabs">
            <button type="button" :class="{ active: uploadResultTab === 'accepted' }" @click="uploadResultTab = 'accepted'">
              {{ t('成功 {n}', { n: (uploadResult.items || []).length }) }}
            </button>
            <button type="button" :class="{ active: uploadResultTab === 'duplicated' }" @click="uploadResultTab = 'duplicated'">
              {{ t('重复 {n}', { n: (uploadResult.duplicatedItems || []).length }) }}
            </button>
            <button type="button" :class="{ active: uploadResultTab === 'rejected' }" @click="uploadResultTab = 'rejected'">
              {{ t('失败 {n}', { n: (uploadResult.rejected || []).length }) }}
            </button>
          </div>
          <div class="vision-result-list">
            <template v-if="uploadResultTab === 'accepted'">
              <div v-for="item in uploadResult.items || []" :key="item.sampleId" class="vision-result-item">
                <span>{{ item.filename }}</span>
                <small>{{ item.sampleId }} · {{ t('{n} 个框', { n: item.boxCount || 0 }) }}</small>
              </div>
              <div v-if="!(uploadResult.items || []).length" class="vision-muted">{{ t('无成功记录') }}</div>
            </template>
            <template v-else-if="uploadResultTab === 'duplicated'">
              <div v-for="(item, idx) in uploadResult.duplicatedItems || []" :key="'d' + idx" class="vision-result-item">
                <span>{{ item.name }}</span>
                <small>{{ item.reason || t('图片内容重复') }}</small>
              </div>
              <div v-if="!(uploadResult.duplicatedItems || []).length" class="vision-muted">{{ t('无重复记录') }}</div>
            </template>
            <template v-else>
              <div v-for="(item, idx) in uploadResult.rejected || []" :key="'r' + idx" class="vision-result-item">
                <span>{{ item.name }}</span>
                <small>{{ item.reason }}</small>
              </div>
              <div v-if="!(uploadResult.rejected || []).length" class="vision-muted">{{ t('无失败记录') }}</div>
            </template>
          </div>
        </div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="uploading" @click="closeUpload">{{ t('关闭') }}</button>
        <button
          v-if="uploadResult"
          class="btn btn-sm"
          type="button"
          :disabled="uploading"
          @click="viewUploadedSamples"
        >{{ t('查看已上传样本') }}</button>
        <button class="btn btn-sm" type="button" :disabled="uploading" @click="resetUploadSelection">{{ t('重置选择') }}</button>
        <button class="btn btn-primary btn-sm" type="button" :disabled="uploading || !uploadImages.length" @click="submitUpload">
          {{ uploading ? t('上传中…') : t('开始上传') }}
        </button>
      </template>
    </AppModal>

    <!-- 详情 -->
    <AppModal
      :open="detailOpen"
      :title="detail ? t('样本详情 {id}', { id: detail.sampleId }) : t('样本详情')"
      body-class="vision-modal-body"
      @close="detailOpen = false"
    >
      <PageState v-if="detailLoading && !detail" :loading="true" :loading-text="t('样本详情加载中…')" />
      <div v-else-if="detailError" class="vision-alert vision-alert--error">
        <div>{{ detailError }}</div>
        <button class="btn btn-sm" type="button" @click="openDetail(detailId)">{{ t('重试') }}</button>
      </div>
      <div v-else-if="detail" class="vision-detail">
        <div class="vision-detail-meta">
          <span>{{ t('批次') }}：{{ detail.batchId || '-' }}</span>
          <span>{{ t('类型') }}：<StatusTag :tone="detail.sampleType === 'abnormal' ? 'red' : 'green'" :label="sampleTypeLabel(detail.sampleType)" /></span>
          <span>{{ t('标签') }}：{{ detail.label || '-' }}</span>
          <span>{{ t('来源') }}：{{ detail.source || '-' }}</span>
          <span>{{ t('版本') }}：{{ detail.version }}</span>
          <span>{{ t('创建时间') }}：{{ detail.createdAt || '-' }}</span>
          <span>{{ t('更新时间') }}：{{ detail.updatedAt || '-' }}</span>
          <span v-if="detail.createdBy">{{ t('创建人') }}：{{ detail.createdBy }}</span>
          <span v-if="detail.updatedBy">{{ t('更新人') }}：{{ detail.updatedBy }}</span>
          <span v-if="detail.isDeleted">{{ t('已删除') }} · {{ detail.deletedBy || '-' }} · {{ detail.deletedAt || '-' }}</span>
        </div>
        <div v-if="detail.remark" class="vision-detail-remark">{{ t('备注') }}：{{ detail.remark }}</div>
        <div class="vision-annotation-view">
          <div class="vision-detail-preview">
            <div class="vision-thumb-box vision-thumb-box--lg">
              <img
                v-if="detailImageUrl"
                :src="detailImageUrl"
                :alt="detail.filename"
                class="vision-detail-image"
                @click="lightboxOpen = true"
              />
              <div v-else-if="detailImageError" class="vision-thumb-error">
                <span>{{ t('图片加载失败') }}</span>
                <button class="btn btn-sm" type="button" @click="retryDetailImage">{{ t('重试') }}</button>
              </div>
              <span v-else class="vision-thumb-tip">{{ t('加载中…') }}</span>
              <svg
                v-if="showDetailBoxes && detailBoxes.length && detail.width && detail.height && detailImageUrl"
                class="vision-overlay"
                :viewBox="`0 0 ${detail.width} ${detail.height}`"
                preserveAspectRatio="none"
                aria-hidden="true"
              >
                <g
                  v-for="(b, idx) in detailBoxes"
                  :key="idx"
                  :class="{ 'is-highlighted': detailSelectedBox === idx }"
                  @click.stop="detailSelectedBox = idx"
                >
                  <rect
                    :x="b.box.x"
                    :y="b.box.y"
                    :width="b.box.width"
                    :height="b.box.height"
                    fill="none"
                    :stroke="labelColor(b.label, idx)"
                    :stroke-width="detailSelectedBox === idx ? 5 : 3"
                  />
                  <title>{{ boxLabel(b) }}</title>
                </g>
              </svg>
            </div>
            <div class="vision-preview-tools">
              <button class="btn btn-sm" type="button" :disabled="!detailImageUrl" @click="lightboxOpen = true">
                {{ t('查看大图') }}
              </button>
              <button class="btn btn-sm" type="button" :disabled="!detailImageUrl" @click="downloadDetailImage">
                {{ t('下载原图') }}
              </button>
              <label v-if="detailBoxes.length" class="vision-check">
                <input v-model="showDetailBoxes" type="checkbox" />
                {{ t('显示标注框') }}
              </label>
            </div>
          </div>
          <div class="vision-item-info">
            <div>{{ t('文件名') }}：{{ detail.filename }}</div>
            <div>{{ t('尺寸') }}：{{ detail.width || '?' }} × {{ detail.height || '?' }}</div>
            <div>{{ t('大小') }}：{{ formatBytes(detail.bytes) }}</div>
            <div v-if="detail.sha256" class="vision-sha">{{ t('SHA-256') }}：<span class="mono">{{ detail.sha256 }}</span></div>
            <div>{{ t('标注框数量') }}：{{ detail.boxCount || 0 }}</div>
            <div>{{ t('标签') }}：{{ detail.labels || '-' }}</div>
            <div v-if="detailBoxes.length" class="vision-box-list">
              <button
                v-for="(b, idx) in detailBoxes"
                :key="idx"
                type="button"
                class="vision-box-row"
                :class="{ active: detailSelectedBox === idx }"
                @click="detailSelectedBox = idx"
              >
                <span class="vision-box-dot" :style="{ background: labelColor(b.label, idx) }"></span>
                {{ t('框 {i}', { i: idx + 1 }) }}：{{ boxLabel(b) }}
                ({{ b.box.x }}, {{ b.box.y }}, {{ b.box.width }} × {{ b.box.height }})
              </button>
            </div>
            <div class="vision-actions">
              <button v-if="detail.hasAnnotation" class="btn btn-sm" type="button" @click="downloadAnnotation(detail)">
                {{ t('下载标注文件') }}
              </button>
              <button v-if="!detail.isDeleted && canWrite" class="btn btn-sm" type="button" @click="openEdit(detail)">
                {{ t('编辑') }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </AppModal>

    <!-- 大图预览 -->
    <AppModal :open="lightboxOpen" :title="detail ? detail.filename : t('大图预览')" body-class="vision-modal-body" @close="lightboxOpen = false">
      <div class="vision-lightbox">
        <div class="vision-lightbox__tools">
          <button class="btn btn-sm" type="button" @click="lightboxZoom = Math.max(0.5, lightboxZoom - 0.25)">−</button>
          <span>{{ Math.round(lightboxZoom * 100) }}%</span>
          <button class="btn btn-sm" type="button" @click="lightboxZoom = Math.min(4, lightboxZoom + 0.25)">+</button>
          <button class="btn btn-sm" type="button" @click="lightboxZoom = 1">{{ t('适应窗口') }}</button>
        </div>
        <div class="vision-lightbox__stage">
          <img
            v-if="detailImageUrl"
            :src="detailImageUrl"
            :alt="detail?.filename"
            :style="{ transform: `scale(${lightboxZoom})` }"
          />
        </div>
      </div>
    </AppModal>

    <!-- 编辑 -->
    <AppModal
      :open="editOpen"
      :title="editForm.sampleId ? t('编辑样本 {id}', { id: editForm.sampleId }) : t('编辑样本')"
      body-class="vision-modal-body"
      @close="requestCloseEdit"
    >
      <div class="vision-form">
        <div class="vision-form-grid">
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
          <label class="vision-field">
            <span>{{ t('标签') }}</span>
            <input v-model.trim="editForm.label" class="search-input" maxlength="128" />
          </label>
        </div>
        <label class="vision-field">
          <span>{{ t('备注') }}</span>
          <input v-model.trim="editForm.remark" class="search-input" maxlength="512" />
        </label>

        <div class="vision-edit-tabs">
          <button type="button" :class="{ active: editMode === 'visual' }" @click="setEditMode('visual')">
            {{ t('可视化标注') }}
          </button>
          <button type="button" :class="{ active: editMode === 'json' }" @click="setEditMode('json')">
            {{ t('JSON 标注') }}
          </button>
          <span class="vision-muted vision-small">{{ t('共 {n} 个标注框', { n: editBoxes.length }) }}</span>
        </div>

        <template v-if="editMode === 'visual'">
          <div v-if="!editVisualReady" class="vision-alert vision-alert--error">
            <span>{{ editImageReady ? t('缺少图片尺寸，已切换为 JSON 标注编辑') : (editImageError ? t('图片加载失败，已可切换 JSON 标注编辑') : t('图片加载中…')) }}</span>
            <button class="btn btn-sm" type="button" @click="setEditMode('json')">{{ t('切换到 JSON 标注') }}</button>
          </div>
          <div v-else class="vision-editor-layout">
            <div class="vision-editor-canvas">
              <img :src="editImageUrl" :alt="editForm.sampleId" class="vision-editor-img" draggable="false" />
              <svg
                ref="editSvg"
                class="vision-editor-svg"
                :viewBox="`0 0 ${editWidth} ${editHeight}`"
                preserveAspectRatio="none"
                @pointerdown="onEditorPointerDown"
                @pointermove="onEditorPointerMove"
                @pointerup="onEditorPointerUp"
                @pointercancel="onEditorPointerUp"
                @pointerleave="onEditorPointerUp"
              >
                <g
                  v-for="(b, idx) in editBoxes"
                  :key="idx"
                  :class="{ 'is-selected': editSelected === idx }"
                  @pointerdown.stop="startMoveBox(idx, $event)"
                >
                  <rect
                    :x="b.box.x"
                    :y="b.box.y"
                    :width="b.box.width"
                    :height="b.box.height"
                    fill="transparent"
                    :stroke="labelColor(b.label, idx)"
                    :stroke-width="editSelected === idx ? 5 : 3"
                  />
                  <text
                    :x="b.box.x + 4"
                    :y="Math.max(14, b.box.y + 14)"
                    :fill="labelColor(b.label, idx)"
                    font-size="14"
                    paint-order="stroke"
                    stroke="#fff"
                    stroke-width="3"
                  >{{ b.label }}</text>
                  <rect
                    v-if="editSelected === idx"
                    :x="b.box.x + b.box.width - 4"
                    :y="b.box.y + b.box.height - 4"
                    width="10"
                    height="10"
                    fill="#fff"
                    :stroke="labelColor(b.label, idx)"
                    stroke-width="2"
                    class="vision-resize-handle"
                    @pointerdown.stop="startResizeBox(idx, $event)"
                  />
                </g>
              </svg>
            </div>
            <div class="vision-editor-side">
              <div class="vision-editor-tools">
                <button class="btn btn-sm" type="button" @click="addEditBox">{{ t('新增标注框') }}</button>
                <button class="btn btn-sm" type="button" :disabled="editSelected < 0" @click="removeSelectedBox">{{ t('删除选中框') }}</button>
                <button class="btn btn-sm" type="button" :disabled="!editDirty" @click="resetEdit">{{ t('撤销修改') }}</button>
              </div>
              <div v-if="editSelected >= 0 && editBoxes[editSelected]" class="vision-editor-selected">
                <label class="vision-field">
                  <span>{{ t('选中框标签') }}</span>
                  <input v-model.trim="editBoxes[editSelected].label" class="search-input" :placeholder="t('如 scratches')" />
                </label>
                <div class="vision-editor-coord">
                  x={{ editBoxes[editSelected].box.x }}，y={{ editBoxes[editSelected].box.y }}，
                  w={{ editBoxes[editSelected].box.width }}，h={{ editBoxes[editSelected].box.height }}
                </div>
              </div>
              <div v-else class="vision-muted vision-small">{{ t('拖拽空白处新建标注框，拖拽已有框移动，拖动右下角调整大小。') }}</div>
            </div>
          </div>
        </template>
        <label v-else class="vision-field">
          <span>{{ t('标注 JSON（数组，可选）') }}</span>
          <textarea
            v-model="editForm.annotationJson"
            class="search-input vision-textarea"
            rows="12"
            spellcheck="false"
          ></textarea>
        </label>

        <div v-if="editError" class="vision-alert vision-alert--error">
          <div>{{ editError }}</div>
          <button v-if="editConflict" class="btn btn-sm" type="button" @click="reloadEdit">{{ t('重新加载最新数据') }}</button>
        </div>
        <div v-if="editMode === 'visual' && !editImageReady && !editImageError" class="vision-muted vision-small">
          {{ t('正在加载样本图片…') }}
        </div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="editing" @click="requestCloseEdit">{{ t('取消') }}</button>
        <button class="btn btn-primary btn-sm" type="button" :disabled="editing" @click="submitEdit">
          {{ editing ? t('保存中…') : t('保存') }}
        </button>
      </template>
    </AppModal>

    <!-- 批量操作 -->
    <AppModal :open="batchOpen" :title="batchTitle" body-class="vision-modal-body" @close="batchOpen = false">
      <div class="vision-form">
        <div class="vision-alert vision-alert--info">
          {{ t('已选择 {n} 条样本', { n: selectedIds.length }) }}
        </div>
        <template v-if="batchAction === 'update'">
          <label class="vision-check">
            <input v-model="batchFields.sampleType" type="checkbox" />
            {{ t('修改样本类型') }}
          </label>
          <select v-if="batchFields.sampleType" v-model="batchForm.sampleType" class="filter-select">
            <option value="normal">{{ t('正常样本') }}</option>
            <option value="abnormal">{{ t('异常样本') }}</option>
          </select>
          <label class="vision-check">
            <input v-model="batchFields.label" type="checkbox" />
            {{ t('修改标签') }}
          </label>
          <input v-if="batchFields.label" v-model.trim="batchForm.label" class="search-input" maxlength="128" :placeholder="t('留空表示清除标签')" />
          <label class="vision-check">
            <input v-model="batchFields.remark" type="checkbox" />
            {{ t('修改备注') }}
          </label>
          <input v-if="batchFields.remark" v-model.trim="batchForm.remark" class="search-input" maxlength="512" :placeholder="t('留空表示清除备注')" />
        </template>
        <p v-else class="vision-batch-confirm-text">{{ batchConfirmText }}</p>
        <div v-if="batchError" class="vision-alert vision-alert--error">{{ batchError }}</div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="batchBusy" @click="batchOpen = false">{{ t('取消') }}</button>
        <button class="btn btn-primary btn-sm" type="button" :disabled="batchBusy" @click="submitBatch">
          {{ batchBusy ? t('处理中…') : t('确认执行') }}
        </button>
      </template>
    </AppModal>

    <!-- 通用确认 -->
    <AppModal :open="confirmState.open" :title="confirmState.title" body-class="vision-modal-body" @close="confirmState.open = false">
      <p class="vision-confirm-text">{{ confirmState.message }}</p>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="confirmState.busy" @click="confirmState.open = false">{{ t('取消') }}</button>
        <button class="btn btn-sm btn-alarm" type="button" :disabled="confirmState.busy" @click="confirmConfirm">
          {{ confirmState.busy ? t('处理中…') : t('确认') }}
        </button>
      </template>
    </AppModal>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useLocale } from '@/i18n';
import { currentRole, hasPermission } from '@/store/auth';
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
  getVisionSampleStats,
  getVisionSampleFacets,
  batchVisionSamples,
  uploadVisionSamples,
  updateVisionSample,
  deleteVisionSample,
  restoreVisionSample,
  downloadVisionSampleAnnotation,
  downloadVisionSampleImage,
  fetchVisionSampleImage,
} from '@/api';
import { useAuthedMedia } from '@/composables/useAuthedMedia';
import {
  normalizeBoxes,
  boxLabel,
  boxesToEditor,
  editorToBoxes,
  boxesToJson,
  parseAnnotationJson,
  validateEditorBoxes,
  clampBox,
  labelColor,
  formatBytes,
  fileStem,
  parseAnnotationText,
} from './sampleUtils';

const { t } = useLocale();
const media = useAuthedMedia();

const canWrite = computed(() => hasPermission('vision:write') || hasPermission('business:write'));
const canPurge = computed(() => {
  if (!canWrite.value) return false;
  try { return ['sysadmin', 'admin'].includes(currentRole()); } catch { return false; }
});

const meta = ref({ limits: {} });
const limits = computed(() => meta.value.limits || {});
const acceptImages = computed(() => (limits.value.allowedImageExts || []).map((e) => '.' + e).join(','));
const acceptAnnotations = computed(() => (limits.value.allowedAnnotationExts || []).map((e) => '.' + e).join(','));

const stats = ref({
  total: 0, active: 0, deleted: 0, normal: 0, abnormal: 0,
  annotated: 0, unannotated: 0, batches: 0, topLabels: [],
});
const facets = reactive({ batches: [], labels: [] });
const kpiCards = computed(() => [
  { key: 'total', label: t('全部样本'), value: stats.value.total, tone: 'primary', hint: t('批次 {n}', { n: stats.value.batches || 0 }) },
  { key: 'normal', label: t('正常样本'), value: stats.value.normal, tone: 'success' },
  { key: 'abnormal', label: t('异常样本'), value: stats.value.abnormal, tone: 'danger' },
  { key: 'annotated', label: t('已标注 / 未标注'), value: `${stats.value.annotated} / ${stats.value.unannotated}`, tone: 'warning' },
  { key: 'deleted', label: t('已删除'), value: stats.value.deleted, tone: 'muted' },
]);

const samples = ref([]);
const total = ref(0);
const page = ref(1);
const pageSize = ref(20);
const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)));
const loading = ref(false);
const listError = ref('');
const busyId = ref('');
const selectedIds = ref([]);
const selectedSet = computed(() => new Set(selectedIds.value));
const pageIds = computed(() => samples.value.map((row) => row.sampleId));
const allSelected = computed(() => pageIds.value.length > 0 && pageIds.value.every((id) => selectedSet.value.has(id)));
const someSelected = computed(() => selectedIds.value.length > 0 && !allSelected.value);

const draftFilters = reactive({
  sample_type: '', label: '', batch_id: '', keyword: '', start: '', end: '', deleted: 'active',
});
const appliedFilters = ref({ ...draftFilters });
let requestSeq = 0;
const feedback = ref({ type: '', text: '' });
let feedbackTimer = null;

const labelOptions = computed(() => {
  const set = new Set(facets.labels.map((x) => x.value).filter(Boolean));
  for (const v of [draftFilters.label, appliedFilters.value.label]) if (v) set.add(v);
  return Array.from(set);
});
const batchOptions = computed(() => {
  const set = new Set(facets.batches.map((x) => x.value).filter(Boolean));
  for (const v of [draftFilters.batch_id, appliedFilters.value.batch_id]) if (v) set.add(v);
  return Array.from(set);
});
const activeChips = computed(() => {
  const f = appliedFilters.value;
  const out = [];
  if (f.sample_type) out.push({ key: 'sample_type', label: t('类型'), value: sampleTypeLabel(f.sample_type) });
  if (f.label) out.push({ key: 'label', label: t('标签'), value: f.label });
  if (f.batch_id) out.push({ key: 'batch_id', label: t('批次'), value: f.batch_id });
  if (f.keyword) out.push({ key: 'keyword', label: t('关键词'), value: f.keyword });
  if (f.start) out.push({ key: 'start', label: t('开始日期'), value: f.start });
  if (f.end) out.push({ key: 'end', label: t('结束日期'), value: f.end });
  if (f.deleted && f.deleted !== 'active') {
    out.push({ key: 'deleted', label: t('状态'), value: f.deleted === 'deleted' ? t('仅已删除') : t('全部（含已删除）') });
  }
  return out;
});

function sampleTypeLabel(type) {
  return type === 'abnormal' ? t('异常样本') : t('正常样本');
}

function setFeedback(text, type = 'info') {
  feedback.value = { type, text: text || '' };
  if (feedbackTimer) clearTimeout(feedbackTimer);
  if (text) feedbackTimer = setTimeout(() => { feedback.value = { type: '', text: '' }; }, 6000);
}
function clearFeedback() {
  feedback.value = { type: '', text: '' };
  if (feedbackTimer) clearTimeout(feedbackTimer);
}

function sampleMediaKey(id) {
  return 'sample:' + String(id || '');
}
function ensureSampleImage(id, { force = false } = {}) {
  const sid = String(id || '').trim();
  if (!sid) return Promise.resolve('');
  return media.load(sampleMediaKey(sid), () => fetchVisionSampleImage(sid), { force });
}
function sampleImageUrl(id) {
  return media.url(sampleMediaKey(id));
}
function sampleImageError(id) {
  return media.error(sampleMediaKey(id));
}
function retrySampleImage(id) {
  ensureSampleImage(id, { force: true });
}

async function loadMeta() {
  try {
    meta.value = await getVisionMeta();
  } catch (e) {
    setFeedback(t('视觉检测配置加载失败：{msg}', { msg: e.message || e }), 'error');
  }
}
async function loadStats() {
  try {
    const data = await getVisionSampleStats();
    stats.value = { ...stats.value, ...(data || {}) };
  } catch {
    /* KPI 加载失败不阻断样本列表 */
  }
}
async function loadFacets() {
  try {
    const data = await getVisionSampleFacets();
    facets.batches = Array.isArray(data?.batches) ? data.batches : [];
    facets.labels = Array.isArray(data?.labels) ? data.labels : [];
  } catch {
    /* 筛选选项失败时仍允许手动/默认筛选 */
  }
}

function applyFilters() {
  appliedFilters.value = { ...draftFilters };
  page.value = 1;
  selectedIds.value = [];
  loadSamples();
}
function resetFilters() {
  Object.assign(draftFilters, {
    sample_type: '', label: '', batch_id: '', keyword: '', start: '', end: '', deleted: 'active',
  });
  appliedFilters.value = { ...draftFilters };
  page.value = 1;
  selectedIds.value = [];
  loadSamples();
}
function removeFilter(key) {
  const defaultValue = key === 'deleted' ? 'active' : '';
  draftFilters[key] = defaultValue;
  appliedFilters.value = { ...appliedFilters.value, [key]: defaultValue };
  page.value = 1;
  selectedIds.value = [];
  loadSamples();
}
function onPageChange(p) {
  page.value = p;
  selectedIds.value = [];
  loadSamples();
}
function changePageSize() {
  page.value = 1;
  selectedIds.value = [];
  loadSamples();
}

async function loadSamples() {
  const seq = ++requestSeq;
  loading.value = true;
  listError.value = '';
  try {
    const data = await getVisionSamples({
      ...appliedFilters.value,
      page: page.value,
      page_size: pageSize.value,
    });
    if (seq !== requestSeq) return;
    samples.value = Array.isArray(data) ? data : [];
    const m = pageMeta(data);
    total.value = Number(m?.total ?? samples.value.length);
    const maxPage = Math.max(1, Math.ceil(total.value / pageSize.value));
    if (page.value > maxPage) {
      page.value = maxPage;
      return loadSamples();
    }
    const validIds = new Set(pageIds.value);
    selectedIds.value = selectedIds.value.filter((id) => validIds.has(id));
    for (const row of samples.value) ensureSampleImage(row.sampleId);
  } catch (e) {
    if (seq !== requestSeq) return;
    listError.value = e.message || String(e);
  } finally {
    if (seq === requestSeq) loading.value = false;
  }
}

async function refreshAll() {
  clearFeedback();
  await Promise.all([loadStats(), loadFacets(), loadSamples()]);
}

onMounted(async () => {
  await loadMeta();
  await Promise.all([loadStats(), loadFacets(), loadSamples()]);
});
onBeforeUnmount(() => {
  for (const item of uploadImages.value) revokePreview(item.previewUrl);
  if (feedbackTimer) clearTimeout(feedbackTimer);
});

function toggleSelect(id) {
  if (selectedSet.value.has(id)) selectedIds.value = selectedIds.value.filter((x) => x !== id);
  else selectedIds.value = [...selectedIds.value, id];
}
function toggleAll() {
  if (allSelected.value) {
    const pageSet = new Set(pageIds.value);
    selectedIds.value = selectedIds.value.filter((id) => !pageSet.has(id));
  } else {
    selectedIds.value = Array.from(new Set([...selectedIds.value, ...pageIds.value]));
  }
}

/* ---------------- 上传 ---------------- */
const uploadOpen = ref(false);
const uploadImages = ref([]);
const uploadAnnotations = ref([]);
const uploadForm = reactive({ sampleType: 'normal', label: '', remark: '', batchId: '' });
const uploading = ref(false);
const uploadProgress = ref(0);
const uploadDragging = ref(false);
const annotationDragging = ref(false);
const imageInput = ref(null);
const annotationInput = ref(null);
const uploadErrors = ref([]);
const uploadResult = ref(null);
const uploadResultTab = ref('accepted');
let uploadKeySeq = 0;

function revokePreview(url) {
  if (url) { try { URL.revokeObjectURL(url); } catch { /* 忽略 */ } }
}
function resetUploadSelection() {
  for (const item of uploadImages.value) revokePreview(item.previewUrl);
  uploadImages.value = [];
  uploadAnnotations.value = [];
  uploadErrors.value = [];
  uploadProgress.value = 0;
  uploadResult.value = null;
}
function openUpload() {
  resetUploadSelection();
  uploadForm.sampleType = 'normal';
  uploadForm.label = '';
  uploadForm.remark = '';
  uploadForm.batchId = '';
  uploadOpen.value = true;
}
function closeUpload() {
  if (uploading.value) return;
  uploadOpen.value = false;
  resetUploadSelection();
}
function addImageFiles(files) {
  const incoming = Array.from(files || []).filter((f) => f && typeof f.name === 'string');
  const existing = new Set(uploadImages.value.map((x) => `${x.name}:${x.size}:${x.file.lastModified}`));
  for (const file of incoming) {
    const key = `${file.name}:${file.size}:${file.lastModified}`;
    if (existing.has(key)) continue;
    existing.add(key);
    let previewUrl = '';
    try { previewUrl = URL.createObjectURL(file); } catch { previewUrl = ''; }
    uploadImages.value.push({
      key: 'up' + (++uploadKeySeq), file, name: file.name, size: file.size, previewUrl,
    });
  }
}
function addAnnotationFiles(files) {
  const incoming = Array.from(files || []).filter((f) => f && typeof f.name === 'string');
  const existing = new Set(uploadAnnotations.value.map((x) => `${x.name}:${x.size}`));
  for (const file of incoming) {
    const key = `${file.name}:${file.size}`;
    if (existing.has(key)) continue;
    existing.add(key);
    const item = reactive({
      key: 'an' + (++uploadKeySeq), file, name: file.name, size: file.size,
      status: 'checking', boxCount: 0, labels: '', error: '',
    });
    uploadAnnotations.value.push(item);
    (async () => {
      try {
        const text = await file.text();
        const res = await parseAnnotationText(text, file.name);
        if (res.error) {
          item.status = 'error';
          item.error = res.error;
        } else {
          item.status = 'ok';
          item.boxCount = res.boxes.length;
          item.labels = Array.from(new Set(res.boxes.map((b) => b.label).filter(Boolean))).join(', ');
        }
      } catch (e) {
        item.status = 'error';
        item.error = e.message || String(e);
      }
    })();
  }
}
function onPickUploadImages(ev) {
  addImageFiles(ev.target.files);
  ev.target.value = '';
}
function onPickUploadAnnotations(ev) {
  addAnnotationFiles(ev.target.files);
  ev.target.value = '';
}
function onDropImages(ev) {
  uploadDragging.value = false;
  addImageFiles(ev.dataTransfer?.files);
}
function onDropAnnotations(ev) {
  annotationDragging.value = false;
  addAnnotationFiles(ev.dataTransfer?.files);
}
function removeUploadImage(idx) {
  const item = uploadImages.value[idx];
  if (item) revokePreview(item.previewUrl);
  uploadImages.value.splice(idx, 1);
}
function removeUploadAnnotation(idx) {
  uploadAnnotations.value.splice(idx, 1);
}
function pairedAnnotation(imageItem) {
  const stem = fileStem(imageItem.name);
  return uploadAnnotations.value.find((a) => fileStem(a.name) === stem) || null;
}
function isAnnotationMatched(annotationItem) {
  const stem = fileStem(annotationItem.name);
  return uploadImages.value.some((img) => fileStem(img.name) === stem);
}

function validateUpload() {
  const errors = [];
  if (!uploadForm.sampleType) errors.push(t('请选择样本类型'));
  if (!uploadImages.value.length) errors.push(t('请选择样本图片'));
  const maxFiles = Number(limits.value.maxSampleFiles || 200);
  if (uploadImages.value.length > maxFiles) errors.push(t('单次最多上传 {n} 张图片', { n: maxFiles }));
  const allowedImg = (limits.value.allowedImageExts || []).map((x) => String(x).toLowerCase());
  const maxMb = Number(limits.value.maxImageMb || 10);
  for (const item of uploadImages.value) {
    const ext = String(item.name || '').split('.').pop().toLowerCase();
    if (allowedImg.length && !allowedImg.includes(ext)) errors.push(t('不支持的图片格式：{name}', { name: item.name }));
    if (item.size > maxMb * 1024 * 1024) errors.push(t('图片 {name} 超过 {n} MB 限制', { name: item.name, n: maxMb }));
  }
  const allowedAnn = (limits.value.allowedAnnotationExts || []).map((x) => String(x).toLowerCase());
  const maxAnnMb = Number(limits.value.maxAnnotationMb || 2);
  for (const item of uploadAnnotations.value) {
    const ext = String(item.name || '').split('.').pop().toLowerCase();
    if (allowedAnn.length && !allowedAnn.includes(ext)) errors.push(t('不支持的标注格式：{name}', { name: item.name }));
    if (item.size > maxAnnMb * 1024 * 1024) errors.push(t('标注 {name} 超过 {n} MB 限制', { name: item.name, n: maxAnnMb }));
    if (item.status === 'error') errors.push(t('标注 {name} 解析失败：{msg}', { name: item.name, msg: item.error }));
  }
  return errors;
}

async function submitUpload() {
  uploadErrors.value = validateUpload();
  uploadResult.value = null;
  if (uploadErrors.value.length) return;
  const fd = new FormData();
  for (const item of uploadImages.value) fd.append('images', item.file, item.name);
  for (const item of uploadAnnotations.value) fd.append('annotations', item.file, item.name);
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
    uploadResultTab.value = (data?.accepted || 0) > 0 ? 'accepted' : ((data?.rejected?.length || 0) > 0 ? 'rejected' : 'duplicated');
    uploadProgress.value = 1;
    for (const item of uploadImages.value) revokePreview(item.previewUrl);
    uploadImages.value = [];
    uploadAnnotations.value = [];
    page.value = 1;
    await Promise.all([loadSamples(), loadStats(), loadFacets()]);
  } catch (e) {
    uploadProgress.value = 0;
    uploadErrors.value = [e.message || String(e)];
  } finally {
    uploading.value = false;
  }
}
function viewUploadedSamples() {
  uploadOpen.value = false;
  resetUploadSelection();
  page.value = 1;
  refreshAll();
}

/* ---------------- 详情 ---------------- */
const detailOpen = ref(false);
const detailLoading = ref(false);
const detailError = ref('');
const detail = ref(null);
const detailId = ref('');
const detailSelectedBox = ref(-1);
const showDetailBoxes = ref(true);
const lightboxOpen = ref(false);
const lightboxZoom = ref(1);
let detailSeq = 0;
const detailBoxes = computed(() => boxesToEditor(detail.value?.annotation));
const detailImageUrl = computed(() => (detail.value ? sampleImageUrl(detail.value.sampleId) : ''));
const detailImageError = computed(() => (detail.value ? sampleImageError(detail.value.sampleId) : ''));

async function openDetail(sampleId) {
  const seq = ++detailSeq;
  detailId.value = sampleId;
  detail.value = null;
  detailError.value = '';
  detailSelectedBox.value = -1;
  detailLoading.value = true;
  detailOpen.value = true;
  try {
    const data = await getVisionSample(sampleId);
    if (seq !== detailSeq) return;
    detail.value = data;
    detailLoading.value = false;
    ensureSampleImage(sampleId);
  } catch (e) {
    if (seq !== detailSeq) return;
    detailError.value = e.message || String(e);
  } finally {
    if (seq === detailSeq) detailLoading.value = false;
  }
}
function retryDetailImage() {
  if (detail.value) ensureSampleImage(detail.value.sampleId, { force: true });
}
async function downloadAnnotation(row) {
  try {
    await downloadVisionSampleAnnotation(row.sampleId, `${row.sampleId}.xml`);
  } catch (e) {
    setFeedback(t('下载标注失败：{msg}', { msg: e.message || e }), 'error');
  }
}
async function downloadDetailImage() {
  if (!detail.value) return;
  try {
    await downloadVisionSampleImage(detail.value.sampleId, detail.value.filename || `${detail.value.sampleId}.img`);
  } catch (e) {
    setFeedback(t('下载图片失败：{msg}', { msg: e.message || e }), 'error');
  }
}

/* ---------------- 编辑 / 可视化标注 ---------------- */
const editOpen = ref(false);
const editError = ref('');
const editConflict = ref(false);
const editing = ref(false);
const editMode = ref('visual');
const editBoxes = ref([]);
const editSelected = ref(-1);
const editWidth = ref(0);
const editHeight = ref(0);
const editSvg = ref(null);
const editOriginalBoxes = ref([]);
const editOriginalForm = ref({ sampleType: 'normal', label: '', remark: '' });
const editSnapshot = ref('');
const editImageError = computed(() => (editForm.sampleId ? sampleImageError(editForm.sampleId) : ''));
const editImageUrl = computed(() => (editForm.sampleId ? sampleImageUrl(editForm.sampleId) : ''));
const editImageReady = computed(() => Boolean(editWidth.value && editHeight.value));
const editVisualReady = computed(() => Boolean(editImageReady.value && editImageUrl.value));
const editForm = reactive({
  sampleId: '', version: 1, sampleType: 'normal', label: '', remark: '', annotationJson: '[]',
});
const editDirty = computed(() => snapshotEdit() !== editSnapshot.value);
let dragState = null;

function cloneBoxes(boxes) {
  return (boxes || []).map((b) => ({
    label: b.label || 'defect',
    ...(b.score != null ? { score: b.score } : {}),
    box: { ...b.box },
  }));
}
function snapshotEdit() {
  return JSON.stringify({
    sampleType: editForm.sampleType,
    label: editForm.label,
    remark: editForm.remark,
    boxes: editBoxes.value,
  });
}

async function openEdit(row) {
  editError.value = '';
  editConflict.value = false;
  editSelected.value = -1;
  let data = row;
  try {
    data = await getVisionSample(row.sampleId);
  } catch {
    data = row;
  }
  editForm.sampleId = data.sampleId;
  editForm.version = data.version || 1;
  editForm.sampleType = data.sampleType || 'normal';
  editForm.label = data.label || '';
  editForm.remark = data.remark || '';
  editWidth.value = Number(data.width) || 0;
  editHeight.value = Number(data.height) || 0;
  const boxes = boxesToEditor(data.annotation ?? data.annotationJson);
  editBoxes.value = boxes;
  editOriginalBoxes.value = cloneBoxes(boxes);
  editOriginalForm.value = {
    sampleType: editForm.sampleType, label: editForm.label, remark: editForm.remark,
  };
  editForm.annotationJson = boxesToJson(boxes);
  editSnapshot.value = snapshotEdit();
  editMode.value = editImageReady.value && data.width && data.height ? 'visual' : 'json';
  editOpen.value = true;
  ensureSampleImage(data.sampleId);
}

function setEditMode(mode) {
  if (mode === editMode.value) return;
  if (mode === 'json') {
    editForm.annotationJson = boxesToJson(editBoxes.value);
    editMode.value = 'json';
  } else {
    const parsed = parseAnnotationJson(editForm.annotationJson);
    if (parsed.error) {
      editError.value = parsed.error;
      return;
    }
    editBoxes.value = parsed.boxes;
    editSelected.value = -1;
    editError.value = '';
    editMode.value = 'visual';
  }
}

function pointInImage(ev) {
  const el = editSvg.value;
  if (!el) return { x: 0, y: 0 };
  const rect = el.getBoundingClientRect();
  const x = rect.width ? ((ev.clientX - rect.left) / rect.width) * editWidth.value : 0;
  const y = rect.height ? ((ev.clientY - rect.top) / rect.height) * editHeight.value : 0;
  return { x: Math.max(0, Math.min(editWidth.value, x)), y: Math.max(0, Math.min(editHeight.value, y)) };
}
function onEditorPointerDown(ev) {
  if (editMode.value !== 'visual' || !editVisualReady.value) return;
  if (ev.target !== editSvg.value) return;
  const p = pointInImage(ev);
  const label = (editForm.label || 'defect').trim() || 'defect';
  const box = { label, box: clampBox({ x: p.x, y: p.y, width: 2, height: 2 }, editWidth.value, editHeight.value) };
  editBoxes.value = [...editBoxes.value, box];
  editSelected.value = editBoxes.value.length - 1;
  dragState = { mode: 'draw', index: editSelected.value, startX: p.x, startY: p.y };
}
function startMoveBox(idx, ev) {
  if (ev.button !== undefined && ev.button !== 0) return;
  const p = pointInImage(ev);
  const b = editBoxes.value[idx];
  if (!b) return;
  editSelected.value = idx;
  dragState = { mode: 'move', index: idx, startX: p.x, startY: p.y, origin: { ...b.box } };
}
function startResizeBox(idx, ev) {
  const p = pointInImage(ev);
  const b = editBoxes.value[idx];
  if (!b) return;
  editSelected.value = idx;
  dragState = { mode: 'resize', index: idx, startX: p.x, startY: p.y, origin: { ...b.box } };
}
function onEditorPointerMove(ev) {
  if (!dragState) return;
  const p = pointInImage(ev);
  const b = editBoxes.value[dragState.index];
  if (!b) return;
  if (dragState.mode === 'draw') {
    const x = Math.min(dragState.startX, p.x);
    const y = Math.min(dragState.startY, p.y);
    b.box = clampBox({
      x, y,
      width: Math.max(1, Math.abs(p.x - dragState.startX)),
      height: Math.max(1, Math.abs(p.y - dragState.startY)),
    }, editWidth.value, editHeight.value);
  } else if (dragState.mode === 'move') {
    const dx = p.x - dragState.startX;
    const dy = p.y - dragState.startY;
    b.box = clampBox({
      ...dragState.origin,
      x: dragState.origin.x + dx,
      y: dragState.origin.y + dy,
    }, editWidth.value, editHeight.value);
  } else if (dragState.mode === 'resize') {
    b.box = clampBox({
      ...dragState.origin,
      width: Math.max(1, p.x - dragState.origin.x),
      height: Math.max(1, p.y - dragState.origin.y),
    }, editWidth.value, editHeight.value);
  }
}
function onEditorPointerUp() {
  if (!dragState) return;
  const current = dragState;
  dragState = null;
  if (current.mode === 'draw') {
    const b = editBoxes.value[current.index];
    if (b && (b.box.width < 4 || b.box.height < 4)) {
      editBoxes.value.splice(current.index, 1);
      editSelected.value = -1;
    }
  }
}
function addEditBox() {
  if (!editVisualReady.value) {
    setEditMode('json');
    return;
  }
  const w = Math.max(20, Math.round(editWidth.value * 0.25));
  const h = Math.max(20, Math.round(editHeight.value * 0.25));
  const x = Math.max(0, Math.round((editWidth.value - w) / 2));
  const y = Math.max(0, Math.round((editHeight.value - h) / 2));
  const item = { label: (editForm.label || 'defect').trim() || 'defect', box: clampBox({ x, y, width: w, height: h }, editWidth.value, editHeight.value) };
  editBoxes.value = [...editBoxes.value, item];
  editSelected.value = editBoxes.value.length - 1;
}
function removeSelectedBox() {
  if (editSelected.value < 0) return;
  editBoxes.value.splice(editSelected.value, 1);
  editSelected.value = -1;
}
function resetEdit() {
  editForm.sampleType = editOriginalForm.value.sampleType;
  editForm.label = editOriginalForm.value.label;
  editForm.remark = editOriginalForm.value.remark;
  editBoxes.value = cloneBoxes(editOriginalBoxes.value);
  editForm.annotationJson = boxesToJson(editBoxes.value);
  editSelected.value = -1;
  editError.value = '';
  editConflict.value = false;
}

const confirmState = reactive({ open: false, title: '', message: '', busy: false, action: null });
function askConfirm(title, message, action) {
  confirmState.open = true;
  confirmState.title = title;
  confirmState.message = message;
  confirmState.action = action;
}
async function confirmConfirm() {
  if (confirmState.busy) return;
  const action = confirmState.action;
  confirmState.busy = true;
  try {
    await action?.();
    confirmState.open = false;
  } finally {
    confirmState.busy = false;
  }
}

function requestCloseEdit() {
  if (editing.value) return;
  if (!editDirty.value) {
    editOpen.value = false;
    return;
  }
  askConfirm(t('放弃未保存的修改？'), t('当前编辑内容尚未保存，关闭后将丢失。'), () => {
    editOpen.value = false;
  });
}

async function submitEdit() {
  editError.value = '';
  editConflict.value = false;
  let boxes;
  if (editMode.value === 'json') {
    const parsed = parseAnnotationJson(editForm.annotationJson);
    if (parsed.error) {
      editError.value = parsed.error;
      return;
    }
    boxes = parsed.boxes;
  } else {
    boxes = cloneBoxes(editBoxes.value);
  }
  const validation = validateEditorBoxes(boxes, editWidth.value, editHeight.value);
  if (validation) {
    editError.value = validation;
    return;
  }
  editing.value = true;
  try {
    const updated = await updateVisionSample(editForm.sampleId, {
      version: editForm.version,
      sampleType: editForm.sampleType,
      label: editForm.label,
      remark: editForm.remark,
      annotationJson: editorToBoxes(boxes),
    });
    if (detail.value && detail.value.sampleId === updated.sampleId) detail.value = updated;
    editOpen.value = false;
    setFeedback(t('样本已保存'), 'success');
    await Promise.all([loadSamples(), loadStats(), loadFacets()]);
  } catch (e) {
    editError.value = e.message || String(e);
    editConflict.value = Number(e?.status) === 409;
  } finally {
    editing.value = false;
  }
}
async function reloadEdit() {
  if (!editForm.sampleId) return;
  try {
    const row = await getVisionSample(editForm.sampleId);
    editForm.version = row.version || 1;
    editForm.sampleType = row.sampleType || 'normal';
    editForm.label = row.label || '';
    editForm.remark = row.remark || '';
    const boxes = boxesToEditor(row.annotation ?? row.annotationJson);
    editBoxes.value = boxes;
    editOriginalBoxes.value = cloneBoxes(boxes);
    editForm.annotationJson = boxesToJson(boxes);
    editSnapshot.value = snapshotEdit();
    editError.value = '';
    editConflict.value = false;
    editOpen.value = false;
    setFeedback(t('已加载最新数据'), 'info');
    await openEdit(row);
  } catch (e) {
    editError.value = e.message || String(e);
  }
}

/* ---------------- 单条/批量操作 ---------------- */
function askDelete(row) {
  askConfirm(t('确认删除样本 {id}？', { id: row.sampleId }), t('删除后可在“仅已删除/全部”中恢复。'), () => doDelete(row));
}
async function doDelete(row) {
  busyId.value = row.sampleId;
  try {
    await deleteVisionSample(row.sampleId, false);
    setFeedback(t('样本已删除'), 'success');
    await Promise.all([loadSamples(), loadStats(), loadFacets()]);
  } catch (e) {
    setFeedback(e.message || String(e), 'error');
  } finally {
    busyId.value = '';
  }
}
async function doRestore(row) {
  busyId.value = row.sampleId;
  try {
    await restoreVisionSample(row.sampleId);
    setFeedback(t('样本已恢复'), 'success');
    await Promise.all([loadSamples(), loadStats(), loadFacets()]);
  } catch (e) {
    setFeedback(e.message || String(e), 'error');
  } finally {
    busyId.value = '';
  }
}
function askPurge(row) {
  askConfirm(t('确认彻底删除样本 {id}？该操作不可恢复。', { id: row.sampleId }), t('彻底删除后图片和标注文件将无法恢复。'), () => doPurge(row));
}
async function doPurge(row) {
  busyId.value = row.sampleId;
  try {
    await deleteVisionSample(row.sampleId, true);
    setFeedback(t('样本已彻底删除'), 'success');
    await Promise.all([loadSamples(), loadStats(), loadFacets()]);
  } catch (e) {
    setFeedback(e.message || String(e), 'error');
  } finally {
    busyId.value = '';
  }
}

const batchOpen = ref(false);
const batchAction = ref('delete');
const batchBusy = ref(false);
const batchError = ref('');
const batchFields = reactive({ sampleType: false, label: false, remark: false });
const batchForm = reactive({ sampleType: 'normal', label: '', remark: '' });
const batchTitle = computed(() => {
  if (batchAction.value === 'delete') return t('批量删除样本');
  if (batchAction.value === 'restore') return t('批量恢复样本');
  return t('批量修改样本');
});
const batchConfirmText = computed(() => (
  batchAction.value === 'delete'
    ? t('确认将选中的 {n} 条样本标记为已删除？', { n: selectedIds.value.length })
    : t('确认恢复选中的 {n} 条样本？', { n: selectedIds.value.length })
));
function openBatch(action) {
  if (!selectedIds.value.length) return;
  batchAction.value = action;
  batchError.value = '';
  batchFields.sampleType = false;
  batchFields.label = false;
  batchFields.remark = false;
  const first = samples.value.find((r) => selectedSet.value.has(r.sampleId));
  batchForm.sampleType = first?.sampleType || 'normal';
  batchForm.label = '';
  batchForm.remark = '';
  batchOpen.value = true;
}
async function submitBatch() {
  batchError.value = '';
  const payload = { action: batchAction.value, sampleIds: [...selectedIds.value] };
  if (batchAction.value === 'update') {
    if (!batchFields.sampleType && !batchFields.label && !batchFields.remark) {
      batchError.value = t('请至少勾选一个要修改的字段');
      return;
    }
    if (batchFields.sampleType) payload.sampleType = batchForm.sampleType;
    if (batchFields.label) payload.label = batchForm.label;
    if (batchFields.remark) payload.remark = batchForm.remark;
  }
  batchBusy.value = true;
  try {
    const data = await batchVisionSamples(payload);
    const parts = [t('已更新 {n}', { n: data?.updated || 0 })];
    if (data?.skipped) parts.push(t('跳过 {n}', { n: data.skipped }));
    if (data?.conflicts?.length) parts.push(t('冲突 {n}', { n: data.conflicts.length }));
    if (data?.notFound?.length) parts.push(t('不存在 {n}', { n: data.notFound.length }));
    if (data?.failed?.length) parts.push(t('失败 {n}', { n: data.failed.length }));
    setFeedback(parts.join('，'), (data?.failed?.length || 0) ? 'error' : 'success');
    batchOpen.value = false;
    selectedIds.value = [];
    await Promise.all([loadSamples(), loadStats(), loadFacets()]);
  } catch (e) {
    batchError.value = e.message || String(e);
  } finally {
    batchBusy.value = false;
  }
}
</script>

<style scoped>
.vision-page { display: grid; gap: 14px; }
.vision-kpi-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }
.vision-kpi {
  display: grid; gap: 4px; padding: 12px 14px; border: 1px solid var(--c-line);
  border-radius: var(--r-card); background: var(--c-surface, #fff);
}
.vision-kpi__label { font-size: var(--fs-aux); color: var(--c-text-3); }
.vision-kpi__value { font-family: var(--font-num); font-size: 22px; color: var(--c-text-1); line-height: 1.2; }
.vision-kpi__hint { font-size: var(--fs-aux); color: var(--c-text-3); }
.vision-kpi--primary .vision-kpi__value { color: var(--c-primary); }
.vision-kpi--success .vision-kpi__value { color: var(--c-success); }
.vision-kpi--danger .vision-kpi__value { color: var(--c-danger); }
.vision-kpi--warning .vision-kpi__value { color: var(--c-warning); }
.vision-kpi--muted .vision-kpi__value { color: var(--c-text-3); }
.vision-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.vision-head-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.vision-sub { color: var(--c-text-2); font-size: var(--fs-body); margin-bottom: 12px; }
.vision-feedback {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 9px 12px; border-radius: var(--r-small); font-size: var(--fs-body); margin-bottom: 10px;
}
.vision-feedback--success { background: rgba(27, 168, 110, 0.1); color: var(--c-success); border: 1px solid rgba(27, 168, 110, 0.3); }
.vision-feedback--error { background: rgba(204, 0, 12, 0.08); color: var(--c-danger); border: 1px solid rgba(204, 0, 12, 0.25); }
.vision-feedback--info { background: var(--c-primary-05); color: var(--c-text-1); border: 1px solid var(--c-line); }
.vision-feedback__close { border: 0; background: transparent; color: inherit; font-size: 18px; cursor: pointer; line-height: 1; }
.vision-filter-keyword { min-width: 220px; }
.vision-chips { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 10px 0 2px; font-size: 12px; }
.vision-chips__label { color: var(--c-text-3); }
.vision-filter-chip {
  display: inline-flex; align-items: center; gap: 5px; border: 1px solid var(--c-line);
  background: var(--c-primary-05); color: var(--c-text-1); border-radius: 12px;
  padding: 3px 9px; font-size: 12px; cursor: pointer;
}
.vision-filter-chip:hover { border-color: var(--c-primary); }
.vision-batch-bar {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 10px; margin-top: 10px; padding: 9px 12px; border-radius: var(--r-small);
  background: var(--c-primary-05); border: 1px solid var(--c-line); font-size: 13px;
}
.vision-batch-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.vision-list-shell { position: relative; }
.vision-list-loading {
  position: absolute; inset: 0; z-index: 2; display: flex; align-items: center; justify-content: center;
  background: rgba(255, 255, 255, 0.64); color: var(--c-text-2); font-size: 13px; border-radius: var(--r-small);
}
.vision-table-wrap { overflow-x: auto; margin-top: 10px; }
.vision-col-check { width: 34px; text-align: center; }
.vision-thumb {
  display: inline-flex; padding: 0; border: 0; background: transparent; cursor: pointer;
  border-radius: var(--r-small); overflow: hidden;
}
.vision-list-thumb {
  width: 64px; height: 48px; object-fit: cover; display: flex; align-items: center; justify-content: center;
  border-radius: var(--r-small); background: var(--c-primary-05); font-size: 10px; color: var(--c-text-3);
  text-align: center; line-height: 1.2; border: 1px solid var(--c-line);
}
.vision-list-thumb--empty, .vision-list-thumb--error { width: 64px; height: 48px; }
.vision-list-thumb--error { color: var(--c-danger); cursor: pointer; }
.vision-filename { font-size: 12px; color: var(--c-text-2); max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.vision-tag-stack { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
.vision-label-chip {
  display: inline-flex; padding: 2px 7px; border-radius: 10px; background: var(--c-primary-05);
  color: var(--c-text-1); font-size: 12px; max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.vision-box-count { font-family: var(--font-num); font-weight: 600; color: var(--c-text-1); }
.vision-labels { color: var(--c-text-2); font-size: 12px; display: block; max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.vision-muted { color: var(--c-text-3); }
.vision-small { font-size: 12px; }
.is-deleted-row { opacity: 0.64; }
.is-selected-row { background: var(--c-primary-05); }
.vision-row-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.link-btn { border: 0; background: transparent; color: var(--c-primary); cursor: pointer; padding: 2px 4px; border-radius: var(--r-small); font: inherit; font-weight: var(--fw-medium); text-decoration: underline; text-underline-offset: 2px; }
.link-btn:hover { background: var(--c-primary-05); color: var(--c-text-1); }
.vision-pager-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.vision-page-size { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--c-text-2); }
.vision-page-size .filter-select { width: auto; min-width: 68px; }
.vision-form { display: grid; gap: 12px; }
.vision-form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.vision-field { display: grid; gap: 4px; font-size: 12px; color: var(--c-text-2); }
.vision-field .search-input, .vision-field .filter-select { width: 100%; box-sizing: border-box; }
.vision-radio-row { display: flex; flex-wrap: wrap; gap: 16px; }
.vision-radio { display: inline-flex; align-items: center; gap: 5px; color: var(--c-text-1); }
.vision-check { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: var(--c-text-2); white-space: nowrap; }
.vision-textarea { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; resize: vertical; width: 100%; box-sizing: border-box; }
.vision-hidden-input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.vision-upload-grid { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr); gap: 14px; }
.vision-upload-panel { display: grid; gap: 8px; align-content: start; }
.vision-upload-title { font-size: 12px; color: var(--c-text-2); }
.vision-dropzone {
  display: grid; gap: 4px; padding: 14px; border: 1px dashed var(--c-primary); border-radius: var(--r-card);
  background: var(--c-primary-05); cursor: pointer; font-size: 12px; color: var(--c-text-2);
}
.vision-dropzone strong { color: var(--c-primary); font-size: 13px; }
.vision-dropzone.is-dragging { background: var(--c-primary-10, rgba(82, 119, 158, 0.16)); border-style: solid; }
.vision-dropzone--sm { padding: 10px; }
.vision-upload-grid-list { display: grid; gap: 8px; max-height: 230px; overflow: auto; }
.vision-upload-card {
  display: grid; grid-template-columns: 58px minmax(0, 1fr) auto; gap: 8px; align-items: center;
  padding: 7px; border: 1px solid var(--c-line); border-radius: var(--r-small);
}
.vision-upload-card__thumb {
  width: 58px; height: 46px; border-radius: var(--r-small); background: var(--c-primary-05);
  display: flex; align-items: center; justify-content: center; overflow: hidden; font-size: 10px; color: var(--c-text-3);
}
.vision-upload-card__thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.vision-upload-card__name { font-size: 12px; color: var(--c-text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.vision-upload-card__meta { font-size: 11px; color: var(--c-text-3); }
.vision-upload-card__pair { margin-top: 3px; }
.vision-pair { font-size: 11px; color: var(--c-text-3); }
.vision-pair--ok { color: var(--c-success); }
.vision-pair--error { color: var(--c-danger); }
.vision-pair--none { color: var(--c-text-3); }
.vision-icon-btn { border: 0; background: transparent; color: var(--c-text-2); font-size: 18px; cursor: pointer; line-height: 1; padding: 2px 5px; border-radius: var(--r-small); }
.vision-icon-btn:hover { background: var(--c-danger); color: #fff; }
.vision-annotation-list { display: grid; gap: 6px; max-height: 230px; overflow: auto; }
.vision-annotation-item { display: flex; align-items: center; gap: 6px; padding: 6px 8px; border: 1px solid var(--c-line); border-radius: var(--r-small); font-size: 12px; }
.vision-annotation-item.is-unmatched { border-color: var(--c-warning); background: rgba(217, 119, 6, 0.06); }
.vision-annotation-item.is-error { border-color: var(--c-danger); background: rgba(204, 0, 12, 0.06); }
.vision-annotation-item__main { display: grid; gap: 2px; min-width: 0; flex: 1; }
.vision-annotation-item__main span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.vision-annotation-item__main small { color: var(--c-text-3); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.vision-alert { padding: 8px 10px; border-radius: var(--r-small); font-size: 12px; line-height: 1.6; display: grid; gap: 5px; }
.vision-alert--error { background: rgba(204, 0, 12, 0.08); color: var(--c-danger); border: 1px solid rgba(204, 0, 12, 0.25); }
.vision-alert--info { background: rgba(27, 168, 110, 0.08); color: var(--c-success); border: 1px solid rgba(27, 168, 110, 0.25); }
.vision-progress { display: flex; align-items: center; gap: 10px; font-size: 12px; color: var(--c-text-2); }
.vision-progress__bar { flex: 1; height: 7px; border-radius: 4px; background: var(--c-primary-05); overflow: hidden; }
.vision-progress-bar { height: 100%; background: var(--c-primary); border-radius: 4px; transition: width 0.2s ease; min-width: 2px; }
.vision-upload-result { display: grid; gap: 8px; }
.vision-result-tabs { display: flex; flex-wrap: wrap; gap: 6px; }
.vision-result-tabs button { border: 1px solid var(--c-line); background: transparent; color: var(--c-text-2); border-radius: 14px; padding: 3px 10px; font-size: 12px; cursor: pointer; }
.vision-result-tabs button.active { border-color: var(--c-primary); color: var(--c-primary); background: var(--c-primary-05); }
.vision-result-list { max-height: 130px; overflow: auto; display: grid; gap: 4px; font-size: 12px; }
.vision-result-item { display: flex; justify-content: space-between; gap: 8px; padding: 4px 6px; border-bottom: 1px dashed var(--c-line); }
.vision-result-item span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.vision-result-item small { color: var(--c-text-3); white-space: nowrap; }
.vision-detail { display: grid; gap: 10px; }
.vision-detail-meta { display: flex; flex-wrap: wrap; gap: 6px 14px; align-items: center; font-size: 12px; color: var(--c-text-2); }
.vision-detail-remark { font-size: 12px; color: var(--c-text-2); }
.vision-annotation-view { display: grid; grid-template-columns: minmax(0, 420px) minmax(0, 1fr); gap: 14px; align-items: start; }
.vision-detail-preview { display: grid; gap: 8px; }
.vision-thumb-box { position: relative; background: var(--c-primary-05); border-radius: var(--r-small); overflow: hidden; display: flex; align-items: center; justify-content: center; min-height: 160px; border: 1px solid var(--c-line); }
.vision-thumb-box--lg { cursor: zoom-in; }
.vision-detail-image { display: block; width: 100%; height: auto; max-height: 460px; object-fit: contain; }
.vision-thumb-tip, .vision-thumb-error { display: grid; gap: 8px; justify-items: center; color: var(--c-text-3); font-size: 12px; padding: 20px; }
.vision-overlay { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: auto; }
.vision-overlay g { cursor: pointer; }
.vision-preview-tools { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.vision-item-info { display: grid; gap: 5px; font-size: 12px; color: var(--c-text-2); align-content: start; }
.vision-sha { word-break: break-all; font-size: 11px; }
.vision-box-list { display: grid; gap: 3px; max-height: 190px; overflow: auto; }
.vision-box-row { display: flex; align-items: center; gap: 6px; text-align: left; border: 1px solid transparent; background: transparent; padding: 4px 6px; border-radius: var(--r-small); font: inherit; font-size: 12px; color: var(--c-text-2); cursor: pointer; }
.vision-box-row:hover, .vision-box-row.active { border-color: var(--c-primary); background: var(--c-primary-05); color: var(--c-text-1); }
.vision-box-dot { width: 9px; height: 9px; border-radius: 50%; flex: none; }
.vision-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
.vision-lightbox { display: grid; gap: 10px; }
.vision-lightbox__tools { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.vision-lightbox__stage { overflow: auto; max-height: 70vh; display: flex; align-items: flex-start; justify-content: center; background: var(--c-primary-05); border-radius: var(--r-small); }
.vision-lightbox__stage img { max-width: 100%; height: auto; transition: transform 0.15s ease; transform-origin: top center; display: block; }
.vision-edit-tabs { display: flex; align-items: center; gap: 6px; font-size: 12px; }
.vision-edit-tabs button { border: 1px solid var(--c-line); background: transparent; color: var(--c-text-2); border-radius: 14px; padding: 4px 11px; cursor: pointer; font: inherit; }
.vision-edit-tabs button.active { border-color: var(--c-primary); color: var(--c-primary); background: var(--c-primary-05); }
.vision-editor-layout { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(220px, 0.6fr); gap: 12px; align-items: start; }
.vision-editor-canvas { position: relative; border: 1px solid var(--c-line); border-radius: var(--r-small); background: var(--c-primary-05); overflow: hidden; user-select: none; touch-action: none; min-height: 180px; }
.vision-editor-img { display: block; width: 100%; height: auto; pointer-events: none; }
.vision-editor-svg { position: absolute; inset: 0; width: 100%; height: 100%; cursor: crosshair; touch-action: none; }
.vision-editor-svg rect { cursor: move; }
.vision-editor-svg .vision-resize-handle { cursor: nwse-resize; }
.vision-editor-side { display: grid; gap: 10px; font-size: 12px; }
.vision-editor-tools { display: flex; flex-wrap: wrap; gap: 6px; }
.vision-editor-selected { display: grid; gap: 6px; padding: 8px; border: 1px solid var(--c-line); border-radius: var(--r-small); background: var(--c-primary-05); }
.vision-editor-coord { color: var(--c-text-3); font-size: 11px; font-family: var(--font-num); }
.vision-batch-confirm-text, .vision-confirm-text { font-size: 13px; line-height: 1.7; color: var(--c-text-2); }
.vision-modal-body { max-height: 76vh; overflow: auto; }
@media (max-width: 960px) {
  .vision-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .vision-upload-grid, .vision-annotation-view, .vision-editor-layout { grid-template-columns: 1fr; }
}
@media (max-width: 760px) {
  .vision-form-grid { grid-template-columns: 1fr; }
  .vision-head { flex-direction: column; }
  .vision-table thead { display: none; }
  .vision-table, .vision-table tbody, .vision-table tr, .vision-table td { display: block; width: 100%; box-sizing: border-box; }
  .vision-table tr { border: 1px solid var(--c-line); border-radius: var(--r-small); margin-bottom: 10px; padding: 8px; }
  .vision-table td { border: 0; padding: 4px 0; display: flex; align-items: center; justify-content: space-between; gap: 10px; text-align: right; }
  .vision-table td[data-label]:not([data-label=""])::before { content: attr(data-label); color: var(--c-text-3); }
  .vision-col-check { text-align: left; }
  .vision-row-actions { justify-content: flex-start; flex-wrap: wrap; }
}
</style>
