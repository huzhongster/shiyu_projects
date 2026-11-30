<template>
  <div class="hx-empty">
    <slot name="icon">
      <el-icon class="hx-empty__icon"><component :is="iconComp" /></el-icon>
    </slot>
    <div v-if="text" class="hx-empty__text">{{ text }}</div>
    <div v-if="desc" class="hx-empty__desc">{{ desc }}</div>
    <div v-if="$slots.action" class="hx-empty__action"><slot name="action" /></div>
  </div>
</template>

<script setup>
/**
 * 空态。**必须显式区分三种「没东西」**，这是本项目反复踩的坑：
 *   1. 还没有数据 → 引导用户怎么做（给 action 插槽）
 *   2. 查了但没有结果 → 提示放宽条件
 *   3. 后端说「算不出来」（如 Cpk 的 status=spec_missing）→ 这是正常业务态，
 *      不是错误，文案要说清楚缺什么，而不是弹红色报错。
 */
import { computed } from 'vue';
import { Box, Search, DocumentRemove } from '@element-plus/icons-vue';

const props = defineProps({
  /** 引导文案（主） */
  text: { type: String, default: '' },
  /** 补充说明（次） */
  desc: { type: String, default: '' },
  /** box = 无数据 / search = 无匹配 / doc = 无记录 */
  icon: { type: String, default: 'box' },
});

const ICONS = { box: Box, search: Search, doc: DocumentRemove };
const iconComp = computed(() => ICONS[props.icon] || Box);
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.hx-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 36px 16px;
  text-align: center;
}

.hx-empty__icon {
  color: var(--c-line-strong);
  font-size: 32px;
}

.hx-empty__text {
  color: var(--c-text-2);
  font-size: var(--fs-body);
}

.hx-empty__desc {
  max-width: 460px;
  color: var(--c-text-3);
  font-size: var(--fs-sm);
  line-height: 20px;
}

.hx-empty__action {
  margin-top: 4px;
}
</style>
