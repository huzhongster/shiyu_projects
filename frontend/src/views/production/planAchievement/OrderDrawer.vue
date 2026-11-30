<script setup lang="ts">
/**
 * 工单明细抽屉（分页取 `/plan/orders`）。
 *
 * 为什么单独拉一次而不复用看板数据：看板只带 `orders` 的聚合，
 * 明细必须分页（窗口内 30–62 张，全量一次拉也无所谓，但接口本来就是分页的，
 * 这里跟着接口走，避免以后工单变多时前端先崩）。
 *
 * 从某个工位行点进来时（`highlightStation` 有值），多一列「该工位包数」，
 * 数字取 `stationPacks[station]` —— 这是**该工单在这个工位实际加工过的包数**，
 * 不是计划量，所以列头写「加工包数」而不是「计划」。
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getPlanOrders, type PlanOrder } from '@/api/production'
import { LEVEL_META, numberText, ratioText, shortTime } from '@/config/production'
import { useRequestGuard } from '../useRequestGuard.js'

const props = defineProps<{
  modelValue: boolean
  start?: string
  stop?: string
  /** 后端查询参数名就是 `anchor`（`auto` / `now`），不是 `anchor_mode`。 */
  anchor?: string
  /** 从工位表点进来时带工位号；为空则显示全部工位列的总览。 */
  highlightStation?: string
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
}>()

const rows = ref<PlanOrder[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const loading = ref(false)
const error = ref('')

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const stationOf = (row: PlanOrder) => (
  props.highlightStation ? row.stationPacks?.[props.highlightStation] : undefined
)

const levelMeta = (level?: string) => LEVEL_META[level as keyof typeof LEVEL_META] || LEVEL_META.unknown

/** 翻页很快时旧页的响应可能后到，只认最后一个请求。 */
const guard = useRequestGuard()

const load = async () => {
  const token = guard.begin()
  loading.value = true
  error.value = ''
  try {
    const result = await getPlanOrders({
      start: props.start,
      stop: props.stop,
      anchor: (props.anchor as 'auto' | 'now') || 'auto',
      page: page.value,
      size: size.value,
    })
    if (!guard.isCurrent(token)) return
    rows.value = result.items
    total.value = Number(result.meta.total ?? result.items.length)
  } catch (err: any) {
    if (!guard.isCurrent(token)) return
    rows.value = []
    total.value = 0
    error.value = err?.msg || '工单明细加载失败'
  } finally {
    if (guard.isCurrent(token)) loading.value = false
  }
}

/** 每次打开都重新拉：窗口/锚点可能在父级被改过。 */
watch(() => props.modelValue, (open) => {
  if (!open) return
  page.value = 1
  load()
})

// 抽屉关闭后旧页的响应不该再写回来。
onBeforeUnmount(() => guard.invalidate())

const onPage = (value: number) => {
  page.value = value
  load()
}
</script>

<template>
  <el-drawer
    v-model="visible"
    :title="highlightStation ? '工单明细 · 全线' : '工单明细'"
    size="62%"
    :destroy-on-close="false"
    class="order-drawer"
  >
    <template #header>
      <div class="od-head">
        <!--
          从工位行走进来时列表**不过滤**：一张工单要过四站，按工位筛就成了
          「这个工位加工过的工单」，和「这个工位的产出」不是一回事。
          标题里写清「全线」，副标题说明哪一列被标注了。
        -->
        <h3>{{ highlightStation ? '工单明细 · 全线' : '工单明细' }}</h3>
        <span class="muted">
          <!-- 加载中显示 —：「窗口内 0 张」会被读成「这段时间没有工单」 -->
          <template v-if="loading">窗口内 —</template>
          <template v-else>窗口内 {{ numberText(total) }} 张</template>
          <template v-if="highlightStation">· 已标注 {{ highlightStation }} 的加工包数</template>
        </span>
      </div>
    </template>

    <el-alert
      v-if="error"
      type="error"
      :closable="false"
      show-icon
      :title="error"
      class="od-alert"
    />

    <el-table v-loading="loading" :data="rows" size="small" row-key="orderCode" class="od-table">
      <el-table-column label="工单" min-width="150" fixed>
        <template #default="{ row }">
          <span class="mono">{{ row.orderCode }}</span>
          <div class="muted sub">{{ row.planner || '—' }} · {{ row.orderTypeLabel || '—' }}</div>
        </template>
      </el-table-column>

      <el-table-column label="计划区间" min-width="180">
        <template #default="{ row }">
          <span class="mono">{{ shortTime(row.planStart) }}</span>
          <span class="prod-unit">→</span>
          <span class="mono">{{ shortTime(row.planEnd) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="计划量" min-width="86" align="right">
        <template #default="{ row }">
          <span class="mono">{{ numberText(row.requiredQty) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="已生产" min-width="96" align="right">
        <template #default="{ row }">
          <span class="mono">{{ numberText(row.productionQty) }}</span>
          <div v-if="row.productionSource !== 'erp'" class="muted sub">
            MES {{ numberText(row.mesQty) }}
          </div>
          <div v-else-if="row.qtyMismatch" class="muted sub">
            ERP {{ numberText(row.producedQty) }} / MES {{ numberText(row.mesQty) }}
          </div>
        </template>
      </el-table-column>

      <el-table-column label="MES 良品 / NG" min-width="112" align="right">
        <template #default="{ row }">
          <template v-if="row.qualityKnown">
            <span class="mono">{{ numberText(row.goodQty) }}</span>
            <span class="prod-unit">/</span>
            <span class="mono" :class="(row.ngQty ?? 0) > 0 ? 'warn' : 'muted'">{{ numberText(row.ngQty) }}</span>
          </template>
          <span
            v-else
            class="mono prod-dash"
            title="该工单为模组/电芯，MES 没有 Pack 良品/NG 判定；以上方已生产数量为准"
          >—</span>
        </template>
      </el-table-column>

      <el-table-column label="欠产" min-width="82" align="right">
        <template #default="{ row }">
          <span class="mono" :class="(row.shortfallQty ?? 0) > 0 ? 'bad' : 'muted'">
            {{ numberText(row.shortfallQty) }}
          </span>
        </template>
      </el-table-column>

      <el-table-column label="达成" min-width="82" align="right">
        <template #default="{ row }">
          <span class="mono">{{ ratioText(row.attainment) }}</span>
        </template>
      </el-table-column>

      <el-table-column v-if="highlightStation" :label="`${highlightStation} 加工`" min-width="104" align="right">
        <template #default="{ row }">
          <span
            v-if="stationOf(row) === undefined"
            class="mono prod-dash"
            title="该工单在本工位没有生命周期记录（未排产到本工位，或包码未过本工位）"
          >—</span>
          <span v-else class="mono">{{ numberText(stationOf(row)) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="瓶颈节拍" min-width="96" align="right">
        <template #default="{ row }">
          <span v-if="row.bottleneckTakt == null" class="prod-dash">—</span>
          <span v-else class="mono">{{ numberText(row.bottleneckTakt, 1) }}<span class="prod-unit">s</span></span>
        </template>
      </el-table-column>

      <el-table-column label="收尾" min-width="150">
        <template #default="{ row }">
          <span v-if="row.actualEnd" class="mono">{{ shortTime(row.actualEnd) }}</span>
          <span v-else class="prod-dash">未收尾</span>
          <el-tag
            v-if="row.risk"
            size="small"
            effect="plain"
            :type="levelMeta(row.risk.level).tag"
            class="od-tag"
          >
            {{ levelMeta(row.risk.level).text }}
          </el-tag>
        </template>
      </el-table-column>

      <el-table-column label="判定依据" min-width="220">
        <template #default="{ row }">
          <span class="muted sub">{{ row.risk?.reason || '—' }}</span>
        </template>
      </el-table-column>

      <template #empty>
        <div v-if="!loading" class="prod-empty">窗口内没有工单</div>
      </template>
    </el-table>

    <div class="od-pager">
      <el-pagination
        background
        layout="prev, pager, next, sizes, total"
        :total="total"
        :current-page="page"
        :page-size="size"
        :page-sizes="[20, 50, 100]"
        @current-change="onPage"
        @size-change="(value: number) => { size = value; page = 1; load() }"
      />
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.od-head {
  display: flex;
  align-items: baseline;
  gap: 10px;

  h3 {
    margin: 0;
    font-size: 15px;
    color: #1f2d3d;
  }
}

.od-alert {
  margin-bottom: 8px;
}

.od-table {
  width: 100%;

  :deep(.cell) {
    font-size: 12px;
  }
}

.od-tag {
  margin-left: 6px;
}

.od-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}

.sub {
  font-size: 11px;
  line-height: 1.3;
}

.warn {
  color: #c05621;
}

.bad {
  color: #c0392b;
}
</style>
