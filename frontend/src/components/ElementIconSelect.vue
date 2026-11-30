<script setup lang="ts">
import { computed, ref, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { Search } from '@element-plus/icons-vue'
import * as ElementPlusIcons from '@element-plus/icons-vue'

interface IconOption {
  name: string
  component: Component
}

const props = withDefaults(defineProps<{
  modelValue: string
  placeholder?: string
}>(), {
  placeholder: '',
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
}>()

const { t } = useI18n()

defineOptions({
  inheritAttrs: false,
})

const visible = ref(false)
const keyword = ref('')

const iconOptions: IconOption[] = Object.entries(ElementPlusIcons)
  .filter(([name]) => !['default'].includes(name))
  .map(([name, component]) => ({
    name,
    component: component as Component,
  }))
  .sort((prev, next) => prev.name.localeCompare(next.name))

const selectedIcon = computed(() => iconOptions.find((item) => item.name === props.modelValue))
const resolvedPlaceholder = computed(() => props.placeholder || t('common.placeholder_select'))

const filteredIcons = computed(() => {
  const value = keyword.value.trim().toLowerCase()
  if (!value) return iconOptions
  return iconOptions.filter((item) => item.name.toLowerCase().includes(value))
})

const openDialog = () => {
  visible.value = true
}

const clearIcon = () => {
  emit('update:modelValue', '')
}

const selectIcon = (icon: IconOption) => {
  emit('update:modelValue', icon.name)
  visible.value = false
}
</script>

<template>
  <div class="element-icon-picker">
    <el-input
      v-bind="$attrs"
      :model-value="modelValue"
      class="icon-display"
      clearable
      :placeholder="resolvedPlaceholder"
      @clear="clearIcon"
    >
      <template v-if="selectedIcon" #prefix>
        <el-icon>
          <component :is="selectedIcon.component" />
        </el-icon>
      </template>

      <template #append>
        <el-icon @click.stop="openDialog"><DArrowRight /></el-icon>
      </template>
    </el-input>

    <el-dialog v-model="visible" :title="t('menu.icon_select_title')" width="60rem" append-to-body>
      <section class="icon-dialog-toolbar">
        <el-input
          v-model="keyword"
          clearable
          :placeholder="t('common.placeholder_input')"
          :prefix-icon="Search"
        />
        <span class="icon-count">{{ t('menu.icon_count', { count: filteredIcons.length }) }}</span>
      </section>

      <section class="icon-grid">
        <button
          v-for="item in filteredIcons"
          :key="item.name"
          class="icon-card"
          :class="{ selected: item.name === modelValue }"
          type="button"
          @click="selectIcon(item)"
        >
          <el-icon size="var(--text-5xl)">
            <component :is="item.component" />
          </el-icon>
          <span class="card-name">{{ item.name }}</span>
        </button>
      </section>

      <el-empty v-if="filteredIcons.length === 0" :description="t('menu.icon_empty')" />
    </el-dialog>
  </div>
</template>

<style scoped lang="scss">
.element-icon-picker {
  width: 100%;
}

.icon-display {
  width: 100%;
}
</style>

<style lang="scss" scoped>
.icon-dialog-toolbar {
  margin-bottom: var(--spac-base);
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--spac-sm);
}

.icon-count {
  color: var(--text-grey);
  font-size: var(--text-sm);
  white-space: nowrap;
}

.icon-grid {
  max-height: 60vh;
  overflow-y: auto;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(7.5rem, 1fr));
  gap: var(--spac-sm);
  padding-right: var(--spac-xs);
}

.icon-card {
  appearance: none;
  min-width: 0;
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  padding: var(--spac-xs);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--spac-xs);
  color: var(--text-color);
  background: var(--bg-white);
  cursor: pointer;
  text-align: center;
  transition: 0.16s ease;

  &:hover,
  &.selected {
    color: var(--primary-color);
    border-color: var(--primary-color);
    background: var(--primary-light);
    box-shadow: var(--shadow-primary-hover);
  }

  .card-name {
    max-width: 100%;
    min-height: 2rem;
    overflow: hidden;
    color: inherit;
    text-overflow: ellipsis;
    word-break: break-all;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    font-size: var(--text-xs);
    line-height: 1.2;
  }
}
</style>
