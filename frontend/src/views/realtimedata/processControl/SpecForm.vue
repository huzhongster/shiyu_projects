<script setup lang="ts">
/**
 * 规范限新建/编辑弹窗。
 *
 * 与旧版的区别：
 *  - 设备/点位不再是自由文本输入 → 全部来自 `GET /api/ts/devices`
 *    与 `GET /api/ts/devices/{id}/points`，避免写入后端不存在的点位
 *    （后端 `create_specification` 会用 `ts_source.point_meta` 校验并 422）；
 *  - 字段名对齐后端 `cc_specs.WRITABLE`：`lsl / usl / target / unit /
 *    sourceType / enabled / remark / materialBatch / drawingNo`；
 *  - 编辑走 `PUT /specifications/{device_id}/{metric_field}`（局部更新），
 *    设备与点位不可改。
 */
import { computed, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import {
  createSpecification,
  getDevicePoints,
  updateSpecification,
  unitRaw,
  type SpecRecord,
  type TsPoint,
} from '@/api/diecast'
import { DIECAST_DEVICES } from '@/config/diecast'

const { t } = useI18n()

const emit = defineEmits<{ saved: [] }>()

const SOURCE_TYPE_OPTIONS = [
  { label: '手动', value: 'manual' },
  { label: '图纸', value: 'drawing' },
  { label: '标准', value: 'standard' },
  { label: '推导', value: 'derived' },
  { label: '客户', value: 'customer' },
]

const visible = ref(false)
const loading = ref(false)
const pointsLoading = ref(false)
const isEditing = ref(false)
const points = ref<TsPoint[]>([])

const form = reactive({
  device_id: '',
  metric_field: '',
  lsl: null as number | null,
  usl: null as number | null,
  target: null as number | null,
  unit: '',
  sourceType: 'manual',
  enabled: true,
  remark: '',
  materialBatch: '',
  drawingNo: '',
})

const deviceOptions = computed(() => DIECAST_DEVICES.map((item) => ({
  label: `${item.name}（${item.deviceId}）`,
  value: item.deviceId,
})))

/** 点位下拉：展示参数编码 + 中文名 + 单位。 */
const pointOptions = computed(() => points.value.map((point) => ({
  label: `${point.paramCode}${point.propertyName ? ` · ${point.propertyName}` : ''}`,
  value: point.paramCode,
  // `point.unit` 可能是 `{value, candidate, confirmed}` 对象，不能直接拼进表单
  unit: unitRaw(point.unit),
})))

const deviceName = computed(() => (
  DIECAST_DEVICES.find((item) => item.deviceId === form.device_id)?.name || form.device_id
))

/** 切换设备时重新拉取点位清单。 */
const loadPoints = async () => {
  points.value = []
  if (!form.device_id) return
  pointsLoading.value = true
  try {
    const res = await getDevicePoints(form.device_id)
    points.value = res.points
  }
  catch (error: any) {
    ElMessage.error(error?.msg || error?.message || '点位清单加载失败')
  }
  finally {
    pointsLoading.value = false
  }
}

/** 选择点位后自动带出单位。 */
const handlePointChange = (value: string) => {
  const hit = pointOptions.value.find((item) => item.value === value)
  if (hit?.unit && !form.unit) form.unit = hit.unit
}

const init = async (row: SpecRecord | null) => {
  isEditing.value = !!row
  form.device_id = row?.device_id ?? ''
  form.metric_field = row?.metric_field ?? ''
  form.lsl = row?.lsl ?? null
  form.usl = row?.usl ?? null
  form.target = row?.target ?? null
  form.unit = row?.unit ?? ''
  form.sourceType = row?.sourceType ?? row?.source_type ?? 'manual'
  form.enabled = row?.enabled !== false
  form.remark = row?.remark ?? ''
  form.materialBatch = row?.materialBatch ?? ''
  form.drawingNo = row?.drawingNo ?? ''
  visible.value = true
  if (form.device_id) await loadPoints()
}

/**
 * 从「点位能力详情」抽屉跳过来：设备+点位已经确定，直接开新建表单。
 *
 * 不能复用 `init(row)` —— 那会把 `isEditing` 置 true，保存时走 PUT，
 * 而这个点位可能压根还没有规范限，PUT 会 404。
 */
const prefill = async (deviceId: string, paramCode: string) => {
  await init(null)
  form.device_id = deviceId
  await loadPoints()
  form.metric_field = paramCode
  handlePointChange(paramCode)
}

const close = () => {
  visible.value = false
}

const save = async () => {
  if (!form.device_id || !form.metric_field) {
    ElMessage.warning('请选择设备与点位')
    return
  }
  if (form.lsl === null && form.usl === null) {
    ElMessage.warning('LSL 与 USL 至少要填一个，否则仍然无法计算 Cp/Cpk')
    return
  }
  if (form.lsl !== null && form.usl !== null && form.lsl >= form.usl) {
    ElMessage.warning('LSL 必须小于 USL')
    return
  }

  const payload: Partial<SpecRecord> = {
    lsl: form.lsl,
    usl: form.usl,
    target: form.target,
    unit: form.unit,
    source_type: form.sourceType,
    enabled: form.enabled,
    remark: form.remark,
    material_batch: form.materialBatch,
    drawing_no: form.drawingNo,
  }

  loading.value = true
  try {
    if (isEditing.value) {
      await updateSpecification(form.device_id, form.metric_field, payload)
    }
    else {
      await createSpecification({
        device_id: form.device_id,
        metric_field: form.metric_field,
        ...payload,
      })
    }
    ElMessage.success(t('common.save_success'))
    visible.value = false
    emit('saved')
  }
  catch (error: any) {
    ElMessage.error(error?.msg || error?.message || t('common.save_failed'))
  }
  finally {
    loading.value = false
  }
}

defineExpose({ init, prefill, close })
</script>

<template>
  <el-dialog
    v-model="visible"
    width="48vw"
    align-center
    destroy-on-close
    :close-on-click-modal="false"
    :title="isEditing ? `编辑规范限 · ${deviceName}` : '新增规范限'"
  >
    <el-form label-width="110px">
      <el-form-item label="设备" required>
        <el-select
          v-model="form.device_id"
          :disabled="isEditing"
          style="width: 100%"
          placeholder="请选择设备"
          @change="loadPoints"
        >
          <el-option v-for="item in deviceOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
      </el-form-item>

      <el-form-item label="点位" required>
        <el-select
          v-if="!isEditing"
          v-model="form.metric_field"
          :loading="pointsLoading"
          filterable
          style="width: 100%"
          placeholder="请选择点位"
          @change="handlePointChange"
        >
          <el-option v-for="item in pointOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-input v-else v-model="form.metric_field" disabled />
      </el-form-item>

      <el-form-item label="下限 LSL">
        <el-input-number v-model="form.lsl" :precision="4" :controls="false" style="width: 100%" placeholder="留空表示不限" />
      </el-form-item>
      <el-form-item label="上限 USL">
        <el-input-number v-model="form.usl" :precision="4" :controls="false" style="width: 100%" placeholder="留空表示不限" />
      </el-form-item>
      <el-form-item label="目标值">
        <el-input-number v-model="form.target" :precision="4" :controls="false" style="width: 100%" />
      </el-form-item>
      <el-form-item label="单位">
        <el-input v-model="form.unit" placeholder="如 MPa、mm、kN" />
      </el-form-item>
      <el-form-item label="限值来源">
        <el-select v-model="form.sourceType" style="width: 100%">
          <el-option v-for="item in SOURCE_TYPE_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
      </el-form-item>
      <el-form-item label="启用">
        <el-switch v-model="form.enabled" />
      </el-form-item>
      <el-form-item label="物料批次">
        <el-input v-model="form.materialBatch" placeholder="可选" />
      </el-form-item>
      <el-form-item label="图号">
        <el-input v-model="form.drawingNo" placeholder="可选" />
      </el-form-item>
      <el-form-item label="备注">
        <el-input v-model="form.remark" type="textarea" :rows="2" />
      </el-form-item>
    </el-form>

    <template #footer>
      <el-button @click="close">{{ t('common.cancel') }}</el-button>
      <el-button type="primary" :loading="loading" @click="save">{{ t('common.save') }}</el-button>
    </template>
  </el-dialog>
</template>
