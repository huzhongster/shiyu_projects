<script setup lang="ts">
import AskQaBox from './components/AskQaBox.vue'
import IndustrialAiIntro from './components/IndustrialAiIntro.vue'
import { useAskPage } from './ai'

const { state, qaBoxRef } = useAskPage()
</script>

<template>
  <AskQaBox
      ref="qaBoxRef"
      show-upload
      :show-messages="!state.newAsk"
      @message-start="state.newAsk = false"
  >
    <template #intro>
      <IndustrialAiIntro class="welcome-box" />
    </template>
  </AskQaBox>
</template>

<style scoped lang="scss">
.welcome-box {
  width: var(--ask-width);
  margin: auto;
}
</style>
