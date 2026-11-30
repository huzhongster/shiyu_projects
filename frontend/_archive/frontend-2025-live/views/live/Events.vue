<template>
  <div class="lv-ev">
    <div class="lv-toolbar">
      <el-radio-group v-model="kind" size="small">
        <el-radio-button value="all">{{ t('全部') }}（{{ all.length }}）</el-radio-button>
        <el-radio-button value="process">{{ t('工序') }}（{{ counts.process }}）</el-radio-button>
        <el-radio-button value="ng">{{ t('NG') }}（{{ counts.ng }}）</el-radio-button>
        <el-radio-button value="call">{{ t('呼叫') }}（{{ counts.call }}）</el-radio-button>
      </el-radio-group>

      <el-input v-model="keyword" class="lv-toolbar__search" :placeholder="t('搜索工位 / 电池包 / 呼叫人')" clearable />

      <span class="lv-toolbar__hit">{{ t('命中 {n} / {total}', { n: rows.length, total: all.length }) }}</span>
      <el-button text @click="reset">{{ t('重置') }}</el-button>
    </div>

    <section class="panel">
      <div class="panel-title">
        {{ t('事件流') }}
        <span class="lv-sub">{{ t('工序完成与按键呼叫合并按时间倒序；最多取最近 60 条') }}</span>
      </div>
      <LiveEventFeed :events="rows" :limit="rows.length" :loading="loading" />
    </section>

    <p class="lv-foot">
      {{
        t('口径：工序取顶层已完成记录（StepLevel=0、Status=2、Result≠3）；呼叫取 Pack_ButtonCallRecord 的 CallType；NG 是工序行里 Result=2 的那些，不是独立事件。')
      }}
    </p>
  </div>
</template>

<script setup>
/**
 * 事件流：把工序完成和按键呼叫放在同一条时间线上。
 *
 * 「NG」这个筛选是个**视图过滤**（`kind=process && result===2`），不是后端的
 * 第三种事件类型 —— 后端只有 `process` / `call` 两种 kind。
 */
import { computed, ref } from 'vue';
import { useLocale } from '@/i18n';
import LiveEventFeed from '@/components/live/LiveEventFeed.vue';

const props = defineProps({
  snapshot: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  windowMin: { type: Number, default: 1440 },
});

const { t } = useLocale();

const kind = ref('all');
const keyword = ref('');

const all = computed(() => (props.snapshot && props.snapshot.events) || []);

const isNg = (row) => row.kind === 'process' && row.result === 2;

const counts = computed(() => {
  const out = { process: 0, ng: 0, call: 0 };
  for (const row of all.value) {
    if (row.kind === 'call') out.call += 1;
    else {
      out.process += 1;
      if (isNg(row)) out.ng += 1;
    }
  }
  return out;
});

const rows = computed(() => {
  const kw = keyword.value.trim().toUpperCase();
  return all.value.filter((row) => {
    if (kind.value === 'call' && row.kind !== 'call') return false;
    if (kind.value === 'process' && row.kind !== 'process') return false;
    if (kind.value === 'ng' && !isNg(row)) return false;
    if (!kw) return true;
    const hay = [row.station, row.pack, row.caller, row.code, row.name]
      .filter(Boolean)
      .join(' ')
      .toUpperCase();
    return hay.includes(kw);
  });
});

const reset = () => {
  kind.value = 'all';
  keyword.value = '';
};
</script>

<style scoped>
.lv-ev {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.lv-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  padding: 10px 12px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.lv-toolbar__search {
  width: 20rem;
  max-width: 100%;
}

.lv-toolbar__hit {
  font-size: 12px;
  color: var(--c-text-2);
}

.lv-sub {
  margin-left: 8px;
  font-size: 12px;
  font-weight: 400;
  color: var(--c-text-3);
}

.lv-foot {
  margin: 0;
  padding: 10px 12px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--c-text-2);
  background: var(--c-bg-fill);
  border-radius: var(--r-md);
}
</style>
