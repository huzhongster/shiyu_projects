<script setup lang="ts">
/**
 * 驾驶舱统一折叠容器。
 *
 * 折叠状态写入 localStorage，刷新后保持；内容用 v-if 挂载，展开时才初始化
 * ECharts，避免隐藏容器宽高为 0。默认展开/收起由各区块传入。
 */
import { ref, watch } from 'vue'
import { ArrowDown, ArrowUp } from '@element-plus/icons-vue'

const props = withDefaults(defineProps<{
  id: string
  title: string
  description?: string
  defaultOpen?: boolean
}>(), {
  description: '',
  defaultOpen: false,
})

// v2：清掉旧版本默认展开的本地状态，升级后首次进入全部收起。
const storageKey = `cockpit.section.v2.${props.id}`

const readStored = (): boolean => {
  try {
    const value = localStorage.getItem(storageKey)
    return value === null ? props.defaultOpen : value === '1'
  } catch {
    return props.defaultOpen
  }
}

const open = ref(readStored())

watch(open, (value) => {
  try {
    localStorage.setItem(storageKey, value ? '1' : '0')
  } catch {
    // 隐私模式下 localStorage 可能不可写，不影响本次展开
  }
})

const toggle = () => {
  open.value = !open.value
}
</script>

<template>
  <section class="cockpit-section" :class="{ 'is-open': open }">
    <div
      class="cockpit-section__head"
      role="button"
      tabindex="0"
      :aria-expanded="open"
      @click="toggle"
      @keydown.enter="toggle"
      @keydown.space.prevent="toggle"
    >
      <div class="cockpit-section__title">
        <div class="cockpit-section__title-line">
          <h3>{{ title }}</h3>
          <slot name="meta" />
        </div>
        <p v-if="description">{{ description }}</p>
      </div>
      <div class="cockpit-section__actions">
        <div class="cockpit-section__action-links" @click.stop @keydown.stop>
          <slot name="actions" />
        </div>
        <span class="cockpit-section__toggle-text">{{ open ? '收起' : '展开' }}</span>
        <el-icon class="cockpit-section__chevron">
          <ArrowUp v-if="open" />
          <ArrowDown v-else />
        </el-icon>
      </div>
    </div>

    <div v-if="open" class="cockpit-section__body">
      <slot />
    </div>
  </section>
</template>

<style scoped lang="scss">
.cockpit-section {
  min-width: 0;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  background: #fff;
  overflow: hidden;
}

.cockpit-section__head {
  display: flex;
  width: 100%;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 13px 16px;
  border: 0;
  border-bottom: 1px solid transparent;
  background: linear-gradient(180deg, #fbfdff 0%, #fff 100%);
  text-align: left;
  cursor: pointer;
  transition: background 0.18s ease, border-color 0.18s ease;

  &:hover {
    background: #f5f9ff;
  }

  &:focus-visible {
    outline: 2px solid var(--c-primary);
    outline-offset: -2px;
  }
}

.cockpit-section.is-open .cockpit-section__head {
  border-bottom-color: var(--el-border-color-lighter);
}

.cockpit-section__title {
  min-width: 0;

  h3 {
    margin: 0;
    color: #1f2d3d;
    font-size: 15px;
    font-weight: 600;
  }

  p {
    margin: 4px 0 0;
    max-width: 900px;
    color: #6b7785;
    font-size: 12px;
    line-height: 1.65;
  }
}

.cockpit-section__title-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.cockpit-section__actions {
  display: flex;
  flex: none;
  align-items: center;
  gap: 8px;
  color: #6b7785;
  font-size: 12px;
}

.cockpit-section__action-links {
  display: flex;
  align-items: center;
  gap: 8px;
}

.cockpit-section__toggle-text {
  white-space: nowrap;
}

.cockpit-section__chevron {
  color: #8a96a3;
  font-size: 14px;
}

.cockpit-section__body {
  min-width: 0;
  padding: 12px;
}

@media (max-width: 720px) {
  .cockpit-section__head {
    padding: 12px;
  }

  .cockpit-section__toggle-text {
    display: none;
  }

  .cockpit-section__body {
    padding: 8px;
  }
}
</style>
