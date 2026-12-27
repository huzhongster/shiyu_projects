<template>
  <div class="audit-page">
    <header>
      <div>
        <h1>安全审计日志</h1>
        <p>防篡改哈希链日志，仅日志审计员可查看。时间为 UTC。</p>
      </div>
      <button class="ghost" type="button" :disabled="loading" @click="verify">校验完整性</button>
    </header>
    <form class="filters" @submit.prevent="load">
      <label>起始日期<input v-model="filters.start" type="date" /></label>
      <label>结束日期<input v-model="filters.end" type="date" /></label>
      <label>事件<input v-model.trim="filters.event" placeholder="如 auth.login" /></label>
      <label>结果<select v-model="filters.outcome"><option value="">全部</option><option>success</option><option>failure</option><option>blocked</option></select></label>
      <button type="submit">查询</button>
    </form>
    <p v-if="verifyText" class="verify" :class="{ bad: verifyBad }">{{ verifyText }}</p>
    <p v-if="error" class="error">{{ error }}</p>
    <div class="table-wrap">
      <table>
        <thead><tr><th>UTC 时间</th><th>事件</th><th>结果</th><th>操作者</th><th>路由</th><th>原因</th><th>序号</th></tr></thead>
        <tbody>
          <tr v-for="e in rows" :key="e.seq">
            <td>{{ e.ts }}</td><td>{{ e.event }}</td><td>{{ e.outcome }}</td><td>{{ e.actor || '—' }}</td>
            <td class="route">{{ e.route || '—' }}</td><td>{{ e.reason || '—' }}</td><td>{{ e.seq }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue';
import { queryAuditLogs, verifyAuditLogs } from '@/api';

const filters = reactive({ start: '', end: '', event: '', outcome: '' });
const rows = ref([]);
const loading = ref(false);
const error = ref('');
const verifyText = ref('');
const verifyBad = ref(false);

function params() {
  const p = { page_size: 200 };
  for (const [k, v] of Object.entries(filters)) if (v) p[k] = v;
  return p;
}

async function load() {
  error.value = ''; loading.value = true;
  try {
    const data = await queryAuditLogs(params());
    rows.value = data.items || [];
  } catch (e) { error.value = (e && e.message) || '查询失败'; }
  finally { loading.value = false; }
}

async function verify() {
  error.value = ''; verifyText.value = '';
  try {
    const data = await verifyAuditLogs({ start: filters.start || undefined, end: filters.end || undefined });
    verifyBad.value = !data.valid;
    verifyText.value = data.valid
      ? `完整性校验通过：${data.records} 条记录，序号 ${data.firstSeq}–${data.lastSeq}`
      : `完整性异常：${(data.errors || []).slice(0, 3).join('；')}`;
  } catch (e) { error.value = (e && e.message) || '校验失败'; }
}

onMounted(load);
</script>

<style scoped>
.audit-page { padding: 24px; display: grid; gap: 14px; }
header { display: flex; justify-content: space-between; align-items: center; gap: 16px; }
h1 { margin: 0 0 6px; font-size: 22px; }
header p { margin: 0; color: #64748b; font-size: 13px; }
.filters { display: flex; flex-wrap: wrap; gap: 10px; align-items: end; background: #fff; padding: 12px; border: 1px solid #e2e8f0; border-radius: 10px; }
label { display: grid; gap: 4px; font-size: 12px; color: #475569; }
input, select { height: 34px; border: 1px solid #cbd5e1; border-radius: 6px; padding: 0 8px; }
button { height: 34px; padding: 0 14px; border: 0; border-radius: 6px; background: #be123c; color: #fff; cursor: pointer; }
button.ghost { background: #334155; }
.table-wrap { overflow: auto; background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; max-height: 70vh; }
table { width: 100%; border-collapse: collapse; font-size: 12px; }
th, td { padding: 8px; border-bottom: 1px solid #eef2f7; text-align: left; white-space: nowrap; }
.route { max-width: 360px; overflow: hidden; text-overflow: ellipsis; }
.verify { margin: 0; padding: 10px; border-radius: 8px; background: #ecfdf5; color: #047857; font-size: 13px; }
.verify.bad, .error { background: #fef2f2; color: #b91c1c; }
.error { margin: 0; padding: 10px; border-radius: 8px; font-size: 13px; }
</style>
