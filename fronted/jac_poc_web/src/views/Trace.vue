<template>
  <ForwardTrace v-if="sub === 'forward'" />
  <ReverseTrace v-else-if="sub === 'backward'" />
  <template v-else>
    <EvidenceLedger class="mb14" />
    <div v-if="T" class="panel">
      <div class="panel-title">{{ t('追溯链路记录与上链存证') }}</div>
      <table class="tbl">
        <thead><tr><th>{{ t('追溯ID') }}</th><th>{{ t('方向') }}</th><th>{{ t('追溯起点') }}</th><th>{{ t('物料') }}</th><th>{{ t('批次') }}</th><th>{{ t('设备') }}</th><th>{{ t('结论') }}</th><th>{{ t('状态') }}</th></tr></thead>
        <tbody><tr v-for="lk in T.links" :key="lk.id">
          <td>{{ lk.id }}</td><td>{{ t(lk.direction) }}</td><td>{{ lk.start }}</td><td>{{ lk.part }}</td>
          <td style="font-family:var(--font-num)">{{ lk.lot }}</td><td>{{ lk.equipment }}</td>
          <td style="max-width:280px">
            <span v-if="lk.resultRedacted" style="color:var(--text-dim)">{{ t('需管理员权限（X-Role: admin）') }}</span>
            <span v-else>{{ lk.result || '—' }}</span>
          </td>
          <td><span class="tag" :class="lk.status === '已确认' ? 'tag-red' : 'tag-blue'">{{ tEnum('status', lk.status) }}</span></td>
        </tr></tbody>
      </table>
    </div>
    <div v-else-if="err" class="panel">
      <div class="panel-title">{{ t('追溯数据加载失败') }}</div>
      <div style="color:var(--text-dim)">{{ err }}</div>
    </div>
    <div v-else class="panel" style="color:var(--text-dim)">{{ t('追溯数据加载中…') }}</div>
  </template>
</template>

<script setup>
import { ref, watch } from 'vue';
import { getTracePackage } from '@/api';
import EvidenceLedger from '@/components/evidence/EvidenceLedger.vue';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';
import ForwardTrace from './trace/ForwardTrace.vue';
import ReverseTrace from './trace/ReverseTrace.vue';

const { t } = useLocale();

const props = defineProps({ sub: { type: String, default: 'backward' } });

const T = ref(null);
const err = ref('');

async function loadPackage() {
  if (T.value) return;
  try {
    T.value = await getTracePackage();
  } catch (e) {
    err.value = t('追溯接口失败：') + (e.message || e);
  }
}

// 正向 / 反向为内置样例页，无需请求后端；仅链路存证页加载接口数据
watch(
  () => props.sub,
  (sub) => {
    if (sub === 'chain') loadPackage();
  },
  { immediate: true }
);
</script>
