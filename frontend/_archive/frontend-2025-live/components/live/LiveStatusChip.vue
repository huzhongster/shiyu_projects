<template>
  <div class="lsc">
    <span class="lsc__dot" :class="dotClass" :title="dotTitle" />

    <span class="lsc__pair">
      <span class="lsc__k">{{ t('数据时刻') }}</span>
      <b class="lsc__v mono">{{ anchorAt }}</b>
    </span>

    <el-tooltip v-if="stale" placement="top" :content="staleTip">
      <span class="tag tag-yellow lsc__stale">{{ staleLabel }}</span>
    </el-tooltip>

    <el-tooltip placement="top" :content="tickTip">
      <span class="lsc__pair lsc__pair--tick">
        <span class="lsc__k">{{ t('第 {n} 次刷新', { n: tickCount }) }}</span>
      </span>
    </el-tooltip>

    <span v-if="lastOkLabel" class="lsc__pair lsc__pair--weak">
      <span class="lsc__k">{{ t('上次成功') }}</span>
      <span class="lsc__v">{{ lastOkLabel }}</span>
    </span>

    <span v-if="error" class="lsc__err" :title="errorText">{{ t('取数失败：') }}{{ errorText }}</span>

    <span class="lsc__spacer" />

    <el-select
      :model-value="Math.round(intervalMs / 1000)"
      size="small"
      class="lsc__sel"
      :disabled="paused"
      @update:model-value="(v) => $emit('interval', Number(v) * 1000)"
    >
      <el-option v-for="s in INTERVALS" :key="s" :label="t('{n} 秒', { n: s })" :value="s" />
    </el-select>

    <el-button size="small" @click="$emit('pause')">
      {{ paused ? t('继续') : t('暂停') }}
    </el-button>
    <el-button size="small" type="primary" :loading="loading" @click="$emit('refresh')">
      {{ t('刷新') }}
    </el-button>
  </div>
</template>

<script setup>
/**
 * 实时状态条：把「这份数据是什么时候的、刷了几次、还刷不刷」一次说清。
 *
 * 为什么一定要显示「第 N 次刷新」：本项目的演示库数据是冻结的，
 * `anchor.is_stale` 恒为 true、数字永远不变。用户唯一能看到的「还在工作」的
 * 证据就是这个计数在涨。只显示数据时刻会让页面看起来像挂了。
 */
import { computed } from 'vue';
import { useLocale } from '@/i18n';
import { INTERVALS } from '@/api/live';
import { fmtAge, fmtStamp, fmtHm } from '@/utils/liveFormat';

const props = defineProps({
  /** `/live/snapshot` 里的 `anchor` 段 */
  anchor: { type: Object, default: () => ({}) },
  tickCount: { type: Number, default: 0 },
  intervalMs: { type: Number, default: 5000 },
  paused: { type: Boolean, default: false },
  /** 最近一次失败的错误对象（成功后会被清空） */
  error: { type: [Object, Error], default: null },
  loading: { type: Boolean, default: false },
  /** 上次成功的时间（Date），用来判断是不是已经很久没成功过 */
  lastOkAt: { type: Date, default: null },
});

defineEmits(['refresh', 'interval', 'pause']);

const { t } = useLocale();

const anchorAt = computed(() => fmtStamp(props.anchor && props.anchor.at));
const stale = computed(() => Boolean(props.anchor && props.anchor.is_stale));
const staleLabel = computed(() => t('落后 {age}', { age: fmtAge(props.anchor && props.anchor.data_lag_seconds) }));
const staleTip = computed(() =>
  t(
    '业务数据比数据库时钟落后 {age}。锚点模式 auto 下窗口按「5 张表最新业务时间」对齐，所以数字是稳定的历史切片，不是故障。',
    { age: fmtAge(props.anchor && props.anchor.data_lag_seconds) }
  )
);

const tickTip = computed(() =>
  t('每次成功取数 +1。演示库的数据是冻结的，数字不会变，这个计数是唯一能证明还在轮询的证据。')
);

const dotClass = computed(() => {
  if (props.paused) return 'is-paused';
  if (props.error) return 'is-bad';
  return 'is-ok';
});

const dotTitle = computed(() => {
  if (props.paused) return t('已暂停轮询');
  if (props.error) return t('最近一次取数失败');
  return t('轮询中');
});

const errorText = computed(() => {
  const e = props.error;
  if (!e) return '';
  return e.message || String(e);
});

const lastOkLabel = computed(() => {
  const d = props.lastOkAt;
  if (!(d instanceof Date)) return '';
  return fmtHm(
    `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ` +
      `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:00`
  );
});
</script>

<style scoped>
.lsc {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  padding: 8px 12px;
  background: var(--c-bg-fill);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  font-size: 13px;
  color: var(--c-text-2);
}

.lsc__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: 0 0 auto;
  background: var(--c-success);
  box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.16);
}

.lsc__dot.is-bad {
  background: var(--c-danger);
  box-shadow: 0 0 0 3px rgba(234, 67, 53, 0.16);
}

.lsc__dot.is-paused {
  background: #9aa5b1;
  box-shadow: 0 0 0 3px rgba(154, 165, 177, 0.16);
}

.lsc__pair {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  min-width: 0;
}

.lsc__pair--tick .lsc__k {
  color: var(--c-text-1);
  font-variant-numeric: tabular-nums;
}

.lsc__pair--weak {
  opacity: 0.72;
}

.lsc__k {
  color: var(--c-text-2);
}

.lsc__v {
  color: var(--text-title);
  font-weight: 600;
}

.lsc__stale {
  cursor: help;
}

.lsc__err {
  max-width: 26rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--c-danger);
}

.lsc__spacer {
  flex: 1 1 auto;
}

.lsc__sel {
  width: 94px;
}
</style>
