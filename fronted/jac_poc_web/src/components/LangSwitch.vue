<template>
  <div class="lang-switch" role="group" aria-label="Language / 语言">
    <button
      v-for="o in options"
      :key="o.value"
      type="button"
      class="lang-btn"
      :class="{ active: lang === o.value }"
      :aria-pressed="lang === o.value"
      @click="setLang(o.value)"
    >{{ o.label }}</button>
  </div>
</template>

<script setup>
/**
 * 语言切换（中 / EN）。
 *
 * 放在顶栏右侧、时钟左边：与参考项目一致用两个文本按钮而不是下拉框，
 * 演示时一眼可见、一次点击生效。
 */
import { useLocale } from '@/i18n';

const { lang, setLang } = useLocale();

const options = [
  { label: '中', value: 'zh-CN' },
  { label: 'EN', value: 'en-US' },
];
</script>
