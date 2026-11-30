<script setup lang="ts">
/**
 * 欠产拆分（停机 / 废品 / 物料）+ 折算产能损失。
 *
 * 这一块是**最容易被误读**的地方，所以按「先说清口径、再给数字」的顺序排：
 *
 * 1. 拆分三项 `downtime + scrap + material` **严格等于** `total`（后端按权重
 *    比例归集），它是「把欠产按比例摊到三类原因上」，**不是因果归因**。
 *    `method` 与 `reconcile` 两句必须原文展示，不能改写成更好听的说法。
 * 2. `capacityLoss.totalPacks`（373 包）远大于 `split.total`（108 包），
 *    因为实测节拍快于计划节拍，部分损失被产能余量吸收。两个数**不做对账**。
 *    页面上把两条线并排放，就是为了让这个「不平」显性化，而不是藏起来。
 */
import { computed } from 'vue'
import type { PlanCapacityLoss, PlanSplit } from '@/api/production'
import { durationText, numberText, ratioText } from '@/config/production'

const props = defineProps<{
  split: PlanSplit | null
  capacityLoss: PlanCapacityLoss | null
  loading?: boolean
}>()

const total = computed(() => props.split?.total ?? 0)

interface Slice {
  key: string
  label: string
  value: number | null
  color: string
  detail: string
}

/** 三片欠产按后端给的值直接切；`total` 为 0 时占比一律 `—`。 */
const slices = computed<Slice[]>(() => {
  const s = props.split
  if (!s) return []
  const basis = s.basis || {}
  return [
    {
      key: 'downtime',
      label: '停机损失',
      value: s.downtime,
      color: '#c0392b',
      detail: s.downtime == null
        ? '报警源为空，无法按停机归集'
        : `非计划停机 ${durationText(basis.downtimeSeconds)} ÷ 线体节拍`,
    },
    {
      key: 'scrap',
      label: '废品损失',
      value: s.scrap,
      color: '#d48a17',
      detail: `${numberText(basis.scrapPacks)} 包 NG × 折算 ${durationText(basis.scrapSeconds)}`,
    },
    {
      key: 'material',
      label: '物料 / 其它',
      value: s.material,
      color: '#6b8e9f',
      detail: `折算 ${durationText(basis.materialSeconds)}`,
    },
  ]
})

const share = (value: number | null) => (
  value != null && total.value > 0 ? value / total.value : null
)
</script>

<template>
  <section v-loading="loading" class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>欠产拆分</h3>
        <p>
          欠产 <b class="mono">{{ numberText(split?.total) }}</b>
          <span class="prod-unit">包</span>
          · 按权重比例归集到三类原因
        </p>
      </div>
    </div>

    <el-alert
      v-if="split?.available === false"
      type="warning"
      :closable="false"
      show-icon
      title="报警数据源为空，欠产无法按停机/废品/物料拆分"
      description="Pack_EquipmentAlarmLog 当前为 0 行；下方三项显示 —，不是 0。"
      class="sf-alert"
    />
    <div v-if="slices.length && split?.available !== false" class="sf-slices">
      <div v-for="slice in slices" :key="slice.key" class="sf-slice">
        <div class="sf-slice-top">
          <span class="sf-dot" :style="{ background: slice.color }" />
          <span class="sf-label">{{ slice.label }}</span>
          <span class="mono sf-value">{{ numberText(slice.value) }}</span>
          <span class="prod-unit">包</span>
          <span class="muted sf-share">{{ ratioText(share(slice.value)) }}</span>
        </div>
        <div class="sf-bar">
          <div
            class="sf-bar-fill"
            :style="{ width: `${Math.min(100, (share(slice.value) ?? 0) * 100)}%`, background: slice.color }"
          />
        </div>
        <div class="sf-detail muted">{{ slice.detail }}</div>
      </div>
    </div>
    <div v-else-if="split?.available !== false" class="prod-empty">所选窗口内没有欠产</div>

    <div v-if="split?.method" class="sf-method">{{ split.method }}</div>

    <!-- 折算产能损失：与上面的欠产并排，故意让「不平」可见 -->
    <div v-if="capacityLoss" class="sf-cap">
      <div class="sf-cap-head">
        <span>折算产能损失</span>
        <span class="mono sf-cap-total">{{ numberText(capacityLoss.totalPacks) }}</span>
        <span class="prod-unit">包</span>
      </div>
      <div class="sf-cap-body muted">
        停机 {{ numberText(capacityLoss.downtimePacks) }} 包 + 废品 {{ numberText(capacityLoss.scrapPacks) }} 包
        ，按实测节拍 {{ numberText(capacityLoss.taktSeconds, 1) }} s/包 折算
      </div>
      <div v-if="capacityLoss.note" class="sf-cap-note">{{ capacityLoss.note }}</div>
    </div>

    <div v-if="split?.reconcile" class="sf-method sf-reconcile">{{ split.reconcile }}</div>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.sf-slices {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sf-slice-top {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12px;
}

.sf-dot {
  width: 8px;
  height: 8px;
  border-radius: 2px;
}

.sf-label {
  color: #44505c;
}

.sf-value {
  margin-left: auto;
  font-size: 13px;
  font-weight: 600;
}

.sf-share {
  min-width: 44px;
  text-align: right;
  font-size: 11px;
}

.sf-bar {
  height: 6px;
  margin: 4px 0 2px;
  border-radius: 3px;
  background: #eef2f7;
  overflow: hidden;
}

.sf-bar-fill {
  height: 100%;
  border-radius: 3px;
  transition: width 0.3s;
}

.sf-detail {
  font-size: 11px;
}

.sf-method {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 4px;
  background: #f7f9fc;
  font-size: 11px;
  line-height: 1.65;
  color: #6b7785;
}

.sf-reconcile {
  background: #fffaf1;
  color: #775019;
}

.sf-cap {
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px dashed #cfd8e3;
  border-radius: 5px;
}

.sf-cap-head {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12px;
  color: #44505c;
}

.sf-cap-total {
  margin-left: auto;
  font-size: 16px;
  font-weight: 700;
  color: #2f6f9f;
}

.sf-cap-body {
  margin-top: 2px;
  font-size: 11px;
}

.sf-cap-note {
  margin-top: 6px;
  font-size: 11px;
  line-height: 1.6;
  color: #9aa4ad;
}
</style>
