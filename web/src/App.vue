<script setup lang="ts">
import { onMounted } from 'vue'

import ActionHost from '@/components/action-host/ActionHost.vue'
import AppToast from '@/components/ui/AppToast.vue'
import { useTerm } from '@/composables/useTerm'

const term = useTerm()

// 术语字典预热：菜单首屏、表头、抽屉标题都依赖它。
// `load()` 幂等且失败静默（`TERM_ALIAS` 关闭时后端返回 40307，已降级为无别名）。
onMounted(() => {
  void term.load()
})
</script>

<template>
  <RouterView />
  <ActionHost />
  <AppToast />
</template>
