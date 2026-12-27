<template>
  <FmeaWorkbench v-if="sub === 'fmea'" />
  <div v-else-if="K">
    <div class="panel mb14" v-if="sub === 'graph'">
      <div class="panel-title">{{ t('knowledge.graphTitle') }}</div>
      <div class="search-bar" style="margin-bottom:8px">
        <span class="tag tag-blue" v-for="(v, k) in K.stats" :key="k" style="min-height:30px">{{ k }} {{ v }}</span>
      </div>
      <div ref="graphEl" class="chart chart-lg" style="height:560px"></div>
    </div>
  </div>
  <div v-else-if="err" class="panel">
    <div class="panel-title">{{ t('知识库加载失败') }}</div>
    <div style="color:var(--text-dim)">{{ err }}</div>
  </div>
  <div v-else class="panel" style="color:var(--text-dim)">{{ t('知识库加载中…') }}</div>
</template>

<script setup>
import { ref, onMounted, watch, nextTick } from 'vue';
import { getKnowledge } from '@/api';
import { mountChart, CHART_TEXT, useChartCleanup } from '@/utils/chart';
import { useLocale } from '@/i18n';
import FmeaWorkbench from '@/components/fmea/FmeaWorkbench.vue';

const { t } = useLocale();

const props = defineProps({ sub: { type: String, default: 'graph' } });

const K = ref(null);
const err = ref('');
const graphEl = ref(null);
const chartRefs = { graph: null };

const catColor = {
  工序: '#52779E', 工位: '#1BA86E', 拧紧点: '#EB6100', 拧紧枪: '#CC000C',
  拧紧程序: '#52779E', 工艺参数: '#1BA86E', 失效模式: '#CC000C', 控制措施: '#EB6100',
};

function renderGraph() {
  if (props.sub !== 'graph' || !graphEl.value || chartRefs.graph) return;
  const d = K.value;
  chartRefs.graph = mountChart(graphEl.value, {
    backgroundColor: 'transparent', textStyle: CHART_TEXT,
    tooltip: {
      formatter: (p) => (p.dataType === 'node'
        ? `${p.data.categoryName || ''} · ${p.data.name}${p.data.rpn ? ` · RPN ${p.data.rpn}` : ''}`
        : (p.data.type || '')),
    },
    legend: { data: d.categories, textStyle: CHART_TEXT, top: 0 },
    series: [{
      type: 'graph', layout: 'force', roam: true, draggable: true,
      force: { repulsion: 260, edgeLength: [60, 140] },
      categories: d.categories.map((c) => ({ name: c, itemStyle: { color: catColor[c] } })),
      label: { show: true, color: '#111111', fontSize: 12, position: 'right' },
      edgeSymbol: ['none', 'arrow'], edgeSymbolSize: 6,
      lineStyle: { color: 'rgba(82,119,158,0.35)', width: 1, curveness: 0.08 },
      emphasis: { focus: 'adjacency', lineStyle: { color: '#52779E', width: 2 } },
      labelLayout: { hideOverlap: true },
      data: d.nodes.map((n) => ({
        id: n.id, name: n.name, symbolSize: n.symbolSize,
        category: Math.max(0, d.categories.indexOf(n.category)),
        categoryName: n.category,
        dim: n.dim, rpn: n.rpn,
        label: n.category === '控制措施' ? { show: false } : undefined,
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
  if (props.sub === 'fmea') return;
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
