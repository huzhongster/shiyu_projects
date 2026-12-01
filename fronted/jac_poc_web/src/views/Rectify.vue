<template>
  <div v-if="rows">
    <div class="grid grid-3 mb14">
      <div class="panel kpi-card"><div class="kpi-label">{{ t('整改工单总数') }}</div><div class="kpi-value">{{ total }}</div></div>
      <div class="panel kpi-card kpi-ok"><div class="kpi-label">{{ t('已闭环') }}</div><div class="kpi-value">{{ closed }}</div></div>
      <div class="panel kpi-card kpi-warn"><div class="kpi-label">{{ t('进行中') }}</div><div class="kpi-value">{{ total - closed }}</div></div>
    </div>
    <div class="panel">
      <div class="panel-title">{{ t('协同整改闭环工单（发现问题 → 定位原因 → 协同整改 → 效果验证 → 回流知识库）') }}</div>
      <div class="search-bar">
        <input v-model.trim="keyword" class="search-input"
               :placeholder="t('搜索工单号 / 问题描述 / 整改措施 / 责任部门（如 RW001）')"
               @keyup.enter="load" />
        <button class="btn btn-sm btn-primary" @click="load" :disabled="loading">{{ t('common.query') }}</button>
        <button class="btn btn-sm" @click="clear" :disabled="loading || !keyword">{{ t('common.reset') }}</button>
        <span class="muted" style="align-self:center">{{ t('命中 {n} 张工单', { n: total }) }}</span>
      </div>
      <table class="tbl">
        <thead><tr><th>{{ t('工单号') }}</th><th>{{ t('来源') }}</th><th>{{ t('问题描述') }}</th><th>{{ t('整改措施') }}</th><th>{{ t('责任部门/人') }}</th><th>{{ t('创建时间') }}</th><th>{{ t('计划/实际完成') }}</th><th>{{ t('状态') }}</th><th>{{ t('验证结果') }}</th><th>{{ t('回流知识库') }}</th></tr></thead>
        <tbody>
          <tr v-for="r in rows" :key="r.rw" :class="{ 'row-alarm': r.overdue, 'row-warn': !r.closed && !r.overdue }">
            <td style="font-weight:700">{{ r.rw }}</td><td>{{ r.source }}</td>
            <td style="max-width:260px">{{ r.problem }}</td>
            <td style="max-width:260px;font-size:var(--fs-sm)">{{ r.measure || '—' }}</td>
            <td>{{ r.dept }} · {{ r.person }}</td><td>{{ r.create }}</td>
            <td style="font-size:var(--fs-sm)">{{ r.plan }} / {{ r.actual || '—' }}</td>
            <td><span class="tag" :class="r.closed ? 'tag-green' : (r.overdue ? 'tag-red' : 'tag-yellow')">{{ tEnum('status', r.status) }}</span></td>
            <td style="max-width:220px;font-size:var(--fs-sm)">{{ r.verify || '—' }}</td>
            <td><span class="tag" :class="r.kb === '是' ? 'tag-blue' : 'tag-gray'">{{ tEnum('yesno', r.kb) }}</span></td>
          </tr>
        </tbody>
      </table>
      <div v-if="!rows.length" style="color:var(--text-dim);font-size:var(--fs-sm);margin-top:8px">{{ t('暂无整改工单') }}</div>
    </div>
  </div>
  <div v-else-if="err" class="panel">
    <div class="panel-title">{{ t('整改工单加载失败') }}</div>
    <div style="color:var(--text-dim)">{{ err }}</div>
  </div>
  <div v-else class="panel" style="color:var(--text-dim)">{{ t('整改工单加载中…') }}</div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue';
import { getRectify } from '@/api';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';

const { t } = useLocale();

const rows = ref(null);
const err = ref('');
const keyword = ref('');
const loading = ref(false);
const total = computed(() => rows.value.length);
const closed = computed(() => rows.value.filter((r) => r.closed).length);

async function load() {
  loading.value = true;
  try {
    // 后端 /rectify/list 支持 keyword（工单号/问题描述/措施/部门/验证结果）
    rows.value = await getRectify(keyword.value ? { keyword: keyword.value } : {});
    err.value = '';
  } catch (e) {
    rows.value = null;
    err.value = t('接口调用失败：') + (e.message || e);
  } finally {
    loading.value = false;
  }
}

function clear() {
  keyword.value = '';
  load();
}

onMounted(load);
</script>
