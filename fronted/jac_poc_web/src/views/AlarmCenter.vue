<template>
  <div>
    <div v-if="ins.total" class="panel mb14 alarm-pool-note">
      <span class="tag tag-blue">{{ t('例行化巡检') }}</span>
      <span>
        {{ t('巡检告警池另有 {n} 条实例', { n: ins.total }) }}{{ t('（待处理 {p} · 红灯 {r}）', { p: ins.pending ?? '—', r: ins.byLevel?.['红灯'] || 0 }) }}{{ t('，由 cron 定时判异 / 预警 / 告警自动产出，按「确认 → 静默 / 派单 → 闭环」流转。') }}
      </span>
      <router-link class="btn btn-sm" to="/inspect/result">{{ t('打开巡检告警闭环') }}</router-link>
    </div>

    <div class="panel">
      <div class="panel-title panel-title--bar">{{ t('报警中心') }}</div>
      <AppTabs :model-value="pool" :items="poolTabs" :aria-label="t('来源')" @update:model-value="setPool" />
      <FilterBar @submit="load">
        <label class="filter-field"><span>{{ t('等级') }}</span>
          <select v-model="filter" class="filter-select" @change="page = 1">
            <option v-for="f in LEVELS" :key="f" :value="f">{{ tEnum('level', f) }}</option>
          </select>
        </label>
        <label class="filter-field"><span>{{ t('common.search') }}</span>
          <input v-model.trim="keyword" class="search-input"
                 :placeholder="t('搜索工单号 / 点位 / 标题（如 RW001）')"
                 @keyup.enter="load" />
        </label>
        <template #actions>
          <button class="btn btn-sm btn-primary" type="submit" :disabled="loading">{{ t('common.query') }}</button>
          <button class="btn btn-sm" type="button" @click="resetFilters" :disabled="loading || (!keyword && filter === '全部')">{{ t('common.reset') }}</button>
          <span class="muted">{{ t('共 {n} 起；带「⚠ 查看根因」红色按钮的可穿透到根因描述与追溯细节', { n: list.length }) }}</span>
        </template>
      </FilterBar>

      <table class="tbl alarm-table">
        <thead>
          <tr>
            <th>{{ t('等级') }}</th>
            <th>{{ t('标题') }}</th>
            <th>{{ t('来源') }}</th>
            <th>{{ t('时间') }}</th>
            <th>{{ t('状态') }}</th>
            <th>{{ t('关联工单') }}</th>
            <th>{{ t('操作') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="a in pagedList" :key="a.id + a.time"
              class="alarm-item"
              :class="{ 'row-alarm': a.level === '红灯', 'row-warn': a.level === '预警' }">
            <td><span class="tag" :class="lvlTag(a.level)">{{ tEnum('level', a.level) }}</span></td>
            <td>
              <div class="alarm-title">{{ a.title }}</div>
              <div class="alarm-sub mono">{{ a.id }}</div>
            </td>
            <td>{{ t(a.source) }}</td>
            <td class="mono">{{ a.time }}</td>
            <td><span class="tag tag-gray">{{ tEnum('status', a.status) }}</span></td>
            <td class="mono">{{ a.rw || a.action?.rw || '—' }}</td>
            <td class="alarm-actions">
              <button v-if="a.rootCause" class="btn btn-sm btn-alarm" @click="show(a)">⚠ {{ t('查看根因') }}</button>
              <button v-else class="btn btn-sm" type="button" @click="show(a)">{{ t('查看详情') }}</button>
            </td>
          </tr>
          <tr v-if="!pagedList.length"><td colspan="7" class="muted">{{ t('当前筛选条件下无报警') }}</td></tr>
        </tbody>
      </table>

      <AppPager
        :page="page"
        :pages="pages"
        :total="list.length"
        :total-label="t('common.total', { n: list.length })"
        :aria-label="t('报警中心')"
        @change="page = $event"
      />
    </div>

    <div v-if="err" class="panel">
      <div class="panel-title">{{ t('报警数据加载失败') }}</div>
      <div class="muted">{{ err }}</div>
    </div>
    <div v-else-if="loading && !alarms.length" class="panel muted">{{ t('报警数据加载中…') }}</div>
    <div v-else-if="!list.length" class="panel muted">{{ t('当前筛选条件下无报警') }}</div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import { getAlarms, getInspectStats } from '@/api';
import { pageMeta } from '@/api/http';
import { lvlTag } from '@/utils/format';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';
import AppTabs from '@/components/ui/AppTabs.vue';
import AppPager from '@/components/ui/AppPager.vue';
import FilterBar from '@/components/ui/FilterBar.vue';

const { t } = useLocale();
const emit = defineEmits(['show-alarm']);

const POOLS = computed(() => [
  { key: 'mes', label: t('历史剧本') },
  { key: 'inspect', label: t('巡检实例') },
  { key: 'all', label: t('两池合并') },
]);
const poolTabs = computed(() => POOLS.value);
const LEVELS = ['全部', '红灯', '判异', '预警'];

const alarms = ref([]);
const err = ref('');
const ins = ref({});
const pool = ref('mes');
const total = ref(0);
const loading = ref(false);
const filter = ref('全部');
const keyword = ref('');
const page = ref(1);
const pageSize = 10;

const list = computed(() => (filter.value === '全部' ? alarms.value : alarms.value.filter((a) => a.level === filter.value)));
const pages = computed(() => Math.max(1, Math.ceil(list.value.length / pageSize)));
const pagedList = computed(() => list.value.slice((page.value - 1) * pageSize, page.value * pageSize));

const show = (a) => emit('show-alarm', a);

async function load() {
  loading.value = true;
  err.value = '';
  page.value = 1;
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

function resetFilters() {
  keyword.value = '';
  filter.value = '全部';
  load();
}

function setPool(key) {
  if (pool.value === key) return;
  pool.value = key;
  load();
}

onMounted(() => {
  getInspectStats().then((s) => { ins.value = s || {}; }).catch(() => { ins.value = {}; });
  load();
});
</script>

<style scoped>
.alarm-pool-note { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: var(--fs-body); line-height: var(--lh-body); }
.alarm-pool-note .btn { margin-left: auto; }
.alarm-title { font-size: var(--fs-body); line-height: var(--lh-body); color: var(--c-text-1); }
.alarm-sub { color: var(--c-text-3); font-size: var(--fs-aux); }
.alarm-table td { vertical-align: middle; }
.alarm-table .alarm-actions { white-space: nowrap; }
</style>
