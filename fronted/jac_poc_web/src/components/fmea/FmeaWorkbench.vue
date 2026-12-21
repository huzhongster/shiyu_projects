<template>
  <div>
    <div class="grid grid-4 mb14">
      <div class="panel kpi-card">
        <div class="kpi-label">{{ t('PFMEA 记录总数') }}</div>
        <div class="kpi-value">{{ stats.total || 0 }}</div>
      </div>
      <div class="panel kpi-card kpi-warn">
        <div class="kpi-label">{{ t('高风险（RPN≥200）') }}</div>
        <div class="kpi-value">{{ stats.highRisk || 0 }}</div>
      </div>
      <div class="panel kpi-card">
        <div class="kpi-label">{{ t('平均 RPN') }}</div>
        <div class="kpi-value">{{ stats.avgRpn ?? 0 }}</div>
      </div>
      <div class="panel kpi-card">
        <div class="kpi-label">{{ t('已软删记录') }}</div>
        <div class="kpi-value">{{ meta.deleted || 0 }}</div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-title panel-title--bar">{{ t('knowledge.fmeaTitle') }}</div>
      <AppTabs v-model="tab" :items="tabs" :aria-label="t('knowledge.fmeaTitle')" />

      <!-- ── 记录明细 ───────────────────────────────────── -->
      <div v-if="tab === 'records'">
        <FilterBar @submit="reloadRecords">
          <label class="filter-field"><span>{{ t('common.search') }}</span>
            <input v-model.trim="filters.keyword" class="search-input"
                   :placeholder="t('knowledge.fmeaSearchPlaceholder')" @keyup.enter="reloadRecords" />
          </label>
          <label class="filter-field"><span>{{ t('维度') }}</span>
            <select v-model="filters.dim" class="search-input" @change="reloadRecords">
              <option value="">{{ t('全部') }}</option>
              <option v-for="d in meta.dims || []" :key="d" :value="d">{{ t(dimShort(d)) }}</option>
            </select>
          </label>
          <label class="filter-field"><span>{{ t('来源') }}</span>
            <select v-model="filters.origin" class="search-input" @change="reloadRecords">
              <option value="">{{ t('全部') }}</option>
              <option v-for="o in meta.origins || []" :key="o" :value="o">{{ o }}</option>
            </select>
          </label>
          <label class="filter-field"><span>{{ t('最小 RPN') }}</span>
            <input v-model.number="filters.min_rpn" type="number" min="0" max="1000"
                   class="search-input" style="width:96px" @keyup.enter="reloadRecords" />
          </label>
          <label class="filter-field" style="gap:6px">
            <input v-model="filters.include_deleted" type="checkbox" @change="reloadRecords" />
            <span>{{ t('包含已删除') }}</span>
          </label>
          <template #actions>
            <button class="btn btn-sm" type="button" :disabled="loading" @click="reloadRecords">{{ t('common.query') }}</button>
            <button class="btn btn-sm" type="button" :disabled="loading" @click="resetFilters">{{ t('common.reset') }}</button>
            <button class="btn btn-sm btn-primary" type="button" @click="openCreate">{{ t('新增失效模式') }}</button>
          </template>
        </FilterBar>

        <div class="dim-legend" role="note" :aria-label="t('维度颜色语义')">
          <span class="dim-legend__title">{{ t('维度颜色语义') }}</span>
          <span v-for="d in DIM_KEYS" :key="d" class="dim-legend__item" :title="dimTitle(d)">
            <span class="tag" :class="dimTag(d)">{{ t(dimShort(d)) }}</span>
            <span>{{ t(DIM_META[d].desc) }}</span>
          </span>
          <span class="dim-legend__note">{{ t('颜色仅表示根因维度分类，不代表严重度；风险高低看 RPN') }}</span>
        </div>

        <PageState :loading="loading" :error="err" :empty="!loading && !err && !rows.length"
                   @retry="reloadRecords">
          <table class="tbl">
            <thead>
              <tr>
                <th>ID</th><th>{{ t('工序') }}</th><th>{{ t('设备') }}</th><th>{{ t('失效模式') }}</th>
                <th>{{ t('失效原因') }}</th><th>{{ t('维度') }}</th><th>{{ t('失效影响') }}</th>
                <th>S</th><th>O</th><th>D</th><th>RPN</th><th>{{ t('来源') }}</th>
                <th>{{ t('状态') }}</th><th>{{ t('操作') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in rows" :key="r.id" :class="{ 'row-alarm': r.rpn >= 200, 'row-warn': r.isDeleted }">
                <td style="font-weight:700;white-space:nowrap">{{ r.id }}</td>
                <td>{{ r.process || '—' }}</td>
                <td>{{ r.equipment || '—' }}</td>
                <td style="max-width:200px">{{ r.mode }}</td>
                <td style="max-width:220px;font-size:var(--fs-sm)">{{ r.cause || '—' }}</td>
                <td>
                  <span class="tag" :class="dimTag(r.dim)" :title="dimTitle(r.dim)">{{ t(dimShort(r.dim)) }}</span>
                </td>
                <td style="max-width:200px;font-size:var(--fs-sm)">{{ r.effect || '—' }}</td>
                <td>{{ r.s }}</td><td>{{ r.o }}</td><td>{{ r.d }}</td>
                <td style="font-family:var(--font-num);font-weight:700">{{ r.rpn }}</td>
                <td><span class="tag" :class="originTone(r.origin)">{{ r.origin }}</span></td>
                <td>
                  <span v-if="r.isDeleted" class="tag tag-red">{{ t('已删除') }}</span>
                  <span v-else class="tag tag-green">{{ t('有效') }}</span>
                </td>
                <td style="white-space:nowrap">
                  <button class="btn btn-sm" type="button" @click="openDetail(r)">{{ t('查看') }}</button>
                  <button class="btn btn-sm" type="button" :disabled="r.isDeleted" @click="openEdit(r)">{{ t('编辑') }}</button>
                  <button v-if="!r.isDeleted" class="btn btn-sm btn-alarm" type="button" @click="removeRecord(r)">{{ t('删除') }}</button>
                  <button v-else class="btn btn-sm" type="button" @click="restoreRecord(r)">{{ t('恢复') }}</button>
                </td>
              </tr>
            </tbody>
          </table>
          <AppPager :page="page" :pages="pages" :total="total"
                    :total-label="t('共 {n} 条', { n: total })" :aria-label="t('PFMEA 记录分页')"
                    @change="onPageChange" />
        </PageState>
      </div>

      <!-- ── 文档与抽取任务 ─────────────────────────────── -->
      <div v-if="tab === 'docs'">
        <div class="panel" style="margin-bottom:14px">
          <div class="panel-title">{{ t('上传资料文档（PDF / Word / Markdown / 文本）') }}</div>
          <div class="search-bar">
            <input ref="fileInput" type="file" accept=".pdf,.docx,.xlsx,.txt,.md,.csv,.json,.log"
                   @change="pickFile" />
            <label class="filter-field"><span>{{ t('标题') }}</span>
              <input v-model.trim="upload.title" class="search-input" :placeholder="t('缺省取文件名')" />
            </label>
            <label class="filter-field"><span>{{ t('分类') }}</span>
              <select v-model="upload.category" class="search-input">
                <option v-for="c in categories" :key="c" :value="c">{{ c }}</option>
              </select>
            </label>
            <label class="filter-field"><span>{{ t('版本') }}</span>
              <input v-model.trim="upload.version" class="search-input" style="width:80px" />
            </label>
            <button class="btn btn-sm btn-primary" type="button" :disabled="uploading || !upload.file"
                    @click="doUpload">{{ uploading ? t('上传中…') : t('上传文档') }}</button>
            <button class="btn btn-sm" type="button" :disabled="loadingDocs" @click="loadDocs">{{ t('刷新') }}</button>
          </div>
          <div v-if="uploadMsg" class="muted" style="margin-top:8px">{{ uploadMsg }}</div>
        </div>

        <PageState :loading="loadingDocs" :error="docsErr" :empty="!loadingDocs && !docsErr && !docs.length"
                   @retry="loadDocs">
          <table class="tbl">
            <thead>
              <tr>
                <th>ID</th><th>{{ t('标题') }}</th><th>{{ t('分类') }}</th><th>{{ t('类型') }}</th>
                <th>{{ t('版本') }}</th><th>{{ t('解析状态') }}</th><th>{{ t('分片数') }}</th>
                <th>{{ t('上传时间') }}</th><th>{{ t('操作') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="d in docs" :key="d.docId">
                <td style="white-space:nowrap">{{ d.docId }}</td>
                <td style="max-width:220px">{{ d.title }}</td>
                <td>{{ d.category }}</td>
                <td>{{ d.docType }}</td>
                <td>{{ d.version }}</td>
                <td>
                  <span class="tag" :class="docStatusTone(d.parseStatus)">{{ d.parseStatus }}</span>
                  <span v-if="d.parseMsg" class="muted" style="margin-left:6px;font-size:var(--fs-sm)">{{ d.parseMsg }}</span>
                </td>
                <td>{{ d.chunkCount }}</td>
                <td style="font-size:var(--fs-sm)">{{ d.uploadedAt || '—' }}</td>
                <td style="white-space:nowrap">
                  <button class="btn btn-sm" type="button" @click="parseDoc(d)">{{ t('解析') }}</button>
                  <button class="btn btn-sm" type="button" @click="chunkDoc(d)">{{ t('切分') }}</button>
                  <button class="btn btn-sm btn-primary" type="button" @click="startExtract(d)">{{ t('开始抽取') }}</button>
                  <button class="btn btn-sm" type="button" @click="openPreview(d)">{{ t('预览') }}</button>
                  <button class="btn btn-sm btn-alarm" type="button" @click="removeDoc(d)">{{ t('删除') }}</button>
                </td>
              </tr>
            </tbody>
          </table>
        </PageState>

        <div class="panel" style="margin-top:14px">
          <div class="panel-title">{{ t('抽取任务') }}</div>
          <div class="search-bar" style="margin-bottom:8px">
            <button class="btn btn-sm" type="button" :disabled="loadingJobs" @click="loadJobs">{{ t('刷新') }}</button>
            <span class="muted">{{ t('后台逐分片调用大模型，结果仅生成待审核候选，不直接写库') }}</span>
          </div>
          <table class="tbl">
            <thead>
              <tr><th>{{ t('任务 ID') }}</th><th>{{ t('文档') }}</th><th>{{ t('状态') }}</th>
                <th>{{ t('进度') }}</th><th>{{ t('候选数') }}</th><th>{{ t('创建时间') }}</th><th>{{ t('操作') }}</th></tr>
            </thead>
            <tbody>
              <tr v-for="j in jobs" :key="j.jobId">
                <td style="white-space:nowrap">{{ j.jobId }}</td>
                <td>{{ j.docId }}</td>
                <td><span class="tag" :class="jobStatusTone(j.status)">{{ j.status }}</span></td>
                <td>{{ j.chunkDone }} / {{ j.chunkTotal }}</td>
                <td>{{ j.candidateCount }}</td>
                <td style="font-size:var(--fs-sm)">{{ j.createdAt || '—' }}</td>
                <td style="white-space:nowrap">
                  <button class="btn btn-sm" type="button" @click="viewJobCandidates(j)">{{ t('查看候选') }}</button>
                  <button v-if="j.status === 'queued' || j.status === 'running'" class="btn btn-sm"
                          type="button" @click="cancelJob(j)">{{ t('取消') }}</button>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-if="!jobs.length" class="muted">{{ t('暂无抽取任务') }}</div>
        </div>
      </div>

      <!-- ── 候选审核 ───────────────────────────────────── -->
      <div v-if="tab === 'candidates'">
        <FilterBar @submit="reloadCandidates">
          <label class="filter-field"><span>{{ t('状态') }}</span>
            <select v-model="candFilters.status" class="search-input" @change="reloadCandidates">
              <option value="pending_review">{{ t('待审核') }}</option>
              <option value="approved">approved</option>
              <option value="merged">merged</option>
              <option value="rejected">rejected</option>
              <option value="">{{ t('全部') }}</option>
            </select>
          </label>
          <label class="filter-field"><span>{{ t('任务 ID') }}</span>
            <input v-model.trim="candFilters.job_id" class="search-input"
                   :placeholder="t('按抽取任务过滤')" @keyup.enter="reloadCandidates" />
          </label>
          <template #actions>
            <button class="btn btn-sm" type="button" :disabled="loadingCands" @click="reloadCandidates">{{ t('common.query') }}</button>
            <button class="btn btn-sm btn-primary" type="button"
                    :disabled="!selectedIds.length" @click="batchReview('approve')">
              {{ t('批量通过（{n}）', { n: selectedIds.length }) }}
            </button>
            <button class="btn btn-sm" type="button"
                    :disabled="!selectedIds.length" @click="batchReview('reject')">
              {{ t('批量驳回（{n}）', { n: selectedIds.length }) }}
            </button>
          </template>
        </FilterBar>
        <div class="dim-legend" role="note" :aria-label="t('维度颜色语义')">
          <span class="dim-legend__title">{{ t('维度颜色语义') }}</span>
          <span v-for="d in DIM_KEYS" :key="d" class="dim-legend__item" :title="dimTitle(d)">
            <span class="tag" :class="dimTag(d)">{{ t(dimShort(d)) }}</span>
            <span>{{ t(DIM_META[d].desc) }}</span>
          </span>
          <span class="dim-legend__note">{{ t('颜色仅表示根因维度分类，不代表严重度；风险高低看 RPN') }}</span>
        </div>
        <PageState :loading="loadingCands" :error="candsErr"
                   :empty="!loadingCands && !candsErr && !cands.length" @retry="reloadCandidates">
          <table class="tbl">
            <thead>
              <tr>
                <th><input type="checkbox" :checked="allChecked" @change="toggleAll" /></th>
                <th>{{ t('候选 ID') }}</th><th>{{ t('工序') }}</th><th>{{ t('失效模式') }}</th>
                <th>{{ t('失效原因') }}</th><th>{{ t('维度') }}</th><th>RPN</th>
                <th>{{ t('建议动作') }}</th><th>{{ t('置信度') }}</th><th>{{ t('状态') }}</th>
                <th>{{ t('操作') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="c in cands" :key="c.candidateId" :class="{ 'row-warn': c.suggestedAction === 'duplicate' }">
                <td>
                  <input type="checkbox" :value="c.candidateId" :disabled="c.status !== 'pending_review'"
                         v-model="selectedIds" />
                </td>
                <td style="white-space:nowrap">{{ c.candidateId }}</td>
                <td>{{ c.processName || '—' }}</td>
                <td style="max-width:190px">{{ c.failureMode }}</td>
                <td style="max-width:220px;font-size:var(--fs-sm)">{{ c.failureCause || '—' }}</td>
                <td>
                  <span class="tag" :class="dimTag(c.dimCategory)" :title="dimTitle(c.dimCategory)">{{ t(dimShort(c.dimCategory)) }}</span>
                </td>
                <td style="font-family:var(--font-num);font-weight:700">{{ c.rpn }}</td>
                <td>
                  <span class="tag" :class="actionTone(c.suggestedAction)">{{ c.suggestedAction }}</span>
                  <span v-if="c.matchedFmId" class="muted" style="font-size:var(--fs-sm)"> → {{ c.matchedFmId }}</span>
                </td>
                <td>{{ c.confidence == null ? '—' : Number(c.confidence).toFixed(2) }}</td>
                <td><span class="tag" :class="candStatusTone(c.status)">{{ c.status }}</span></td>
                <td style="white-space:nowrap">
                  <button class="btn btn-sm" type="button" @click="openCandidate(c)">{{ t('查看') }}</button>
                  <template v-if="c.status === 'pending_review'">
                    <button class="btn btn-sm" type="button" @click="editCandidate(c)">{{ t('编辑') }}</button>
                    <button class="btn btn-sm btn-primary" type="button" @click="approveOne(c)">{{ t('通过') }}</button>
                    <button class="btn btn-sm" type="button" @click="rejectOne(c)">{{ t('驳回') }}</button>
                  </template>
                </td>
              </tr>
            </tbody>
          </table>
          <AppPager :page="candPage" :pages="candPages" :total="candTotal"
                    :total-label="t('共 {n} 条', { n: candTotal })" :aria-label="t('候选分页')"
                    @change="onCandPageChange" />
        </PageState>
      </div>

      <!-- ── 图同步 ─────────────────────────────────────── -->
      <div v-if="tab === 'sync'">
        <div class="search-bar" style="margin-bottom:10px">
          <button class="btn btn-sm" type="button" :disabled="loadingSync" @click="loadSync">{{ t('刷新状态') }}</button>
          <button class="btn btn-sm btn-primary" type="button" :disabled="loadingSync" @click="runSync">{{ t('立即执行待同步任务') }}</button>
        </div>
        <div v-if="syncStats" class="search-bar">
          <span class="tag" v-for="(v, k) in syncStats" :key="k" :class="k === 'failed' && v ? 'tag-red' : 'tag-blue'">
            {{ k }}: {{ v }}
          </span>
        </div>
        <div v-if="syncMsg" class="muted" style="margin-top:10px">{{ syncMsg }}</div>
      </div>
    </div>

    <!-- ── 记录编辑/新增弹窗 ──────────────────────────── -->
    <AppModal :open="formOpen" :title="formMode === 'create' ? t('新增失效模式') : t('编辑失效模式')"
              @close="formOpen = false">
      <div class="form-grid">
        <label v-if="formMode === 'create'"><span>ID（{{ t('可选') }}）</span>
          <input v-model.trim="form.fm_id" placeholder="FM001" /></label>
        <label><span>{{ t('工序') }}</span><input v-model.trim="form.process_name" /></label>
        <label><span>{{ t('设备') }}</span><input v-model.trim="form.equipment_id" /></label>
        <label class="span2"><span>{{ t('失效模式') }} *</span><input v-model.trim="form.failure_mode" /></label>
        <label class="span2"><span>{{ t('失效原因') }}</span><textarea v-model.trim="form.failure_cause" rows="2"></textarea></label>
        <label><span>{{ t('维度') }}</span>
          <select v-model="form.dim_category">
            <option v-for="d in meta.dims || []" :key="d" :value="d">{{ t(dimShort(d)) }}</option>
          </select>
        </label>
        <label><span>{{ t('影响对象') }}</span>
          <select v-model="form.effect_target">
            <option value="">{{ t('未指定') }}</option>
            <option v-for="e in meta.effectTargets || []" :key="e" :value="e">{{ e }}</option>
          </select>
        </label>
        <label class="span2"><span>{{ t('失效影响') }}</span><textarea v-model.trim="form.effect" rows="2"></textarea></label>
        <label><span>S（1-10）</span><input v-model.number="form.severity_s" type="number" min="1" max="10" /></label>
        <label><span>O（1-10）</span><input v-model.number="form.occurrence_o" type="number" min="1" max="10" /></label>
        <label><span>D（1-10）</span><input v-model.number="form.detection_d" type="number" min="1" max="10" /></label>
        <label><span>{{ t('历史频次') }}</span><input v-model.number="form.history_freq" type="number" min="0" /></label>
        <label class="span2"><span>{{ t('检测方法') }}</span><input v-model.trim="form.detect_method" /></label>
        <label class="span2"><span>{{ t('控制措施') }}</span><textarea v-model.trim="form.control_measure" rows="2"></textarea></label>
        <div class="span2 muted">{{ t('预计 RPN') }}：<b>{{ formRpn }}</b></div>
      </div>
      <div v-if="formErr" class="form-err">{{ formErr }}</div>
      <template #footer>
        <button class="btn btn-sm" type="button" @click="formOpen = false">{{ t('common.cancel') }}</button>
        <button class="btn btn-sm btn-primary" type="button" :disabled="formSaving" @click="saveForm">
          {{ formSaving ? t('保存中…') : t('保存') }}
        </button>
      </template>
    </AppModal>

    <!-- ── 详情/审计弹窗 ─────────────────────────────── -->
    <AppModal :open="detailOpen" :title="t('失效模式详情')" @close="detailOpen = false">
      <div v-if="detail" class="form-grid">
        <div><span class="muted">ID</span><div>{{ detail.id }}</div></div>
        <div><span class="muted">{{ t('来源') }}</span><div>{{ detail.origin }}</div></div>
        <div><span class="muted">{{ t('工序') }}</span><div>{{ detail.process || '—' }}</div></div>
        <div><span class="muted">{{ t('设备') }}</span><div>{{ detail.equipment || '—' }}</div></div>
        <div class="span2"><span class="muted">{{ t('失效模式') }}</span><div>{{ detail.mode }}</div></div>
        <div class="span2"><span class="muted">{{ t('失效原因') }}</span><div>{{ detail.cause || '—' }}</div></div>
        <div class="span2"><span class="muted">{{ t('失效影响') }}</span><div>{{ detail.effect || '—' }}</div></div>
        <div>
          <span class="muted">{{ t('维度') }}</span>
          <div>
            <span v-if="detail.dim" class="tag" :class="dimTag(detail.dim)" :title="dimTitle(detail.dim)">{{ t(dimShort(detail.dim)) }}</span>
            <span v-else>—</span>
          </div>
        </div>
        <div><span class="muted">S / O / D / RPN</span><div>{{ detail.s }} / {{ detail.o }} / {{ detail.d }} / <b>{{ detail.rpn }}</b></div></div>
        <div class="span2"><span class="muted">{{ t('检测方法') }}</span><div>{{ detail.detect || '—' }}</div></div>
        <div class="span2"><span class="muted">{{ t('控制措施') }}</span><div>{{ detail.control || '—' }}</div></div>
        <div v-if="detail.sourceExcerpt" class="span2">
          <span class="muted">{{ t('文档摘录') }}</span><div style="font-size:var(--fs-sm)">{{ detail.sourceExcerpt }}</div>
        </div>
        <div class="span2" v-if="detail.origin !== 'mes'">
          <span class="muted">{{ t('版本') }} / {{ t('更新时间') }}</span>
          <div>v{{ detail.version }} · {{ detail.updatedAt || '—' }}</div>
        </div>
      </div>
      <div style="margin-top:12px">
        <div class="panel-title">{{ t('审计历史') }}</div>
        <table class="tbl">
          <thead><tr><th>{{ t('时间') }}</th><th>{{ t('动作') }}</th><th>{{ t('操作人') }}</th><th>{{ t('来源') }}</th></tr></thead>
          <tbody>
            <tr v-for="h in history" :key="h.auditId || h.id">
              <td style="font-size:var(--fs-sm)">{{ h.createdAt || h.created_at }}</td>
              <td>{{ h.action }}</td>
              <td>{{ h.actor }} / {{ h.role }}</td>
              <td>{{ h.source }}</td>
            </tr>
          </tbody>
        </table>
        <div v-if="!history.length" class="muted">{{ t('暂无审计记录') }}</div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="detailSyncing"
                @click="syncOne(detail.id)">{{ detailSyncing ? t('同步中…') : t('同步到图数据库') }}</button>
        <button class="btn btn-sm" type="button" @click="detailOpen = false">{{ t('common.close') }}</button>
      </template>
    </AppModal>

    <!-- ── 候选编辑弹窗 ──────────────────────────────── -->
    <AppModal :open="candOpen" :title="candEditMode ? t('编辑抽取候选') : t('抽取候选详情')"
              body-class="modal-wide" @close="candOpen = false">
      <div v-if="candForm" class="form-grid">
        <div><span class="muted">{{ t('候选 ID') }}</span><div>{{ candForm.candidateId }}</div></div>
        <div><span class="muted">{{ t('建议动作') }}</span>
          <div>{{ candForm.suggestedAction }}<span v-if="candForm.matchedFmId"> → {{ candForm.matchedFmId }}</span></div>
        </div>
        <label><span>{{ t('工序') }}</span><input v-model.trim="candForm.processName" :disabled="!candEditMode" /></label>
        <label><span>{{ t('设备') }}</span><input v-model.trim="candForm.equipmentId" :disabled="!candEditMode" /></label>
        <label class="span2"><span>{{ t('失效模式') }}</span><input v-model.trim="candForm.failureMode" :disabled="!candEditMode" /></label>
        <label class="span2"><span>{{ t('失效原因') }}</span><textarea v-model.trim="candForm.failureCause" rows="2" :disabled="!candEditMode"></textarea></label>
        <label><span>{{ t('维度') }}</span>
          <select v-model="candForm.dimCategory" :disabled="!candEditMode">
            <option v-for="d in meta.dims || []" :key="d" :value="d">{{ t(dimShort(d)) }}</option>
          </select>
        </label>
        <label><span>{{ t('影响对象') }}</span>
          <select v-model="candForm.effectTarget" :disabled="!candEditMode">
            <option value="">{{ t('未指定') }}</option>
            <option v-for="e in meta.effectTargets || []" :key="e" :value="e">{{ e }}</option>
          </select>
        </label>
        <label class="span2"><span>{{ t('失效影响') }}</span><textarea v-model.trim="candForm.effect" rows="2" :disabled="!candEditMode"></textarea></label>
        <label><span>S</span><input v-model.number="candForm.severityS" type="number" min="1" max="10" :disabled="!candEditMode" /></label>
        <label><span>O</span><input v-model.number="candForm.occurrenceO" type="number" min="1" max="10" :disabled="!candEditMode" /></label>
        <label><span>D</span><input v-model.number="candForm.detectionD" type="number" min="1" max="10" :disabled="!candEditMode" /></label>
        <label><span>{{ t('历史频次') }}</span><input v-model.number="candForm.historyFreq" type="number" min="0" :disabled="!candEditMode" /></label>
        <label class="span2"><span>{{ t('检测方法') }}</span><input v-model.trim="candForm.detectMethod" :disabled="!candEditMode" /></label>
        <label class="span2"><span>{{ t('控制措施') }}</span><textarea v-model.trim="candForm.controlMeasure" rows="2" :disabled="!candEditMode"></textarea></label>
        <label class="span2"><span>{{ t('审核备注') }}</span><input v-model.trim="candForm.reviewNote" /></label>
        <div class="span2"><span class="muted">{{ t('文档摘录') }}</span>
          <div style="font-size:var(--fs-sm)">{{ candForm.sourceExcerpt || '—' }}</div></div>
      </div>
      <div v-if="candErr" class="form-err">{{ candErr }}</div>
      <template #footer>
        <button class="btn btn-sm" type="button" @click="candOpen = false">{{ t('common.close') }}</button>
        <template v-if="candForm && candForm.status === 'pending_review'">
          <button class="btn btn-sm" type="button" @click="saveCandidate">{{ t('保存修订') }}</button>
          <button class="btn btn-sm btn-primary" type="button" @click="approveCandidateFromModal">{{ t('通过并入库') }}</button>
          <button class="btn btn-sm" type="button" @click="rejectCandidateFromModal">{{ t('驳回') }}</button>
        </template>
      </template>
    </AppModal>

    <!-- ── 文档预览弹窗 ──────────────────────────────── -->
    <AppModal :open="previewOpen" :title="previewTitle" body-class="modal-wide" @close="previewOpen = false">
      <div class="search-bar" style="margin-bottom:8px">
        <input v-model.trim="previewQ" class="search-input" :placeholder="t('高亮关键词')" @keyup.enter="loadPreview" />
        <button class="btn btn-sm" type="button" @click="loadPreview">{{ t('预览') }}</button>
        <button v-if="previewDocId" class="btn btn-sm" type="button" @click="downloadDoc">
          {{ t('下载原文件') }}
        </button>
      </div>
      <pre style="white-space:pre-wrap;max-height:60vh;overflow:auto;font-size:var(--fs-sm)">{{ previewText || t('暂无预览内容，请先切分文档') }}</pre>
    </AppModal>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import {
  approveFmeaCandidate,
  batchReviewFmeaCandidates,
  cancelFmeaExtractJob,
  chunkKbDocument,
  createFmea,
  createFmeaExtractJob,
  deleteFmea,
  deleteKbDocument,
  getFmeaCandidates,
  getFmeaDetail,
  getFmeaExtractJobs,
  getFmeaGraphSyncStatus,
  getFmeaHistory,
  getFmeaList,
  getFmeaMeta,
  getFmeaStats,
  getKbDocuments,
  downloadKbDocument,
  parseKbDocument,
  previewKbDocument,
  rejectFmeaCandidate,
  restoreFmea,
  runFmeaGraphSync,
  syncFmeaGraph,
  updateFmea,
  updateFmeaCandidate,
  uploadKbDocument,
} from '@/api';
import { pageMeta } from '@/api/http';
import { DIM_META, dimTag, dimShort } from '@/utils/format';
import { useLocale } from '@/i18n';
import AppTabs from '@/components/ui/AppTabs.vue';
import AppPager from '@/components/ui/AppPager.vue';
import AppModal from '@/components/ui/AppModal.vue';
import FilterBar from '@/components/ui/FilterBar.vue';
import PageState from '@/components/ui/PageState.vue';

const { t } = useLocale();
const categories = ['工艺规范', '失效案例', '整改案例', '标准作业', '供应商资料', '未分类'];
const DIM_KEYS = Object.keys(DIM_META);

/** 维度语义提示：红=硬件 / 黄=工况 / 蓝=参数 / 绿=运维（颜色仅代表分类，不代表严重度） */
function dimTitle(d) {
  const m = DIM_META[d];
  if (!m) return '';
  return t('{short}：{desc}。颜色仅表示根因维度分类，不代表严重度；风险高低看 RPN', {
    short: t(m.short),
    desc: t(m.desc),
  });
}

const tab = ref('records');
const tabs = computed(() => [
  { key: 'records', label: t('PFMEA 明细'), count: stats.value.total ?? undefined },
  { key: 'docs', label: t('文档与抽取'), count: docs.value.length || undefined },
  { key: 'candidates', label: t('候选审核'), count: candTotal.value || undefined },
  { key: 'sync', label: t('图同步') },
]);

// ── meta/stats ─────────────────────────────────────────
const meta = ref({});
const stats = ref({});

async function loadMeta() {
  try {
    const [m, s] = await Promise.all([getFmeaMeta(), getFmeaStats()]);
    meta.value = m || {};
    stats.value = s || {};
  } catch { /* 元数据失败不阻塞主表 */ }
}

// ── 记录列表 ───────────────────────────────────────────
const rows = ref([]);
const loading = ref(false);
const err = ref('');
const page = ref(1);
const pageSize = 20;
const total = ref(0);
const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));
const filters = ref({ keyword: '', dim: '', origin: '', min_rpn: null, include_deleted: false });

async function loadRecords() {
  loading.value = true;
  try {
    const params = { page: page.value, page_size: pageSize };
    if (filters.value.keyword) params.keyword = filters.value.keyword;
    if (filters.value.dim) params.dim = filters.value.dim;
    if (filters.value.origin) params.origin = filters.value.origin;
    if (filters.value.min_rpn != null && filters.value.min_rpn !== '') params.min_rpn = filters.value.min_rpn;
    if (filters.value.include_deleted) params.include_deleted = 1;
    const data = await getFmeaList(params);
    rows.value = Array.isArray(data) ? data : [];
    const m = pageMeta(data);
    total.value = m ? Number(m.total || rows.value.length) : rows.value.length;
    err.value = '';
  } catch (e) {
    rows.value = [];
    err.value = (e.message || String(e));
  } finally {
    loading.value = false;
  }
}

function reloadRecords() { page.value = 1; loadRecords(); }
function resetFilters() {
  filters.value = { keyword: '', dim: '', origin: '', min_rpn: null, include_deleted: false };
  reloadRecords();
}
function onPageChange(p) { page.value = p; loadRecords(); }

// ── 表单 ───────────────────────────────────────────────
const formOpen = ref(false);
const formMode = ref('create');
const form = ref({});
const formErr = ref('');
const formSaving = ref(false);
const editId = ref('');
const formRpn = computed(() => (Number(form.value.severity_s) || 0)
  * (Number(form.value.occurrence_o) || 0) * (Number(form.value.detection_d) || 0));

function blankForm() {
  return {
    fm_id: '', process_name: '', equipment_id: '', failure_mode: '', failure_cause: '',
    dim_category: (meta.value.dims && meta.value.dims[0]) || '工况层',
    effect: '', effect_target: '', severity_s: 5, occurrence_o: 5, detection_d: 5,
    detect_method: '', control_measure: '', history_freq: 0, version: 0,
  };
}
function openCreate() {
  formMode.value = 'create';
  editId.value = '';
  form.value = blankForm();
  formErr.value = '';
  formOpen.value = true;
}
function openEdit(r) {
  formMode.value = 'edit';
  editId.value = r.id;
  form.value = {
    fm_id: r.fmId || r.id,
    process_name: r.processName || r.process || '',
    equipment_id: r.equipmentId || r.equipment || '',
    failure_mode: r.failureMode || r.mode || '',
    failure_cause: r.failureCause || r.cause || '',
    dim_category: r.dimCategory || r.dim || '工况层',
    effect: r.effect || '',
    effect_target: r.effectTarget || '',
    severity_s: Number(r.severityS ?? r.s ?? 5),
    occurrence_o: Number(r.occurrenceO ?? r.o ?? 5),
    detection_d: Number(r.detectionD ?? r.d ?? 5),
    detect_method: r.detectMethod || r.detect || '',
    control_measure: r.controlMeasure || r.control || '',
    history_freq: Number(r.historyFreq ?? r.history ?? 0),
    version: Number(r.version || 0),
  };
  formErr.value = '';
  formOpen.value = true;
}

async function saveForm() {
  formSaving.value = true;
  formErr.value = '';
  try {
    const p = form.value;
    const payload = {
      process_name: p.process_name, equipment_id: p.equipment_id,
      failure_mode: p.failure_mode, failure_cause: p.failure_cause,
      dim_category: p.dim_category, effect: p.effect, effect_target: p.effect_target,
      severity_s: Number(p.severity_s), occurrence_o: Number(p.occurrence_o),
      detection_d: Number(p.detection_d), detect_method: p.detect_method,
      control_measure: p.control_measure, history_freq: Number(p.history_freq || 0),
    };
    if (formMode.value === 'create') {
      if (p.fm_id) payload.fm_id = p.fm_id;
      await createFmea(payload);
    } else {
      payload.version = Number(p.version || 0);
      await updateFmea(editId.value, payload);
    }
    formOpen.value = false;
    await Promise.all([loadMeta(), loadRecords()]);
  } catch (e) {
    formErr.value = e.message || String(e);
  } finally {
    formSaving.value = false;
  }
}

async function removeRecord(r) {
  if (!window.confirm(t('确认删除失效模式 {id}？删除后可从“包含已删除”中恢复。', { id: r.id }))) return;
  try {
    await deleteFmea(r.id);
    await Promise.all([loadMeta(), loadRecords()]);
  } catch (e) {
    window.alert(e.message || String(e));
  }
}

async function restoreRecord(r) {
  try {
    await restoreFmea(r.id);
    await Promise.all([loadMeta(), loadRecords()]);
  } catch (e) {
    window.alert(e.message || String(e));
  }
}

// ── 详情与审计 ─────────────────────────────────────────
const detailOpen = ref(false);
const detail = ref(null);
const history = ref([]);
const detailSyncing = ref(false);

async function openDetail(r) {
  detailOpen.value = true;
  detail.value = r;
  history.value = [];
  try {
    const [d, h] = await Promise.all([
      getFmeaDetail(r.id, r.isDeleted ? { include_deleted: 1 } : undefined),
      getFmeaHistory(r.id, { limit: 100 }),
    ]);
    detail.value = d;
    history.value = (h && h.items) || [];
  } catch (e) {
    history.value = [];
  }
}

async function syncOne(id) {
  detailSyncing.value = true;
  try {
    const res = await syncFmeaGraph(id);
    window.alert(t('图同步结果：{status}', { status: (res && res.status) || 'done' }));
  } catch (e) {
    window.alert(e.message || String(e));
  } finally {
    detailSyncing.value = false;
  }
}

// ── 文档 ───────────────────────────────────────────────
const docs = ref([]);
const loadingDocs = ref(false);
const docsErr = ref('');
const upload = ref({ file: null, title: '', category: '工艺规范', version: 'v1' });
const uploading = ref(false);
const uploadMsg = ref('');
const fileInput = ref(null);

function pickFile(ev) {
  const f = ev.target.files && ev.target.files[0];
  upload.value.file = f || null;
  if (f && !upload.value.title) upload.value.title = f.name.replace(/\.[^.]+$/, '');
}

async function loadDocs() {
  loadingDocs.value = true;
  try {
    const data = await getKbDocuments({ page_size: 100 });
    docs.value = Array.isArray(data) ? data : [];
    docsErr.value = '';
  } catch (e) {
    docs.value = [];
    docsErr.value = e.message || String(e);
  } finally {
    loadingDocs.value = false;
  }
}

async function doUpload() {
  if (!upload.value.file) return;
  uploading.value = true;
  uploadMsg.value = '';
  try {
    const fd = new FormData();
    fd.append('file', upload.value.file);
    if (upload.value.title) fd.append('title', upload.value.title);
    fd.append('category', upload.value.category || '未分类');
    fd.append('version', upload.value.version || 'v1');
    const res = await uploadKbDocument(fd);
    uploadMsg.value = res && res.duplicated
      ? t('文件已存在，复用文档 {id}', { id: res.docId })
      : t('上传成功：{id}', { id: res && res.docId });
    upload.value.file = null;
    upload.value.title = '';
    if (fileInput.value) fileInput.value.value = '';
    await loadDocs();
  } catch (e) {
    uploadMsg.value = e.message || String(e);
  } finally {
    uploading.value = false;
  }
}

async function parseDoc(d) {
  try {
    await parseKbDocument(d.docId, { force: 1 });
    await loadDocs();
  } catch (e) {
    window.alert(e.message || String(e));
  }
}

async function chunkDoc(d) {
  try {
    await chunkKbDocument(d.docId);
    await loadDocs();
  } catch (e) {
    window.alert(e.message || String(e));
  }
}

async function removeDoc(d) {
  if (!window.confirm(t('确认删除文档 {title} 及其全部分片？', { title: d.title }))) return;
  try {
    await deleteKbDocument(d.docId);
    await loadDocs();
  } catch (e) {
    window.alert(e.message || String(e));
  }
}

// ── 抽取任务 ───────────────────────────────────────────
const jobs = ref([]);
const loadingJobs = ref(false);
let pollTimer = null;

async function loadJobs(silent = false) {
  if (!silent) loadingJobs.value = true;
  try {
    const data = await getFmeaExtractJobs({ page_size: 50 });
    jobs.value = Array.isArray(data) ? data : [];
    const active = jobs.value.some((j) => j.status === 'queued' || j.status === 'running');
    if (active && !pollTimer) {
      pollTimer = setInterval(async () => {
        await loadJobs(true);
        const still = jobs.value.some((j) => j.status === 'queued' || j.status === 'running');
        if (!still && pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      }, 3000);
    }
  } catch {
    if (!silent) jobs.value = [];
  } finally {
    if (!silent) loadingJobs.value = false;
  }
}

async function startExtract(d) {
  try {
    const job = await createFmeaExtractJob({ doc_id: d.docId });
    tab.value = 'docs';
    await loadJobs();
    if (job && job.jobId) uploadMsg.value = t('已启动抽取任务：{id}', { id: job.jobId });
  } catch (e) {
    window.alert(e.message || String(e));
  }
}

async function cancelJob(j) {
  try {
    await cancelFmeaExtractJob(j.jobId);
    await loadJobs();
  } catch (e) {
    window.alert(e.message || String(e));
  }
}

function viewJobCandidates(j) {
  candFilters.value = { status: '', job_id: j.jobId };
  candPage.value = 1;
  tab.value = 'candidates';
  loadCandidates();
}

// ── 候选审核 ───────────────────────────────────────────
const cands = ref([]);
const candTotal = ref(0);
const candPage = ref(1);
const candPageSize = 20;
const candPages = computed(() => Math.max(1, Math.ceil(candTotal.value / candPageSize)));
const loadingCands = ref(false);
const candsErr = ref('');
const candFilters = ref({ status: 'pending_review', job_id: '' });
const selectedIds = ref([]);
const allChecked = computed(() => cands.value.length > 0
  && cands.value.filter((c) => c.status === 'pending_review').every((c) => selectedIds.value.includes(c.candidateId)));

async function loadCandidates() {
  loadingCands.value = true;
  try {
    const params = { page: candPage.value, page_size: candPageSize };
    if (candFilters.value.status) params.status = candFilters.value.status;
    if (candFilters.value.job_id) params.job_id = candFilters.value.job_id;
    const data = await getFmeaCandidates(params);
    cands.value = Array.isArray(data) ? data : [];
    const m = pageMeta(data);
    candTotal.value = m ? Number(m.total || cands.value.length) : cands.value.length;
    selectedIds.value = [];
    candsErr.value = '';
  } catch (e) {
    cands.value = [];
    candsErr.value = e.message || String(e);
  } finally {
    loadingCands.value = false;
  }
}
function reloadCandidates() { candPage.value = 1; loadCandidates(); }
function onCandPageChange(p) { candPage.value = p; loadCandidates(); }
function toggleAll(ev) {
  if (ev.target.checked) {
    selectedIds.value = cands.value.filter((c) => c.status === 'pending_review').map((c) => c.candidateId);
  } else {
    selectedIds.value = [];
  }
}

const candOpen = ref(false);
const candEditMode = ref(false);
const candForm = ref(null);
const candErr = ref('');

function candidateToForm(c) {
  return {
    ...c,
    severityS: Number(c.severityS), occurrenceO: Number(c.occurrenceO),
    detectionD: Number(c.detectionD), historyFreq: Number(c.historyFreq || 0),
    reviewNote: c.reviewNote || '',
  };
}
function openCandidate(c) {
  candEditMode.value = false;
  candForm.value = candidateToForm(c);
  candErr.value = '';
  candOpen.value = true;
}
async function editCandidate(c) {
  candEditMode.value = true;
  candErr.value = '';
  try {
    const full = await getFmeaCandidate(c.candidateId);
    candForm.value = candidateToForm(full);
    candOpen.value = true;
  } catch (e) {
    candErr.value = e.message || String(e);
    candOpen.value = true;
  }
}
function candidatePayload(c) {
  return {
    process_name: c.processName, equipment_id: c.equipmentId,
    failure_mode: c.failureMode, failure_cause: c.failureCause,
    dim_category: c.dimCategory, effect: c.effect, effect_target: c.effectTarget,
    severity_s: Number(c.severityS), occurrence_o: Number(c.occurrenceO),
    detection_d: Number(c.detectionD), detect_method: c.detectMethod,
    control_measure: c.controlMeasure, history_freq: Number(c.historyFreq || 0),
  };
}
async function saveCandidate() {
  if (!candForm.value) return;
  try {
    await updateFmeaCandidate(candForm.value.candidateId, candidatePayload(candForm.value));
    candOpen.value = false;
    await Promise.all([loadCandidates(), loadMeta()]);
  } catch (e) {
    candErr.value = e.message || String(e);
  }
}
async function approveCandidateFromModal() {
  if (!candForm.value) return;
  try {
    await approveFmeaCandidate(candForm.value.candidateId, { note: candForm.value.reviewNote || undefined });
    candOpen.value = false;
    await Promise.all([loadCandidates(), loadMeta(), loadRecords()]);
  } catch (e) {
    candErr.value = e.message || String(e);
  }
}
async function rejectCandidateFromModal() {
  if (!candForm.value) return;
  try {
    await rejectFmeaCandidate(candForm.value.candidateId, { note: candForm.value.reviewNote || undefined });
    candOpen.value = false;
    await loadCandidates();
  } catch (e) {
    candErr.value = e.message || String(e);
  }
}
async function approveOne(c) {
  try {
    await approveFmeaCandidate(c.candidateId, {});
    await Promise.all([loadCandidates(), loadMeta(), loadRecords()]);
  } catch (e) {
    window.alert(e.message || String(e));
  }
}
async function rejectOne(c) {
  try {
    await rejectFmeaCandidate(c.candidateId, {});
    await loadCandidates();
  } catch (e) {
    window.alert(e.message || String(e));
  }
}
async function batchReview(action) {
  if (!selectedIds.value.length) return;
  try {
    const res = await batchReviewFmeaCandidates({ candidate_ids: selectedIds.value, action });
    await Promise.all([loadCandidates(), loadMeta(), loadRecords()]);
    if (res && res.failed) {
      window.alert(t('批量完成：成功 {ok} 条，失败 {fail} 条', { ok: res.succeeded, fail: res.failed }));
    }
  } catch (e) {
    window.alert(e.message || String(e));
  }
}

// ── 预览 ───────────────────────────────────────────────
const previewOpen = ref(false);
const previewTitle = ref('');
const previewDocId = ref('');
const previewQ = ref('');
const previewText = ref('');

async function loadPreview() {
  if (!previewDocId.value) return;
  try {
    const data = await previewKbDocument(previewDocId.value, { q: previewQ.value || undefined, fmt: 'text' });
    previewText.value = (data && data.text) || '';
  } catch (e) {
    previewText.value = e.message || String(e);
  }
}
async function openPreview(d) {
  previewTitle.value = d.title || d.docId;
  previewDocId.value = d.docId;
  previewQ.value = '';
  previewText.value = '';
  previewOpen.value = true;
  await loadPreview();
}
async function downloadDoc() {
  try {
    await downloadKbDocument(previewDocId.value, 0);
  } catch (e) {
    window.alert(e.message || String(e));
  }
}

// ── 图同步 ─────────────────────────────────────────────
const syncStats = ref(null);
const loadingSync = ref(false);
const syncMsg = ref('');

async function loadSync() {
  loadingSync.value = true;
  try {
    const data = await getFmeaGraphSyncStatus();
    syncStats.value = (data && data.status) || data || null;
    syncMsg.value = '';
  } catch (e) {
    syncMsg.value = e.message || String(e);
  } finally {
    loadingSync.value = false;
  }
}
async function runSync() {
  loadingSync.value = true;
  try {
    const res = await runFmeaGraphSync();
    syncMsg.value = t('已处理：{n} 条', { n: (res && res.processed && res.processed.length) ?? 0 });
    await loadSync();
  } catch (e) {
    syncMsg.value = e.message || String(e);
  } finally {
    loadingSync.value = false;
  }
}

// ── 标签色 ─────────────────────────────────────────────
const originTone = (o) => ({ mes: 'tag-blue', manual: 'tag-green', extract: 'tag-yellow' }[o] || 'tag-gray');
const docStatusTone = (s) => ({
  pending: 'tag-gray', parsed: 'tag-blue', chunked: 'tag-green', failed: 'tag-red', unsupported: 'tag-yellow',
}[s] || 'tag-gray');
const jobStatusTone = (s) => ({
  queued: 'tag-gray', running: 'tag-blue', review_ready: 'tag-green', failed: 'tag-red', cancelled: 'tag-yellow',
}[s] || 'tag-gray');
const candStatusTone = (s) => ({
  pending_review: 'tag-yellow', approved: 'tag-green', merged: 'tag-blue', rejected: 'tag-red',
}[s] || 'tag-gray');
const actionTone = (a) => ({ create: 'tag-green', update: 'tag-blue', duplicate: 'tag-yellow' }[a] || 'tag-gray');

onMounted(async () => {
  await Promise.all([loadMeta(), loadRecords(), loadDocs(), loadJobs()]);
});
onBeforeUnmount(() => {
  if (pollTimer) clearInterval(pollTimer);
});
</script>

<style scoped>
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 14px;
}
.form-grid label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--fs-sm);
  color: var(--c-text-2);
}
.form-grid input,
.form-grid select,
.form-grid textarea {
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-small);
  font: inherit;
  color: var(--c-text-1);
  background: var(--c-bg);
}
.form-grid .span2 { grid-column: span 2; }
.form-err { margin-top: 10px; color: var(--c-danger, #c00); font-size: var(--fs-sm); }
:deep(.modal-wide) { max-width: 880px; width: 92vw; }
.dim-legend {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin: 0 0 10px;
  padding: 8px 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-small);
  background: var(--c-primary-05, #F7F5F5);
  font-size: var(--fs-sm);
  color: var(--c-text-2);
}
.dim-legend__title { font-weight: 500; color: var(--c-text-1); }
.dim-legend__item { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.dim-legend__note { color: var(--c-text-3); font-size: var(--fs-xs); }
</style>
