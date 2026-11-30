<template>
  <el-dialog
    v-model="visible"
    title="一键生成试运行规范限"
    width="1180px"
    top="6vh"
    append-to-body
    destroy-on-close
  >
    <div class="sbd">
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        title="派生限不是真规范限"
        description="下面这批 LSL/USL 是由「历史基准窗口的中位数 ∓ k×稳健σ」反推出来的，会以 sourceType=derived、limitClass=provisional 写入，acceptance_allowed 恒为 false —— 它能让你看到过程相对基准漂了多少，但不能用来判合格。拿到图纸/客户规范后请用 sourceType=drawing 覆盖。"
      />

      <section class="sbd-form">
        <div class="sbd-form__item">
          <label>设备</label>
          <el-select v-model="form.device_id" clearable placeholder="全部设备" class="w200">
            <el-option
              v-for="item in DIECAST_DEVICES"
              :key="item.deviceId"
              :label="`${item.name}（${item.deviceId}）`"
              :value="item.deviceId"
            />
          </el-select>
        </div>
        <div class="sbd-form__item">
          <label>目标 Cpk</label>
          <el-input-number v-model="form.target_cpk" :min="1" :max="2.5" :step="0.01" :precision="2" />
          <span class="sbd-form__hint">k = 3 × 目标Cpk = <b>{{ kValue }}</b></span>
        </div>
        <div class="sbd-form__item">
          <label>最小样本量</label>
          <el-input-number v-model="form.min_n" :min="20" :max="5000" :step="10" />
        </div>
        <div class="sbd-form__item">
          <label>物理量程裁剪</label>
          <el-switch v-model="form.clamp" />
          <span class="sbd-form__hint">按字典量程裁掉负温度之类的越界派生值</span>
        </div>
        <div class="sbd-form__item">
          <label>基准窗口</label>
          <el-date-picker
            v-model="dateRange"
            type="datetimerange"
            start-placeholder="自动（库内实际范围）"
            end-placeholder="自动"
            value-format="YYYY-MM-DD HH:mm:ss"
            class="w360"
          />
        </div>
        <el-button type="primary" :loading="loading" @click="preview">预览</el-button>
      </section>

      <template v-if="plan">
        <div class="sbd-meta">
          <span>生成于 <b>{{ plan.generated_at }}</b></span>
          <span>基准窗口 <b>{{ plan.window?.start }} ~ {{ plan.window?.end }}</b>（{{ plan.window?.source }}）</span>
          <span>k = <b>{{ plan.k }}</b>，目标 Cpk = <b>{{ plan.target_cpk }}</b></span>
          <span>可派生 <b>{{ plan.analyzable }}</b> / 待评估 <b>{{ plan.total }}</b></span>
          <span v-if="plan.skipped?.length">跳过 <b>{{ plan.skipped.length }}</b></span>
          <span>已选 <b>{{ selectedKeys.length }}</b></span>
        </div>

        <el-table
          ref="tableRef"
          :data="plan.items"
          size="small"
          border
          height="380"
          row-key="rowKey"
          @selection-change="onSelectionChange"
        >
          <el-table-column type="selection" width="42" reserve-selection />
          <el-table-column prop="device_id" label="设备" width="130" />
          <el-table-column prop="param" label="点位" width="120" />
          <el-table-column prop="param_name" label="名称" min-width="110" />
          <el-table-column prop="n" label="n" width="70" align="right" />
          <el-table-column label="中心" width="100" align="right">
            <template #default="{ row }">{{ fmt(row.center, 4) }}</template>
          </el-table-column>
          <el-table-column label="σ稳健" width="95" align="right">
            <template #default="{ row }">{{ fmt(row.sigma, 4) }}</template>
          </el-table-column>
          <el-table-column label="σ经典" width="95" align="right">
            <template #default="{ row }">
              <span :class="{ 'sbd-diff': sigmaDiff(row) }">{{ fmt(row.sigma_classic, 4) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="派生 LSL" width="100" align="right">
            <template #default="{ row }">{{ fmt(row.lsl, 4) }}</template>
          </el-table-column>
          <el-table-column label="派生 USL" width="100" align="right">
            <template #default="{ row }">{{ fmt(row.usl, 4) }}</template>
          </el-table-column>
          <el-table-column label="Target" width="100" align="right">
            <template #default="{ row }">{{ fmt(row.target, 4) }}</template>
          </el-table-column>
          <el-table-column label="基准 Cpk" width="90" align="right">
            <template #default="{ row }">{{ fmt(row.baseline_cpk, 2) }}</template>
          </el-table-column>
          <el-table-column label="基准超限率" width="100" align="right">
            <template #default="{ row }">
              {{ row.baseline_out_ratio === null || row.baseline_out_ratio === undefined
                ? '—' : (row.baseline_out_ratio * 100).toFixed(2) + '%' }}
            </template>
          </el-table-column>
          <el-table-column label="标记" width="150">
            <template #default="{ row }">
              <el-tag
                v-for="flag in row.flags || []"
                :key="flag"
                size="small"
                :type="flagType(flag)"
                class="sbd-flag"
              >{{ flagLabel(flag) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="复核提示" min-width="220">
            <template #default="{ row }">
              <span class="sbd-hint">{{ row.review_hint || '—' }}</span>
            </template>
          </el-table-column>
        </el-table>

        <ul v-if="flaggedCount" class="sbd-tips">
          <li>
            共 <b>{{ flaggedCount }}</b> 条带风险标记（多峰 / 水平跳变 / 超限率高 / 单边 / 量程裁剪），
            建议先人工确认再勾选应用。
          </li>
        </ul>
      </template>
    </div>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button
        type="primary"
        :disabled="!plan || !selectedKeys.length"
        :loading="applying"
        @click="apply"
      >
        应用所选 {{ selectedKeys.length }} 条
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/**
 * 「一键生成试运行规范限」。
 *
 * 解决的问题：78 个点位的 LSL/USL 全空 → Cp/Cpk 一律算不出来。
 * 做法：拿**历史基准窗口**的中位数 ∓ k×稳健σ 派生一组限值，冻结写库。
 *
 * 两个必须坚持的点：
 *  1. **绝不偷偷放宽口径**。派生限一律 limitClass=provisional、
 *     requiresReview=true、acceptance_allowed=false，界面上明确写「不可判合格」。
 *  2. **限值必须冻结在基准上**。如果每次拿当前数据重算限值，Cpk 会恒等于
 *     k/3，永远「合格」—— 那这条指标就废了。冻结之后 Cpk 才重新表示
 *     「相对基准漂移了多少」。
 */
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  applySpecBootstrap,
  previewSpecBootstrap,
  type SpecBootstrapPlan,
} from '@/api/diecast'
import { DIECAST_DEVICES, formatCapability } from '@/config/diecast'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'applied'): void
}>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const FLAG_LABELS: Record<string, string> = {
  multimodal: '多峰',
  high_out_ratio: '超限率高',
  level_shift: '水平跳变',
  physically_clamped: '量程裁剪',
  one_sided: '单边',
}

const form = ref({
  device_id: '',
  target_cpk: 1.33,
  min_n: 50,
  clamp: true,
})
const dateRange = ref<[string, string] | null>(null)

const loading = ref(false)
const applying = ref(false)
const plan = ref<SpecBootstrapPlan | null>(null)
const selectedKeys = ref<string[]>([])
const tableRef = ref<any>()

/** k 与目标 Cpk 是同一个旋钮（k = 3 × Cpk），所以只让用户输 Cpk。 */
const kValue = computed(() => (form.value.target_cpk * 3).toFixed(2))

const fmt = (value: any, digits = 2) => formatCapability(
  value === null || value === undefined || value === '' ? null : Number(value),
  digits,
)

/** 稳健 σ 与经典 σ 差一倍以上，说明有尖峰/离群/跳变，派生限要打问号。 */
const sigmaDiff = (row: any) => {
  const a = Number(row?.sigma)
  const b = Number(row?.sigma_classic)
  if (!Number.isFinite(a) || !Number.isFinite(b) || b <= 0) return false
  const ratio = a / b
  return ratio > 2 || ratio < 0.5
}

const flagType = (flag: string) => {
  if (flag === 'multimodal' || flag === 'level_shift') return 'danger'
  if (flag === 'one_sided') return 'info'
  return 'warning'
}
const flagLabel = (flag: string) => FLAG_LABELS[flag] || flag

const flaggedCount = computed(() => (
  (plan.value?.items || []).filter((item) => (item.flags || []).length).length
))

const preview = async () => {
  loading.value = true
  try {
    const body: Record<string, any> = {
      target_cpk: form.value.target_cpk,
      min_n: form.value.min_n,
      clamp: form.value.clamp,
    }
    if (form.value.device_id) body.device_id = form.value.device_id
    if (dateRange.value?.length === 2) {
      body.start = dateRange.value[0]
      body.stop = dateRange.value[1]
    }
    const res: any = await previewSpecBootstrap(body)
    const p = (res.plan || null) as SpecBootstrapPlan | null
    if (p) {
      p.items = (p.items || []).map((item: any) => ({
        ...item,
        rowKey: `${item.device_id}|${item.param}`,
      }))
    }
    plan.value = p
    selectedKeys.value = []
    if (!p?.items?.length) {
      ElMessage.warning(res.note || '没有可派生的点位（样本量不足或该点位不适合做能力分析）')
      return
    }
    // 默认勾选「没有风险标记」的行，带标记的默认不选 —— 让用户主动去点。
    const safe = p.items.filter((item: any) => !(item.flags || []).length)
    selectedKeys.value = safe.map((item: any) => item.rowKey)
    // el-table 的勾选状态要等渲染完才能设
    setTimeout(() => {
      tableRef.value?.clearSelection?.()
      for (const row of p.items) {
        if (selectedKeys.value.includes((row as any).rowKey)) {
          tableRef.value?.toggleRowSelection?.(row, true)
        }
      }
    }, 0)
  }
  catch (error: any) {
    ElMessage.error(error?.msg || error?.message || '预览失败')
    plan.value = null
  }
  finally {
    loading.value = false
  }
}

const onSelectionChange = (rows: any[]) => {
  selectedKeys.value = rows.map((row) => row.rowKey)
}

const apply = async () => {
  if (!selectedKeys.value.length) return
  applying.value = true
  try {
    const res: any = await applySpecBootstrap({
      target_cpk: form.value.target_cpk,
      min_n: form.value.min_n,
      clamp: form.value.clamp,
      keys: selectedKeys.value,
      actor: 'web',
    })
    // result.written 是数组、result.applied 才是条数 —— 别拿数组当数字渲染
    const n = Number(res?.result?.applied ?? selectedKeys.value.length)
    const skipped = res?.result?.skipped?.length || 0
    ElMessage.success(
      `已写入 ${n} 条试运行规范限（不可用于合格判定）${skipped ? `，跳过 ${skipped} 条` : ''}`,
    )
    visible.value = false
    emit('applied')
  }
  catch (error: any) {
    ElMessage.error(error?.msg || error?.message || '应用失败')
  }
  finally {
    applying.value = false
  }
}

watch(() => props.modelValue, (open) => {
  if (open) {
    plan.value = null
    selectedKeys.value = []
  }
})
</script>

<style scoped lang="scss">
.sbd {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sbd-form {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;

  &__item {
    display: flex;
    align-items: center;
    gap: 6px;

    label {
      font-size: 12px;
      color: #606266;
    }
  }

  &__hint {
    font-size: 11px;
    color: #909399;
  }
}

.w200 { width: 200px; }
.w360 { width: 360px; }

.sbd-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  font-size: 12px;
  color: #606266;

  b { color: #303133; }
}

.sbd-flag { margin-right: 4px; }

.sbd-hint {
  font-size: 11px;
  color: #909399;
  line-height: 1.5;
}

.sbd-diff {
  color: #f59e0b;
  font-weight: 600;
}

.sbd-tips {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  color: #e6a23c;
}
</style>
