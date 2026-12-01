<script setup lang="ts">
/** 工单详情抽屉：外壳只负责开合，内容全部复用 `WoDetailPanel`。 */
import AppDrawer from '@/components/ui/AppDrawer.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import WoDetailPanel from './WoDetailPanel.vue'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const props = withDefaults(defineProps<{
  open: boolean
  woId: number
  title?: string
}>(), { title: '工单详情' })

const emit = defineEmits<{ close: []; changed: [] }>()
</script>

<template>
  <AppDrawer
    :open="props.open"
    :title="props.title"
    :width="640"
    show-footer
    @close="emit('close')"
  >
    <WoDetailPanel
      v-if="props.open && props.woId"
      :wo-id="props.woId"
      compact
      @changed="emit('changed')"
    />
    <template #footer>
      <CfgButton variant="ghost" @click="emit('close')">关闭</CfgButton>
    </template>
  </AppDrawer>
</template>
