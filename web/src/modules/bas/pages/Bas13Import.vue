<script setup lang="ts">
/**
 * BAS-13 数据导入中心。
 *
 * 与「系统 → 模板导入（CFG-11）」共用同一个 `ImportCenter` 组件：
 * 基础资料批量建档（物料、工序、路线、员工、客商、价目表…）都在这一页完成。
 */
import ImportCenter from '@/components/business/ImportCenter.vue'
</script>

<template>
  <ImportCenter
    page-id="BAS-13"
    hint="基础资料批量建档：先选模板 → 拖入 CSV/Excel → 预检逐行报错 → 执行导入。预检不落库，执行受「模板导入」能力开关管控。"
  />
</template>
