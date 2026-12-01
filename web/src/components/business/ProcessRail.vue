<script setup lang="ts">
import { computed } from 'vue'
import type { ProcessNode } from '@/types/business'

const props = withDefaults(defineProps<{
  nodes: ProcessNode[]
  delayed?: boolean
  readonly?: boolean
}>(), {
  delayed: false,
  readonly: false,
})

const emit = defineEmits<{
  select: [node: ProcessNode]
}>()

interface RailNode extends ProcessNode {
  placeholder?: boolean
}

const visibleNodes = computed<RailNode[]>(() => {
  if (props.nodes.length <= 4) return props.nodes
  const hidden = props.nodes.length - 3
  return [
    ...props.nodes.slice(0, 3),
    { id: 'more', name: `+${hidden}`, percent: 0, completed: hidden, planned: hidden, placeholder: true },
  ]
})

function nodeClass(node: RailNode): Record<string, boolean> {
  return {
    'is-complete': node.percent >= 100,
    'is-running': node.percent > 0 && node.percent < 100,
    'is-idle': node.percent === 0,
    'is-delayed': props.delayed,
    'is-placeholder': Boolean(node.placeholder),
  }
}
</script>

<template>
  <div class="process-rail" aria-label="生产进度">
    <template v-for="(node, index) in visibleNodes" :key="node.id">
      <span v-if="index > 0" class="process-rail__line" :class="{ 'is-complete': visibleNodes[index - 1]?.percent === 100 }" aria-hidden="true" />
      <button
        class="process-rail__node"
        :class="nodeClass(node)"
        type="button"
        :disabled="readonly || node.placeholder"
        :title="node.placeholder ? node.name : `${node.name} 完成 ${node.completed}/${node.planned}`"
        @click.stop="emit('select', node)"
      >
        <span class="process-rail__ring">
          <svg v-if="!node.placeholder" viewBox="0 0 28 28" aria-hidden="true">
            <circle class="process-rail__track" cx="14" cy="14" r="12" pathLength="100" />
            <circle v-if="node.percent > 0" class="process-rail__progress" cx="14" cy="14" r="12" pathLength="100" :stroke-dasharray="`${Math.min(node.percent, 100)} 100`" />
          </svg>
          <span class="process-rail__percent num">{{ node.placeholder ? node.name : node.percent === 0 ? '-' : `${node.percent}%` }}</span>
        </span>
        <span v-if="!node.placeholder" class="process-rail__name" :title="node.name">{{ node.name }}</span>
      </button>
    </template>
  </div>
</template>

<style scoped>
.process-rail {
  display: flex;
  align-items: center;
  width: max-content;
  min-width: 280px;
  height: 48px;
}

.process-rail__node {
  display: flex;
  align-items: center;
  flex-direction: column;
  flex: 0 0 56px;
  gap: var(--sp-1);
  height: 48px;
  padding: 0;
  border: 0;
  color: var(--text-3);
  background: transparent;
}

.process-rail__ring {
  position: relative;
  display: block;
  width: 28px;
  height: 28px;
}

.process-rail__ring svg {
  width: 28px;
  height: 28px;
  transform: rotate(-90deg);
}

.process-rail__track,
.process-rail__progress {
  fill: none;
  stroke-width: 2;
}

.process-rail__track { stroke: var(--ring-track); }
.process-rail__progress { stroke: var(--brand-500); }
.process-rail__node.is-complete .process-rail__track { stroke: var(--brand-500); }
.process-rail__node.is-idle .process-rail__track { stroke: var(--status-idle); }
.process-rail__node.is-delayed .process-rail__track,
.process-rail__node.is-delayed .process-rail__progress { stroke: var(--danger); }

.process-rail__percent {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: var(--text-2);
  font-size: var(--fs-10);
  font-weight: 600;
}

.process-rail__name {
  display: block;
  overflow: hidden;
  width: 56px;
  color: var(--text-2);
  font-size: var(--fs-12);
  line-height: var(--fs-16);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.process-rail__line {
  flex: 0 0 var(--sp-6);
  height: 2px;
  margin: 0 calc(-1 * var(--sp-2)) var(--sp-5);
  background: var(--ring-track);
}

.process-rail__line.is-complete {
  background: var(--brand-500);
}

.process-rail__node.is-placeholder .process-rail__ring {
  border: 1px dashed var(--border-control);
  border-radius: var(--r-full);
}
</style>
