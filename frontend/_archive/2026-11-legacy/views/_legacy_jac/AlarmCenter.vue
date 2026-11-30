<template>
  <div>
    <!-- 巡检告警与报警中心同源不同池：这里给个入口，避免角标数字对不上 -->
    <div v-if="ins.total" class="panel mb14" style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
      <span class="tag tag-blue">{{ t('例行化巡检') }}</span>
      <span style="font-size:var(--fs-body)">
        {{ t('巡检告警池另有 {n} 条实例', { n: ins.total }) }}{{ t('（待处理 {p} · 红灯 {r}）', { p: ins.pending ?? '—', r: ins.byLevel?.['红灯'] || 0 }) }}{{ t('，由 cron 定时判异 / 预警 / 告警自动产出，按「确认 → 静默 / 派单 → 闭环」流转。') }}
      </span>
      <span class="topbar-spacer" style="flex:1"></span>
      <router-link class="btn btn-sm" to="/inspect/result">{{ t('打开巡检告警闭环') }}</router-link>
    </div>
    <div class="search-bar">
      <!-- 两个池一个视图：历史剧本（有根因穿透）/ 巡检实例（cron 产出的告警实例）/ 合并 -->
      <span style="color:var(--text-dim);font-size:var(--fs-body);align-self:center">{{ t('来源') }}</span>
      <button v-for="p in POOLS" :key="p.key" class="btn btn-sm" :class="{ 'is-on': pool === p.key }"
              @click="setPool(p.key)">{{ p.label }}</button>
      <span style="color:var(--text-dim);font-size:var(--fs-body);align-self:center">|</span>
      <button v-for="f in LEVELS" :key="f" class="btn btn-sm" :class="{ 'is-on': filter === f }"
              @click="filter = f">{{ tEnum('level', f) }}</button>
      <input v-model.trim="keyword" class="search-input"
             :placeholder="t('搜索工单号 / 点位 / 标题（如 RW001）')"
             @keyup.enter="load" />
      <button class="btn btn-sm btn-primary" @click="load" :disabled="loading">{{ t('common.query') }}</button>
      <button class="btn btn-sm" @click="clearKeyword" :disabled="loading || !keyword">{{ t('common.reset') }}</button>
      <span style="color:var(--text-dim);font-size:var(--fs-body);align-self:center">
        {{ t('共 {n} 起；带「⚠ 查看根因」红色按钮的可穿透到根因描述与追溯细节', { n: total }) }}</span>
    </div>
    <div class="alarm-item" v-for="a in list" :key="a.id + a.time"
         :class="{ 'is-red': a.level === '红灯', 'is-judge': a.level === '判异', 'is-warn': a.level === '预警' }">
      <span class="tag" :class="lvlTag(a.level)">{{ tEnum('level', a.level) }}</span>
      <div class="alarm-info">
        <div class="t">{{ a.title }}</div>
        <div class="m"><span>{{ a.id }}</span><span>{{ a.time }}</span><span>{{ t(a.source) }}</span><span>{{ t('状态：{v}', { v: tEnum('status', a.status) }) }}</span><span v-if="a.rw || a.action?.rw">{{ t('工单 {v}', { v: a.rw || a.action.rw }) }}</span></div>
      </div>
      <button v-if="a.rootCause" class="btn btn-alarm" @click="show(a)">⚠ {{ t('查看根因') }}</button>
      <span v-else class="tag tag-gray">{{ t('过程波动 · 无根因穿透') }}</span>
    </div>
    <div v-if="err" class="panel">
      <div class="panel-title">{{ t('报警数据加载失败') }}</div>
      <div style="color:var(--text-dim)">{{ err }}</div>
    </div>
    <div v-else-if="loading && !alarms.length" class="panel" style="color:var(--text-dim)">{{ t('报警数据加载中…') }}</div>
    <div v-else-if="!list.length" class="panel" style="color:var(--text-dim)">{{ t('当前筛选条件下无报警') }}</div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue';
import { getAlarms, getInspectStats } from '@/api';
import { pageMeta } from '@/api/http';
import { lvlTag } from '@/utils/format';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';

const { t } = useLocale();

const emit = defineEmits(['show-alarm']);

// 与后端 /alarm/list?pool= 对齐：mes=历史剧本（默认）/ inspect=例行巡检实例池 / all=合并
const POOLS = computed(() => [
  { key: 'mes', label: t('历史剧本') },
  { key: 'inspect', label: t('巡检实例') },
  { key: 'all', label: t('两池合并') },
]);

// 全部 / 红灯 / 判异 / 预警（筛选值仍是中文线上值，仅展示翻译）
const LEVELS = ['全部', '红灯', '判异', '预警'];

const alarms = ref([]);
const err = ref('');
const ins = ref({});
const pool = ref('mes');
const total = ref(0);
const loading = ref(false);
const filter = ref('全部');
const keyword = ref('');
const list = computed(() => (filter.value === '全部' ? alarms.value : alarms.value.filter((a) => a.level === filter.value)));

const show = (a) => emit('show-alarm', a);

async function load() {
  loading.value = true;
  err.value = '';
  try {
    // page_size 拉满：巡检池有 100+ 实例，默认 50 会把列表截断“看起来只有 50 条”
    const rows = await getAlarms({
      pool: pool.value,
      page_size: 200,
      ...(keyword.value ? { keyword: keyword.value } : {}),
    });
    const meta = pageMeta(rows);
    alarms.value = rows || [];
    total.value = meta?.total ?? (rows ? rows.length : 0);
  } catch (e) {
    alarms.value = [];
    total.value = 0;
    err.value = t('接口调用失败：') + (e.message || e);
  } finally {
    loading.value = false;
  }
}

function clearKeyword() {
  keyword.value = '';
  load();
}

function setPool(key) {
  if (pool.value === key) return;
  pool.value = key;
  load();
}

onMounted(() => {
  // 巡检计数取不到不影响主列表
  getInspectStats().then((s) => { ins.value = s || {}; }).catch(() => { ins.value = {}; });
  load();
});
</script>
