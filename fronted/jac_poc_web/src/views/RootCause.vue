<template>
  <div v-if="knowledge">
    <template v-if="sub === 'suggest'">
      <div class="panel"><div class="panel-title">{{ t('智能分析报告与决策建议输出') }}</div>
        <div class="desc-box" style="white-space:pre-wrap;line-height:1.9">{{ suggestion }}</div></div>
    </template>
    <template v-else>
      <div class="grid grid-4 mb14">
        <div class="panel kpi-card" v-for="d in dimStat" :key="d.key">
          <div class="kpi-label">{{ d.icon }} {{ tEnum('dim', d.key) }}</div>
          <div class="kpi-value" style="font-size:var(--fs-xl)">{{ d.cnt }}<span class="unit">{{ t('类失效模式') }}</span></div>
          <div class="kpi-foot">{{ d.desc }}</div>
          <div class="kpi-foot">{{ t('最高 RPN：') }}<b style="color:var(--warn)">{{ d.maxRpn }}</b></div>
          <button class="btn btn-alarm btn-sm" style="margin-top:12px" @click="emitShow(alarmOfDim(d.key))">⚠ {{ t('查看典型案例根因') }}</button>
        </div>
      </div>
      <div class="panel">
        <div class="panel-title">{{ t('失效模式库（PFMEA 本体，按 RPN 排序）') }}</div>
        <table class="tbl">
          <thead><tr><th>ID</th><th>{{ t('工序') }}</th><th>{{ t('失效模式') }}</th><th>{{ t('失效原因') }}</th><th>{{ t('维度') }}</th><th>S/O/D</th><th>RPN</th><th>{{ t('历史频次') }}</th></tr></thead>
          <tbody>
            <tr v-for="f in fmeaSorted" :key="f.id" :class="{ 'row-alarm': f.rpn >= 200 }">
              <td>{{ f.id }}</td><td>{{ f.process }}</td><td>{{ f.mode }}</td>
              <td style="max-width:260px">{{ f.cause }}</td>
              <td><span class="tag" :class="dimTag(f.dim)">{{ tEnum('dim', f.dim) }}</span></td>
              <td style="font-family:var(--font-num)">{{ f.s }}/{{ f.o }}/{{ f.d }}</td>
              <td style="font-family:var(--font-num);font-weight:700" :style="{ color: f.rpn >= 200 ? 'var(--alarm)' : 'inherit' }">{{ f.rpn }}</td>
              <td>{{ f.freq }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
  <div v-else-if="err" class="panel">
    <div class="panel-title">{{ t('根因分析数据加载失败') }}</div>
    <div style="color:var(--text-dim)">{{ err }}</div>
  </div>
  <div v-else class="panel" style="color:var(--text-dim)">{{ t('根因分析数据加载中…') }}</div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue';
import { getKnowledge, getAlarms } from '@/api';
import { dimTag } from '@/utils/format';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';

const { t } = useLocale();

const props = defineProps({ sub: { type: String, default: 'engine' } });
const emit = defineEmits(['show-alarm']);

const DIMS = computed(() => [
  { key: '参数层', icon: '∿', desc: t('工艺参数 / 来料参数偏离窗口：摩擦系数、标定值、程序目标值') },
  { key: '硬件层', icon: '✦', desc: t('设备硬件磨损退化：套筒、轴承、电极帽等易损件') },
  { key: '工况层', icon: '▣', desc: t('装配工况与环境：尺寸链偏差、间隙、温湿度波动') },
  { key: '运维层', icon: '✎', desc: t('人员操作与流程执行：拧紧顺序、批次切换清线、培训状态') },
]);

const knowledge = ref(null);
const err = ref('');
const alarms = ref([]);

const fmeaSorted = computed(() => [...knowledge.value.fmea].sort((a, b) => b.rpn - a.rpn));
const dimStat = computed(() => {
  const fm = knowledge.value.fmea;
  return DIMS.value.map((d) => ({
    ...d,
    cnt: fm.filter((f) => f.dim === d.key).length,
    maxRpn: Math.max(0, ...fm.filter((f) => f.dim === d.key).map((f) => f.rpn)),
  }));
});
/** 典型案例：取该维度下带根因的业务报警（维度来自真实数据的 rootCause.dim） */
const alarmOfDim = (dim) =>
  alarms.value.find((a) => a.rootCause && a.rootCause.dim === dim);

const suggestion = computed(() => {
  const fm = knowledge.value.fmea || [];
  const story = alarms.value.filter((a) => a.rootCause);
  let out = t('【四维根因分析报告与决策建议】') + '\n\n';
  out += t('■ 口径：失效模式库 {a} 条（RPN ≥ 200 共 {b} 条），带根因结论的报警 {c} 起。', {
    a: fm.length,
    b: fm.filter((f) => f.rpn >= 200).length,
    c: story.length,
  }) + '\n\n';
  ['参数层', '硬件层', '工况层', '运维层'].forEach((dim) => {
    const rows = fm.filter((f) => f.dim === dim).sort((a, b) => b.rpn - a.rpn);
    const cases = story.filter((a) => a.rootCause.dim === dim);
    out += '■ ' + tEnum('dim', dim) + t('：失效模式 {n} 条', { n: rows.length }) +
      (rows.length ? t('，RPN 最高 {rpn}（{id} {mode}，原因：{cause}）', {
        rpn: rows[0].rpn, id: rows[0].id, mode: rows[0].mode, cause: rows[0].cause,
      }) : '') + '。\n';
    out += cases.length
      ? cases.map((a) => '  · ' + (a.time || '').slice(5, 16) + ' ' + a.point + ' ' +
          a.title + t(' —— 根因：{cause}（置信度 {c}）', { cause: a.rootCause.cause, c: a.rootCause.certainty })).join('\n') + '\n'
      : '  · ' + t('本期无已确认案例，保持监控。') + '\n';
    out += '\n';
  });
  const top = fmeaSorted.value.slice(0, 3).map((f) => f.id + ' ' + f.mode + '（RPN=' + f.rpn + '）').join('、');
  out += t('■ 优先改进顺序（按 RPN）：{top}。建议先处理参数层高 RPN 项（收紧来料特性窗口），再按硬件层易损件寿命台账推进预防性更换。', { top });
  return out;
});

const emitShow = (a) => a && emit('show-alarm', a);

onMounted(async () => {
  try {
    [knowledge.value, alarms.value] = await Promise.all([getKnowledge(), getAlarms()]);
  } catch (e) {
    knowledge.value = null;
    err.value = t('接口调用失败：') + (e.message || e);
  }
});
</script>
