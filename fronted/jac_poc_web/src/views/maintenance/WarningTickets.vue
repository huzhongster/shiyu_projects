<template>
  <div class="wt-page">
    <section class="panel wt-hero">
      <div class="wt-hero__top">
        <div>
          <div class="wt-eyebrow">{{ pageCopy.eyebrow }}</div>
          <h2 class="wt-title">{{ pageCopy.title }}</h2>
          <p class="wt-sub">{{ pageCopy.sub }}</p>
        </div>
        <div class="wt-hero__actions">
          <button class="btn btn-sm" type="button" :disabled="loading" @click="refreshAll">
            {{ loading ? t('刷新中…') : t('刷新') }}
          </button>
          <button class="btn btn-sm" type="button" @click="openSilence">{{ t('区域静默') }}</button>
          <button v-if="can('warning:config')" class="btn btn-sm" type="button" @click="openRules">{{ t('责任人规则') }}</button>
          <button v-if="can('warning:dispatch') || can('ops:execute')" class="btn btn-sm" type="button"
                  :disabled="sweeping" @click="runSweep">
            {{ sweeping ? t('扫描中…') : t('补跑超时回退') }}
          </button>
        </div>
      </div>

      <div class="wt-kpis">
        <button class="panel kpi-card wt-kpi" type="button" @click="quickStatus('待处理')">
          <span class="kpi-label">{{ t('待处理') }}</span>
          <span class="kpi-value">{{ stats.pending ?? '—' }}</span>
          <span class="kpi-foot">{{ t('等待确认/认领') }}<template v-if="stats.suppressed"> · {{ t('静默 {n}', { n: stats.suppressed }) }}</template></span>
        </button>
        <button class="panel kpi-card wt-kpi" type="button" @click="quickStatus('处理中')">
          <span class="kpi-label">{{ t('处理中 / 已派单') }}</span>
          <span class="kpi-value">{{ (stats.processing || 0) + (stats.dispatched || 0) }}</span>
          <span class="kpi-foot">{{ t('处理中 {a} · 已派单 {b}', { a: stats.processing ?? 0, b: stats.dispatched ?? 0 }) }}</span>
        </button>
        <button class="panel kpi-card wt-kpi wt-kpi--danger" :class="{ 'is-alert': (stats.overdue || 0) > 0 }" type="button"
                @click="quickOverdue">
          <span class="kpi-label">{{ t('超时未处理') }}</span>
          <span class="kpi-value">{{ stats.overdue ?? 0 }}</span>
          <span class="kpi-foot">{{ t('今日已自动退回 {n} 单', { n: stats.returnedToday ?? 0 }) }}</span>
        </button>
        <button class="panel kpi-card wt-kpi wt-kpi--ok" type="button" @click="quickStatus('已闭环')">
          <span class="kpi-label">{{ t('今日闭环') }}</span>
          <span class="kpi-value">{{ stats.closedToday ?? 0 }}</span>
          <span class="kpi-foot">{{ t('累计闭环 {n} 单', { n: stats.closed ?? 0 }) }}</span>
        </button>
      </div>
    </section>

    <section class="panel wt-main">
      <div class="wt-main__head">
        <div>
          <div class="panel-title wt-main__title">{{ pageCopy.listTitle }}</div>
          <div class="wt-main__hint">{{ t('当前账号可按服务端返回的动作执行；灰色按钮会在悬停时说明原因。') }}</div>
        </div>
        <span class="wt-clock" v-if="stats.generatedAt">{{ t('数据时钟') }} {{ stats.generatedAt }}</span>
      </div>

      <AppTabs :model-value="filters.status" :items="statusTabs" :aria-label="t('工单状态')"
               @update:model-value="setStatus" />

      <FilterBar @submit="applyFilters">
        <label class="filter-field"><span>{{ t('搜索') }}</span>
          <input v-model.trim="filters.keyword" class="search-input wt-search"
                 :placeholder="t('工单号 / 设备号 / 告警号 / 整改单号 / 处理人')" @keyup.enter="applyFilters" />
        </label>
        <label class="filter-field"><span>{{ t('等级') }}</span>
          <select v-model="filters.level" class="search-input" @change="applyFilters">
            <option value="">{{ t('全部') }}</option>
            <option v-for="lv in LEVELS" :key="lv" :value="lv">{{ lv }}</option>
          </select>
        </label>
        <label class="filter-field"><span>{{ t('类型') }}</span>
          <select v-model="filters.kind" class="search-input" @change="applyFilters">
            <option value="">{{ t('全部') }}</option>
            <option v-for="k in kindOptions" :key="k.value" :value="k.value">{{ k.label }}</option>
          </select>
        </label>
        <label class="filter-field"><span>{{ t('责任状态') }}</span>
          <select v-model="filters.ownership" class="search-input" @change="applyFilters">
            <option value="">{{ t('全部') }}</option>
            <option value="unassigned">{{ t('待指派') }}</option>
            <option value="returned">{{ t('退回待认领') }}</option>
            <option value="assigned">{{ t('处理中已认领') }}</option>
            <option value="dispatched">{{ t('已派整改') }}</option>
          </select>
        </label>
        <label class="filter-field wt-check"><input v-model="filters.mine" type="checkbox" @change="applyFilters" /><span>{{ t('只看我处理的') }}</span></label>
        <label class="filter-field wt-check"><input v-model="filters.overdue" type="checkbox" @change="applyFilters" /><span>{{ t('只看超时') }}</span></label>
        <label class="filter-field"><span>{{ t('静默') }}</span>
          <select v-model="filters.suppressed" class="search-input" @change="applyFilters">
            <option value="exclude">{{ t('不含静默') }}</option>
            <option value="include">{{ t('包含静默') }}</option>
            <option value="only">{{ t('只看静默') }}</option>
          </select>
        </label>
        <template #actions>
          <button class="btn btn-sm btn-primary" type="submit" :disabled="loading">{{ t('查询') }}</button>
          <button class="btn btn-sm" type="button" :disabled="loading" @click="resetFilters">{{ t('重置') }}</button>
        </template>
      </FilterBar>

      <div v-if="flash" class="wt-flash" :class="flashTone" role="status">{{ flash }}</div>
      <div v-if="err && !rows.length" class="wt-error">{{ err }}</div>

      <div v-if="selectedRows.length" class="wt-batch">
        <span>{{ t('已选 {n} 条', { n: selectedRows.length }) }}</span>
        <button class="btn btn-sm btn-primary" type="button" :disabled="busy || !canBatchConfirm"
                @click="openConfirm(null)">{{ t('批量确认') }}</button>
        <button class="btn btn-sm" type="button" :disabled="busy || !canBatchClose"
                @click="openClose(null)">{{ t('批量闭环') }}</button>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="clearSelection">{{ t('清空选择') }}</button>
        <span v-if="!canBatchConfirm && !canBatchClose" class="muted">{{ t('所选工单当前不可批量确认/闭环') }}</span>
      </div>

      <PageState :loading="loading" :error="err" :empty="!loading && !err && !rows.length"
                 :description="pageCopy.empty" @retry="refreshAll">
        <div class="wt-table-wrap">
          <table class="tbl wt-table">
            <thead>
              <tr>
                <th class="wt-col-check">
                  <input type="checkbox" :aria-label="t('全选可操作工单')"
                         :checked="allSelectableChecked" :disabled="!selectableRows.length"
                         @change="toggleAll" />
                </th>
                <th>{{ t('工单 / 等级') }}</th>
                <th>{{ t('设备号 / 区域') }}</th>
                <th>{{ t('发生时间 / 异常时段') }}</th>
                <th>{{ t('类型 / 规则') }}</th>
                <th>{{ t('状态 / 处理人') }}</th>
                <th>{{ t('处理时限') }}</th>
                <th>{{ t('操作') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in rows" :key="r.ticketNo"
                  :class="{ 'wt-row-closed': r.status === '已闭环', 'wt-row-overdue': r.overdue, 'wt-row-muted': r.suppressed }">
                <td class="wt-col-check">
                  <input type="checkbox" :aria-label="t('选择工单 {no}', { no: r.ticketNo })"
                         :checked="selectedIds.includes(r.ticketNo)" :disabled="!selectable(r)"
                         @change="toggleSelect(r)" />
                </td>
                <td>
                  <button class="wt-link" type="button" :title="t('查看工单详情与操作流水')" @click="openDetail(r)">{{ r.ticketNo }}</button>
                  <div class="wt-inline-tags">
                    <span class="tag" :class="lvlTag(r.level)">{{ r.level }}</span>
                    <span v-if="r.suppressed" class="tag tag-gray">{{ t('区域静默') }}</span>
                    <span v-if="r.isLegacy" class="tag tag-gray">{{ t('历史') }}</span>
                  </div>
                  <div v-if="r.signalRecovered" class="wt-mini wt-mini--ok">{{ t('信号已恢复') }}</div>
                </td>
                <td>
                  <div class="wt-device mono">{{ r.deviceCode || '—' }}</div>
                  <div class="wt-mini">{{ r.deviceName || r.entity || '—' }}</div>
                  <div class="wt-mini">{{ r.areaName || t('区域未识别') }}</div>
                </td>
                <td>
                  <div class="wt-time">{{ r.occurredAt || '—' }}</div>
                  <div class="wt-mini" v-if="hasWindow(r)">{{ t('异常时段') }} {{ shortTime(r.windowStart) }} ~ {{ shortTime(r.windowEnd) }}</div>
                </td>
                <td>
                  <div>{{ r.kindName }}<span v-if="r.ruleCode" class="tag tag-blue wt-rule">{{ r.ruleCode }}</span></div>
                  <div class="wt-mini wt-title-text" :title="r.title">{{ r.title }}</div>
                </td>
                <td>
                  <span class="tag" :class="statusTone(r.status)">{{ r.status }}</span>
                  <div v-if="r.assigneeName" class="wt-assignee">{{ t('处理人') }} <b>{{ r.assigneeName }}</b></div>
                  <div v-if="r.assigneeName && r.assigneeDept" class="wt-mini">{{ r.assigneeDept }}<template v-if="r.backupAssigneeName"> · {{ t('备份') }} {{ r.backupAssigneeName }}</template></div>
                  <div v-if="r.assigneeName && r.assignSource" class="wt-mini">{{ sourceLabel(r.assignSource) }}</div>
                  <div v-if="!r.assigneeName && r.rwNo" class="wt-mini">{{ t('历史派单，待指定处理人') }}</div>
                  <div v-else-if="!r.assigneeName && r.returnCount" class="wt-mini wt-mini--warn">{{ t('退回待认领') }}</div>
                  <div v-else-if="!r.assigneeName" class="wt-mini">{{ t('待指派') }}</div>
                  <div v-if="r.rwNo" class="wt-mini">{{ t('整改单') }} {{ r.rwNo }}</div>
                </td>
                <td>
                  <template v-if="r.status === '处理中'">
                    <div class="wt-due" :class="{ 'is-over': r.overdue }">{{ dueLabel(r) }}</div>
                    <div class="wt-mini">{{ r.handleDueAt ? shortTime(r.handleDueAt) : '—' }}</div>
                    <div v-if="r.returnCount" class="wt-mini wt-mini--warn">{{ t('已退回 {n} 次', { n: r.returnCount }) }}</div>
                  </template>
                  <span v-else class="wt-mini">—</span>
                </td>
                <td class="wt-actions-cell">
                  <div class="wt-actions">
                    <button class="btn btn-sm wt-evidence-btn" type="button" @click="viewEvidence(r)">
                      {{ evidenceButtonLabel(r) }}
                    </button>
                    <button v-if="r.status === '待处理'" class="btn btn-sm btn-primary" type="button"
                            :disabled="!r.actions.confirm" :title="r.disabledReasons.confirm || ''"
                            @click="openConfirm(r)">{{ t('确认并认领') }}</button>
                    <button v-else-if="r.status === '处理中' && !r.actions.close" class="btn btn-sm" type="button" disabled
                            :title="r.disabledReasons.confirm || r.disabledReasons.close || t('已被认领')">
                      {{ r.assigneeName ? t('已认领') : t('确认') }}
                    </button>
                    <button v-if="r.actions.close" class="btn btn-sm btn-primary" type="button" @click="openClose(r)">
                      {{ t('闭环') }}
                    </button>
                    <button v-if="r.actions.dispatch" class="btn btn-sm" type="button" @click="openDispatch(r)">{{ t('派单') }}</button>
                    <button v-if="r.actions.reassign" class="btn btn-sm" type="button" @click="openReassign(r)">{{ t('转派') }}</button>
                    <button v-if="r.actions.reopen" class="btn btn-sm" type="button" @click="openReopen(r)">{{ t('回撤闭环') }}</button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <AppPager :page="page" :pages="pages" :total="total"
                  :total-label="t('共 {n} 条', { n: total })" :aria-label="t('预警工单分页')"
                  @change="onPage" />
      </PageState>
    </section>

    <!-- 确认并认领 -->
    <AppModal :open="modal.type === 'confirm'" :title="confirmTitle" @close="closeModal">
      <div v-if="modal.rows && modal.rows.length" class="wt-modal-body">
        <div v-if="modal.rows.length > 1" class="wt-batch-list">
          <span v-for="r in modal.rows" :key="r.ticketNo" class="wt-chip">{{ r.ticketNo }} · {{ r.deviceCode || r.entity || '—' }}</span>
        </div>
        <div class="wt-field">
          <label>{{ t('处理时限') }} <b class="wt-required">*</b></label>
          <div class="wt-presets">
            <button v-for="p in duePresets" :key="p.minutes" type="button" class="wt-preset"
                    :class="{ on: modal.duePreset === String(p.minutes) }"
                    @click="modal.duePreset = String(p.minutes)">{{ p.label }}</button>
            <button type="button" class="wt-preset" :class="{ on: modal.duePreset === 'custom' }"
                    @click="modal.duePreset = 'custom'">{{ t('自定义') }}</button>
          </div>
          <input v-if="modal.duePreset === 'custom'" v-model="modal.customDue" type="datetime-local" class="wt-input" />
          <p class="wt-help">{{ t('确认后你将成为处理人；超时未处理将自动退回待处理并通知你。') }}</p>
        </div>
        <div class="wt-field">
          <label>{{ t('确认说明（可选）') }}</label>
          <textarea v-model.trim="modal.note" class="wt-textarea" rows="2" maxlength="500"
                    :placeholder="t('例如：已联系设备工程师现场确认')"></textarea>
        </div>
        <div v-if="modal.error" class="wt-form-error">{{ modal.error }}</div>
        <div v-if="modal.result" class="wt-result">
          <div class="wt-result__head">{{ t('批量结果：成功 {a} / 失败 {b}', { a: modal.result.succeeded, b: modal.result.failed }) }}</div>
          <div v-for="item in modal.result.results" :key="item.id" class="wt-result__row" :class="{ fail: !item.ok }">
            <b>{{ item.id }}</b>
            <span>{{ item.ok ? t('已确认') : (item.error && item.error.message) || t('失败') }}</span>
          </div>
        </div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="closeModal">{{ modal.result ? t('关闭') : t('取消') }}</button>
        <button v-if="!modal.result" class="btn btn-sm btn-primary" type="button" :disabled="busy" @click="submitConfirm">
          {{ busy ? t('提交中…') : t('确认并认领') }}
        </button>
      </template>
    </AppModal>

    <!-- 闭环 -->
    <AppModal :open="modal.type === 'close'" :title="closeTitle" @close="closeModal">
      <div v-if="modal.rows && modal.rows.length" class="wt-modal-body">
        <div v-if="modal.rows.length > 1" class="wt-batch-list">
          <span v-for="r in modal.rows" :key="r.ticketNo" class="wt-chip">{{ r.ticketNo }} · {{ r.assigneeName || '—' }}</span>
        </div>
        <div class="wt-field">
          <label>{{ t('闭环类型') }} <b class="wt-required">*</b></label>
          <div class="wt-presets">
            <button v-for="ct in closeTypes" :key="ct.code" type="button" class="wt-preset"
                    :class="{ on: modal.closeType === ct.code, danger: ct.code === '误报' && modal.closeType === ct.code }"
                    @click="setCloseType(ct.code)">{{ ct.label || ct.code }}</button>
          </div>
        </div>
        <div class="wt-field" v-if="activeCloseType && activeCloseType.requiresReason">
          <label>{{ t('误报原因') }} <b class="wt-required">*</b></label>
          <select v-model="modal.reasonCode" class="wt-input">
            <option value="">{{ t('请选择原因码') }}</option>
            <option v-for="rc in activeCloseType.reasonCodes || []" :key="rc.code" :value="rc.code">{{ rc.label || rc.code }}</option>
          </select>
        </div>
        <div class="wt-field" v-if="modal.rows.length === 1">
          <label>{{ t('闭环处置说明') }} <b class="wt-required">*</b></label>
          <textarea v-model.trim="modal.note" class="wt-textarea" rows="3" maxlength="1000"
                    :placeholder="t('必填：说明已采取的措施或误报依据')"></textarea>
        </div>
        <template v-else>
          <div class="wt-field">
            <label>{{ t('统一闭环处置说明') }} <b v-if="!modal.perRow" class="wt-required">*</b></label>
            <textarea v-model.trim="modal.note" class="wt-textarea" rows="2" maxlength="1000" :disabled="modal.perRow"
                      :placeholder="t('统一说明：将写入每一张选中的工单')"></textarea>
            <label class="wt-inline-check"><input v-model="modal.perRow" type="checkbox" />{{ t('按工单分别填写说明') }}</label>
          </div>
          <div v-if="modal.perRow" class="wt-per-row">
            <div v-for="r in modal.rows" :key="r.ticketNo" class="wt-field">
              <label>{{ r.ticketNo }} <span class="wt-mini">{{ r.deviceCode || r.entity || '—' }}</span> <b class="wt-required">*</b></label>
              <textarea v-model.trim="modal.rowNotes[r.ticketNo]" class="wt-textarea" rows="2" maxlength="1000"
                        :placeholder="t('填写该工单的处置说明')"></textarea>
            </div>
          </div>
        </template>
        <div v-if="modal.rows.length > 1" class="wt-help">{{ t('批量闭环逐单校验，一项失败不影响其他项。') }}</div>
        <div v-if="modal.error" class="wt-form-error">{{ modal.error }}</div>
        <div v-if="modal.result" class="wt-result">
          <div class="wt-result__head">{{ t('批量结果：成功 {a} / 失败 {b}', { a: modal.result.succeeded, b: modal.result.failed }) }}</div>
          <div v-for="item in modal.result.results" :key="item.id" class="wt-result__row" :class="{ fail: !item.ok }">
            <b>{{ item.id }}</b>
            <span>{{ item.ok ? t('已闭环') : (item.error && item.error.message) || t('失败') }}</span>
          </div>
        </div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="closeModal">{{ modal.result ? t('关闭') : t('取消') }}</button>
        <button v-if="!modal.result" class="btn btn-sm btn-primary" type="button" :disabled="busy" @click="submitClose">
          {{ busy ? t('提交中…') : t('提交闭环') }}
        </button>
      </template>
    </AppModal>

    <!-- 派单 -->
    <AppModal :open="modal.type === 'dispatch'" :title="t('派单至整改工单')" @close="closeModal">
      <div v-if="modal.row" class="wt-modal-body">
        <div class="wt-target">
          <b>{{ modal.row.ticketNo }}</b> · {{ modal.row.deviceCode || modal.row.entity || '—' }}
          <span class="wt-mini">{{ modal.row.title }}</span>
        </div>
        <div v-if="modal.candidateLoading" class="wt-help">{{ t('正在读取责任人推荐…') }}</div>
        <template v-else>
          <div v-if="modal.recommended" class="wt-reco">
            <div class="wt-reco__top">
              <div>
                <span class="wt-reco__eyebrow">{{ t('推荐主责人') }}</span>
                <b>{{ modal.recommended.name }} · {{ modal.recommended.dept || t('未维护部门') }}</b>
                <div class="wt-mini">{{ modal.recommended.basis }} · {{ channelSummary(modal.recommended) }} · {{ t('当前待办 {n} 单', { n: modal.recommended.openCount || 0 }) }}</div>
              </div>
              <button class="btn btn-sm" type="button" @click="applyRecommendation">{{ t('采用推荐') }}</button>
            </div>
          </div>
          <div v-if="modal.conflicts && modal.conflicts.length" class="wt-warn-box">
            {{ t('命中多条同级责任人规则且主责人不同，请人工选择：') }}
            <span v-for="c in modal.conflicts" :key="c.ruleId" class="wt-chip">{{ c.primaryName }}（{{ c.basis }}）</span>
          </div>
          <p v-else-if="!modal.recommended && modal.candidateReason" class="wt-help">{{ modal.candidateReason }}</p>
          <div class="wt-field">
            <label>{{ t('主责人') }} <b class="wt-required">*</b></label>
            <select :value="modal.assigneeUid" class="wt-input" @change="onAssigneeChange($event.target.value)">
              <option value="">{{ t('请选择主责人') }}</option>
              <option v-for="u in modal.candidates" :key="u.uid" :value="u.uid" :disabled="!u.eligible">
                {{ u.name }}{{ u.dept ? ' · ' + u.dept : '' }}（{{ channelSummary(u) || t('无可用渠道') }}）{{ u.eligible ? '' : ' · 不可指派' }}
              </option>
            </select>
          </div>
          <div v-if="modal.assigneeUid && selectedCandidate && !selectedCandidate.eligible" class="wt-warn-box">
            {{ (selectedCandidate.reasons || []).join('；') }}
          </div>
          <div v-if="selectedCandidate" class="wt-owner-card">
            <div><span>{{ t('责任部门') }}</span><b>{{ selectedCandidate.dept || '—' }}</b></div>
            <div><span>{{ t('可用渠道') }}</span><b>{{ channelSummary(selectedCandidate) || '—' }}</b></div>
            <div><span>{{ t('当前未闭环') }}</span><b>{{ selectedCandidate.openCount || 0 }} {{ t('单') }}</b></div>
          </div>
          <div class="wt-field">
            <label>{{ t('备份人（可选）') }}</label>
            <select :value="modal.backupUid" class="wt-input" @change="onBackupChange($event.target.value)">
              <option value="">{{ t('不设置备份人') }}</option>
              <option v-for="u in backupCandidates" :key="u.uid" :value="u.uid">{{ u.name }}{{ u.dept ? ' · ' + u.dept : '' }}</option>
            </select>
            <p class="wt-help">{{ t('备份人接收知会与升级提醒，不因此获得闭环权限。') }}</p>
          </div>
          <div class="wt-field">
            <label>{{ t('计划完成时间') }} <b class="wt-required">*</b></label>
            <input v-model="modal.planFinish" type="date" class="wt-input" />
          </div>
          <div class="wt-field">
            <label>{{ t('初始整改措施') }}</label>
            <textarea v-model.trim="modal.measure" class="wt-textarea" rows="3" maxlength="1000"
                      :placeholder="t('缺省带入预警详情')"></textarea>
          </div>
          <div class="wt-field">
            <label>{{ t('派单说明（可选）') }}</label>
            <input v-model.trim="modal.note" class="wt-input" maxlength="500" />
          </div>
          <div v-if="modal.preview" class="wt-preview">
            <div class="wt-preview__title">{{ t('通知预览') }}</div>
            <div v-for="item in previewItems" :key="item.key" class="wt-preview__row">
              <b>{{ item.name }}</b>
              <span class="wt-mini">{{ item.roleLabel }}</span>
              <template v-if="item.selected && item.selected.length">
                <span v-for="ch in item.selected" :key="ch" class="tag tag-blue">{{ channelLabel(ch) }}</span>
              </template>
              <span v-else class="wt-mini wt-mini--warn">{{ t('当前无可用渠道，将记录为无法触达') }}</span>
            </div>
            <div v-for="w in modal.preview.warnings || []" :key="w" class="wt-mini wt-mini--warn">{{ w }}</div>
          </div>
          <p class="wt-help">{{ t('派单会创建一张关联整改工单；提交后将按等级通知主责人，整改工单闭环后当前工单才能闭环。') }}</p>
        </template>
        <div v-if="modal.error" class="wt-form-error">{{ modal.error }}</div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="closeModal">{{ t('取消') }}</button>
        <button class="btn btn-sm btn-primary" type="button" :disabled="busy || !modal.assigneeUid || (selectedCandidate && !selectedCandidate.eligible)" @click="submitDispatch">
          {{ busy ? t('提交中…') : t('确认派单') }}
        </button>
      </template>
    </AppModal>

    <!-- 转派 -->
    <AppModal :open="modal.type === 'reassign'" :title="t('转派处理人')" @close="closeModal">
      <div v-if="modal.row" class="wt-modal-body">
        <div class="wt-target">
          <b>{{ modal.row.ticketNo }}</b> · {{ t('当前处理人') }} {{ modal.row.assigneeName || '—' }}
        </div>
        <div v-if="modal.candidateLoading" class="wt-help">{{ t('正在读取责任人候选…') }}</div>
        <template v-else>
          <div v-if="modal.recommended && modal.recommended.uid !== modal.assigneeUid" class="wt-reco">
            <div class="wt-reco__top">
              <div>
                <span class="wt-reco__eyebrow">{{ t('规则推荐') }}</span>
                <b>{{ modal.recommended.name }} · {{ modal.recommended.dept || t('未维护部门') }}</b>
                <div class="wt-mini">{{ modal.recommended.basis }} · {{ channelSummary(modal.recommended) }}</div>
              </div>
              <button class="btn btn-sm" type="button" @click="applyRecommendation">{{ t('采用推荐') }}</button>
            </div>
          </div>
          <div v-if="modal.conflicts && modal.conflicts.length" class="wt-warn-box">
            {{ t('责任人规则存在冲突，请人工选择。') }}
          </div>
          <div class="wt-field">
            <label>{{ t('新主责人') }} <b class="wt-required">*</b></label>
            <select :value="modal.assigneeUid" class="wt-input" @change="onAssigneeChange($event.target.value)">
              <option value="">{{ t('请选择主责人') }}</option>
              <option v-for="u in modal.candidates" :key="u.uid" :value="u.uid" :disabled="!u.eligible">
                {{ u.name }}{{ u.dept ? ' · ' + u.dept : '' }}（{{ channelSummary(u) || t('无可用渠道') }}）{{ u.eligible ? '' : ' · 不可指派' }}
              </option>
            </select>
          </div>
          <div v-if="selectedCandidate" class="wt-owner-card">
            <div><span>{{ t('责任部门') }}</span><b>{{ selectedCandidate.dept || '—' }}</b></div>
            <div><span>{{ t('可用渠道') }}</span><b>{{ channelSummary(selectedCandidate) || '—' }}</b></div>
            <div><span>{{ t('当前未闭环') }}</span><b>{{ selectedCandidate.openCount || 0 }} {{ t('单') }}</b></div>
          </div>
          <div class="wt-field">
            <label>{{ t('备份人（可选）') }}</label>
            <select :value="modal.backupUid" class="wt-input" @change="onBackupChange($event.target.value)">
              <option value="">{{ t('不设置备份人') }}</option>
              <option v-for="u in backupCandidates" :key="u.uid" :value="u.uid">{{ u.name }}{{ u.dept ? ' · ' + u.dept : '' }}</option>
            </select>
          </div>
          <div class="wt-field">
            <label>{{ t('新处理时限（可选）') }}</label>
            <input v-model="modal.dueAt" type="datetime-local" class="wt-input" />
            <p class="wt-help">{{ t('不修改则保留原时限；原时限已过则按默认时限重算。') }}</p>
          </div>
          <div class="wt-field">
            <label>{{ t('转派原因') }} <b class="wt-required">*</b></label>
            <textarea v-model.trim="modal.reason" class="wt-textarea" rows="2" maxlength="500"
                      :placeholder="t('例如：原处理人临时调班')"></textarea>
          </div>
          <div v-if="modal.preview" class="wt-preview">
            <div class="wt-preview__title">{{ t('通知预览') }}</div>
            <div v-for="item in previewItems" :key="item.key" class="wt-preview__row">
              <b>{{ item.name }}</b>
              <span class="wt-mini">{{ item.roleLabel }}</span>
              <template v-if="item.selected && item.selected.length">
                <span v-for="ch in item.selected" :key="ch" class="tag tag-blue">{{ channelLabel(ch) }}</span>
              </template>
              <span v-else class="wt-mini wt-mini--warn">{{ t('当前无可用渠道') }}</span>
            </div>
          </div>
          <p class="wt-help">{{ t('转派会通知新主责人与原主责人，并取消原主责人尚未发送的提醒。') }}</p>
        </template>
        <div v-if="modal.error" class="wt-form-error">{{ modal.error }}</div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="closeModal">{{ t('取消') }}</button>
        <button class="btn btn-sm btn-primary" type="button" :disabled="busy || !modal.assigneeUid || (selectedCandidate && !selectedCandidate.eligible)" @click="submitReassign">
          {{ busy ? t('提交中…') : t('确认转派') }}
        </button>
      </template>
    </AppModal>

    <!-- 回撤闭环 -->
    <AppModal :open="modal.type === 'reopen'" :title="t('回撤误提交的闭环')" @close="closeModal">
      <div v-if="modal.row" class="wt-modal-body">
        <div class="wt-target">
          <b>{{ modal.row.ticketNo }}</b> · {{ t('原闭环') }} {{ modal.row.closeType || '—' }} / {{ modal.row.closedByName || '—' }}
        </div>
        <div class="wt-warn-box">
          {{ t('回撤会作废最近一次闭环记录（保留流水），把工单恢复到处理中；不会自动重开关联整改工单或撤销知识库文档。') }}
        </div>
        <div class="wt-field">
          <label>{{ t('回撤原因') }} <b class="wt-required">*</b></label>
          <textarea v-model.trim="modal.reason" class="wt-textarea" rows="3" maxlength="500"
                    :placeholder="t('必填：说明为什么需要撤销这次闭环')"></textarea>
        </div>
        <div v-if="modal.error" class="wt-form-error">{{ modal.error }}</div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="closeModal">{{ t('取消') }}</button>
        <button class="btn btn-sm btn-primary" type="button" :disabled="busy" @click="submitReopen">
          {{ busy ? t('提交中…') : t('确认回撤') }}
        </button>
      </template>
    </AppModal>

    <!-- 详情 -->
    <AppModal :open="modal.type === 'detail'" :title="detailTitle" body-class="wt-modal-wide" @close="closeModal">
      <div v-if="detailLoading" class="wt-modal-body"><div class="wt-help">{{ t('加载工单详情…') }}</div></div>
      <div v-else-if="detail" class="wt-modal-body wt-detail">
        <div class="wt-detail__top">
          <div class="wt-detail__device">
            <b class="mono">{{ detail.deviceCode || '—' }}</b>
            <span>{{ detail.deviceName || detail.entity || '—' }}</span>
            <span class="tag tag-gray">{{ detail.areaName || t('区域未识别') }}</span>
          </div>
          <button class="btn btn-sm btn-primary" type="button" @click="viewEvidence(detail)">{{ t('查看设备异常') }}</button>
        </div>
        <div class="wt-detail__grid">
          <div><span>{{ t('发生时间') }}</span><b>{{ detail.occurredAt || '—' }}</b></div>
          <div><span>{{ t('异常时段') }}</span><b>{{ shortTime(detail.windowStart) }} ~ {{ shortTime(detail.windowEnd) }}</b></div>
          <div><span>{{ t('类型 / 规则') }}</span><b>{{ detail.kindName }} {{ detail.ruleCode || '' }}</b></div>
          <div><span>{{ t('等级') }}</span><b>{{ detail.level }}</b></div>
          <div><span>{{ t('状态') }}</span><b>{{ detail.status }}</b></div>
          <div><span>{{ t('主责人 / 部门') }}</span><b>{{ detail.assigneeName || '—' }}{{ detail.assigneeDept ? ' · ' + detail.assigneeDept : '' }}</b></div>
          <div><span>{{ t('责任来源 / 备份') }}</span><b>{{ sourceLabel(detail.assignSource) || '—' }}{{ detail.backupAssigneeName ? ' · ' + t('备份 {n}', { n: detail.backupAssigneeName }) : '' }}</b></div>
          <div><span>{{ t('处理时限') }}</span><b>{{ detail.handleDueAt || '—' }}</b></div>
          <div><span>{{ t('关联整改单') }}</span><b>{{ detail.rwNo || '—' }} {{ detail.linkedRectify ? '· ' + detail.linkedRectify.status : '' }}</b></div>
        </div>
        <div class="wt-detail__block">
          <span>{{ t('预警说明') }}</span>
          <p>{{ detail.title }}</p>
          <p class="wt-mini">{{ detail.detail }}</p>
        </div>
        <div v-if="detail.closeType" class="wt-detail__block">
          <span>{{ t('闭环结论') }}</span>
          <p><b>{{ detail.closeType }}</b> · {{ detail.closedByName || '—' }} · {{ detail.closedAt }}</p>
          <p>{{ detail.closeNote }}</p>
        </div>
        <div class="wt-detail__block">
          <span>{{ t('通知记录') }}<template v-if="(detail.notifications || []).length"> · {{ detail.notifications.length }}</template></span>
          <div v-if="!(detail.notifications || []).length" class="wt-help">{{ t('暂无通知记录') }}</div>
          <div v-else class="wt-notify-table-wrap">
            <table class="wt-notify-table">
              <thead>
                <tr><th>{{ t('事件') }}</th><th>{{ t('渠道') }}</th><th>{{ t('接收人') }}</th><th>{{ t('状态') }}</th><th>{{ t('操作') }}</th></tr>
              </thead>
              <tbody>
                <tr v-for="n in detail.notifications" :key="n.id">
                  <td>{{ n.eventLabel }}<div v-if="n.cancelReason" class="wt-mini">{{ n.cancelReason }}</div></td>
                  <td>{{ n.channelLabel }}</td>
                  <td>{{ n.recipientName || '—' }}<div v-if="n.targetMasked" class="wt-mini">{{ n.targetMasked }}</div></td>
                  <td>
                    <span class="tag" :class="notifyTone(n.status)">{{ n.statusLabel }}</span>
                    <div v-if="n.lastError" class="wt-mini wt-mini--warn" :title="n.lastError">{{ n.lastError }}</div>
                    <div v-if="n.attempts" class="wt-mini">{{ t('尝试 {n} 次', { n: n.attempts }) }}</div>
                  </td>
                  <td>
                    <button v-if="canRetryNotification(n)" class="btn btn-sm" type="button" :disabled="notifyBusy"
                            @click="retryNotify(n)">{{ t('重发') }}</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div class="wt-detail__block">
          <span>{{ t('操作流水') }}</span>
          <div class="wt-timeline">
            <div v-for="a in detail.timeline || []" :key="a.id" class="wt-timeline__item">
              <i :class="{ voided: a.voidedByActionId }"></i>
              <div>
                <b>{{ actionLabel(a.action) }}</b>
                <span>{{ a.at }} · {{ a.actorName || '系统' }}</span>
                <p v-if="a.note">{{ a.note }}<template v-if="a.reasonCode"> · {{ a.reasonCode }}</template></p>
                <p v-if="a.voidedByActionId" class="wt-mini wt-mini--warn">{{ t('该闭环已被回撤作废') }}</p>
              </div>
            </div>
          </div>
        </div>
      </div>
      <template #footer>
        <button v-if="detail && detail.assigneeUid && detail.status !== '已闭环' && can('warning:dispatch')"
                class="btn btn-sm" type="button" :disabled="notifyBusy" @click="notifyCurrentOwner">
          {{ notifyBusy ? t('提交中…') : t('再次通知责任人') }}
        </button>
        <button class="btn btn-sm" type="button" @click="closeModal">{{ t('关闭') }}</button>
      </template>
    </AppModal>

    <!-- 设备异常证据 / 内嵌时序曲线 -->
    <AppModal :open="modal.type === 'evidence'" :title="t('设备异常与时段曲线')" body-class="wt-modal-wide" @close="closeModal">
      <div v-if="modal.row" class="wt-modal-body">
        <div class="wt-detail__top">
          <div class="wt-detail__device">
            <b class="mono">{{ modal.row.deviceCode || '—' }}</b>
            <span>{{ modal.row.areaName || t('区域未识别') }}</span>
            <span class="tag tag-gray">{{ modal.row.kindName }}</span>
          </div>
          <button v-if="evidenceJump" class="btn btn-sm btn-primary" type="button" @click="goEvidence(modal.row)">{{ evidenceJump.label }}</button>
        </div>
        <div class="wt-detail__grid">
          <div><span>{{ t('发生时间') }}</span><b>{{ modal.row.occurredAt }}</b></div>
          <div><span>{{ t('异常时段') }}</span><b>{{ shortTime(modal.row.windowStart) }} ~ {{ shortTime(modal.row.windowEnd) }}</b></div>
          <div><span>{{ t('指标 / 规则') }}</span><b>{{ modal.row.metric || modal.row.param || '—' }} · {{ modal.row.ruleName || modal.row.ruleCode || '—' }}</b></div>
          <div><span>{{ t('实测 / 阈值') }}</span><b>{{ modal.row.value ?? '—' }} / {{ modal.row.threshold ?? '—' }}</b></div>
        </div>
        <p class="wt-detail__desc">{{ modal.row.title }}</p>
        <p class="wt-mini">{{ modal.row.detail }}</p>
        <AskChartCard v-if="evidenceChart" :chart="evidenceChart" />
        <div v-else class="wt-empty-evidence">
          {{ evidenceJump
            ? t('该类型没有可直接绘制的时间序列点位；可点击右上角进入对应业务详情页查看。')
            : t('该类型暂无独立曲线或业务详情页，请查看预警说明与操作流水。') }}
        </div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" @click="closeModal">{{ t('关闭') }}</button>
      </template>
    </AppModal>

    <!-- 区域静默 -->
    <AppModal :open="modal.type === 'silence'" :title="t('区域不生产静默')" body-class="wt-modal-wide" @close="closeModal">
      <div class="wt-modal-body">
        <div class="wt-warn-box">
          {{ t('静默只抑制区域内与时段重叠的未闭环预警（不提示、不计超时），不删除数据；可在下方撤销并恢复。') }}
        </div>

        <div class="wt-silence-grid">
          <div class="wt-detail__block">
            <span>{{ t('新建静默窗口') }}</span>
            <div class="wt-field">
              <label>{{ t('区域') }} <b class="wt-required">*</b></label>
              <select v-model="silenceForm.areaName" class="wt-input" @change="silencePreview = null">
                <option value="">{{ t('请选择区域') }}</option>
                <option v-for="a in silenceAreas" :key="a.areaName" :value="a.areaName">
                  {{ a.areaName }}（未闭环 {{ a.openCount }}）{{ a.silenced ? ' · 静默中' : '' }}
                </option>
              </select>
            </div>
            <div class="wt-silence-times">
              <div class="wt-field">
                <label>{{ t('开始') }}</label>
                <input v-model="silenceForm.start" type="datetime-local" class="wt-input" />
              </div>
              <div class="wt-field">
                <label>{{ t('结束') }}</label>
                <input v-model="silenceForm.end" type="datetime-local" class="wt-input" />
              </div>
            </div>
            <div class="wt-field">
              <label>{{ t('原因') }}</label>
              <select v-model="silenceForm.reasonCode" class="wt-input">
                <option value="planned_stop">{{ t('计划停产') }}</option>
                <option value="maintenance">{{ t('设备检修') }}</option>
                <option value="model_change">{{ t('换型/换线') }}</option>
                <option value="line_stop">{{ t('临时停线') }}</option>
                <option value="other">{{ t('其他') }}</option>
              </select>
            </div>
            <div class="wt-field">
              <label>{{ t('备注') }}</label>
              <input v-model.trim="silenceForm.note" class="wt-input" maxlength="500" :placeholder="t('例如：计划停产一天')" />
            </div>
            <label class="wt-inline-check"><input v-model="silenceForm.suppressOpen" type="checkbox" />{{ t('同时抑制时段内已有未闭环工单') }}</label>
            <div class="wt-silence-actions">
              <button class="btn btn-sm" type="button" :disabled="silenceBusy || !silenceForm.areaName" @click="doSilencePreview">
                {{ t('预览影响') }}
              </button>
              <button class="btn btn-sm btn-primary" type="button" :disabled="silenceBusy" @click="submitSilence">
                {{ silenceBusy ? t('提交中…') : t('确认静默') }}
              </button>
            </div>
            <div v-if="silencePreview" class="wt-help">
              {{ t('将影响 {n} 张未闭环工单', { n: silencePreview.affected }) }}
              <template v-if="silencePreview.sampleTicketNos && silencePreview.sampleTicketNos.length">
                ：{{ silencePreview.sampleTicketNos.join('、') }}
              </template>
            </div>
            <div v-if="silenceError" class="wt-form-error">{{ silenceError }}</div>
          </div>

          <div class="wt-detail__block">
            <span>{{ t('当前 / 历史静默') }}</span>
            <div v-if="!silences.length" class="wt-help">{{ t('暂无静默记录') }}</div>
            <div v-for="s in silences" :key="s.id" class="wt-silence-item">
              <div>
                <b>{{ s.areaName }}</b>
                <span class="tag" :class="silenceTone(s.status)">{{ silenceLabel(s.status) }}</span>
              </div>
              <div class="wt-mini">{{ s.startAt }} ~ {{ s.endAt }} · {{ s.createdBy || '—' }}</div>
              <div class="wt-mini">{{ s.reasonLabel }} {{ s.note ? '· ' + s.note : '' }}</div>
              <template v-if="s.status === 'active' || s.status === 'upcoming'">
                <div class="wt-silence-revoke" v-if="silenceRevoke && silenceRevoke.id === s.id">
                  <label class="wt-inline-check">
                    <input v-model="silenceRevoke.restore" type="checkbox" />{{ t('恢复被该窗口抑制的未闭环工单') }}
                  </label>
                  <input v-model.trim="silenceRevoke.note" class="wt-input" maxlength="300" :placeholder="t('撤销原因（可选）')" />
                  <div class="wt-silence-actions">
                    <button class="btn btn-sm btn-primary" type="button" :disabled="silenceBusy" @click="submitRevoke(s)">{{ t('确认撤销') }}</button>
                    <button class="btn btn-sm" type="button" :disabled="silenceBusy" @click="silenceRevoke = null">{{ t('取消') }}</button>
                  </div>
                </div>
                <button v-else class="btn btn-sm" type="button" @click="silenceRevoke = { id: s.id, restore: true, note: '' }">{{ t('撤销静默') }}</button>
              </template>
            </div>
          </div>
        </div>
        <div v-if="silenceFlash" class="wt-flash wt-flash--ok">{{ silenceFlash }}</div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" @click="closeModal">{{ t('关闭') }}</button>
      </template>
    </AppModal>

    <!-- 责任人推荐规则 -->
    <AppModal :open="modal.type === 'rules'" :title="t('责任人推荐规则')" body-class="wt-modal-wide" @close="closeModal">
      <div class="wt-modal-body">
        <div class="wt-warn-box">
          {{ t('规则只用于推荐主责人和备份人，派单仍需人工确认；同级规则冲突时不会自动选人。') }}
        </div>
        <div class="wt-rule-list">
          <div v-if="!ruleRows.length" class="wt-help">{{ t('暂无责任人规则，可在下方新增。') }}</div>
          <div v-for="r in ruleRows" :key="r.id" class="wt-rule-item">
            <div class="wt-rule-item__main">
              <b>{{ r.ruleName || t('未命名规则') }}</b>
              <span class="tag" :class="r.enabled ? 'tag-green' : 'tag-gray'">{{ r.enabled ? t('启用') : t('停用') }}</span>
              <span class="wt-mini">{{ ruleScope(r) }} · {{ t('主责') }} {{ r.primaryName }}（{{ r.primaryDept || '—' }}） · {{ t('备份') }} {{ r.backupName || '—' }} · {{ t('组') }} {{ r.escalationGroup }} · {{ t('优先级') }} {{ r.priority }}</span>
            </div>
            <button class="btn btn-sm" type="button" @click="editRule(r)">{{ t('编辑') }}</button>
          </div>
        </div>
        <div class="wt-detail__block">
          <span>{{ ruleEditingId ? t('编辑规则') : t('新增规则') }}</span>
          <div class="wt-rule-grid">
            <div class="wt-field">
              <label>{{ t('规则名称') }}</label>
              <input v-model.trim="ruleForm.ruleName" class="wt-input" maxlength="64" :placeholder="t('例如：涂装车间时序异常')" />
            </div>
            <div class="wt-field">
              <label>{{ t('优先级') }}</label>
              <input v-model.number="ruleForm.priority" class="wt-input" type="number" step="1" />
            </div>
            <div class="wt-field">
              <label>{{ t('区域（可空）') }}</label>
              <input v-model.trim="ruleForm.areaName" class="wt-input" maxlength="128" />
            </div>
            <div class="wt-field">
              <label>{{ t('设备号（可空，优先级最高）') }}</label>
              <input v-model.trim="ruleForm.deviceCode" class="wt-input" maxlength="128" />
            </div>
            <div class="wt-field">
              <label>{{ t('异常类型（可空）') }}</label>
              <select v-model="ruleForm.kind" class="wt-input">
                <option value="">{{ t('不限') }}</option>
                <option v-for="k in kindOptions" :key="k.value" :value="k.value">{{ k.label }}</option>
              </select>
            </div>
            <div class="wt-field">
              <label>{{ t('等级（可空）') }}</label>
              <select v-model="ruleForm.level" class="wt-input">
                <option value="">{{ t('不限') }}</option>
                <option v-for="lv in LEVELS" :key="lv" :value="lv">{{ lv }}</option>
              </select>
            </div>
            <div class="wt-field">
              <label>{{ t('推荐主责人') }} <b class="wt-required">*</b></label>
              <select v-model="ruleForm.primaryUid" class="wt-input">
                <option value="">{{ t('请选择') }}</option>
                <option v-for="u in assignees" :key="u.uid" :value="u.uid">{{ u.name }}{{ u.dept ? ' · ' + u.dept : '' }}</option>
              </select>
            </div>
            <div class="wt-field">
              <label>{{ t('推荐备份人（可选）') }}</label>
              <select v-model="ruleForm.backupUid" class="wt-input">
                <option value="">{{ t('不设置') }}</option>
                <option v-for="u in assignees" :key="u.uid" :value="u.uid" :disabled="u.uid === ruleForm.primaryUid">{{ u.name }}{{ u.dept ? ' · ' + u.dept : '' }}</option>
              </select>
            </div>
            <div class="wt-field">
              <label>{{ t('升级组键') }}</label>
              <input v-model.trim="ruleForm.escalationGroup" class="wt-input" maxlength="64" placeholder="area_ops" />
            </div>
            <label class="wt-inline-check wt-rule-check"><input v-model="ruleForm.enabled" type="checkbox" />{{ t('启用规则') }}</label>
          </div>
          <div v-if="ruleError" class="wt-form-error">{{ ruleError }}</div>
          <div class="wt-silence-actions">
            <button class="btn btn-sm btn-primary" type="button" :disabled="ruleBusy || !ruleForm.primaryUid" @click="submitRule">
              {{ ruleBusy ? t('保存中…') : (ruleEditingId ? t('保存修改') : t('新增规则')) }}
            </button>
            <button class="btn btn-sm" type="button" :disabled="ruleBusy" @click="resetRuleForm">{{ t('重置') }}</button>
          </div>
        </div>
      </div>
      <template #footer>
        <button class="btn btn-sm" type="button" @click="closeModal">{{ t('关闭') }}</button>
      </template>
    </AppModal>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useRouter, useRoute } from 'vue-router';
import { useLocale } from '@/i18n';
import { lvlTag } from '@/utils/format';
import { ApiError, pageMeta, getWarningAssignees, getWarningAreas, getWarningMeta, getWarningStats, getWarningTicket, getWarningTickets, confirmWarningTicket, dispatchWarningTicket, closeWarningTicket, reopenWarningTicket, reassignWarningTicket, batchConfirmWarning, batchCloseWarning, previewWarningSilence, createWarningSilence, revokeWarningSilence, sweepWarningTickets, getWarningOwnerCandidates, getWarningNotificationPreview, notifyWarningTicket, retryWarningNotification, getWarningOwnerRules, createWarningOwnerRule, updateWarningOwnerRule } from '@/api';
import AppModal from '@/components/ui/AppModal.vue';
import AppTabs from '@/components/ui/AppTabs.vue';
import AppPager from '@/components/ui/AppPager.vue';
import FilterBar from '@/components/ui/FilterBar.vue';
import PageState from '@/components/ui/PageState.vue';
import AskChartCard from '@/components/ask/AskChartCard.vue';

const { t } = useLocale();
const router = useRouter();
const route = useRoute();
const props = defineProps({
  domain: { type: String, default: 'paint' },
});
const domain = computed(() => (props.domain === 'tightening' ? 'tightening' : 'paint'));
const isTightening = computed(() => domain.value === 'tightening');

const LEVELS = ['红灯', '判异', '预警'];
const PAINT_KINDS = [
  { value: 'spc', label: 'SPC 判异' },
  { value: 'cpk', label: '过程能力' },
  { value: 'equipment', label: '设备健康' },
  { value: 'ts_limit', label: '时序越限' },
  { value: 'ts_anomaly', label: '时序异常' },
];
const TIGHTENING_KINDS = [{ value: 'tightening_spc', label: '拧紧判异' }];
const kindOptions = computed(() => {
  const fromMeta = meta.value && meta.value.kinds;
  return Array.isArray(fromMeta) && fromMeta.length
    ? fromMeta
    : (isTightening.value ? TIGHTENING_KINDS : PAINT_KINDS);
});
const pageCopy = computed(() => (isTightening.value ? {
  eyebrow: t('过程质量追溯 · 车门拧紧预警'),
  title: t('车门拧紧预警工单'),
  sub: t('仅展示来自车门拧紧真实判异与告警的工单；确认即认领并设置处理时限，闭环需填写处置说明，误报沉淀原因码。'),
  listTitle: t('车门拧紧预警工单列表'),
  empty: t('暂无符合条件的车门拧紧预警工单'),
} : {
  eyebrow: t('设备预测性维护 · 涂装工艺/设备/点位预警'),
  title: t('涂装预警工单'),
  sub: t('仅展示来自涂装工艺、设备、点位真实判异与巡检告警的工单；确认即认领并设置处理时限，闭环需填写处置说明，误报沉淀原因码。'),
  listTitle: t('涂装预警工单列表'),
  empty: t('暂无符合条件的涂装预警工单'),
}));

const loading = ref(false);
const busy = ref(false);
const notifyBusy = ref(false);
const sweeping = ref(false);
const err = ref('');
const flash = ref('');
const flashTone = ref('wt-flash--ok');
const rows = ref([]);
const total = ref(0);
const pages = ref(1);
const page = ref(1);
const pageSize = 20;
const meta = ref({});
const stats = ref({});
const assignees = ref([]);
const selectedIds = ref([]);
const filters = reactive({
  status: 'active', keyword: '', level: '', kind: '', ownership: '',
  mine: false, overdue: false, suppressed: 'exclude',
});
const modal = ref({ type: '', row: null, rows: [] });

function can(perm) {
  return (meta.value.permissions || []).includes(perm);
}

function showFlash(text, tone = 'wt-flash--ok') {
  flash.value = text;
  flashTone.value = tone;
  window.clearTimeout(showFlash._tm);
  showFlash._tm = window.setTimeout(() => { flash.value = ''; }, 4500);
}

function errMsg(e) {
  if (e instanceof ApiError) return e.message || '请求失败';
  return (e && e.message) || String(e);
}

async function loadMeta() {
  try {
    meta.value = await getWarningMeta(domain.value);
  } catch (e) { /* 页面仍可用 */ }
}

async function loadAssignees() {
  try {
    assignees.value = (await getWarningAssignees(domain.value)) || [];
  } catch (e) { assignees.value = []; }
}

async function loadStats() {
  try {
    stats.value = (await getWarningStats(domain.value)) || {};
  } catch (e) { /* 保留旧值 */ }
}

function queryParams() {
  const p = {
    status: filters.status === 'all' ? '' : filters.status,
    level: filters.level || undefined,
    kind: filters.kind || undefined,
    ownership: filters.ownership || undefined,
    keyword: filters.keyword || undefined,
    suppressed: filters.suppressed,
    page: page.value,
    page_size: pageSize,
  };
  if (filters.mine) p.mine = 1;
  if (filters.overdue) p.overdue = 1;
  return p;
}

async function loadTickets() {
  loading.value = true;
  err.value = '';
  try {
    const data = await getWarningTickets(queryParams(), domain.value);
    rows.value = Array.isArray(data) ? data : [];
    const pm = pageMeta(data);
    total.value = (pm && pm.total) ?? rows.value.length;
    pages.value = (pm && pm.pages) || Math.max(1, Math.ceil(total.value / pageSize));
    selectedIds.value = selectedIds.value.filter((id) => rows.value.some((r) => r.ticketNo === id && selectable(r)));
  } catch (e) {
    err.value = errMsg(e);
    rows.value = [];
  } finally {
    loading.value = false;
  }
}

async function refreshAll() {
  await Promise.all([loadMeta(), loadStats(), loadTickets()]);
}

const statusTabs = computed(() => {
  const s = stats.value || {};
  return [
    { key: 'active', label: t('未闭环'), count: (s.pending || 0) + (s.processing || 0) + (s.dispatched || 0) },
    { key: '待处理', label: t('待处理'), count: s.pending || 0 },
    { key: '处理中', label: t('处理中'), count: s.processing || 0 },
    { key: '已派单', label: t('已派单'), count: s.dispatched || 0 },
    { key: '已闭环', label: t('已闭环'), count: s.closed || 0 },
    { key: 'all', label: t('全部'), count: s.total || 0 },
  ];
});

function setStatus(key) {
  filters.status = key;
  filters.overdue = false;
  page.value = 1;
  loadTickets();
}

function quickStatus(status) {
  filters.status = status;
  filters.overdue = false;
  filters.mine = false;
  page.value = 1;
  loadTickets();
}

function quickOverdue() {
  filters.status = '处理中';
  filters.overdue = true;
  page.value = 1;
  loadTickets();
}

function applyFilters() {
  page.value = 1;
  loadTickets();
}

function resetFilters() {
  Object.assign(filters, {
    status: 'active', keyword: '', level: '', kind: '', ownership: '',
    mine: false, overdue: false, suppressed: 'exclude',
  });
  page.value = 1;
  loadTickets();
}

function onPage(p) {
  page.value = p;
  selectedIds.value = [];
  loadTickets();
}

function selectable(r) {
  return !!r && !r.suppressed && !!(r.actions && (r.actions.confirm || r.actions.close));
}

const selectableRows = computed(() => rows.value.filter(selectable));
const selectedRows = computed(() => rows.value.filter((r) => selectedIds.value.includes(r.ticketNo)));
const allSelectableChecked = computed(() => selectableRows.value.length > 0
  && selectableRows.value.every((r) => selectedIds.value.includes(r.ticketNo)));
const canBatchConfirm = computed(() => selectedRows.value.some((r) => r.actions && r.actions.confirm));
const canBatchClose = computed(() => selectedRows.value.some((r) => r.actions && r.actions.close));

function toggleSelect(r) {
  if (selectedIds.value.includes(r.ticketNo)) selectedIds.value = selectedIds.value.filter((x) => x !== r.ticketNo);
  else selectedIds.value = [...selectedIds.value, r.ticketNo];
}
function toggleAll() {
  if (allSelectableChecked.value) selectedIds.value = [];
  else selectedIds.value = selectableRows.value.map((r) => r.ticketNo);
}
function clearSelection() { selectedIds.value = []; }

function hasWindow(r) {
  return r.windowStart && r.windowEnd && (r.windowStart !== r.windowEnd || r.windowStart !== r.occurredAt);
}
function shortTime(text) {
  if (!text) return '—';
  return String(text).replace(/^(\d{4})-/, '$1-').slice(5, 16);
}
function statusTone(status) {
  return { 待处理: 'tag-yellow', 处理中: 'tag-blue', 已派单: 'tag-blue', 已闭环: 'tag-green' }[status] || 'tag-gray';
}
function dueLabel(r) {
  if (r.remainingMinutes == null) return '—';
  const n = Math.abs(Number(r.remainingMinutes));
  const d = Math.floor(n / 1440);
  const h = Math.floor((n % 1440) / 60);
  const m = n % 60;
  const span = d ? `${d}天${h}小时` : (h ? `${h}小时${m}分钟` : `${m}分钟`);
  return r.overdue ? t('已超时 {s}', { s: span }) : t('剩余 {s}', { s: span });
}
function actionLabel(a) {
  return {
    created: '生成工单', confirmed: '确认并认领', dispatched: '派单', closed: '闭环',
    reopened: '回撤闭环', returned: '超时退回', reassigned: '转派',
    suppressed: '区域静默', unsuppressed: '恢复抑制',
  }[a] || a;
}
function sourceLabel(s) {
  return {
    claim: '本人认领', dispatch_manual: '人工派单', dispatch_recommended: '推荐采用',
    reassign: '转派', returned: '超时退回', legacy: '历史数据',
  }[s] || '';
}
function channelLabel(ch) {
  return { feishu: '飞书', feishu_chat: '飞书群', email: '邮件', sms: '短信', webhook: 'Webhook' }[ch] || ch;
}
function channelSummary(u) {
  if (!u) return '';
  if (Array.isArray(u.channelLabels) && u.channelLabels.length) return u.channelLabels.join(' + ');
  const c = u.channels || {};
  return [c.feishu ? '飞书' : '', c.email ? '邮件' : '', c.sms ? '短信' : ''].filter(Boolean).join(' + ');
}
function notifyTone(status) {
  return {
    sent: 'tag-green', pending: 'tag-blue', sending: 'tag-blue', failed: 'tag-yellow',
    dead: 'tag-red', blocked: 'tag-red', unknown: 'tag-yellow', cancelled: 'tag-gray', skipped: 'tag-gray',
  }[status] || 'tag-gray';
}
function canRetryNotification(n) {
  return can('warning:config') && ['failed', 'dead', 'blocked', 'unknown'].includes(n && n.status);
}

/* 请求幂等键：一次弹窗动作生成一个，网络重试时复用。 */
function nextRequestId(prefix = 'wt') {
  const rnd = (typeof crypto !== 'undefined' && crypto.randomUUID)
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}-${rnd}`.slice(0, 72);
}

function toApiTime(v) {
  if (!v) return undefined;
  const s = String(v).trim().replace('T', ' ');
  if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(s)) return `${s}:00`;
  return s;
}
function toInputTime(v) {
  if (!v) return '';
  return String(v).slice(0, 16).replace(' ', 'T');
}
function addDays(dateText, days) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateText || '');
  if (!m) return dateText || '';
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

const duePresets = computed(() => meta.value.duePresets || [
  { minutes: 30, label: '30 分钟' }, { minutes: 120, label: '2 小时' },
  { minutes: 240, label: '4 小时' }, { minutes: 480, label: '8 小时' }, { minutes: 1440, label: '24 小时' },
]);
const closeTypes = computed(() => meta.value.closeTypes || []);
const activeCloseType = computed(() => closeTypes.value.find((x) => x.code === modal.value.closeType) || null);
const selectedCandidate = computed(() => {
  const list = modal.value.candidates || assignees.value || [];
  return list.find((u) => u.uid === modal.value.assigneeUid) || null;
});
const backupCandidates = computed(() => {
  const list = modal.value.candidates || assignees.value || [];
  return list.filter((u) => u.uid !== modal.value.assigneeUid && u.eligible !== false);
});
const previewItems = computed(() => {
  const p = modal.value.preview || {};
  const out = [];
  if (p.primary) {
    out.push({
      key: 'primary', name: p.primary.name || '主责人', roleLabel: t('主责人'),
      selected: p.primary.selected || [],
    });
  }
  if (p.backup) {
    out.push({
      key: 'backup', name: p.backup.name || '备份人', roleLabel: t('备份人'),
      selected: p.backup.selected || [],
    });
  }
  return out;
});

const confirmTitle = computed(() => modal.value.rows && modal.value.rows.length > 1
  ? t('批量确认并认领（{n} 条）', { n: modal.value.rows.length })
  : t('确认并认领'));
const closeTitle = computed(() => modal.value.rows && modal.value.rows.length > 1
  ? t('批量闭环（{n} 条）', { n: modal.value.rows.length })
  : t('工单闭环'));

function closeModal() {
  modal.value = { type: '', row: null, rows: [] };
}
function openModal(type, extra = {}) {
  modal.value = { type, row: null, rows: [], error: '', result: null, ...extra };
}

/* ── 确认 ── */
function openConfirm(row) {
  const list = row ? [row] : selectedRows.value.filter((r) => r.actions && r.actions.confirm);
  if (!list.length) return;
  openModal('confirm', {
    rows: list, requestId: nextRequestId('cf'),
    duePreset: String(meta.value.defaultDueMinutes || 120),
    customDue: '', note: '',
  });
}
async function submitConfirm() {
  const m = modal.value;
  if (!m.rows || !m.rows.length) return;
  let payloadDue = {};
  if (m.duePreset === 'custom') {
    const dueAt = toApiTime(m.customDue);
    if (!dueAt) { m.error = t('请选择自定义处理时限'); return; }
    payloadDue = { dueAt };
  } else {
    payloadDue = { dueMinutes: Number(m.duePreset) };
  }
  busy.value = true;
  m.error = '';
  try {
    if (m.rows.length === 1) {
      const r = m.rows[0];
      await confirmWarningTicket(r.ticketNo, {
        requestId: m.requestId, version: r.version, ...payloadDue, note: m.note || '',
      }, domain.value);
      closeModal();
      showFlash(t('已确认并认领，处理人已更新'));
    } else {
      const items = m.rows.map((r) => ({ id: r.ticketNo, version: r.version }));
      m.result = await batchConfirmWarning({
        requestId: m.requestId, items, ...payloadDue, note: m.note || '',
      }, domain.value);
    }
    clearSelection();
    await Promise.all([loadTickets(), loadStats()]);
  } catch (e) {
    m.error = errMsg(e);
    if (e instanceof ApiError && [40302, 40901].includes(e.code)) {
      await Promise.all([loadTickets(), loadStats()]);
    }
  } finally {
    busy.value = false;
  }
}

/* ── 闭环 ── */
function setCloseType(code) {
  modal.value.closeType = code;
  modal.value.reasonCode = '';
}
function openClose(row) {
  const list = row ? [row] : selectedRows.value.filter((r) => r.actions && r.actions.close);
  if (!list.length) return;
  const firstType = closeTypes.value[0]?.code || '已处置';
  const notes = {};
  list.forEach((r) => { notes[r.ticketNo] = ''; });
  openModal('close', {
    rows: list, requestId: nextRequestId('cl'),
    closeType: firstType, reasonCode: '', note: '', perRow: false, rowNotes: notes,
  });
}
async function submitClose() {
  const m = modal.value;
  if (!m.rows || !m.rows.length) return;
  const typeMeta = activeCloseType.value;
  if (!typeMeta) { m.error = t('请选择闭环类型'); return; }
  if (typeMeta.requiresReason && !m.reasonCode) { m.error = t('误报必须选择原因码'); return; }
  const noteFor = (r) => (m.perRow ? (m.rowNotes[r.ticketNo] || '') : (m.note || '')).trim();
  if (m.rows.some((r) => !noteFor(r))) { m.error = t('每张工单的闭环处置说明都不能为空'); return; }
  busy.value = true;
  m.error = '';
  try {
    if (m.rows.length === 1) {
      const r = m.rows[0];
      await closeWarningTicket(r.ticketNo, {
        requestId: m.requestId, version: r.version,
        closeType: m.closeType, reasonCode: m.reasonCode || undefined, note: noteFor(r),
      }, domain.value);
      closeModal();
      showFlash(t('工单已闭环，处置说明已记录'));
    } else {
      const items = m.rows.map((r) => ({
        id: r.ticketNo, version: r.version,
        closeType: m.closeType, reasonCode: m.reasonCode || undefined, note: noteFor(r),
      }));
      m.result = await batchCloseWarning({ requestId: m.requestId, items }, domain.value);
    }
    clearSelection();
    await Promise.all([loadTickets(), loadStats()]);
  } catch (e) {
    m.error = errMsg(e);
    if (e instanceof ApiError && e.code === 40901) await Promise.all([loadTickets(), loadStats()]);
  } finally {
    busy.value = false;
  }
}

/* ── 责任人候选 / 通知预览 ── */
async function loadCandidates(ticketNo, keep = '') {
  modal.value.candidateLoading = true;
  modal.value.conflicts = [];
  modal.value.candidateReason = '';
  modal.value.recommended = null;
  modal.value.candidates = assignees.value || [];
  modal.value.assigneeUid = keep || '';
  try {
    const data = await getWarningOwnerCandidates(ticketNo, domain.value);
    modal.value.candidates = data.candidates || modal.value.candidates;
    modal.value.recommended = data.recommended || null;
    modal.value.conflicts = data.conflicts || [];
    modal.value.candidateReason = data.reason || '';
    modal.value.escalationGroupName = data.escalationGroupName || '';
  } catch (e) {
    modal.value.candidateReason = errMsg(e);
  } finally {
    modal.value.candidateLoading = false;
  }
  await loadPreview();
}
async function loadPreview() {
  const m = modal.value;
  if (!m.row || !m.assigneeUid) { m.preview = null; return; }
  try {
    m.preview = await getWarningNotificationPreview(m.row.ticketNo, {
      assignee_uid: m.assigneeUid,
      backup_uid: m.backupUid || '',
    }, domain.value);
  } catch (e) {
    m.preview = null;
  }
}
function applyRecommendation() {
  const m = modal.value;
  const rec = m.recommended;
  if (!rec) return;
  m.assigneeUid = rec.uid;
  m.ownerRuleId = rec.ruleId || null;
  if (m.backupUid === rec.uid) m.backupUid = '';
  loadPreview();
}
function onAssigneeChange(uid) {
  const m = modal.value;
  m.assigneeUid = uid || '';
  m.ownerRuleId = null;
  if (m.backupUid === uid) m.backupUid = '';
  loadPreview();
}
function onBackupChange(uid) {
  modal.value.backupUid = uid || '';
  loadPreview();
}

/* ── 派单 ── */
function openDispatch(row) {
  if (!assignees.value.length) loadAssignees();
  const baseDate = (stats.value.generatedAt || new Date().toISOString().slice(0, 10)).slice(0, 10);
  openModal('dispatch', {
    row, requestId: nextRequestId('ds'), assigneeUid: '', backupUid: '', ownerRuleId: null,
    candidates: assignees.value, recommended: null, conflicts: [], candidateReason: '',
    candidateLoading: true, preview: null, planFinish: addDays(baseDate, 3),
    measure: '', note: '',
  });
  loadCandidates(row.ticketNo);
}
async function submitDispatch() {
  const m = modal.value;
  if (!m.assigneeUid) { m.error = t('请选择主责人'); return; }
  if (selectedCandidate.value && selectedCandidate.value.eligible === false) {
    m.error = (selectedCandidate.value.reasons || []).join('；') || t('所选主责人不可指派');
    return;
  }
  if (!m.planFinish) { m.error = t('请选择计划完成时间'); return; }
  busy.value = true;
  m.error = '';
  try {
    await dispatchWarningTicket(m.row.ticketNo, {
      requestId: m.requestId, version: m.row.version,
      assigneeUid: m.assigneeUid, backupAssigneeUid: m.backupUid || undefined,
      ownerRuleId: m.ownerRuleId || undefined,
      measure: m.measure || undefined, planFinish: m.planFinish, note: m.note || '',
    }, domain.value);
    closeModal();
    showFlash(t('派单成功，已生成关联整改工单并加入通知队列'));
    await Promise.all([loadTickets(), loadStats()]);
  } catch (e) {
    m.error = errMsg(e);
    if (e instanceof ApiError && e.code === 40901) await Promise.all([loadTickets(), loadStats()]);
  } finally {
    busy.value = false;
  }
}

/* ── 转派 ── */
function openReassign(row) {
  if (!assignees.value.length) loadAssignees();
  openModal('reassign', {
    row, requestId: nextRequestId('rs'), assigneeUid: '', backupUid: '', dueAt: '', reason: '',
    candidates: assignees.value, recommended: null, conflicts: [], candidateReason: '',
    candidateLoading: true, preview: null,
  });
  loadCandidates(row.ticketNo);
}
async function submitReassign() {
  const m = modal.value;
  if (!m.assigneeUid) { m.error = t('请选择新主责人'); return; }
  if (modal.value.assigneeUid === modal.value.row.assigneeUid) {
    m.error = t('新主责人与当前处理人相同，请选择其他人');
    return;
  }
  if (selectedCandidate.value && selectedCandidate.value.eligible === false) {
    m.error = (selectedCandidate.value.reasons || []).join('；') || t('所选主责人不可指派');
    return;
  }
  if (!m.reason) { m.error = t('请填写转派原因'); return; }
  busy.value = true;
  m.error = '';
  try {
    await reassignWarningTicket(m.row.ticketNo, {
      requestId: m.requestId, version: m.row.version,
      assigneeUid: m.assigneeUid, backupAssigneeUid: m.backupUid || undefined,
      dueAt: toApiTime(m.dueAt), reason: m.reason,
    }, domain.value);
    closeModal();
    showFlash(t('已转派，新主责人已收到通知，原主责人未发送提醒已取消'));
    await Promise.all([loadTickets(), loadStats()]);
  } catch (e) {
    m.error = errMsg(e);
    if (e instanceof ApiError && e.code === 40901) await Promise.all([loadTickets(), loadStats()]);
  } finally {
    busy.value = false;
  }
}

/* ── 回撤 ── */
function openReopen(row) {
  openModal('reopen', { row, requestId: nextRequestId('ro'), reason: '' });
}
async function submitReopen() {
  const m = modal.value;
  if (!m.reason) { m.error = t('请填写回撤原因'); return; }
  busy.value = true;
  m.error = '';
  try {
    await reopenWarningTicket(m.row.ticketNo, {
      requestId: m.requestId, version: m.row.version, reason: m.reason,
    }, domain.value);
    closeModal();
    showFlash(t('闭环已回撤，原闭环记录保留为作废流水'));
    await Promise.all([loadTickets(), loadStats()]);
  } catch (e) {
    m.error = errMsg(e);
    if (e instanceof ApiError && e.code === 40901) await Promise.all([loadTickets(), loadStats()]);
  } finally {
    busy.value = false;
  }
}

/* ── 详情 ── */
const detail = ref(null);
const detailLoading = ref(false);
const detailTitle = computed(() => (detail.value ? `${t('预警工单')} ${detail.value.ticketNo}` : t('预警工单详情')));
async function refreshDetail(ticketNo) {
  detail.value = await getWarningTicket(ticketNo, domain.value);
}
async function openDetail(row) {
  openModal('detail');
  detail.value = null;
  detailLoading.value = true;
  try {
    detail.value = await getWarningTicket(row.ticketNo, domain.value);
  } catch (e) {
    closeModal();
    showFlash(errMsg(e), 'wt-flash--err');
  } finally {
    detailLoading.value = false;
  }
}
async function notifyCurrentOwner() {
  if (!detail.value || notifyBusy.value) return;
  notifyBusy.value = true;
  try {
    const res = await notifyWarningTicket(
      detail.value.ticketNo, { requestId: nextRequestId('nt') }, domain.value,
    );
    showFlash(t('已加入通知队列（{n} 条）', { n: res.enqueued || 0 }));
    await refreshDetail(detail.value.ticketNo);
  } catch (e) {
    showFlash(errMsg(e), 'wt-flash--err');
  } finally {
    notifyBusy.value = false;
  }
}
async function retryNotify(n) {
  if (!detail.value || notifyBusy.value) return;
  notifyBusy.value = true;
  try {
    await retryWarningNotification(n.id, domain.value);
    showFlash(t('通知任务已重置为待发送'));
    await refreshDetail(detail.value.ticketNo);
  } catch (e) {
    showFlash(errMsg(e), 'wt-flash--err');
  } finally {
    notifyBusy.value = false;
  }
}

/* ── 设备异常与曲线 ── */
function rectifyNoOf(row) {
  if (row.rwNo) return row.rwNo;
  const entity = String(row.entity || '').trim();
  if (/^RW[-\w]+$/i.test(entity)) return entity;
  const hit = /RW[-\w]+/i.exec(String(row.title || ''));
  return hit ? hit[0] : '';
}

function buildEvidenceJump(row) {
  const target = row.evidenceTarget || {};
  if (target.type === 'ts' && target.entity && target.param) {
    const query = {
      entity: target.entity,
      param: target.param,
      mode: 'replay',
      at: row.windowEnd || row.occurredAt || '',
      win: '60',
      scope: 'focus',
    };
    if (target.ruleCode || row.ruleCode) {
      const startMs = target.windowStartMs || localMs(row.windowStart);
      if (startMs) {
        query.event = [target.entity, target.param, row.ruleCode || target.ruleCode || '', row.kind || '', startMs].join('|');
      }
    }
    return { label: t('在新页面查看详细曲线'), path: '/maintenance/tsanomaly', query };
  }
  if (target.type === 'spc' && target.pointKey) {
    return { label: t('查看点位控制图'), path: '/spc/chart', query: { point: target.pointKey } };
  }
  if (target.type === 'pdm' && target.deviceCode) {
    return { label: t('查看设备健康详情'), path: '/maintenance/health', query: { q: target.deviceCode } };
  }
  if (target.type === 'tightening' && target.entity && target.param) {
    return {
      label: t('查看拧紧异常'),
      path: '/tightening/cpk',
      query: {
        serial: target.deviceCode || target.entity,
        metric: target.param,
        start: row.windowStart || '',
        end: row.windowEnd || '',
        anomaly: target.anomalyId || '',
      },
    };
  }
  if (row.kind === 'rectify') {
    const rw = rectifyNoOf(row);
    return {
      label: t('查看关联整改工单'),
      path: '/rectify',
      query: rw ? { rw } : {},
    };
  }
  return null;
}

function evidenceButtonLabel(row) {
  const target = row.evidenceTarget || {};
  if ((target.type === 'ts' && target.entity && target.param)
    || (target.type === 'spc' && target.pointKey)
    || (target.type === 'pdm' && target.deviceCode)) {
    return t('查看设备异常');
  }
  if (target.type === 'tightening') return t('查看拧紧异常');
  if (row.kind === 'rectify') return t('查看关联整改');
  return t('查看证据');
}

const evidenceJump = computed(() => {
  const row = modal.value.row;
  return modal.value.type === 'evidence' && row ? buildEvidenceJump(row) : null;
});

function viewEvidence(row) {
  if (buildEvidenceJump(row)) {
    goEvidence(row);
    return;
  }
  openModal('evidence', { row });
}

function localMs(text) {
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/.exec(text || '');
  if (!m) return 0;
  return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)).getTime();
}

async function goEvidence(row) {
  const jump = buildEvidenceJump(row);
  if (!jump) return;
  router.push({ path: jump.path, query: jump.query });
}

function shiftClock(text, minutes) {
  if (!text) return '';
  const ms = localMs(text);
  if (!ms) return text;
  const d = new Date(ms + minutes * 60_000);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
const evidenceChart = computed(() => {
  const r = modal.value.row;
  if (!r || modal.value.type !== 'evidence') return null;
  const target = r.evidenceTarget || {};
  if (target.type !== 'ts' || !target.entity || !target.param) return null;
  const start = shiftClock(r.windowStart || r.occurredAt, -10);
  const end = shiftClock(r.windowEnd || r.occurredAt, 10);
  if (!start || !end) return null;
  return {
    title: `${r.deviceCode || target.entity} · ${r.param || target.param}`,
    label: r.param || target.param,
    param: r.param || target.param,
    entity: target.entity,
    window: { start, stop: end },
    query: { entity: target.entity, param: r.param || target.param, start, end, runState: 1, maxPoints: 1200 },
  };
});

/* ── 区域静默 ── */
const silenceAreas = ref([]);
const silences = ref([]);
const silenceBusy = ref(false);
const silenceError = ref('');
const silenceFlash = ref('');
const silencePreview = ref(null);
const silenceRevoke = ref(null);
const silenceForm = reactive({
  areaName: '', start: '', end: '', reasonCode: 'planned_stop', note: '', suppressOpen: true,
});

function silenceLabel(s) {
  return { active: t('生效中'), upcoming: t('待生效'), expired: t('已过期'), revoked: t('已撤销') }[s] || s;
}
function silenceTone(s) {
  return { active: 'tag-red', upcoming: 'tag-yellow', expired: 'tag-gray', revoked: 'tag-gray' }[s] || 'tag-gray';
}
async function loadSilenceData() {
  try {
    const data = await getWarningAreas(domain.value);
    silenceAreas.value = data.areas || [];
    silences.value = data.silences || [];
  } catch (e) {
    silenceError.value = errMsg(e);
  }
}
function openSilence() {
  const base = (stats.value.generatedAt || '').slice(0, 10) || new Date().toISOString().slice(0, 10);
  Object.assign(silenceForm, {
    // 默认覆盖“数据时钟当日整天”：结束用次日 00:00，避免 23:59 时点创建即过期。
    areaName: '', start: `${base}T00:00`, end: `${addDays(base, 1)}T00:00`,
    reasonCode: 'planned_stop', note: '', suppressOpen: true,
  });
  silencePreview.value = null;
  silenceError.value = '';
  silenceFlash.value = '';
  silenceRevoke.value = null;
  openModal('silence');
  loadSilenceData();
}
async function doSilencePreview() {
  if (!silenceForm.areaName) { silenceError.value = t('请选择区域'); return; }
  silenceError.value = '';
  try {
    silencePreview.value = await previewWarningSilence(silenceForm.areaName, {
      start: toApiTime(silenceForm.start), end: toApiTime(silenceForm.end),
    }, domain.value);
  } catch (e) {
    silenceError.value = errMsg(e);
  }
}
async function submitSilence() {
  if (!silenceForm.areaName) { silenceError.value = t('请选择区域'); return; }
  if (!silenceForm.start || !silenceForm.end) { silenceError.value = t('请选择静默时段'); return; }
  silenceBusy.value = true;
  silenceError.value = '';
  try {
    const res = await createWarningSilence(silenceForm.areaName, {
      requestId: nextRequestId('sil'),
      startAt: toApiTime(silenceForm.start), endAt: toApiTime(silenceForm.end),
      reasonCode: silenceForm.reasonCode, note: silenceForm.note,
      suppressOpen: silenceForm.suppressOpen,
    }, domain.value);
    silenceFlash.value = t('静默已生效，抑制 {n} 张未闭环工单', { n: res.affected || 0 });
    silencePreview.value = null;
    await Promise.all([loadSilenceData(), loadStats(), loadTickets()]);
  } catch (e) {
    silenceError.value = errMsg(e);
  } finally {
    silenceBusy.value = false;
  }
}
async function submitRevoke(s) {
  if (!silenceRevoke.value) return;
  silenceBusy.value = true;
  silenceError.value = '';
  try {
    const res = await revokeWarningSilence(s.id, {
      note: silenceRevoke.value.note || '',
      restoreTickets: !!silenceRevoke.value.restore,
    }, domain.value);
    silenceFlash.value = t('静默已撤销，恢复 {n} 张工单', { n: res.restored || 0 });
    silenceRevoke.value = null;
    await Promise.all([loadSilenceData(), loadStats(), loadTickets()]);
  } catch (e) {
    silenceError.value = errMsg(e);
  } finally {
    silenceBusy.value = false;
  }
}

/* ── 责任人规则 ── */
const ruleRows = ref([]);
const ruleBusy = ref(false);
const ruleError = ref('');
const ruleEditingId = ref(null);
const ruleForm = reactive({
  ruleName: '', areaName: '', deviceCode: '', kind: '', level: '',
  primaryUid: '', backupUid: '', escalationGroup: 'area_ops', priority: 0,
  enabled: true, version: null,
});
function resetRuleForm() {
  ruleEditingId.value = null;
  ruleError.value = '';
  Object.assign(ruleForm, {
    ruleName: '', areaName: '', deviceCode: '', kind: '', level: '',
    primaryUid: '', backupUid: '', escalationGroup: 'area_ops', priority: 0,
    enabled: true, version: null,
  });
}
function ruleScope(r) {
  const parts = [];
  if (r.deviceCode) parts.push(`${t('设备')} ${r.deviceCode}`);
  if (r.areaName) parts.push(`${t('区域')} ${r.areaName}`);
  if (r.kind) parts.push(t('类型') + ' ' + r.kind);
  if (r.level) parts.push(`${t('等级')} ${r.level}`);
  return parts.join(' · ') || t('默认规则');
}
async function loadRules() {
  ruleError.value = '';
  try {
    ruleRows.value = (await getWarningOwnerRules(undefined, domain.value)) || [];
  } catch (e) {
    ruleError.value = errMsg(e);
    ruleRows.value = [];
  }
}
function openRules() {
  openModal('rules');
  resetRuleForm();
  if (!assignees.value.length) loadAssignees();
  loadRules();
}
function editRule(r) {
  ruleEditingId.value = r.id;
  ruleError.value = '';
  Object.assign(ruleForm, {
    ruleName: r.ruleName || '', areaName: r.areaName || '', deviceCode: r.deviceCode || '',
    kind: r.kind || '', level: r.level || '', primaryUid: r.primaryUid || '',
    backupUid: r.backupUid || '', escalationGroup: r.escalationGroup || 'area_ops',
    priority: Number(r.priority || 0), enabled: !!r.enabled, version: r.version || 1,
  });
}
async function submitRule() {
  if (!ruleForm.primaryUid) { ruleError.value = t('请选择推荐主责人'); return; }
  ruleBusy.value = true;
  ruleError.value = '';
  const payload = {
    ruleName: ruleForm.ruleName || '',
    areaName: ruleForm.areaName || '',
    deviceCode: ruleForm.deviceCode || '',
    kind: ruleForm.kind || '',
    level: ruleForm.level || '',
    primaryUid: ruleForm.primaryUid,
    backupUid: ruleForm.backupUid || null,
    escalationGroup: ruleForm.escalationGroup || 'area_ops',
    priority: Number(ruleForm.priority || 0),
    enabled: !!ruleForm.enabled,
  };
  try {
    if (ruleEditingId.value) {
      await updateWarningOwnerRule(
        ruleEditingId.value, { ...payload, version: ruleForm.version }, domain.value,
      );
      showFlash(t('责任人规则已更新'));
    } else {
      await createWarningOwnerRule(payload, domain.value);
      showFlash(t('责任人规则已新增'));
    }
    resetRuleForm();
    await loadRules();
  } catch (e) {
    ruleError.value = errMsg(e);
  } finally {
    ruleBusy.value = false;
  }
}

async function runSweep() {
  sweeping.value = true;
  try {
    const res = await sweepWarningTickets(domain.value);
    showFlash(t('超时扫描完成：扫描 {a} 条，自动退回 {b} 条', { a: res.scanned || 0, b: res.returned || 0 }));
    await Promise.all([loadTickets(), loadStats()]);
  } catch (e) {
    showFlash(errMsg(e), 'wt-flash--err');
  } finally {
    sweeping.value = false;
  }
}

watch(domain, async () => {
  closeModal();
  selectedIds.value = [];
  page.value = 1;
  await Promise.all([loadMeta(), loadStats(), loadTickets(), loadAssignees()]);
});

onMounted(async () => {
  await Promise.all([loadMeta(), loadStats(), loadTickets(), loadAssignees()]);
  const linked = route.query.ticket || route.query.ticketNo;
  if (linked) await openDetail({ ticketNo: String(linked) });
});
</script>

<style scoped>
.wt-page { display: flex; flex-direction: column; gap: 14px; }
.wt-hero { padding: 18px 20px 16px; }
.wt-hero__top { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.wt-eyebrow { font-size: 12px; letter-spacing: 0.08em; color: var(--c-primary); font-weight: 700; text-transform: uppercase; }
.wt-title { margin: 5px 0 4px; font-size: 24px; line-height: 1.25; color: var(--c-text-1); }
.wt-sub { margin: 0; max-width: 880px; font-size: 13px; line-height: 1.7; color: var(--c-text-3); }
.wt-hero__actions { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; flex-shrink: 0; }
.wt-kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-top: 16px; }
.wt-kpi { display: flex; flex-direction: column; align-items: flex-start; gap: 5px; text-align: left; border: 1px solid var(--c-line); cursor: pointer; padding: 12px 14px; font-family: inherit; }
.wt-kpi .kpi-value { line-height: 1.15; }
.wt-kpi .kpi-foot { margin-top: 0; }
.wt-kpi:hover { border-color: var(--c-primary); }
.wt-kpi--danger { border-left: 3px solid var(--c-warning); }
.wt-kpi--danger.is-alert { border-left-color: var(--c-danger); background: linear-gradient(180deg, var(--c-danger-bg), var(--c-bg)); }
.wt-kpi--ok { border-left: 3px solid var(--c-success); }
.wt-main { padding: 16px 18px 18px; }
.wt-main__head { display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; margin-bottom: 4px; }
.wt-main__title { margin: 0; }
.wt-main__hint { margin-top: 4px; font-size: 12px; color: var(--c-text-3); }
.wt-clock { font-family: var(--font-num); font-size: 12px; color: var(--c-text-3); white-space: nowrap; }
.wt-search { width: 260px; }
.wt-check { gap: 6px; }
.wt-table-wrap { overflow-x: auto; }
.wt-table { min-width: 1320px; }
.wt-table th:nth-child(2), .wt-table td:nth-child(2) { min-width: 132px; }
.wt-table td { vertical-align: top; padding-top: 10px; padding-bottom: 10px; }
.wt-col-check { width: 32px; }
.wt-link { border: 0; background: none; padding: 0; color: var(--c-primary); font: inherit; font-weight: 700; font-family: var(--font-num); cursor: pointer; text-align: left; white-space: nowrap; }
.wt-link:hover { text-decoration: underline; }
.wt-inline-tags { display: flex; gap: 4px; flex-wrap: wrap; margin-top: 5px; }
.wt-device { font-weight: 700; color: var(--c-text-1); word-break: break-all; max-width: 210px; }
.wt-time { font-family: var(--font-num); font-size: 13px; font-weight: 600; color: var(--c-text-1); white-space: nowrap; }
.wt-mini { margin-top: 3px; font-size: 12px; color: var(--c-text-3); line-height: 1.45; max-width: 230px; }
.wt-mini--ok { color: var(--c-success); font-weight: 600; }
.wt-mini--warn { color: var(--c-warning); }
.wt-title-text { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.wt-rule { margin-left: 5px; }
.wt-assignee { margin-top: 5px; font-size: 12px; color: var(--c-text-2); }
.wt-due { font-size: 12px; font-weight: 700; color: var(--c-primary); }
.wt-due.is-over { color: var(--c-danger); }
.wt-actions-cell { min-width: 320px; }
.wt-actions { display: flex; flex-wrap: wrap; gap: 5px; }
.wt-actions .btn { padding-left: 9px; padding-right: 9px; }
.wt-evidence-btn { border-color: var(--c-primary); color: var(--c-primary); background: var(--c-primary-05); font-weight: 700; }
.wt-evidence-btn:hover { background: var(--c-primary-10); }
.wt-row-closed { opacity: 0.72; }
.wt-row-overdue { background: linear-gradient(90deg, var(--c-danger-bg), transparent 60%); }
.wt-row-muted { opacity: 0.6; }
.wt-batch { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin: 10px 0; padding: 9px 11px; border-radius: var(--r-md); background: var(--c-primary-05); border: 1px solid var(--c-primary-20); font-size: 13px; }
.wt-flash { margin: 9px 0; padding: 9px 11px; border-radius: var(--r-sm); font-size: 13px; }
.wt-flash--ok { background: var(--c-success-bg); color: var(--c-success); }
.wt-flash--err { background: var(--c-danger-bg); color: var(--c-danger); }
.wt-error { margin: 9px 0; padding: 9px 11px; border-radius: var(--r-sm); background: var(--c-danger-bg); color: var(--c-danger); font-size: 13px; }
.wt-modal-body { display: flex; flex-direction: column; gap: 12px; }
:deep(.modal:has(.wt-modal-wide)) { width: min(960px, 94vw); max-width: 960px; }
.wt-batch-list { display: flex; flex-wrap: wrap; gap: 6px; max-height: 90px; overflow: auto; padding: 2px 0; }
.wt-chip { font-size: 11px; font-family: var(--font-num); background: var(--c-bg-fill); border-radius: 999px; padding: 3px 8px; color: var(--c-text-2); }
.wt-field { display: flex; flex-direction: column; gap: 6px; }
.wt-field > label { font-size: 12px; color: var(--c-text-2); font-weight: 600; }
.wt-required { color: var(--c-danger); }
.wt-presets { display: flex; flex-wrap: wrap; gap: 6px; }
.wt-preset { border: 1px solid var(--c-line-strong); background: var(--c-bg); color: var(--c-text-2); border-radius: 999px; padding: 5px 12px; font: inherit; font-size: 12px; cursor: pointer; }
.wt-preset:hover { border-color: var(--c-primary); }
.wt-preset.on { border-color: var(--c-primary); background: var(--c-primary-10); color: var(--c-primary); font-weight: 700; }
.wt-preset.on.danger { border-color: var(--c-danger); background: var(--c-danger-bg); color: var(--c-danger); }
.wt-input, .wt-textarea { width: 100%; border: 1px solid var(--c-line-strong); border-radius: var(--r-md); background: var(--c-bg); color: var(--c-text-1); font: inherit; font-size: 13px; padding: 8px 10px; box-sizing: border-box; }
.wt-textarea { resize: vertical; line-height: 1.55; }
.wt-input:focus, .wt-textarea:focus { outline: 2px solid var(--c-primary); outline-offset: 0; border-color: var(--c-primary); }
.wt-help { margin: 0; font-size: 12px; line-height: 1.55; color: var(--c-text-3); }
.wt-form-error { padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-danger-bg); color: var(--c-danger); font-size: 12px; }
.wt-inline-check { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--c-text-2); cursor: pointer; }
.wt-inline-check input { width: 15px; height: 15px; accent-color: var(--c-primary); }
.wt-reco { padding: 10px 11px; border: 1px solid var(--c-primary-20); border-radius: var(--r-md); background: var(--c-primary-05); }
.wt-reco__top { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
.wt-reco__eyebrow { display: block; font-size: 11px; color: var(--c-primary); font-weight: 700; margin-bottom: 3px; }
.wt-reco b { display: block; font-size: 13px; color: var(--c-text-1); }
.wt-owner-card { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; padding: 9px 10px; border-radius: var(--r-sm); background: var(--c-bg-fill); }
.wt-owner-card > div { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.wt-owner-card span { font-size: 11px; color: var(--c-text-3); }
.wt-owner-card b { font-size: 12px; color: var(--c-text-1); word-break: break-word; }
.wt-preview { padding: 10px 11px; border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-bg-fill); display: flex; flex-direction: column; gap: 7px; }
.wt-preview__title { font-size: 12px; font-weight: 700; color: var(--c-text-2); }
.wt-preview__row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; }
.wt-preview__row .wt-mini { margin: 0; }
.wt-notify-table-wrap { overflow-x: auto; border: 1px solid var(--c-line); border-radius: var(--r-sm); }
.wt-notify-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.wt-notify-table th { text-align: left; padding: 7px 9px; color: var(--c-text-3); font-weight: 600; background: var(--c-bg-fill); white-space: nowrap; }
.wt-notify-table td { padding: 7px 9px; border-top: 1px dashed var(--c-line); vertical-align: top; color: var(--c-text-2); }
.wt-notify-table .wt-mini { max-width: 260px; word-break: break-word; }
.wt-rule-list { display: flex; flex-direction: column; gap: 7px; max-height: 220px; overflow: auto; }
.wt-rule-item { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; padding: 8px 10px; border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-bg-fill); }
.wt-rule-item__main { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.wt-rule-item__main .wt-mini { flex-basis: 100%; margin: 0; max-width: 100%; }
.wt-rule-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.wt-rule-check { align-self: end; padding-bottom: 8px; }
.wt-target { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-bg-fill); font-size: 13px; }
.wt-target .wt-mini { margin: 0; max-width: 100%; }
.wt-warn-box { padding: 9px 11px; border-radius: var(--r-sm); background: var(--c-warning-bg); color: var(--c-text-2); font-size: 12px; line-height: 1.6; border-left: 3px solid var(--c-warning); }
.wt-result { border: 1px solid var(--c-line); border-radius: var(--r-sm); padding: 9px 10px; max-height: 210px; overflow: auto; }
.wt-result__head { font-size: 12px; font-weight: 700; margin-bottom: 6px; }
.wt-result__row { display: flex; justify-content: space-between; gap: 10px; padding: 4px 0; border-top: 1px dashed var(--c-line); font-size: 12px; }
.wt-result__row:first-of-type { border-top: 0; }
.wt-result__row.fail { color: var(--c-danger); }
.wt-detail__top { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.wt-detail__device { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.wt-detail__device b { font-size: 16px; }
.wt-detail__grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.wt-detail__grid > div { background: var(--c-bg-fill); border-radius: var(--r-sm); padding: 8px 9px; display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.wt-detail__grid span { font-size: 11px; color: var(--c-text-3); }
.wt-detail__grid b { font-size: 12px; color: var(--c-text-1); word-break: break-word; }
.wt-detail__block { border-top: 1px dashed var(--c-line); padding-top: 10px; display: flex; flex-direction: column; gap: 5px; }
.wt-detail__block > span { font-size: 12px; font-weight: 700; color: var(--c-text-2); }
.wt-detail__block p { margin: 0; font-size: 13px; line-height: 1.55; }
.wt-detail__desc { margin: 0; font-size: 13px; font-weight: 600; }
.wt-timeline { display: flex; flex-direction: column; gap: 9px; }
.wt-timeline__item { display: flex; gap: 9px; align-items: flex-start; }
.wt-timeline__item > i { width: 9px; height: 9px; border-radius: 50%; background: var(--c-primary); margin-top: 5px; flex-shrink: 0; }
.wt-timeline__item > i.voided { background: var(--c-line-strong); }
.wt-timeline__item b { font-size: 12px; }
.wt-timeline__item span { margin-left: 8px; font-size: 11px; color: var(--c-text-3); }
.wt-timeline__item p { margin: 2px 0 0; font-size: 12px; color: var(--c-text-2); line-height: 1.5; }
.wt-empty-evidence { padding: 18px; border-radius: var(--r-md); background: var(--c-bg-fill); font-size: 13px; color: var(--c-text-3); text-align: center; }
.wt-silence-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 14px; }
.wt-silence-times { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.wt-silence-actions { display: flex; gap: 7px; flex-wrap: wrap; }
.wt-silence-item { padding: 9px 10px; border: 1px solid var(--c-line); border-radius: var(--r-sm); display: flex; flex-direction: column; gap: 4px; }
.wt-silence-item > div:first-child { display: flex; align-items: center; gap: 7px; }
.wt-silence-revoke { display: flex; flex-direction: column; gap: 6px; padding-top: 6px; border-top: 1px dashed var(--c-line); }
.wt-batch + .wt-table-wrap { margin-top: 2px; }
@media (max-width: 1100px) {
  .wt-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .wt-detail__grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .wt-owner-card { grid-template-columns: 1fr; }
  .wt-rule-grid { grid-template-columns: 1fr; }
  .wt-silence-grid { grid-template-columns: 1fr; }
}
@media (max-width: 700px) {
  .wt-hero__top { flex-direction: column; }
  .wt-hero__actions { justify-content: flex-start; }
  .wt-kpis { grid-template-columns: 1fr; }
  .wt-detail__grid { grid-template-columns: 1fr; }
  .wt-search { width: 100%; }
}
</style>
