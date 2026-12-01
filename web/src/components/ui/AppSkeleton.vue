<script setup lang="ts">
withDefaults(defineProps<{
  rows?: number
  columns?: number
  variant?: 'table' | 'lines' | 'cards'
}>(), {
  rows: 8,
  columns: 5,
  variant: 'table',
})
</script>

<template>
  <div v-if="variant === 'table'" class="app-skeleton-table" data-testid="skeleton-table" aria-label="数据加载中" aria-busy="true">
    <div v-for="row in rows" :key="row" class="app-skeleton-table__row">
      <span v-for="column in columns" :key="column" class="app-skeleton-table__cell" :class="{ 'is-primary': column === 1 }" />
    </div>
  </div>
  <div v-else-if="variant === 'cards'" class="app-skeleton-cards" aria-label="数据加载中" aria-busy="true">
    <span v-for="row in rows" :key="row" />
  </div>
  <div v-else class="app-skeleton-lines" aria-label="数据加载中" aria-busy="true">
    <span v-for="row in rows" :key="row" />
  </div>
</template>

<style scoped>
.app-skeleton-table__row {
  display: flex;
  align-items: center;
  gap: var(--sp-6);
  height: var(--row-h);
  padding: 0 var(--sp-3);
  border-bottom: 1px solid var(--line);
}

.app-skeleton-table__cell,
.app-skeleton-lines span,
.app-skeleton-cards span {
  display: block;
  height: var(--sp-3);
  border-radius: var(--r-xs);
  background: var(--fill-2);
  animation: app-skeleton var(--dur-skeleton) ease-in-out infinite;
}

.app-skeleton-table__cell {
  width: 15%;
}

.app-skeleton-table__cell.is-primary {
  width: 40%;
}

.app-skeleton-lines {
  display: grid;
  gap: var(--sp-4);
}

.app-skeleton-lines span:nth-child(2n) {
  width: 72%;
}

.app-skeleton-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: var(--sp-4);
}

.app-skeleton-cards span {
  height: 120px;
}
</style>
