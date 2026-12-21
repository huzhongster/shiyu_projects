<template>
  <div class="vision-view">
    <AppTabs
      :model-value="sub"
      :items="tabs"
      :aria-label="t('视觉检测')"
      @update:model-value="switchTab"
    />
    <VisionDetect v-if="sub === 'detect'" />
    <VisionSamples v-else-if="sub === 'samples'" />
    <div v-else class="panel">
      <PageState :empty="true" :description="t('暂不支持该视觉检测子页面')" />
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue';
import { useRouter } from 'vue-router';
import { useLocale } from '@/i18n';
import PageState from '@/components/ui/PageState.vue';
import AppTabs from '@/components/ui/AppTabs.vue';
import VisionDetect from '@/components/vision/VisionDetect.vue';
import VisionSamples from '@/components/vision/VisionSamples.vue';

const props = defineProps({
  sub: { type: String, default: 'detect' },
});
const { t } = useLocale();
const router = useRouter();
const tabs = computed(() => [
  { key: 'detect', label: t('批量图片检测') },
  { key: 'samples', label: t('训练样本维护') },
]);
function switchTab(key) {
  if (key && key !== props.sub) router.push(`/vision/${key}`);
}
</script>

<style scoped>
.vision-view { display: grid; gap: 12px; }
</style>
