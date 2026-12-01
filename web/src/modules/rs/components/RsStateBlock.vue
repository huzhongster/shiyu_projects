<script setup lang="ts">
/** 空态 / 异常 / 无权限 / 离线 的统一占位块。 */
import AppButton from '@/components/ui/AppButton.vue'

withDefaults(
  defineProps<{
    /** empty | error | forbidden | offline | loading */
    kind?: 'empty' | 'error' | 'forbidden' | 'offline' | 'loading'
    title?: string
    description?: string
    actionText?: string
    secondaryText?: string
  }>(),
  {
    kind: 'empty',
    title: '',
    description: '',
    actionText: '',
    secondaryText: '',
  },
)

defineEmits<{ action: []; secondary: [] }>()

const PRESET: Record<string, { icon: string; title: string; description: string }> = {
  empty: { icon: '∅', title: '暂无数据', description: '当前筛选条件下没有符合条件的记录，试试放宽时间范围或清空筛选。' },
  error: { icon: '!', title: '数据加载失败', description: '网络异常或服务暂时不可用，请稍后重试。' },
  forbidden: { icon: '⛔', title: '无查看权限', description: '当前角色未开通该报表的查看权限，请联系管理员分配。' },
  offline: { icon: '⚡', title: '后端不可达', description: '当前展示的是演示数据，仅供界面评审使用。' },
  loading: { icon: '⏳', title: '加载中', description: '正在按当前筛选条件计算报表…' },
}
</script>

<template>
  <div class="rs-state">
    <div class="rs-state__icon" aria-hidden="true">{{ PRESET[kind]?.icon }}</div>
    <div class="rs-state__title">{{ title || PRESET[kind]?.title }}</div>
    <div>{{ description || PRESET[kind]?.description }}</div>
    <div v-if="actionText || secondaryText || $slots.default" class="rs-state__ops">
      <slot>
        <AppButton v-if="actionText" variant="primary" size="sm" @click="$emit('action')">
          {{ actionText }}
        </AppButton>
        <AppButton v-if="secondaryText" size="sm" @click="$emit('secondary')">
          {{ secondaryText }}
        </AppButton>
      </slot>
    </div>
  </div>
</template>
