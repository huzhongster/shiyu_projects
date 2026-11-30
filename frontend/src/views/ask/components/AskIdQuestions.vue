<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = withDefaults(
  defineProps<{
    type?: 'capacity_analysis' | 'root_cause_analysis'
    title?: string
  }>(),
  {
    type: 'root_cause_analysis',
    title: '',
  },
)

const emit = defineEmits<{
  select: [prompt: string]
}>()

const { t, locale, messages } = useI18n()

const getPrompts = (prefix: string) => (
  Object.keys((messages.value as any)[locale.value] || {})
    .filter((key) => key.startsWith(prefix))
    .sort((prev, next) => prev.localeCompare(next, undefined, { numeric: true }))
    .map((key) => t(key))
)

const rootPrompts = computed(() => getPrompts('ask.prompt.root'))
const oeePrompts = computed(() => getPrompts('ask.prompt.oee'))

// 接口失败时的本地兜底问题，按分析类型在根因 / OEE 两组间切换。
const fallbackPrompts = computed(() => (
  props.type === 'capacity_analysis' ? oeePrompts.value : rootPrompts.value
))

// 推荐问题面板标题。
const menuName = computed(() => props.title || t('ask.help_title'))

// 直接使用 i18n 里维护的本地问题清单。
// 注：原实现会请求 `/recommended_questions` 取 AI 生成的问题，
// 长城后端没有该路由，已改为纯本地清单（同样支持中英切换）。
const prompts = computed(() => fallbackPrompts.value)
</script>

<template>
  <!--推荐问题-->
  <section class="ask-id-prompt-panel" :aria-label="t('ask.recommended_questions')">
    <h2>{{ menuName }}</h2>
    <div class="prompt-list">
      <div
        v-for="prompt in prompts"
        :key="prompt"
        class="prompt-pill"
        @click="emit('select', prompt)"
      >
        {{ prompt }}
      </div>
    </div>
  </section>
</template>

<style scoped lang="scss">
.ask-id-prompt-panel {
  width: 70%;
  margin: auto;
  text-align: center;

  h2 {
    margin: 0 0 2rem;
    color: var(--text-title);
    font-size: var(--text-5xl);
    font-weight: 700;
  }
}

.prompt-list {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: var(--spac-sm)
}

.prompt-pill {
  max-width: 100%;
  line-height: 2.14rem;
  padding: 0 var(--spac-base);
  border-radius: var(--rounded-sm);
  display: inline-flex;
  background: var(--bg-white);
  border: 1px solid var(--border-color);
  white-space: normal;
  cursor: pointer;
  transition:
    color 0.2s ease,
    background 0.2s ease,
    box-shadow 0.2s ease;

  &:hover {
    transform: translateY(-1px);
    color: var(--primary-color);
    border-color: var(--primary-light);
    box-shadow: var(--shadow-primary-hover);
  }
}
</style>
