<script setup lang="ts">
/**
 * 编辑巡检计划。
 *
 * ## 两个必须守住的点
 *
 * 1. **`params` 是整份替换**。后端 `update_plan(params=...)` 不做深合并，少写
 *    一个键就真的丢了。所以弹窗一打开就把当前值 `JSON.stringify` 填进去，人改
 *    哪几个键，剩下原样带回去。
 * 2. **cron 的合法性由后端判定**。这里只做「5 段」的形态提示，不自己写一套
 *    校验 —— 两套规则一旦不一致，会出现「前端说能存、后端 400」的鬼故事。真正
 *    的结论看保存后的返回：`cronValid` 和 `nextRunAt`。
 *
 * ## 保存后不重拉列表
 *
 * `PATCH` 回的是改完之后的完整计划对象，父组件直接覆盖行，省一次请求，也避免
 * 「列表和弹窗显示不同」的中间态。
 */
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { updatePlan, type InspectPlan } from '@/api/inspect'
import { OPERATOR } from './constants'

const props = defineProps<{
  modelValue: boolean
  plan: InspectPlan | null
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
  (event: 'saved', plan: InspectPlan): void
}>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const name = ref('')
const cron = ref('')
const enabled = ref(true)
const paramsText = ref('')
const saving = ref(false)

/** 上次保存踩到的后端报错，原样展示（不翻译、不改写）。 */
const serverError = ref('')

/**
 * 常用周期。只做输入辅助：点一下填进去，仍然要后端解析通过才算数。
 * 值都是标准 5 段 cron，和后端 `CronTrigger.from_crontab` 的要求一致。
 */
const CRON_PRESETS = [
  { label: '每 10 分钟', value: '*/10 * * * *' },
  { label: '每 30 分钟', value: '*/30 * * * *' },
  { label: '每小时', value: '5 * * * *' },
  { label: '每 2 小时', value: '10 */2 * * *' },
  { label: '每天 07:20', value: '20 7 * * *' },
  { label: '每天 07:45', value: '45 7 * * *' },
]

/** cron 形态提示：只数段数，合法性交给后端。 */
const cronHint = computed(() => {
  const parts = String(cron.value || '').trim().split(/\s+/).filter(Boolean)
  if (!parts.length) return { type: 'error' as const, text: 'cron 不能为空' }
  if (parts.length !== 5) {
    return { type: 'error' as const, text: `需要 5 段（分 时 日 月 周），当前 ${parts.length} 段` }
  }
  return { type: 'success' as const, text: '5 段格式，保存时由后端真解析校验' }
})

/** JSON 解析结果。非法就禁用保存，不让它变成一次 400。 */
const paramsParsed = computed<{ value: Record<string, any> | null; error: string }>(() => {
  const text = String(paramsText.value || '').trim()
  if (!text) return { value: {}, error: '' }
  try {
    const parsed = JSON.parse(text)
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return { value: null, error: 'params 必须是 JSON 对象（不能是数组或标量）' }
    }
    return { value: parsed as Record<string, any>, error: '' }
  } catch (error: any) {
    return { value: null, error: `JSON 解析失败：${error?.message || '格式错误'}` }
  }
})

const canSave = computed(
  () => !!props.plan && !saving.value && !paramsParsed.value.error && cronHint.value.type === 'success',
)

/** 打开时按当前计划重置。`immediate` 保证首次打开也能填好。 */
watch(
  () => [props.modelValue, props.plan?.taskId] as const,
  ([open]) => {
    if (!open || !props.plan) return
    name.value = props.plan.name
    cron.value = props.plan.cron
    enabled.value = props.plan.enabled
    paramsText.value = JSON.stringify(props.plan.params || {}, null, 2)
    serverError.value = ''
  },
  { immediate: true },
)

const resetParams = () => {
  paramsText.value = JSON.stringify(props.plan?.params || {}, null, 2)
}

const save = async () => {
  if (!props.plan) return
  if (!canSave.value) {
    ElMessage.warning(cronHint.value.type === 'error' ? cronHint.value.text : paramsParsed.value.error)
    return
  }
  saving.value = true
  serverError.value = ''
  try {
    const updated = await updatePlan(props.plan.taskId, {
      name: name.value.trim() || props.plan.name,
      cron: String(cron.value).trim(),
      enabled: enabled.value,
      params: paramsParsed.value.value || {},
      operator: OPERATOR,
    })
    ElMessage.success(
      updated.nextRunAt ? `已保存，下次执行 ${updated.nextRunAt}` : '已保存（已停用，不会再自动执行）',
    )
    emit('saved', updated)
    visible.value = false
  } catch (error: any) {
    // 后端 40001（cron 非法）/ 40401（计划不存在）都原样显示，方便直接改。
    // `msg` 是请求层归一化的文案；再退到 `message`，免得代码级异常（TypeError
    // 之类）只剩一句「保存失败」看不出原因。
    serverError.value = error?.msg || error?.message || '保存失败'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <el-dialog v-model="visible" title="编辑巡检计划" width="680px" top="8vh" append-to-body>
    <template v-if="plan">
      <el-form label-width="86px" label-position="left" size="small">
        <el-form-item label="计划编号">
          <span class="mono">{{ plan.taskId }}</span>
          <el-tag class="ins-gap" size="small" effect="plain">{{ plan.kindName }}</el-tag>
          <span class="ins-muted">版本 r{{ plan.revision }}</span>
        </el-form-item>

        <el-form-item label="计划名称">
          <el-input v-model="name" maxlength="60" show-word-limit placeholder="例如：扭矩 SPC 判异巡检" />
        </el-form-item>

        <el-form-item label="cron">
          <div class="ins-cron">
            <el-input v-model="cron" class="mono" placeholder="*/30 * * * *" />
            <div class="ins-cron-presets">
              <el-button
                v-for="preset in CRON_PRESETS"
                :key="preset.value"
                size="small"
                text
                type="primary"
                @click="cron = preset.value"
              >
                {{ preset.label }}
              </el-button>
            </div>
            <p class="ins-cron-hint" :class="`is-${cronHint.type}`">
              {{ cronHint.text }}
            </p>
          </div>
        </el-form-item>

        <el-form-item label="启用">
          <el-switch v-model="enabled" />
          <span class="ins-muted ins-gap">
            {{ enabled ? '到点自动执行' : '停用：不注册调度，但可以手工执行 / 预览' }}
          </span>
        </el-form-item>

        <el-form-item label="下次执行">
          <span class="mono">{{ plan.nextRunAt || '—' }}</span>
          <span class="ins-muted ins-gap">保存后由后端重新推算</span>
        </el-form-item>

        <el-form-item label="参数">
          <div class="ins-params">
            <div class="ins-params-bar">
              <span class="ins-muted">整份替换：没写的键会被移除</span>
              <el-button size="small" text type="primary" @click="resetParams">恢复当前值</el-button>
            </div>
            <el-input v-model="paramsText" type="textarea" :rows="12" class="mono ins-params-text" spellcheck="false" />
            <p v-if="paramsParsed.error" class="ins-cron-hint is-error">{{ paramsParsed.error }}</p>
          </div>
        </el-form-item>
      </el-form>

      <el-alert
        v-if="serverError"
        class="ins-gap"
        type="error"
        :closable="false"
        show-icon
        :title="serverError"
      />
    </template>

    <template #footer>
      <el-button size="small" @click="visible = false">取消</el-button>
      <el-button type="primary" size="small" :loading="saving" :disabled="!canSave" @click="save">
        保存
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
.ins-gap {
  margin-left: 8px;
}

.ins-muted {
  font-size: 12px;
  color: #9aa4ad;
}

.ins-cron {
  width: 100%;
}

.ins-cron-presets {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
  margin-top: 2px;
}

.ins-cron-hint {
  margin: 2px 0 0;
  font-size: 12px;

  &.is-success {
    color: #3a8f5f;
  }

  &.is-error {
    color: #d43030;
  }
}

.ins-params {
  width: 100%;
}

.ins-params-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
}

.ins-params-text :deep(textarea) {
  font-family: var(--el-font-family-mono, monospace);
  font-size: 12px;
  line-height: 1.55;
}
</style>
