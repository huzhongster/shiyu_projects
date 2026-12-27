<template>
  <div>
    <!-- 调度器状态条：回答「到底有没有在自动跑」 -->
    <div class="panel mb14">
      <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
        <div class="panel-title" style="margin:0">{{ t('例行化巡检调度') }}</div>
        <span class="tag" :class="scheduler.running ? 'tag-green' : 'tag-red'">
          {{ scheduler.running ? t('调度器运行中') : (scheduler.enabled ? t('调度器未启动') : t('调度器已禁用')) }}
        </span>
        <span class="muted">{{ t('时区 {tz}', { tz: scheduler.timezone || '—' }) }}</span>
        <span class="muted">{{ t('计划 {a} / {b} 启用', { a: ov.taskEnabled ?? '—', b: ov.taskTotal ?? '—' }) }}</span>
        <span class="muted">
          {{ t('下次执行：') }}
          <b v-if="ov.nextRun">{{ ov.nextRun.taskId }} @ {{ ov.nextRun.at }}</b>
          <span v-else>—</span>
        </span>
        <span class="muted">{{ t('24h：执行 {a} 次 · 失败 {b} 次 · 新增命中 {c}', { a: fmtNum(ov.runs24h), b: fmtNum(ov.failed24h), c: fmtNum(ov.hits24h) }) }}</span>
        <span class="topbar-spacer" style="flex:1"></span>
        <button class="btn btn-sm" @click="refreshAll" :disabled="busy">{{ t('刷新') }}</button>
        <button class="btn btn-sm btn-primary" @click="runAll" :disabled="busy">{{ t('一键全跑') }}</button>
      </div>
      <div v-if="err" style="color:var(--alarm);font-size:var(--fs-sm);margin-top:8px">{{ err }}</div>
      <div v-if="msg" style="color:var(--ok);font-size:var(--fs-sm);margin-top:8px">{{ msg }}</div>
    </div>

    <!-- ─────────── 计划层 ─────────── -->
    <template v-if="sub === 'plan'">
      <div class="grid grid-4 mb14">
        <div class="panel kpi-card"><div class="kpi-label">{{ t('巡检计划') }}</div><div class="kpi-value">{{ ov.taskTotal ?? '—' }}<span class="unit">{{ t('个') }}</span></div><div class="kpi-foot">{{ t('启用 {n} 个', { n: ov.taskEnabled ?? '—' }) }}</div></div>
        <div class="panel kpi-card kpi-warn"><div class="kpi-label">{{ t('待处理告警') }}</div><div class="kpi-value">{{ fmtNum(stats.pending) }}</div><div class="kpi-foot">{{ t('累计 {n} 条实例', { n: fmtNum(stats.total) }) }}</div></div>
        <div class="panel kpi-card"><div class="kpi-label">{{ t('24h 巡检次数') }}</div><div class="kpi-value">{{ fmtNum(ov.runs24h) }}</div><div class="kpi-foot">{{ t('失败 {n} 次', { n: fmtNum(ov.failed24h) }) }}</div></div>
        <div class="panel kpi-card kpi-ok"><div class="kpi-label">{{ t('24h 新增命中') }}</div><div class="kpi-value">{{ fmtNum(ov.hits24h) }}</div><div class="kpi-foot">{{ t('去重后新告警') }}</div></div>
      </div>

      <div class="panel">
        <div class="panel-title">{{ t('巡检计划（cron 定时驱动，改完立即生效，无需重启）') }}</div>
        <table class="tbl">
          <thead><tr><th>{{ t('计划 ID') }}</th><th>{{ t('名称') }}</th><th>{{ t('类型') }}</th><th>cron</th><th>{{ t('启用') }}</th><th>{{ t('下次执行') }}</th><th>{{ t('上次执行') }}</th><th>{{ t('操作') }}</th></tr></thead>
          <tbody>
            <tr v-for="p in plans" :key="p.taskId" :class="{ 'row-warn': p.lastStatus === 'failed' }">
              <td style="font-weight:700">{{ p.taskId }}</td>
              <td>{{ p.name }}</td>
              <td><span class="tag tag-blue">{{ p.kindName || t(kindLabel(p.kind)) }}</span></td>
              <td class="mono">{{ p.cron }}</td>
              <td><span class="tag" :class="p.enabled ? 'tag-green' : 'tag-gray'">{{ p.enabled ? t('启用') : t('暂停') }}</span></td>
              <td class="mono" style="font-size:var(--fs-sm)">{{ p.nextRunAt || '—' }}</td>
              <td style="font-size:var(--fs-sm)">
                <span v-if="!p.lastRunAt" class="muted">{{ t('尚未执行') }}</span>
                <span v-else>
                  {{ p.lastRunAt }}
                  <span class="tag" :class="runTag(p.lastStatus)">{{ p.lastStatus }}</span>
                  {{ p.lastMs != null ? p.lastMs + 'ms' : '' }}{{ t(' · 命中 {n}', { n: p.lastHits ?? 0 }) }}
                </span>
              </td>
              <td style="white-space:nowrap">
                <button class="btn btn-sm" @click="runOne(p)" :disabled="busy">{{ t('立即执行') }}</button>
                <button class="btn btn-sm" @click="togglePlan(p)" :disabled="busy">{{ p.enabled ? t('暂停') : t('启用') }}</button>
                <button class="btn btn-sm" @click="openEdit(p)">{{ t('编辑') }}</button>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-if="!plans.length" class="muted" style="margin-top:8px">{{ t('暂无巡检计划') }}</div>
      </div>

      <div class="panel" style="margin-top:12px">
        <div class="panel-title">{{ t('调度器任务队列（APScheduler 实际挂载的 job）') }}</div>
        <table class="tbl">
          <thead><tr><th>{{ t('计划 ID') }}</th><th>{{ t('下次触发') }}</th><th>{{ t('计划 cron') }}</th></tr></thead>
          <tbody>
            <tr v-for="j in scheduler.jobs || []" :key="j.taskId">
              <td>{{ j.taskId }}</td><td class="mono">{{ j.nextRunAt || '—' }}</td>
              <td class="mono">{{ (planOf(j.taskId) || {}).cron || '—' }}</td>
            </tr>
          </tbody>
        </table>
        <div v-if="!(scheduler.jobs || []).length" class="muted" style="margin-top:8px">
          {{ t('调度器没有挂载任何 job —— 检查') }} <code>JAC_INSPECT_ENABLED</code> {{ t('是否被设为 0') }}
        </div>
      </div>
    </template>

    <!-- ─────────── 批次层 ─────────── -->
    <template v-else-if="sub === 'run'">
      <div class="panel">
        <div class="panel-title panel-title--bar">{{ t('巡检执行台账（每次 cron / 手动 / 一键全跑都留痕）') }}</div>
        <AppTabs :model-value="runFilter.status" :items="runStatusTabs" :aria-label="t('状态')" @update:model-value="setRunStatus" />
        <FilterBar @submit="loadRuns(1)">
          <label class="filter-field"><span>{{ t('计划') }}</span>
            <select v-model="runFilter.task_id" class="filter-select" @change="loadRuns(1)">
              <option value="">{{ t('全部计划') }}</option>
              <option v-for="p in plans" :key="p.taskId" :value="p.taskId">{{ p.taskId }} · {{ p.name }}</option>
            </select>
          </label>
          <label class="filter-field"><span>{{ t('类型') }}</span>
            <select v-model="runFilter.kind" class="filter-select" @change="loadRuns(1)">
              <option value="">{{ t('全部类型') }}</option>
              <option v-for="k in KINDS" :key="k.value" :value="k.value">{{ t(k.label) }}</option>
            </select>
          </label>
          <template #actions>
            <label class="filter-field"><input v-model="hideHighFreq" type="checkbox" :disabled="busy" @change="loadRuns(1)" /><span>{{ t('只看关键批次') }}</span></label>
            <button class="btn btn-sm btn-primary" type="submit" :disabled="busy">{{ t('查询') }}</button>
            <button class="btn btn-sm" type="button" :disabled="busy" @click="resetRun">{{ t('common.reset') }}</button>
          </template>
        </FilterBar>
        <div v-if="foldHintVisible" class="fold-hint">
          <span class="muted">{{ t('已折叠 {n} 个高频计划（≤ 1 小时一轮）的批次，失败批次仍会显示', { n: highFreqTasks.length }) }}</span>
          <button class="btn btn-sm" type="button" :disabled="busy" @click="expandHighFreq">{{ t('展开高频批次') }}</button>
        </div>
        <table class="tbl">
          <thead><tr><th>{{ t('批次号') }}</th><th>{{ t('计划') }}</th><th>{{ t('类型') }}</th><th>{{ t('触发') }}</th><th>{{ t('计划时间') }}</th><th>{{ t('耗时') }}</th><th>{{ t('状态') }}</th><th>{{ t('扫描') }}</th><th>{{ t('命中 / 新增') }}</th><th>{{ t('错误') }}</th></tr></thead>
          <tbody>
            <tr v-for="r in runs" :key="r.runId" :class="{ 'row-alarm': r.status === 'failed' }">
              <td class="mono" style="font-size:var(--fs-sm)">{{ r.runId }}</td>
              <td>{{ r.taskId }}</td>
              <td><span class="tag tag-blue">{{ r.kindName || t(kindLabel(r.kind)) }}</span></td>
              <td><span class="tag" :class="r.triggerMode === 'cron' ? 'tag-gray' : 'tag-yellow'">{{ r.triggerMode }}</span></td>
              <td class="mono" style="font-size:var(--fs-sm)">{{ r.scheduledAt }}</td>
              <td>{{ r.durationMs != null ? r.durationMs + 'ms' : '—' }}</td>
              <td><span class="tag" :class="runTag(r.status)">{{ runStatusLabel(r.status) }}</span></td>
              <td>{{ fmtNum(r.scanned) }}</td>
              <td>{{ fmtNum(r.hits) }} / {{ fmtNum(r.newHits) }}</td>
              <td style="font-size:var(--fs-sm);max-width:240px;color:var(--alarm)">{{ r.errorText || '' }}</td>
            </tr>
          </tbody>
        </table>
        <div v-if="!runs.length" class="muted" style="margin-top:8px">{{ t('暂无执行记录') }}</div>
        <AppPager
          :page="runPage"
          :pages="runPages"
          :total="runTotal"
          :total-label="t('common.total', { n: runTotal })"
          :aria-label="t('巡检执行台账（每次 cron / 手动 / 一键全跑都留痕）')"
          @change="loadRuns"
        />
      </div>
    </template>

    <!-- ─────────── 实例层（告警闭环） ─────────── -->
    <template v-else>
      <div class="grid grid-4 mb14">
        <div class="panel kpi-card"><div class="kpi-label">{{ t('告警实例总数') }}</div><div class="kpi-value">{{ fmtNum(stats.total) }}</div><div class="kpi-foot">{{ t('最近 {v}', { v: stats.latestSeen || '—' }) }}</div></div>
        <div class="panel kpi-card kpi-danger"><div class="kpi-label">{{ t('待处理') }}</div><div class="kpi-value">{{ fmtNum(stats.byStatus?.['待处理']) }}</div><div class="kpi-foot">{{ t('红灯 {n} 条', { n: fmtNum(stats.byLevel?.['红灯']) }) }}</div></div>
        <div class="panel kpi-card kpi-warn"><div class="kpi-label">{{ t('判异 / 预警') }}</div><div class="kpi-value">{{ fmtNum(stats.byLevel?.['判异']) }}<span class="unit">/ {{ fmtNum(stats.byLevel?.['预警']) }}</span></div><div class="kpi-foot">{{ t('按 Nelson / 阈值触发') }}</div></div>
        <div class="panel kpi-card kpi-ok"><div class="kpi-label">{{ t('已派单 / 已闭环') }}</div><div class="kpi-value">{{ fmtNum(stats.byStatus?.['已派单']) }}<span class="unit">/ {{ fmtNum(stats.byStatus?.['已闭环']) }}</span></div><div class="kpi-foot">{{ t('闭环后回流知识库') }}</div></div>
      </div>

      <div class="panel">
        <div class="panel-title panel-title--bar insp-head">
          <span>{{ t('巡检告警实例（确认 → 静默 / 派单 → 闭环，与报警中心同源）') }}</span>
          <span class="insp-head__actions">
            <label class="insp-domain"
                   :title="t('告警列表展示全部业务域；区域静默、责任人规则与超时扫描作用于所选业务域')">
              <span>{{ t('运维业务域') }}</span>
              <select v-model="opsDomain" class="filter-select" :aria-label="t('运维业务域')" @change="onOpsDomainChange">
                <option v-for="d in OPS_DOMAINS" :key="d.value" :value="d.value">{{ t(d.label) }}</option>
              </select>
            </label>
            <button class="btn btn-sm" type="button" :disabled="busy" @click="refreshAll">{{ t('刷新') }}</button>
            <button class="btn btn-sm" type="button" @click="openSilence()">{{ t('区域静默') }}</button>
            <button v-if="canRules" class="btn btn-sm" type="button" @click="openRules">{{ t('责任人规则') }}</button>
            <button v-if="canSweep" class="btn btn-sm" type="button" :disabled="sweeping" @click="runSweep">
              {{ sweeping ? t('扫描中…') : t('补跑超时回退') }}
            </button>
          </span>
        </div>
        <AppTabs :model-value="almFilter.status" :items="almStatusTabs" :aria-label="t('状态')" @update:model-value="setAlmStatus" />
        <FilterBar @submit="loadAlarms(1)">
          <label class="filter-field"><span>{{ t('类型') }}</span>
            <select v-model="almFilter.kind" class="filter-select" @change="onKindChange">
              <option value="">{{ t('全部类型') }}</option>
              <option v-for="k in KINDS" :key="k.value" :value="k.value">{{ t(k.label) }}</option>
            </select>
          </label>
          <label class="filter-field"><span>{{ t('等级') }}</span>
            <select v-model="almFilter.level" class="filter-select" @change="loadAlarms(1)">
              <option value="">{{ t('全部等级') }}</option>
              <option v-for="lv in LEVELS" :key="lv" :value="lv">{{ tEnum('level', lv) }}</option>
            </select>
          </label>
          <label class="filter-field"><span>{{ t('common.search') }}</span>
            <input v-model.trim="almFilter.keyword" class="search-input" :placeholder="t('搜索点位 / 设备 / 工单 / 供应商 / 标题')"
                   @keyup.enter="loadAlarms(1)" />
          </label>
          <template #actions>
            <button class="btn btn-sm btn-primary" type="submit" :disabled="busy">{{ t('查询') }}</button>
            <button class="btn btn-sm" type="button" :disabled="busy" @click="resetAlm">{{ t('common.reset') }}</button>
          </template>
        </FilterBar>

        <div v-if="selectedNos.length" class="insp-batch">
          <span>{{ t('已选择 {n} 张工单', { n: selectedNos.length }) }}</span>
          <button class="btn btn-sm btn-primary" type="button" :disabled="!canBatchConfirm" @click="openBatch('confirm')">
            {{ t('批量确认并认领') }}
          </button>
          <button class="btn btn-sm" type="button" :disabled="!canBatchClose" @click="openBatch('close')">
            {{ t('批量闭环') }}
          </button>
          <button class="btn btn-sm" type="button" @click="clearSelection">{{ t('清空选择') }}</button>
        </div>

        <div class="insp-table-wrap">
          <table class="tbl insp-table">
            <thead>
              <tr>
                <th class="insp-check">
                  <input type="checkbox" :aria-label="t('全选可操作工单')"
                         :checked="allSelectableChecked" :disabled="!selectableRows.length"
                         @change="toggleAll" />
                </th>
                <th>{{ t('等级') }}</th>
                <th>{{ t('类型') }}</th>
                <th>{{ t('标题') }}</th>
                <th>{{ t('对象') }}</th>
                <th>{{ t('次数') }}</th>
                <th>{{ t('最近触发') }}</th>
                <th>{{ t('工单 / 处理人') }}</th>
                <th>{{ t('处理时限') }}</th>
                <th>{{ t('关联工单') }}</th>
                <th>{{ t('操作') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="a in alarms" :key="a.id"
                  :class="{
                    'row-alarm': a.level === '红灯',
                    'row-warn': a.level !== '红灯' && a.status === '待处理',
                    'insp-row-closed': ticketOf(a).status === '已闭环',
                    'insp-row-muted': ticketOf(a).suppressed,
                  }">
                <td class="insp-check">
                  <input type="checkbox" :aria-label="t('选择工单 {no}', { no: ticketOf(a).ticketNo || a.id })"
                         :checked="selectedNos.includes(ticketOf(a).ticketNo)"
                         :disabled="!selectable(a)" @change="toggleSelect(a)" />
                </td>
                <td><span class="tag" :class="lvlTag(a.level)">{{ tEnum('level', a.level) }}</span></td>
                <td><span class="tag tag-gray">{{ ticketOf(a).kindName || a.kindName || t(kindLabel(a.kind)) }}</span></td>
                <td class="insp-title-cell" @click="openDetail(a)">
                  <div class="insp-title">{{ a.title }}</div>
                  <div class="insp-sub mono">{{ a.id }}</div>
                </td>
                <td class="mono" style="font-size:var(--fs-sm)">{{ a.subject || ticketOf(a).deviceCode || '—' }}</td>
                <td>{{ fmtNum(a.occurCount) }}</td>
                <td class="mono" style="font-size:var(--fs-sm)">{{ a.lastSeen }}</td>
                <td>
                  <template v-if="ticketOf(a).available">
                    <button class="insp-ticket-link" type="button" :title="t('查看工单详情、通知记录与操作流水')"
                            @click="openDetail(a)">
                      {{ ticketOf(a).ticketNo }}
                    </button>
                    <span class="tag insp-ticket-status" :class="statusTone(ticketOf(a).status)">
                      {{ ticketOf(a).status || '—' }}
                    </span>
                    <span v-if="ticketOf(a).suppressed" class="tag tag-gray">{{ t('静默中') }}</span>
                    <div v-if="ticketOf(a).assigneeName" class="insp-owner">
                      {{ t('处理人') }} <b>{{ ticketOf(a).assigneeName }}</b>
                      <template v-if="ticketOf(a).assigneeDept"> · {{ ticketOf(a).assigneeDept }}</template>
                    </div>
                    <div v-else class="insp-owner insp-owner--dim">
                      {{ ticketOf(a).returnCount ? t('退回待认领') : t('待指派') }}
                    </div>
                    <div v-if="ticketOf(a).backupAssigneeName" class="insp-sub">
                      {{ t('备份') }} {{ ticketOf(a).backupAssigneeName }}
                    </div>
                    <div v-if="notifyText(ticketOf(a))" class="insp-notify-mini" :title="notifyTitle(ticketOf(a))">
                      {{ notifyText(ticketOf(a)) }}
                    </div>
                  </template>
                  <template v-else>
                    <span class="tag tag-gray" :title="ticketOf(a).reason || ''">{{ t('未纳入闭环') }}</span>
                    <div v-if="ticketOf(a).reason" class="insp-sub">{{ ticketOf(a).reason }}</div>
                  </template>
                </td>
                <td>
                  <template v-if="ticketOf(a).handleDueAt">
                    <div class="insp-due" :class="{ 'is-over': ticketOf(a).overdue }">
                      {{ ticketOf(a).status === '处理中' ? dueLabel(t, ticketOf(a)) : shortTime(ticketOf(a).handleDueAt) }}
                    </div>
                    <div class="insp-sub">{{ shortTime(ticketOf(a).handleDueAt) }}</div>
                    <div v-if="ticketOf(a).returnCount" class="insp-sub insp-sub--warn">
                      {{ t('已退回 {n} 次', { n: ticketOf(a).returnCount }) }}
                    </div>
                  </template>
                  <span v-else class="muted">—</span>
                </td>
                <td class="mono" style="font-size:var(--fs-sm)">{{ ticketOf(a).rwNo || a.rw || '—' }}</td>
                <td class="insp-actions">
                  <template v-if="ticketOf(a).available">
                    <button v-if="ticketOf(a).status === '待处理'" class="btn btn-sm btn-primary" type="button"
                            :disabled="busy || !ticketOf(a).actions?.confirm"
                            :title="ticketOf(a).disabledReasons?.confirm || ''"
                            @click="openAction('confirm', a)">
                      {{ t('确认并认领') }}
                    </button>
                    <button v-else-if="ticketOf(a).status === '处理中' && !ticketOf(a).actions?.close"
                            class="btn btn-sm" type="button" disabled
                            :title="ticketOf(a).disabledReasons?.close || ticketOf(a).disabledReasons?.confirm || ''">
                      {{ ticketOf(a).assigneeName ? t('已认领') : t('确认') }}
                    </button>
                    <button v-if="ticketOf(a).actions?.close" class="btn btn-sm btn-primary" type="button"
                            :disabled="busy" @click="openAction('close', a)">{{ t('闭环') }}</button>
                    <button v-if="ticketOf(a).actions?.dispatch" class="btn btn-sm" type="button"
                            :disabled="busy" @click="openAction('dispatch', a)">{{ t('派单') }}</button>
                    <button v-if="ticketOf(a).actions?.reassign" class="btn btn-sm" type="button"
                            :disabled="busy" @click="openAction('reassign', a)">{{ t('转派') }}</button>
                    <button v-if="ticketOf(a).actions?.reopen" class="btn btn-sm" type="button"
                            :disabled="busy" @click="openAction('reopen', a)">{{ t('回撤闭环') }}</button>
                    <button v-if="ticketOf(a).status !== '已闭环' && canSilence" class="btn btn-sm" type="button"
                            :disabled="busy" @click="openSilence(a)">{{ t('静默') }}</button>
                    <button class="btn btn-sm" type="button" @click="openDetail(a)">{{ t('详情') }}</button>
                  </template>
                  <button v-else class="btn btn-sm" type="button" @click="openInspectDetail(a)">{{ t('详情') }}</button>
                </td>
              </tr>
              <tr v-if="!alarms.length">
                <td colspan="11" class="muted">{{ t('没有符合条件的告警实例') }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <AppPager
          :page="almPage"
          :pages="almPages"
          :total="almTotal"
          :total-label="t('common.total', { n: almTotal })"
          :aria-label="t('巡检告警实例（确认 → 静默 / 派单 → 闭环，与报警中心同源）')"
          @change="onAlmPage"
        />
      </div>
    </template>

    <!-- 计划编辑弹窗 -->
    <div v-if="edit" class="modal-mask" @click.self="edit = null">
      <div class="modal">
        <div class="modal-head">
          <div class="panel-title" style="margin:0">{{ t('编辑巡检计划') }} · {{ edit.taskId }}</div>
          <button class="modal-close" @click="edit = null">×</button>
        </div>
        <div class="modal-body">
          <div class="kv-grid">
            <div class="k">{{ t('名称') }}</div><div class="v">{{ edit.name }}</div>
            <div class="k">{{ t('cron（5 段）') }}</div>
            <div class="v"><input v-model.trim="editForm.cron" class="search-input" style="width:180px" placeholder="*/5 * * * *" /></div>
            <div class="k">{{ t('启用') }}</div>
            <div class="v"><select v-model="editForm.enabled" class="filter-select"><option :value="true">{{ t('启用') }}</option><option :value="false">{{ t('暂停') }}</option></select></div>
          </div>
          <div class="detail-section" style="margin-top:12px">
            <h4><span class="sec-icon">⚙</span>{{ t('巡检阈值参数（JSON，浅合并进原参数）') }}</h4>
            <textarea v-model="editForm.params" class="search-input" style="width:100%;min-height:120px;padding:8px 12px;font-size:var(--fs-body)"
                      spellcheck="false"></textarea>
          </div>
          <div v-if="actErr" style="color:var(--alarm);font-size:var(--fs-sm)">{{ actErr }}</div>
          <div style="display:flex;gap:12px;justify-content:flex-end;margin-top:12px">
            <button class="btn btn-sm" @click="edit = null">{{ t('取消') }}</button>
            <button class="btn btn-sm btn-primary" @click="saveEdit" :disabled="busy">{{ t('保存并生效') }}</button>
          </div>
        </div>
      </div>
    </div>

    <!-- 告警详情弹窗 -->
    <div v-if="detail" class="modal-mask" @click.self="detail = null">
      <div class="modal">
        <div class="modal-head">
          <div class="panel-title" style="margin:0">{{ detail.title }}</div>
          <button class="modal-close" @click="detail = null">×</button>
        </div>
        <div class="modal-body">
          <div class="detail-section">
            <h4><span class="sec-icon">▤</span>{{ t('告警要素') }}</h4>
            <div class="kv-grid">
              <div class="k">{{ t('告警 ID') }}</div><div class="v mono">{{ detail.id }}</div>
              <div class="k">{{ t('等级 / 类型') }}</div><div class="v">{{ tEnum('level', detail.level) }} · {{ detail.kindName || t(kindLabel(detail.kind)) }}</div>
              <div class="k">{{ t('对象') }}</div><div class="v">{{ detail.subject || '—' }}</div>
              <div class="k">{{ t('指标 / 实测 / 阈值') }}</div>
              <div class="v">{{ detail.metric || '—' }} · {{ detail.value ?? '—' }} / {{ detail.threshold ?? '—' }}</div>
              <div class="k">{{ t('首次 / 最近') }}</div><div class="v">{{ detail.firstSeen }} → {{ detail.lastSeen }}</div>
              <div class="k">{{ t('累计次数') }}</div><div class="v">{{ t('{a}（未复现 {b} 次）', { a: detail.occurCount, b: detail.missCount }) }}</div>
              <div class="k">{{ t('状态') }}</div><div class="v"><span class="tag" :class="statusTag(detail.status)">{{ tEnum('status', detail.status) }}</span></div>
              <div class="k">{{ t('确认人 / 时间') }}</div><div class="v">{{ detail.ackBy || '—' }} {{ detail.ackAt || '' }}</div>
              <div class="k">{{ t('静默至') }}</div><div class="v">{{ detail.muteUntil || '—' }}</div>
              <div class="k">{{ t('来源批次') }}</div><div class="v mono" style="font-size:var(--fs-sm)">{{ detail.runId || '—' }}</div>
            </div>
          </div>
          <div class="detail-section">
            <h4><span class="sec-icon">◎</span>{{ t('判异依据 / 根因线索') }}</h4>
            <div class="desc-box">{{ detail.detail || detail.title }}</div>
          </div>
          <div v-if="detail.rw" class="detail-section">
            <h4><span class="sec-icon">✎</span>{{ t('关联整改工单') }}</h4>
            <div class="desc-box">
              {{ t('工单') }} <b class="mono">{{ detail.rw }}</b>
              <span class="muted"> · {{ t('责任部门') }} {{ detail.action?.dept || '—' }} · {{ t('措施') }} {{ detail.action?.measure || t('待补充') }}</span>
            </div>
          </div>
          <div v-if="detail.action" class="detail-section">
            <h4><span class="sec-icon">⇄</span>{{ t('处置轨迹') }}</h4>
            <div class="desc-box" style="font-size:var(--fs-body)">
              <div v-if="detail.action.rw">{{ t('派单') }} → {{ detail.action.rw }}</div>
              <div>{{ t('确认：') }}{{ detail.ackAt || '—' }} {{ detail.ackNote ? '· ' + detail.ackNote : '' }}</div>
              <div>{{ t('闭环：') }}{{ detail.closedAt || '—' }}</div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 预警工单闭环共享弹窗（与报警中心 / 预警工单页面一致） -->
    <WarningActionModal
      :open="!!actionState"
      :mode="actionState?.mode || 'confirm'"
      :ticket="actionState?.ticket || null"
      :meta="meta"
      :assignees="assignees"
      :domain="actionState?.domain || 'paint'"
      @close="actionState = null"
      @done="onActionDone"
      @stale="onActionStale"
    />

    <WarningDetailModal
      :open="!!ticketDetail"
      :ticket-no="ticketDetail?.ticketNo || ''"
      :alarm="ticketDetail?.alarm || null"
      :meta="meta"
      :domain="ticketDetail?.domain || 'paint'"
      @close="ticketDetail = null"
      @changed="loadAlarms(almPage)"
    />

    <WarningSilenceModal
      :open="silenceOpen"
      :preset-area="silencePresetArea"
      :base-date="silenceBaseDate"
      :domain="silenceDomain"
      @close="silenceOpen = false"
      @changed="loadAlarms(almPage)"
    />

    <WarningOwnerRulesModal
      :open="rulesOpen"
      :meta="meta"
      :assignees="assignees"
      :domain="opsDomain"
      @close="rulesOpen = false"
      @changed="loadDomainMeta"
    />

    <WarningBatchModal
      :open="!!batchState"
      :mode="batchState?.mode || 'confirm'"
      :tickets="batchState?.tickets || []"
      :meta="meta"
      @close="batchState = null"
      @changed="loadAlarms(almPage)"
      @done="onBatchDone"
    />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import {
  getInspectAlarm, getInspectAlarms, getInspectOverview, getInspectPlans, getInspectRuns,
  getInspectScheduler, getInspectStats, getWarningAssignees, getWarningMeta, getWarningTicket,
  pageMeta, runAllInspections, runInspectPlan, sweepWarningTickets, updateInspectPlan,
} from '@/api';
import { hasPermission } from '@/store/auth';
import { fmtNum, lvlTag } from '@/utils/format';
import { dueLabel, errMsg, shortTime, statusTone } from '@/utils/warningWorkflow';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';
import AppTabs from '@/components/ui/AppTabs.vue';
import AppPager from '@/components/ui/AppPager.vue';
import FilterBar from '@/components/ui/FilterBar.vue';
import WarningActionModal from '@/components/warning/WarningActionModal.vue';
import WarningDetailModal from '@/components/warning/WarningDetailModal.vue';
import WarningSilenceModal from '@/components/warning/WarningSilenceModal.vue';
import WarningOwnerRulesModal from '@/components/warning/WarningOwnerRulesModal.vue';
import WarningBatchModal from '@/components/warning/WarningBatchModal.vue';

const { t } = useLocale();

const props = defineProps({ sub: { type: String, default: 'plan' } });

/** 与后端 services/inspect.KINDS 对齐（含拧紧业务单独写入的 tightening_spc） */
const KINDS = [
  { value: 'spc', label: 'SPC 判异' },
  { value: 'cpk', label: '过程能力' },
  { value: 'equipment', label: '设备健康' },
  { value: 'rectify', label: '整改超期' },
  { value: 'supplier', label: '供应商风险' },
  { value: 'supplier_spc', label: '供应商 SPC 判异' },
  { value: 'tightening_spc', label: '拧紧判异' },
  { value: 'ts_limit', label: '设备时序越限' },
  { value: 'ts_anomaly', label: '设备时序异常' },
  { value: 'ts_snapshot', label: '设备时序检测快照' },
  { value: 'ts_summary', label: '设备时序24h汇总' },
  { value: 'health_daily_etl', label: '设备健康日快照' },
];
/** 页面状态 Tab 统一使用预警工单状态；查询旧告警表时把“处理中”映射为“已确认” */
const ALM_STATUSES = ['待处理', '处理中', '已派单', '已闭环'];
const ALM_STATUS_QUERY = { 待处理: '待处理', 处理中: '已确认', 已派单: '已派单', 已闭环: '已闭环' };
const OPS_DOMAINS = [
  { value: 'paint', label: '涂装工艺/设备/点位' },
  { value: 'tightening', label: '车门拧紧' },
  { value: 'supplier', label: '供应商质量' },
  { value: 'rectify', label: '整改超期' },
];
const KIND_DOMAIN = {
  spc: 'paint', cpk: 'paint', equipment: 'paint', ts_limit: 'paint', ts_anomaly: 'paint',
  tightening_spc: 'tightening',
  supplier: 'supplier', supplier_spc: 'supplier',
  rectify: 'rectify',
};
const LEVELS = ['红灯', '判异', '预警'];

/** kind 编码 → 中文标签（仅用于展示，后端给了 kindName 时优先用） */
const kindLabel = (kind) => (KINDS.find((k) => k.value === kind) || {}).label || kind;

const ov = ref({});
const stats = ref({});
const scheduler = ref({});
const plans = ref([]);
const runs = ref([]);
const alarms = ref([]);
const detail = ref(null);
const ticketDetail = ref(null);
const edit = ref(null);
const actionState = ref(null);
const meta = ref({});
const assignees = ref([]);
const opsDomain = ref('paint');
const silenceOpen = ref(false);
const silencePresetArea = ref('');
const silenceBaseDate = ref('');
const silenceDomain = ref('paint');
const rulesOpen = ref(false);
const sweeping = ref(false);
const selectedNos = ref([]);
const batchState = ref(null);
let flashTimer = null;

const busy = ref(false);
const err = ref('');
const msg = ref('');
const actErr = ref('');

const runFilter = reactive({ task_id: '', kind: '', status: '' });

/**
 * 高频计划折叠：cron 间隔 ≤ 60 分钟的例行计划（如健康日快照的 5 * * * *）
 * 每天会写几十上百条批次，不折叠会把真正需要关注的日/周计划冲走。
 */
function cronIntervalMinutes(cron) {
  const parts = String(cron || '').trim().split(/\s+/);
  if (parts.length < 5) return null;
  const [min, hour, dom, month, dow] = parts;
  if (dom !== '*' || month !== '*' || dow !== '*') return null;
  const step = (field) => {
    const m = /^(?:\*|0)\/(\d+)$/.exec(field);
    return m ? Number(m[1]) : null;
  };
  if (min === '*') return 1;
  const minStep = step(min);
  if (minStep) return minStep;
  const hourStep = step(hour);
  if (hourStep && /^\d+$/.test(min)) return hourStep * 60;
  if (hour === '*' && /^\d+$/.test(min)) return 60;
  return null;
}
const highFreqTasks = computed(() => (plans.value || []).filter((p) => {
  if (!p.enabled) return false;
  const interval = cronIntervalMinutes(p.cron);
  return interval != null && interval <= 60;
}));
const hideHighFreq = ref(true);
/** 指定了计划/类型就是在点名要看，这时不再折叠 */
const foldActive = computed(() => hideHighFreq.value && !runFilter.task_id && !runFilter.kind);
const foldHintVisible = computed(() => foldActive.value && highFreqTasks.value.length > 0);
const runPage = ref(1);
const runPageSize = 20;
const runTotal = ref(0);
const runPages = computed(() => Math.max(1, Math.ceil(runTotal.value / runPageSize)));
const runStatusLabel = (s) => ({
  ok: t('common.statusOk'), failed: t('common.statusFailed'),
  skipped: t('common.statusSkipped'), running: t('common.statusRunning'),
}[s] || s);
const runStatusTabs = computed(() => [
  { key: '', label: t('全部') },
  ...['ok', 'failed', 'skipped', 'running'].map((key) => ({ key, label: runStatusLabel(key) })),
]);

const almFilter = reactive({ kind: '', level: '', status: '', keyword: '' });
const almPage = ref(1);
const almPageSize = 20;
const almTotal = ref(0);
const almPages = computed(() => Math.max(1, Math.ceil(almTotal.value / almPageSize)));
const almStatusTabs = computed(() => [
  { key: '', label: t('全部') },
  ...ALM_STATUSES.map((s) => ({ key: s, label: tEnum('status', s === '处理中' ? '处理中' : s) })),
]);
const selectableRows = computed(() => alarms.value.filter(selectable));
const selectedRows = computed(() => alarms.value.filter((a) => selectedNos.value.includes(ticketOf(a).ticketNo)));
const allSelectableChecked = computed(() => selectableRows.value.length > 0
  && selectableRows.value.every((a) => selectedNos.value.includes(ticketOf(a).ticketNo)));
const canBatchConfirm = computed(() => selectedRows.value.some((a) => ticketOf(a).actions?.confirm));
const canBatchClose = computed(() => selectedRows.value.some((a) => ticketOf(a).actions?.close));

const editForm = reactive({ cron: '', enabled: true, params: '{}' });

const planOf = (taskId) => plans.value.find((p) => p.taskId === taskId) || null;
const runTag = (s) => ({ ok: 'tag-green', failed: 'tag-red', skipped: 'tag-gray' }[s] || 'tag-blue');
const statusTag = (s) =>
  ({
    待处理: 'tag-red', 已确认: 'tag-blue', 已静默: 'tag-gray',
    处理中: 'tag-blue', 已派单: 'tag-yellow', 已闭环: 'tag-green',
  }[s] || 'tag-gray');

function hasPerm(permission) {
  const list = meta.value.permissions || [];
  return list.includes(permission) || hasPermission(permission);
}
const canSilence = computed(() => hasPerm('warning:silence'));
const canRules = computed(() => hasPerm('warning:config'));
const canSweep = computed(() => hasPerm('warning:dispatch') || hasPermission('ops:execute'));

function ticketOf(row) {
  return row?.warningTicket || { available: false, reason: t('未纳入闭环') };
}

function selectable(row) {
  const wt = ticketOf(row);
  return Boolean(wt.available && wt.ticketNo && (wt.actions?.confirm || wt.actions?.close));
}

function clearSelection() {
  selectedNos.value = [];
}

function toggleSelect(row) {
  const no = ticketOf(row).ticketNo;
  if (!no) return;
  if (selectedNos.value.includes(no)) selectedNos.value = selectedNos.value.filter((x) => x !== no);
  else selectedNos.value = [...selectedNos.value, no];
}

function toggleAll() {
  if (allSelectableChecked.value) selectedNos.value = [];
  else selectedNos.value = selectableRows.value.map((a) => ticketOf(a).ticketNo);
}

function notifyText(ticket) {
  const s = ticket?.notificationSummary;
  if (!s || !s.total || !s.latest) return '';
  const latest = s.latest;
  const parts = [latest.eventLabel, latest.channelLabel, latest.statusLabel].filter(Boolean);
  let text = t('通知：{v}', { v: parts.join(' · ') });
  if (s.failed) text += ` · ${t('失败/待处理 {n}', { n: s.failed })}`;
  return text;
}

function notifyTitle(ticket) {
  const s = ticket?.notificationSummary;
  if (!s || !s.latest) return '';
  return s.latest.lastError || '';
}

function setRunStatus(value) {
  runFilter.status = value || '';
  loadRuns(1);
}
function resetRun() {
  runFilter.task_id = '';
  runFilter.kind = '';
  runFilter.status = '';
  loadRuns(1);
}
function expandHighFreq() {
  hideHighFreq.value = false;
  loadRuns(1);
}
function setAlmStatus(value) {
  almFilter.status = value || '';
  clearSelection();
  loadAlarms(1);
}
function resetAlm() {
  almFilter.kind = '';
  almFilter.level = '';
  almFilter.status = '';
  almFilter.keyword = '';
  clearSelection();
  if (opsDomain.value !== 'paint') {
    opsDomain.value = 'paint';
    loadDomainMeta();
  }
  loadAlarms(1);
}
function onAlmPage(next) {
  clearSelection();
  loadAlarms(next);
}
function onKindChange() {
  const dom = KIND_DOMAIN[almFilter.kind] || '';
  if (dom && dom !== opsDomain.value) {
    opsDomain.value = dom;
    loadDomainMeta();
  }
  clearSelection();
  loadAlarms(1);
}

function flash(text, isErr) {
  if (isErr) { err.value = text; msg.value = ''; } else { msg.value = text; err.value = ''; }
  if (flashTimer) clearTimeout(flashTimer);
  flashTimer = setTimeout(() => { err.value = ''; msg.value = ''; flashTimer = null; }, 5000);
}

/** 统一包一层：忙标记 + 错误消息（把后端的 error.message 原样透出） */
async function guard(fn) {
  busy.value = true;
  try {
    return await fn();
  } catch (e) {
    flash(e.message || String(e), true);
    return null;
  } finally {
    busy.value = false;
  }
}

async function loadHead() {
  const [o, s, sc, ps] = await Promise.all([
    getInspectOverview().catch(() => null),
    getInspectStats().catch(() => null),
    getInspectScheduler().catch(() => null),
    getInspectPlans().catch(() => []),
  ]);
  ov.value = o || {};
  stats.value = s || {};
  scheduler.value = sc || {};
  plans.value = ps || [];
}

async function loadRuns(page) {
  runPage.value = page || 1;
  const params = {
    page: runPage.value, page_size: runPageSize,
    task_id: runFilter.task_id, kind: runFilter.kind, status: runFilter.status,
  };
  if (foldActive.value && highFreqTasks.value.length) {
    params.exclude_task_ids = highFreqTasks.value.map((p) => p.taskId).join(',');
    params.keep_failed = true;
  }
  const rows = await guard(() => getInspectRuns(params));
  if (!rows) return;
  runs.value = rows;
  runTotal.value = pageMeta(rows)?.total ?? rows.length;
}

async function loadAlarms(page) {
  almPage.value = page || 1;
  const rows = await guard(() => getInspectAlarms({
    page: almPage.value, page_size: almPageSize,
    kind: almFilter.kind, level: almFilter.level,
    status: ALM_STATUS_QUERY[almFilter.status] || almFilter.status,
    keyword: almFilter.keyword,
    with_warning: 1,
  }));
  if (!rows) return;
  alarms.value = rows;
  almTotal.value = pageMeta(rows)?.total ?? rows.length;
}

async function loadDomainMeta() {
  try {
    meta.value = (await getWarningMeta(opsDomain.value)) || {};
  } catch (e) {
    meta.value = {};
  }
}

async function loadAssignees() {
  try {
    assignees.value = (await getWarningAssignees(opsDomain.value)) || [];
  } catch (e) {
    assignees.value = [];
  }
}

async function onOpsDomainChange() {
  await loadDomainMeta();
}

async function refreshAll() {
  await guard(loadHead);
  if (props.sub === 'run') await loadRuns(runPage.value);
  else if (props.sub === 'result') await loadAlarms(almPage.value);
}

async function runOne(p) {
  const r = await guard(() => runInspectPlan(p.taskId));
  if (r) flash(t('{id} 执行完成：扫描 {a}，命中 {b}（新增 {c}），耗时 {d}ms', { id: p.taskId, a: r.scanned, b: r.hits, c: r.newHits, d: r.durationMs }));
  await refreshAll();
}

async function runAll() {
  const d = await guard(() => runAllInspections());
  if (d) flash(t('一键全跑完成：{a} 个计划，成功 {b}，失败 {c}，新增命中 {d}', { a: d.total, b: d.ok, c: d.failed, d: d.newHits }));
  await refreshAll();
}

async function togglePlan(p) {
  const r = await guard(() => updateInspectPlan(p.taskId, { enabled: !p.enabled }));
  if (r) flash(t('{id} 已{act}，调度器即时生效', { id: p.taskId, act: !p.enabled ? t('启用') : t('暂停') }));
  await refreshAll();
}

function openEdit(p) {
  actErr.value = '';
  edit.value = p;
  editForm.cron = p.cron;
  editForm.enabled = !!p.enabled;
  editForm.params = JSON.stringify(p.params || {}, null, 2);
}

async function saveEdit() {
  actErr.value = '';
  let params;
  try {
    params = JSON.parse(editForm.params || '{}');
  } catch (e) {
    actErr.value = t('参数不是合法 JSON：') + e.message;
    return;
  }
  if (params === null || typeof params !== 'object' || Array.isArray(params)) {
    actErr.value = t('参数必须是 JSON 对象');
    return;
  }
  try {
    await updateInspectPlan(edit.value.taskId, {
      cron: editForm.cron, enabled: editForm.enabled, params,
    });
    edit.value = null;
    flash(t('计划已更新并推送到调度器'));
    await refreshAll();
  } catch (e) {
    // 后端 cron 校验失败会回 400 + detail{cron, reason}，这里原样展示
    actErr.value = e.message || String(e);
  }
}

async function openInspectDetail(a) {
  detail.value = a;
  const full = await guard(() => getInspectAlarm(a.id));
  if (full) detail.value = full;
}

function openDetail(a) {
  const wt = ticketOf(a);
  if (wt.available && wt.ticketNo) {
    ticketDetail.value = {
      ticketNo: wt.ticketNo,
      domain: wt.domain || 'paint',
      alarm: a,
    };
    return;
  }
  openInspectDetail(a);
}

async function openAction(mode, row) {
  const summary = ticketOf(row);
  if (!summary.available || !summary.ticketNo) return;
  const domain = summary.domain || 'paint';
  let ticket = { ...summary, domain };
  try {
    const fresh = await getWarningTicket(summary.ticketNo, domain);
    if (fresh) ticket = { ...ticket, ...fresh, domain };
  } catch (e) {
    // 列表摘要已有 version/actions，仍允许弹窗尝试，服务端会再次校验
  }
  actionState.value = { mode, ticket, domain, alarm: row };
}

async function onActionDone({ message } = {}) {
  actionState.value = null;
  clearSelection();
  if (message) flash(message);
  await loadHead();
  await loadAlarms(almPage.value);
}

async function onActionStale() {
  actionState.value = null;
  clearSelection();
  flash(t('工单状态已更新，已刷新列表，请重新操作'));
  await loadAlarms(almPage.value);
}

function openBatch(mode) {
  const field = mode === 'close' ? 'close' : 'confirm';
  const tickets = selectedRows.value
    .filter((a) => ticketOf(a).actions?.[field])
    .map((a) => ({ ...ticketOf(a), domain: ticketOf(a).domain || 'paint' }));
  if (!tickets.length) return;
  batchState.value = { mode, tickets };
}

async function onBatchDone({ message } = {}) {
  batchState.value = null;
  clearSelection();
  if (message) flash(message);
  await loadHead();
  await loadAlarms(almPage.value);
}

function openSilence(row = null) {
  const wt = row ? ticketOf(row) : null;
  silenceDomain.value = row ? (wt.domain || 'paint') : opsDomain.value;
  const base = row?.lastSeen ? String(row.lastSeen).slice(0, 10)
    : (alarms.value[0]?.lastSeen ? String(alarms.value[0].lastSeen).slice(0, 10)
      : new Date().toISOString().slice(0, 10));
  silencePresetArea.value = row ? (wt.areaName || '') : '';
  silenceBaseDate.value = base;
  silenceOpen.value = true;
}

async function openRules() {
  await loadDomainMeta();
  rulesOpen.value = true;
}

async function runSweep() {
  sweeping.value = true;
  try {
    const res = await sweepWarningTickets(opsDomain.value);
    flash(t('超时扫描完成：扫描 {a} 条，自动退回 {b} 条', {
      a: res?.scanned || 0, b: res?.returned || 0,
    }));
    await loadAlarms(almPage.value);
  } catch (e) {
    flash(errMsg(e), true);
  } finally {
    sweeping.value = false;
  }
}

onMounted(async () => {
  await guard(loadHead);
  await Promise.all([loadDomainMeta(), loadAssignees()]);
  if (props.sub === 'run') await loadRuns(1);
  else if (props.sub === 'result') await loadAlarms(1);
});

watch(() => props.sub, async (s) => {
  err.value = ''; msg.value = '';
  if (s === 'run') await loadRuns(1);
  else if (s === 'result') {
    clearSelection();
    await loadAlarms(1);
  }
});

onBeforeUnmount(() => {
  if (flashTimer) clearTimeout(flashTimer);
});
</script>

<style scoped>
.insp-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.insp-head__actions { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.insp-domain { display: inline-flex; align-items: center; gap: 5px; font-size: var(--fs-xs); color: var(--c-text-3); }
.insp-batch {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  margin: 10px 0; padding: 9px 11px; border-radius: var(--r-md);
  background: var(--c-primary-05); border: 1px solid var(--c-primary-20);
  font-size: var(--fs-sm);
}
.insp-check { width: 36px; text-align: center; }
.insp-table-wrap { overflow-x: auto; }
.insp-table td { vertical-align: middle; }
.insp-table .insp-actions { white-space: nowrap; }
.insp-table .insp-actions .btn { margin-right: 6px; margin-bottom: 4px; }
.insp-title-cell { max-width: 320px; cursor: pointer; }
.insp-title { font-size: var(--fs-body); line-height: var(--lh-body); color: var(--c-text-1); border-bottom: 1px dashed var(--text-dim); }
.insp-sub { color: var(--c-text-3); font-size: var(--fs-aux); }
.insp-sub--warn { color: var(--c-warning); }
.insp-ticket-link {
  border: none; background: transparent; padding: 0; cursor: pointer;
  color: var(--c-primary); font-family: var(--font-num); font-weight: 700;
  font-size: var(--fs-body); text-decoration: underline; text-underline-offset: 2px;
}
.insp-ticket-status { margin-left: 6px; }
.insp-owner { margin-top: 4px; font-size: var(--fs-xs); color: var(--c-text-2); }
.insp-owner--dim { color: var(--c-text-3); }
.insp-notify-mini { margin-top: 4px; font-size: var(--fs-xs); color: var(--c-text-3); }
.insp-due { font-size: var(--fs-sm); font-weight: 600; color: var(--c-text-1); }
.insp-due.is-over { color: var(--c-danger); }
.insp-row-closed { opacity: 0.78; }
.insp-row-muted { background: var(--c-bg-fill); }
</style>
