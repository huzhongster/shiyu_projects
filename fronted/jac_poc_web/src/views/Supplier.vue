<template>
  <div class="supplier-view">
    <div class="supplier-view__scope">
      <span class="supplier-view__tag">仅展示保隆</span>
      <span class="supplier-view__desc">
        供应商代码 HW0005 · 数据源：保隆供应商画像报告 / 保隆月度 SPC·CPK 明细（2025-12 ~ 2026-12）
      </span>
    </div>
    <BaolongReport />
  </div>
</template>

<script setup>
import BaolongReport from '@/components/supplier/BaolongReport.vue'

defineProps({
  sub: { type: String, default: 'baolong' },
})
</script>

<style scoped>
.supplier-view {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.supplier-view__scope {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border: 1px solid #dbeafe;
  border-radius: var(--r-card);
  background: #eff6ff;
  font-size: 12px;
}
.supplier-view__tag {
  flex: none;
  padding: 2px 10px;
  border-radius: 999px;
  background: #1d4ed8;
  color: #fff;
  font-weight: var(--fw-medium);
  letter-spacing: 0.02em;
}
.supplier-view__desc {
  color: #475569;
  line-height: 1.6;
}
</style>
