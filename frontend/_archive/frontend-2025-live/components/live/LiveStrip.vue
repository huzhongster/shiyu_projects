<template>
  <button v-if="ready" type="button" class="ls" :title="tip" @click="go">
    <span class="ls__dot" :class="dotClass" />
    <span class="ls__label">{{ t('产线实时') }}</span>

    <span class="ls__pair">
      <i>{{ t('数据时刻') }}</i>
      <b class="mono">{{ anchorAt }}</b>
    </span>

    <span v-for="item in items" :key="item.key" class="ls__pair">
      <i>{{ item.label }}</i>
      <b>{{ item.value }}</b>
    </span>

    <span class="ls__pair ls__pair--weak">
      <i>{{ t('第 {n} 次刷新', { n: tickCount }) }}</i>
    </span>

    <span class="ls__more">{{ t('查看产线实时') }} →</span>
  </button>
</template>

<script setup>
/**
 * 总览页顶部的**实时带**（只取 `kpis`，10 秒一轮）。
 *
 * 三条刻意的设计：
 * 1. **自己取数，不影响父页面**：后端挂掉时这里整段消失，总览的其它内容照常
 *    显示 —— 总览的数据来自 60 秒缓存的看板接口，不该被实时通道拖下水；
 * 2. 只要 `kpis`，不要工位/设备/事件：这是首屏，多拉 20KB 不值；
 * 3. 没有成功过就整条不渲染（`ready` 为 false），避免在页头留一条空壳。
 */
import { computed } from 'vue';
import { useRouter } from 'vue-router';
import { useLocale } from '@/i18n';
import { useLivePoll } from '@/composables/useLivePoll';
import { getLiveSnapshot } from '@/api/live';
import { fmtRate, fmtStamp } from '@/utils/liveFormat';

const { t } = useLocale();
const router = useRouter();

const { data, error, tickCount, paused } = useLivePoll(
  // 带 devices 是为了让「在线设备」有数：服务端只在 parts 含 devices 时才统计设备。
  ({ signal }) => getLiveSnapshot({ parts: ['kpis', 'devices'], signal }),
  { intervalMs: 10000 }
);

const ready = computed(() => Boolean(data.value && data.value.kpis));
const kpis = computed(() => (data.value && data.value.kpis) || {});
const anchorAt = computed(() => fmtStamp(data.value && data.value.anchor && data.value.anchor.at));

const items = computed(() => {
  const d = kpis.value;
  return [
    { key: 'steps', label: t('工序'), value: d.steps == null ? '—' : d.steps },
    { key: 'ng', label: t('NG 率'), value: fmtRate(d.ng_rate) },
    { key: 'done', label: t('下线'), value: d.done_packs == null ? '—' : d.done_packs },
    { key: 'wip', label: t('在制'), value: d.wip_packs == null ? '—' : d.wip_packs },
    {
      key: 'dev',
      label: t('在线设备'),
      value: d.devices_total == null ? '—' : `${d.devices_online}/${d.devices_total}`,
    },
  ];
});

const dotClass = computed(() => (error.value ? 'is-bad' : paused.value ? 'is-paused' : 'is-ok'));

const tip = computed(() =>
  error.value
    ? t('实时通道取数失败（总览其它内容不受影响）：') + (error.value.message || '')
    : t('点击进入「产线实时」查看工位、设备与事件流。数据时刻取 5 张表最新业务时间的最大值。')
);

const go = () => router.push('/live');
</script>

<style scoped>
.ls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 16px;
  width: 100%;
  padding: 8px 12px;
  font: inherit;
  font-size: 13px;
  text-align: left;
  color: var(--c-text-2);
  background: var(--c-primary-050);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.ls:hover {
  border-color: var(--c-primary);
}

.ls__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: 0 0 auto;
  background: var(--c-success);
  box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.16);
}

.ls__dot.is-bad {
  background: var(--c-danger);
  box-shadow: 0 0 0 3px rgba(234, 67, 53, 0.16);
}

.ls__dot.is-paused {
  background: #9aa5b1;
  box-shadow: 0 0 0 3px rgba(154, 165, 177, 0.16);
}

.ls__label {
  font-weight: 600;
  color: var(--c-brand);
}

.ls__pair {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
}

.ls__pair i {
  font-style: normal;
  color: var(--c-text-3);
}

.ls__pair b {
  color: var(--text-title);
  font-variant-numeric: tabular-nums;
}

.ls__pair--weak {
  opacity: 0.7;
}

.ls__more {
  margin-left: auto;
  color: var(--c-primary);
  white-space: nowrap;
}
</style>
