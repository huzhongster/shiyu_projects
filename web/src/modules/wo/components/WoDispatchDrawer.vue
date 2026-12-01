<script setup lang="ts">
/**
 * 派工 / 改派抽屉。
 *
 * 后端契约：`POST /tasks/{id}/dispatch`（assigneeType / assigneeId / qty / planStartAt /
 * planEndAt），`POST /tasks/{id}/reassign`（额外必填 reason）。派工数量上限由后端校验
 * （超过剩余可派工数量返回 QTY_RULE），前端只做默认值填充与提示。
 */
import { computed, reactive, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import { useAppStore } from '@/app/store'
import { employeeApi } from '@/services/masterDataApi'
import type { MasterOption } from '@/services/masterDataTypes'
import { teamsApi } from '@/services/sysApi'
import { formatQty, taskApi, toNumber } from '@/services/workOrderApi'
import type { WorkOrderTask } from '@/services/workOrderApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const props = withDefaults(defineProps<{
  open: boolean
  task: WorkOrderTask | null
  mode?: 'dispatch' | 'reassign'
}>(), { mode: 'dispatch' })

const emit = defineEmits<{ close: []; done: [] }>()

const store = useAppStore()
const saving = ref(false)
const keyword = ref('')
const options = ref<MasterOption[]>([])

const form = reactive({
  assigneeType: 'EMPLOYEE',
  assigneeId: 0,
  qty: '0',
  planStartAt: '',
  planEndAt: '',
  reason: '',
})

const isReassign = computed(() => props.mode === 'reassign')
const dispatchable = computed(() =>
  toNumber(props.task?.dispatchableQty ?? toNumber(props.task?.planQty) - toNumber(props.task?.dispatchedQty)),
)

async function loadOptions(): Promise<void> {
  options.value = []
  try {
    if (form.assigneeType === 'EMPLOYEE') {
      options.value = await employeeApi.options(keyword.value.trim() || undefined)
    } else {
      const page = await teamsApi.list({ keyword: keyword.value.trim() || undefined, pageSize: 100 })
      options.value = page.list.map((team) => ({ id: team.id, label: team.name, code: team.code ?? null }))
    }
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

function reset(): void {
  keyword.value = ''
  options.value = []
  form.assigneeType = props.task?.assigneeType === 'TEAM' ? 'TEAM' : 'EMPLOYEE'
  form.assigneeId = 0
  form.qty = String(dispatchable.value || toNumber(props.task?.planQty))
  form.planStartAt = (props.task?.planStartAt ?? '').slice(0, 10)
  form.planEndAt = (props.task?.planEndAt ?? '').slice(0, 10)
  form.reason = ''
  void loadOptions()
}

watch(() => props.open, (open) => {
  if (open) reset()
})

watch(() => form.assigneeType, () => {
  keyword.value = ''
  void loadOptions()
})

async function submit(): Promise<void> {
  const task = props.task
  if (!task) return
  if (!form.assigneeId) {
    store.notify('请选择指派对象', 'warning')
    return
  }
  if (isReassign.value && !form.reason.trim()) {
    store.notify('改派原因必填', 'warning')
    return
  }
  saving.value = true
  try {
    if (isReassign.value) {
      await taskApi.reassign(task.id, {
        assigneeType: form.assigneeType,
        assigneeId: form.assigneeId,
        reason: form.reason.trim(),
      })
      store.notify('改派成功', 'success')
    } else {
      await taskApi.dispatch(task.id, {
        assigneeType: form.assigneeType,
        assigneeId: form.assigneeId,
        qty: toNumber(form.qty) || undefined,
        planStartAt: form.planStartAt || undefined,
        planEndAt: form.planEndAt || undefined,
      })
      store.notify('派工成功', 'success')
    }
    emit('done')
    emit('close')
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <AppDrawer
    :open="props.open"
    :title="isReassign ? '改派任务' : '派工'"
    :width="480"
    show-footer
    :loading="saving"
    @close="emit('close')"
  >
    <div v-if="props.task" class="cfg-stack">
      <div class="wo-task-brief">
        <div class="wo-task-brief__no">
          {{ props.task.processName ?? '工序' }}
          <span v-if="props.task.isKey" class="wo-inline-tag">关键工序</span>
        </div>
        <div class="cfg-muted">
          {{ props.task.woNo ?? `工单 #${props.task.woId}` }} ·
          计划 {{ formatQty(props.task.planQty) }} {{ props.task.unitName ?? '' }} ·
          已派 {{ formatQty(props.task.dispatchedQty) }}
        </div>
      </div>

      <CfgField label="指派对象类型">
        <div class="wo-seg">
          <button
            type="button"
            class="wo-seg__item"
            :class="{ 'is-active': form.assigneeType === 'EMPLOYEE' }"
            @click="form.assigneeType = 'EMPLOYEE'"
          >
            员工
          </button>
          <button
            type="button"
            class="wo-seg__item"
            :class="{ 'is-active': form.assigneeType === 'TEAM' }"
            @click="form.assigneeType = 'TEAM'"
          >
            班组
          </button>
        </div>
      </CfgField>

      <CfgField label="搜索" :hint="form.assigneeType === 'EMPLOYEE' ? '按姓名/工号过滤' : '按班组名称过滤'">
        <input v-model="keyword" class="cfg-input" type="search" placeholder="输入关键字后回车" @keyup.enter="loadOptions" />
      </CfgField>

      <CfgField :label="form.assigneeType === 'EMPLOYEE' ? '员工' : '班组'">
        <select v-model.number="form.assigneeId" class="cfg-select">
          <option :value="0" disabled>请选择</option>
          <option v-for="option in options" :key="option.id" :value="option.id">
            {{ option.label }}{{ option.code ? ` (${option.code})` : '' }}
          </option>
        </select>
      </CfgField>

      <template v-if="!isReassign">
        <CfgField label="派工数量" :hint="`剩余可派 ${formatQty(dispatchable)}`">
          <input v-model="form.qty" class="cfg-input" type="number" min="0" :max="dispatchable" step="1" />
        </CfgField>
        <div class="cfg-inline">
          <CfgField label="计划开始">
            <input v-model="form.planStartAt" class="cfg-input" type="date" />
          </CfgField>
          <CfgField label="计划完成">
            <input v-model="form.planEndAt" class="cfg-input" type="date" />
          </CfgField>
        </div>
      </template>

      <CfgField v-else label="改派原因" hint="必填，写入派工记录">
        <input v-model="form.reason" class="cfg-input" placeholder="例如：人员请假" />
      </CfgField>
    </div>

    <template #footer>
      <CfgButton variant="ghost" :disabled="saving" @click="emit('close')">取消</CfgButton>
      <CfgButton variant="primary" icon="check" :loading="saving" @click="submit">
        {{ isReassign ? '确认改派' : '确认派工' }}
      </CfgButton>
    </template>
  </AppDrawer>
</template>

<style scoped>
.wo-task-brief {
  padding: var(--sp-3);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--fill-2);
}
.wo-task-brief__no { font-weight: 600; margin-bottom: 2px; }
.wo-inline-tag {
  margin-left: var(--sp-2);
  padding: 0 6px;
  font-size: var(--fs-10);
  color: var(--brand-600);
  background: var(--brand-50);
  border-radius: var(--r-xs);
}
.wo-seg {
  display: inline-flex;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  overflow: hidden;
}
.wo-seg__item {
  padding: 0 var(--sp-3);
  height: var(--ctl-h);
  background: var(--surface);
  border: none;
  cursor: pointer;
  font-size: var(--fs-13);
  color: var(--text-2);
}
.wo-seg__item + .wo-seg__item { border-left: 1px solid var(--line); }
.wo-seg__item.is-active { background: var(--brand-50); color: var(--brand-ink); font-weight: 600; }
</style>
