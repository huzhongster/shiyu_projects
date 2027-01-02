<template>
  <span class="tag" :class="tagClass">{{ label }}</span>
</template>

<script setup>
import { computed } from 'vue';

const props = defineProps({
  tone: { type: String, default: 'gray' },
  label: { type: [String, Number], default: '' },
});
const tagClass = computed(() => ({
  red: 'tag-red',
  yellow: 'tag-yellow',
  green: 'tag-green',
  blue: 'tag-blue',
  gray: 'tag-gray',
}[props.tone] || 'tag-gray'));
</script>
