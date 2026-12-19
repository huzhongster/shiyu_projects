<template>
  <VisionDetect v-if="sub === 'detect'" />
  <VisionSamples v-else-if="sub === 'samples'" />
  <div v-else class="panel">
    <PageState :empty="true" :description="t('暂不支持该视觉检测子页面')" />
  </div>
</template>

<script setup>
import { useLocale } from '@/i18n';
import PageState from '@/components/ui/PageState.vue';
import VisionDetect from '@/components/vision/VisionDetect.vue';
import VisionSamples from '@/components/vision/VisionSamples.vue';

defineProps({
  sub: { type: String, default: 'detect' },
});
const { t } = useLocale();
</script>
