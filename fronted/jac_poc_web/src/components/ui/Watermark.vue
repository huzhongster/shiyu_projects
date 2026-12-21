<template>
  <div class="watermark" aria-hidden="true">
    <div class="watermark-grid">
      <span v-for="n in 20" :key="n">{{ text }}</span>
    </div>
  </div>
</template>

<script setup>
defineProps({
  text: { type: String, default: '' },
});
</script>

<style scoped>
.watermark {
  position: fixed;
  left: var(--w-sidebar);
  top: var(--h-topbar);
  right: 0;
  bottom: 0;
  z-index: 1;
  overflow: hidden;
  pointer-events: none;
}
.watermark-grid {
  position: absolute;
  inset: -30% -20%;
  display: grid;
  grid-template-columns: repeat(4, minmax(180px, 1fr));
  gap: 72px 36px;
  transform: rotate(-45deg);
  transform-origin: center;
}
.watermark span {
  color: var(--c-text-3);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  opacity: 0.10;
  white-space: nowrap;
  user-select: none;
}
@media (max-width: 960px) {
  .watermark { left: 0; }
}
</style>
