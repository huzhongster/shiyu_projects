<template>
  <nav v-if="pages > 0" class="pager" :aria-label="ariaLabel">
    <span>{{ totalText }}</span>
    <div class="pager-pages">
      <button class="pager-page" type="button" :disabled="page <= 1" @click="go(page - 1)">‹</button>
      <template v-for="(item, idx) in pageNumbers" :key="`${item}-${idx}`">
        <span v-if="item === '...'" class="pager-ellipsis">…</span>
        <button
          v-else
          class="pager-page"
          :class="{ 'is-current': item === page }"
          type="button"
          :aria-current="item === page ? 'page' : undefined"
          :disabled="item === page"
          @click="go(item)"
        >{{ item }}</button>
      </template>
      <button class="pager-page" type="button" :disabled="page >= pages" @click="go(page + 1)">›</button>
    </div>
  </nav>
</template>

<script setup>
import { computed } from 'vue';

const props = defineProps({
  page: { type: Number, default: 1 },
  pages: { type: Number, default: 1 },
  total: { type: Number, default: 0 },
  totalLabel: { type: String, default: '' },
  ariaLabel: { type: String, default: '' },
});
const emit = defineEmits(['change']);

const totalText = computed(() => {
  const base = props.totalLabel || `${props.total}`;
  return `${base} · ${props.page} / ${Math.max(1, props.pages)}`;
});

const pageNumbers = computed(() => {
  const total = Math.max(1, props.pages);
  const current = Math.min(Math.max(1, props.page), total);
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
  if (current <= 4) return [1, 2, 3, 4, 5, '...', total];
  if (current >= total - 3) return [1, '...', total - 4, total - 3, total - 2, total - 1, total];
  return [1, '...', current - 1, current, current + 1, '...', total];
});

function go(next) {
  const target = Math.min(Math.max(1, Number(next)), Math.max(1, props.pages));
  if (target !== props.page) emit('change', target);
}
</script>
