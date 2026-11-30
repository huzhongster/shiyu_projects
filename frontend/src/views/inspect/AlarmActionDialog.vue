<script setup lang="ts">
/**
 * 告警处置弹窗：确认 / 静默 / 派单 / 闭环，四合一。
 *
 * ## 为什么要合成一个
 *
 * 四个动作的差别只有「填几个字段」，共用一套弹窗能保证：
 *
 * - 都带 `operator`（台账要留痕）；
 * - 后端拒绝时（非法跳转 `40901`、参数错 `40001`）**报错原样显示在弹窗里**，
 *   不用关掉弹窗再去找 toast —— 否则用户不知道是自己填错了还是状态不对。
 *
 * ## `minutes=0` 是合法值
 *
 * 静默 0 分钟 = 立即解除静默。后端 `_int(minutes, 60)` 特意不用 `minutes or 60`，
 * 就是为了不把 0 吃掉；这里 `<el-input-number :min="0">` 也允许 0，并把这个含义
 * 写在提示里。
 */
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  ackAlarm,
  closeAlarm,
  dispatchAlarm,
  muteAlarm,
  type InspectAlarm,
} from '@/api/inspect'
import { OPERATOR } from './constants'
import InspectLevelTag from './InspectLevelTag.vue'

type Mode = 'ack' | 'mute' | 'dispatch' | 'close'

const props = defineProps<{
  modelValue: boolean
  alarm: InspectAlarm | null
  mode: Mode
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
  (event: 'saved', alarm: InspectAlarm): void
}>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const TITLES: Record<Mode, string> = {
  ack: '确认告警',
  mute: '静默告警',
  dispatch: '派单整改',
  close: '闭环告警',
}

const HINTS: Record<Mode, string> = {
  ack: '确认只是「人已经看到了」，不结束这条告警；后续巡检命中会继续累加次数。',
  mute: '静默期间不再通知；巡检仍会记录命中次数。填 0 表示立即解除静默。',
  dispatch: '派单会生成整改号（RW-INS-…），并记录责任部门 / 责任人 / 措施 / 计划完成时间。',
  close: '闭环是终态。同一问题后续再命中只更新观测值与次数，不会重新打开。',
}

const note = ref('')
const minutes = ref(60)
const dept = ref('')
const person = ref('')
const measure = ref('')
const planFinish = ref('')

const saving = ref(false)
const serverError = ref('')

watch(
  () => [props.modelValue, props.mode, props.alarm?.alarmId] as const,
  ([open]) => {
    if (!open) return
    note.value = ''
    minutes.value = 60
    // 派单时把台账里已有的值填回去（可能是上次派单留下的），避免重复输入
    dept.value = props.alarm?.dispatchDept || ''
    person.value = props.alarm?.dispatchPerson || ''
    measure.value = props.alarm?.dispatchMeasure || ''
    planFinish.value = props.alarm?.planFinish || ''
    serverError.value = ''
  },
  { immediate: true },
)

const canSave = computed(() => {
  if (saving.value || !props.alarm) return false
  if (props.mode === 'dispatch') return person.value.trim().length > 0
  if (props.mode === 'mute') return Number(minutes.value) >= 0
  return true
})

const save = async () => {
  const alarm = props.alarm
  if (!alarm) return
  if (!canSave.value) {
    ElMessage.warning(props.mode === 'dispatch' ? '派单必须填责任人' : '请检查填写内容')
    return
  }
  saving.value = true
  serverError.value = ''
  try {
    let updated: InspectAlarm
    if (props.mode === 'ack') {
      updated = await ackAlarm(alarm.alarmId, { operator: OPERATOR, note: note.value.trim() })
      ElMessage.success('已确认')
    } else if (props.mode === 'mute') {
      updated = await muteAlarm(alarm.alarmId, {
        minutes: Number(minutes.value),
        operator: OPERATOR,
        note: note.value.trim(),
      })
      ElMessage.success(Number(minutes.value) ? `已静默 ${minutes.value} 分钟` : '已解除静默')
    } else if (props.mode === 'dispatch') {
      updated = await dispatchAlarm(alarm.alarmId, {
        dept: dept.value.trim(),
        person: person.value.trim(),
        measure: measure.value.trim(),
        planFinish: planFinish.value || '',
        operator: OPERATOR,
        note: note.value.trim(),
      })
      ElMessage.success(`已派单${updated.rectifyNo ? ` · ${updated.rectifyNo}` : ''}`)
    } else {
      updated = await closeAlarm(alarm.alarmId, { operator: OPERATOR, note: note.value.trim() })
      ElMessage.success('已闭环')
    }
    emit('saved', updated)
    visible.value = false
  } catch (error: any) {
    // 40901 = 状态机不允许这次跳转；40001 = 参数不合法。两种都原样展示。
    serverError.value = error?.msg || '操作失败'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <el-dialog v-model="visible" :title="TITLES[mode]" width="520px" append-to-body>
    <template v-if="alarm">
      <div class="ins-target">
        <div class="ins-target-head">
          <InspectLevelTag :level="alarm.level" />
          <strong>{{ alarm.title }}</strong>
        </div>
        <p class="mono ins-target-sub">
          {{ alarm.alarmId }} · {{ alarm.kindName }} · 当前「{{ alarm.status }}」· 命中 {{ alarm.occurCount }} 次
        </p>
        <p class="ins-target-detail">{{ alarm.detail }}</p>
      </div>

      <p class="ins-hint">{{ HINTS[mode] }}</p>

      <el-form label-width="88px" label-position="left" size="small">
        <template v-if="mode === 'mute'">
          <el-form-item label="静默时长">
            <el-input-number v-model="minutes" :min="0" :max="43200" :step="30" controls-position="right" style="width: 160px" />
            <span class="ins-unit">分钟</span>
            <span class="ins-muted">（0 = 立即解除；上限 43200 = 30 天）</span>
          </el-form-item>
        </template>

        <template v-if="mode === 'dispatch'">
          <el-form-item label="责任部门">
            <el-input v-model="dept" maxlength="40" placeholder="例如：装配车间 / 设备部" />
          </el-form-item>
          <el-form-item label="责任人" required>
            <el-input v-model="person" maxlength="40" placeholder="必填：接收整改的人" />
          </el-form-item>
          <el-form-item label="整改措施">
            <el-input v-model="measure" type="textarea" :rows="2" maxlength="300" show-word-limit placeholder="要做什么" />
          </el-form-item>
          <el-form-item label="计划完成">
            <el-date-picker
              v-model="planFinish"
              type="datetime"
              value-format="YYYY-MM-DD HH:mm:ss"
              placeholder="选择计划完成时间"
              style="width: 220px"
            />
          </el-form-item>
        </template>

        <el-form-item label="备注">
          <el-input
            v-model="note"
            type="textarea"
            :rows="2"
            maxlength="300"
            show-word-limit
            :placeholder="mode === 'close' ? '闭环说明（做了哪些处置）' : '可选'"
          />
        </el-form-item>
      </el-form>

      <el-alert v-if="serverError" type="error" :closable="false" show-icon :title="serverError" />
    </template>

    <template #footer>
      <el-button size="small" @click="visible = false">取消</el-button>
      <el-button type="primary" size="small" :loading="saving" :disabled="!canSave" @click="save">
        {{ TITLES[mode] }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
.ins-target {
  padding: 8px 10px;
  background: #fafcff;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
}

.ins-target-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: #1f2d3d;
}

.ins-target-sub {
  margin: 4px 0 0;
  font-size: 11px;
  color: #9aa4ad;
}

.ins-target-detail {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: #4a5b6d;
}

.ins-hint {
  margin: 8px 0;
  font-size: 12px;
  line-height: 1.6;
  color: #775019;
}

.ins-unit {
  margin: 0 8px;
  font-size: 12px;
  color: #4a5b6d;
}

.ins-muted {
  font-size: 12px;
  color: #9aa4ad;
}
</style>
