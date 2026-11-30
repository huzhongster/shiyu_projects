<template>
  <div v-if="K">
    <div class="panel mb14" v-if="sub === 'graph'">
      <div class="panel-title">{{ t('结构化本体知识图谱（物料-供应商-批次-车辆-失效模式，可拖拽缩放）') }}</div>
      <div class="search-bar" style="margin-bottom:8px">
        <span class="tag tag-blue" v-for="(v, k) in K.stats" :key="k" style="min-height:30px">{{ t('{k}节点 {v}', { k, v }) }}</span>
      </div>
      <div ref="graphEl" class="chart chart-lg" style="height:560px"></div>
    </div>
    <div class="panel" v-if="sub === 'fmea'">
      <div class="panel-title">{{ t('失效模式库 / 失效原因库 / 失效影响库（PFMEA 本体知识库）') }}</div>
      <table class="tbl">
        <thead><tr><th>ID</th><th>{{ t('工序') }}</th><th>{{ t('失效模式') }}</th><th>{{ t('失效原因') }}</th><th>{{ t('失效后果') }}</th><th>{{ t('维度') }}</th><th>RPN</th><th>{{ t('检测方法') }}</th><th>{{ t('控制措施') }}</th></tr></thead>
        <tbody>
          <tr v-for="f in fmeaSorted" :key="f.id" :class="{ 'row-alarm': f.rpn >= 200 }">
            <td>{{ f.id }}</td><td>{{ f.process }}</td><td>{{ f.mode }}</td>
            <td style="max-width:220px">{{ f.cause }}</td>
            <td style="max-width:200px">{{ f.effect }}</td>
            <td><span class="tag" :class="dimTag(f.dim)">{{ tEnum('dim', f.dim) }}</span></td>
            <td style="font-family:var(--font-num);font-weight:700">{{ f.rpn }}</td>
            <td style="max-width:180px;font-size:var(--fs-sm)">{{ f.detect }}</td>
            <td style="max-width:200px;font-size:var(--fs-sm)">{{ f.control }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
  <div v-else-if="err" class="panel">
    <div class="panel-title">{{ t('知识库加载失败') }}</div>
    <div style="color:var(--text-dim)">{{ err }}</div>
  </div>
  <div v-else class="panel" style="color:var(--text-dim)">{{ t('知识库加载中…') }}</div>
</template>

<script setup>
import { ref, computed, onMounted, watch, nextTick } from 'vue';
import { getKnowledge } from '@/api';
import { dimTag } from '@/utils/format';
import { mountChart, CHART_TEXT, useChartCleanup } from '@/utils/chart';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';

const { t } = useLocale();

const props = defineProps({ sub: { type: String, default: 'graph' } });

const K = ref(null);
const err = ref('');
const graphEl = ref(null);
const chartRefs = { graph: null };

const catColor = {
  供应商: '#EB6100', 批次: '#CC000C', 物料: '#478FDC', 失效模式: '#7BA7DA',
  设备: '#1BA86E', 工位: '#2380FC', 点位: '#35A2FC',
};

const fmeaSorted = computed(() => [...K.value.fmea].sort((a, b) => b.rpn - a.rpn));

function renderGraph() {
  if (props.sub !== 'graph' || !graphEl.value || chartRefs.graph) return;
  const d = K.value;
  chartRefs.graph = mountChart(graphEl.value, {
    backgroundColor: 'transparent', textStyle: CHART_TEXT,
    tooltip: {},
    legend: { data: d.categories, textStyle: CHART_TEXT, top: 0 },
    series: [{
      type: 'graph', layout: 'force', roam: true, draggable: true,
      force: { repulsion: 220, edgeLength: [50, 120] },
      categories: d.categories.map((c) => ({ name: c, itemStyle: { color: catColor[c] } })),
      label: { show: true, color: '#111111', fontSize: 11, position: 'right' },
      edgeSymbol: ['none', 'arrow'], edgeSymbolSize: 6,
      lineStyle: { color: 'rgba(71,143,220,0.35)', width: 1, curveness: 0.08 },
      emphasis: { focus: 'adjacency', lineStyle: { color: '#478FDC', width: 2 } },
      data: d.nodes.map((n) => ({
        id: n.id, name: n.name, symbolSize: n.symbolSize,
        category: Math.max(0, d.categories.indexOf(n.category)),
      })),
      links: d.links,
    }],
  });
}

useChartCleanup({ get value() { return chartRefs.graph; } });

watch(() => props.sub, async () => {
  if (chartRefs.graph) { chartRefs.graph.dispose(); chartRefs.graph = null; }
  await nextTick();
  renderGraph();
});

onMounted(async () => {
  try {
    K.value = await getKnowledge();
    await nextTick();
    renderGraph();
  } catch (e) {
    K.value = null;
    err.value = '接口调用失败：' + (e.message || e);
  }
});
</script>
