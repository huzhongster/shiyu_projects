<script setup lang="ts">
/**
 * WO-04 工单详情页。
 *
 * 只做「取参 + 排版」：真正的业务视图在 `WoDetailPanel`，与 WO-01 的详情抽屉是同一份实现。
 * 支持 `?id=` 直达（工单列表、流转卡、消息中心都按此约定跳转）。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { toNumber } from '@/services/workOrderApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import WoDetailPanel from '../components/WoDetailPanel.vue'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const route = useRoute()
const router = useRouter()

const woId = computed(() => toNumber(route.query.id))

function back(): void {
  void router.push('/wo/WO-01')
}
</script>

<template>
  <CfgLayout page-id="WO-04">
    <template #head-actions>
      <CfgButton variant="ghost" icon="arrow-up" @click="back">返回工单列表</CfgButton>
      <CfgButton variant="soft" icon="clipboard" @click="router.push('/wo/WO-05')">任务看板</CfgButton>
    </template>

    <WoDetailPanel v-if="woId" :wo-id="woId" />

    <div v-else class="cfg-panel">
      <div class="cfg-panel__head">未指定工单</div>
      <div class="cfg-panel__body">
        <p class="cfg-muted">请从工单列表打开某张工单，或检查链接中的 <code>id</code> 参数。</p>
        <CfgButton variant="primary" icon="grid" @click="back">去工单列表</CfgButton>
      </div>
    </div>
  </CfgLayout>
</template>
