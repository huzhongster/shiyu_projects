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
        <div class="panel-title panel-title--bar">{{ t('巡检告警实例（确认 → 静默 / 派单 → 闭环，与报警中心同源）') }}</div>
        <AppTabs :model-value="almFilter.status" :items="almStatusTabs" :aria-label="t('状态')" @update:model-value="setAlmStatus" />
        <FilterBar @submit="loadAlarms(1)">
          <label class="filter-field"><span>{{ t('类型') }}</span>
            <select v-model="almFilter.kind" class="filter-select" @change="loadAlarms(1)">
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
        <table class="tbl">
          <thead><tr><th>{{ t('等级') }}</th><th>{{ t('类型') }}</th><th>{{ t('标题') }}</th><th>{{ t('对象') }}</th><th>{{ t('次数') }}</th><th>{{ t('最近触发') }}</th><th>{{ t('状态') }}</th><th>{{ t('关联工单') }}</th><th>{{ t('操作') }}</th></tr></thead>
          <tbody>
            <tr v-for="a in alarms" :key="a.id"
                :class="{ 'row-alarm': a.level === '红灯', 'row-warn': a.level !== '红灯' && a.status === '待处理' }">
              <td><span class="tag" :class="lvlTag(a.level)">{{ tEnum('level', a.level) }}</span></td>
              <td><span class="tag tag-gray">{{ a.kindName || t(kindLabel(a.kind)) }}</span></td>
              <td style="max-width:340px;cursor:pointer" @click="openDetail(a)">
                <span style="border-bottom:1px dashed var(--text-dim)">{{ a.title }}</span>
              </td>
              <td class="mono" style="font-size:var(--fs-sm)">{{ a.subject || '—' }}</td>
              <td>{{ fmtNum(a.occurCount) }}</td>
              <td class="mono" style="font-size:var(--fs-sm)">{{ a.lastSeen }}</td>
              <td><span class="tag" :class="statusTag(a.status)">{{ tEnum('status', a.status) }}</span></td>
              <td class="mono" style="font-size:var(--fs-sm)">{{ a.rw || '—' }}</td>
              <td style="white-space:nowrap">
                <button class="btn btn-sm" @click="openAct('ack', a)" :disabled="busy || a.status === '已闭环'">{{ t('确认') }}</button>
                <button class="btn btn-sm" @click="openAct('mute', a)" :disabled="busy || a.status === '已闭环'">{{ t('静默') }}</button>
                <button class="btn btn-sm" @click="openAct('dispatch', a)" :disabled="busy || !!a.rw">{{ t('派单') }}</button>
                <button class="btn btn-sm" @click="openAct('close', a)" :disabled="busy || a.status === '已闭环'">{{ t('闭环') }}</button>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-if="!alarms.length" class="muted" style="margin-top:8px">{{ t('没有符合条件的告警实例') }}</div>
        <AppPager
          :page="almPage"
          :pages="almPages"
          :total="almTotal"
          :total-label="t('common.total', { n: almTotal })"
          :aria-label="t('巡检告警实例（确认 → 静默 / 派单 → 闭环，与报警中心同源）')"
          @change="loadAlarms"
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

    <!-- 处置动作弹窗（确认 / 静默 / 派单 / 闭环） -->
    <div v-if="act" class="modal-mask" @click.self="act = null">
      <div class="modal">
        <div class="modal-head">
          <div class="panel-title" style="margin:0">{{ t(ACT_LABEL[act.kind]) }} · {{ act.alarm.id }}</div>
          <button class="modal-close" @click="act = null">×</button>
        </div>
        <div class="modal-body">
          <div class="desc-box mb14" style="font-size:var(--fs-body)">{{ act.alarm.title }}</div>
          <div class="kv-grid">
            <div class="k">{{ t('操作人') }}</div><div class="v">{{ actForm.operator }}</div>
            <template v-if="act.kind === 'mute'">
              <div class="k">{{ t('静默分钟') }}</div>
              <div class="v"><input v-model.number="actForm.minutes" type="number" min="1" max="43200" class="search-input" style="width:130px" /></div>
            </template>
            <template v-if="act.kind === 'dispatch'">
              <div class="k">{{ t('责任部门') }}</div>
              <div class="v"><input v-model.trim="actForm.dept" class="search-input" style="width:100%" /></div>
              <div class="k">{{ t('责任人') }}</div>
              <div class="v"><input v-model.trim="actForm.person" class="search-input" style="width:100%" :placeholder="t('可留空')" /></div>
              <div class="k">{{ t('计划完成') }}</div>
              <div class="v"><input v-model.trim="actForm.planFinish" class="search-input" style="width:100%" :placeholder="t('YYYY-MM-DD（可留空）')" /></div>
              <div class="k">{{ t('整改措施') }}</div>
              <div class="v"><input v-model.trim="actForm.measure" class="search-input" style="width:100%" :placeholder="t('初始整改措施（可留空）')" /></div>
            </template>
          </div>
          <div class="detail-section" style="margin-top:12px">
            <h4><span class="sec-icon">✎</span>{{ t('处置说明') }}</h4>
            <textarea v-model.trim="actForm.note" class="search-input" style="width:100%;min-height:90px;padding:8px 12px;font-size:var(--fs-body)"
                      :placeholder="t('写入告警留痕，可留空')"></textarea>
          </div>
          <div v-if="actErr" style="color:var(--alarm);font-size:var(--fs-sm)">{{ actErr }}</div>
          <div style="display:flex;gap:12px;justify-content:flex-end;margin-top:12px">
            <button class="btn btn-sm" @click="act = null">{{ t('取消') }}</button>
            <button class="btn btn-sm btn-primary" @click="submitAct" :disabled="busy">{{ t('提交') }}</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue';
import {
  ackInspectAlarm, closeInspectAlarm, dispatchInspectAlarm, getInspectAlarm,
  getInspectAlarms, getInspectOverview, getInspectPlans, getInspectRuns,
  getInspectScheduler, getInspectStats, muteInspectAlarm, pageMeta,
  runAllInspections, runInspectPlan, updateInspectPlan,
} from '@/api';
import { fmtNum, lvlTag } from '@/utils/format';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';
import AppTabs from '@/components/ui/AppTabs.vue';
import AppPager from '@/components/ui/AppPager.vue';
import FilterBar from '@/components/ui/FilterBar.vue';

const { t } = useLocale();

const props = defineProps({ sub: { type: String, default: 'plan' } });

/** 与后端 services/inspect.KINDS 对齐 */
const KINDS = [
  { value: 'spc', label: 'SPC 判异' },
  { value: 'cpk', label: '过程能力' },
  { value: 'equipment', label: '设备健康' },
  { value: 'rectify', label: '整改超期' },
  { value: 'supplier', label: '供应商风险' },
  { value: 'supplier_spc', label: '供应商 SPC 判异' },
  { value: 'ts_limit', label: '设备时序越限' },
  { value: 'ts_anomaly', label: '设备时序异常' },
  { value: 'ts_snapshot', label: '设备时序检测快照' },
  { value: 'ts_summary', label: '设备时序24h汇总' },
  { value: 'health_daily_etl', label: '设备健康日快照' },
];
/** 与后端告警状态枚举对齐（顺序即流转顺序） */
const STATUSES = ['待处理', '已确认', '已静默', '已派单', '已闭环'];
const LEVELS = ['红灯', '判异', '预警'];
const ACT_LABEL = { ack: '确认告警', mute: '静默告警', dispatch: '派单整改', close: '人工闭环' };

/** kind 编码 → 中文标签（仅用于展示，后端给了 kindName 时优先用） */
const kindLabel = (kind) => (KINDS.find((k) => k.value === kind) || {}).label || kind;

const ov = ref({});
const stats = ref({});
const scheduler = ref({});
const plans = ref([]);
const runs = ref([]);
const alarms = ref([]);
const detail = ref(null);
const edit = ref(null);
const act = ref(null);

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
  ...STATUSES.map((s) => ({ key: s, label: tEnum('status', s) })),
]);

const editForm = reactive({ cron: '', enabled: true, params: '{}' });
const actForm = reactive({
  note: '', minutes: 60, dept: '质量部', person: '', measure: '', planFinish: '',
});

const planOf = (taskId) => plans.value.find((p) => p.taskId === taskId) || null;
const runTag = (s) => ({ ok: 'tag-green', failed: 'tag-red', skipped: 'tag-gray' }[s] || 'tag-blue');
const statusTag = (s) =>
  ({ 待处理: 'tag-red', 已确认: 'tag-blue', 已静默: 'tag-gray', 已派单: 'tag-yellow', 已闭环: 'tag-green' }[s] || 'tag-gray');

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
  loadAlarms(1);
}
function resetAlm() {
  almFilter.kind = '';
  almFilter.level = '';
  almFilter.status = '';
  almFilter.keyword = '';
  loadAlarms(1);
}

function flash(text, isErr) {
  if (isErr) { err.value = text; msg.value = ''; } else { msg.value = text; err.value = ''; }
  setTimeout(() => { err.value = ''; msg.value = ''; }, 5000);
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
    status: almFilter.status, keyword: almFilter.keyword,
  }));
  if (!rows) return;
  alarms.value = rows;
  almTotal.value = pageMeta(rows)?.total ?? rows.length;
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

async function openDetail(a) {
  detail.value = a;
  const full = await guard(() => getInspectAlarm(a.id));
  if (full) detail.value = full;
}

function openAct(kind, a) {
  actErr.value = '';
  actForm.note = '';
  act.value = { kind, alarm: a };
}

async function submitAct() {
  actErr.value = '';
  const { kind, alarm } = act.value;
  const base = { note: actForm.note };
  try {
    let r;
    if (kind === 'ack') r = await ackInspectAlarm(alarm.id, base);
    else if (kind === 'close') r = await closeInspectAlarm(alarm.id, base);
    else if (kind === 'mute') r = await muteInspectAlarm(alarm.id, { ...base, minutes: actForm.minutes });
    else {
      r = await dispatchInspectAlarm(alarm.id, {
        ...base,
        dept: actForm.dept,
        person: actForm.person,
        measure: actForm.measure,
        plan_finish: actForm.planFinish || null,
      });
    }
    act.value = null;
    detail.value = null;
    flash(t('{label}成功', { label: t(ACT_LABEL[kind]) }) + (r?.rw ? t('：已生成工单 {id}', { id: r.rw }) : ''));
    await refreshAll();
  } catch (e) {
    actErr.value = e.message || String(e);
  }
}

onMounted(async () => {
  await guard(loadHead);
  if (props.sub === 'run') await loadRuns(1);
  else if (props.sub === 'result') await loadAlarms(1);
});

watch(() => props.sub, async (s) => {
  err.value = ''; msg.value = '';
  if (s === 'run') await loadRuns(1);
  else if (s === 'result') await loadAlarms(1);
});
</script>
