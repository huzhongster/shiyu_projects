<template>
  <form class="search-bar filter-bar" role="search" @submit.prevent="$emit('submit')">
    <slot />
    <div v-if="$slots.actions" class="filter-bar__actions">
      <slot name="actions" />
    </div>
  </form>
</template>

<script setup>
defineEmits(['submit']);
</script>

<style scoped>
.filter-bar { align-items: center; }
.filter-bar__actions { margin-left: auto; display: flex; align-items: center; gap: 12px; }
@media (max-width: 560px) {
  .filter-bar__actions { margin-left: 0; width: 100%; }
}
</style>
