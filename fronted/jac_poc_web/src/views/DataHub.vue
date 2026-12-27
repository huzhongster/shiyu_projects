<template>
  <div>
    <div v-if="err" class="panel">
      <div class="panel-title">{{ t('质量数据底座指标加载失败') }}</div>
      <div style="color:var(--text-dim)">{{ err }}</div>
    </div>
    <template v-else-if="D">
      <template v-if="sub === 'ingest'">
        <div class="grid grid-3 mb14">
          <div class="panel kpi-card" v-for="c in storeCards" :key="c.name">
            <div class="kpi-label">{{ c.name }}</div>
            <div class="kpi-value" style="font-size:var(--fs-lg)">{{ c.value }}</div>
            <div class="kpi-foot">{{ c.foot }}</div>
          </div>
        </div>
        <div class="panel mb14">
          <div class="panel-title panel-title--bar">
            {{ t('多源数据接入监控') }}
            <button class="btn btn-sm" type="button" style="margin-left:auto" @click="openFoundation">
              {{ t('查看数据底座（时序点位明细）→') }}
            </button>
          </div>
          <table class="tbl">
            <thead><tr><th>{{ t('数据来源') }}</th><th>{{ t('数据类型') }}</th><th>{{ t('目标存储') }}</th><th>{{ t('接入规模') }}</th><th>{{ t('状态') }}</th></tr></thead>
            <tbody><tr v-for="r in D.rows" :key="r.src">
              <td>{{ t(r.src) }}</td><td>{{ t(r.type) }}</td><td>{{ t(r.target) }}</td>
              <td style="font-family:var(--font-num)">{{ r.cnt }}</td>
              <td><span class="tag" :class="r.status === '已接入' ? 'tag-green' : 'tag-yellow'">{{ tEnum('status', r.status) }}</span></td>
            </tr></tbody>
          </table>
        </div>
      </template>

      <div class="panel mb14" v-if="sub === 'govern'">
        <div class="panel-title panel-title--bar">{{ t('数据治理与质量校验') }}</div>
        <div class="search-bar">
          <span class="tag" :class="D.pass ? 'tag-green' : 'tag-red'" style="min-height:30px">
            {{ D.pass ? t('全部校验通过') : t('存在未通过项') }}</span>
          <span class="tag tag-blue" style="min-height:30px">{{ t('通过 {a} / {b} 项', { a: D.passed, b: D.total }) }}</span>
        </div>
        <table class="tbl">
          <thead><tr><th>{{ t('校验项') }}</th><th>{{ t('校验规则') }}</th><th>{{ t('校验结果') }}</th><th>{{ t('判定') }}</th></tr></thead>
          <tbody><tr v-for="r in D.rows" :key="r.item" :class="{ 'row-alarm': !r.pass }">
            <td>{{ t(r.item) }}</td><td>{{ t(r.rule) }}</td><td>{{ t(r.result) }}</td>
            <td><span class="tag" :class="r.pass ? 'tag-green' : 'tag-red'">{{ r.pass ? t('通过') : t('未通过') }}</span></td>
          </tr></tbody>
        </table>
      </div>

      <div class="panel" v-if="sub === 'service'">
        <div class="panel-title panel-title--bar">{{ t('能力服务输出（标准化数据服务接口）') }}</div>
        <table class="tbl">
          <thead><tr><th>{{ t('服务接口') }}</th><th>{{ t('模块') }}</th><th>{{ t('说明') }}</th><th>{{ t('调用量') }}</th></tr></thead>
          <tbody><tr v-for="r in D.rows" :key="r.api">
            <td style="font-family:var(--font-num);color:var(--accent)">{{ r.api }}</td>
            <td>{{ r.module }}</td><td>{{ r.desc }}</td>
            <td style="font-family:var(--font-num)">{{ D.callsTracked ? r.call : '—' }}</td>
          </tr></tbody>
        </table>
        <div style="color:var(--text-dim);font-size:var(--fs-sm);margin-top:8px">{{ t(D.note) }}</div>
      </div>
    </template>
    <div v-else class="panel" style="color:var(--text-dim)">{{ t('质量数据底座指标加载中…') }}</div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted } from 'vue';
import { useRouter } from 'vue-router';
import { getDataHub } from '@/api';
import { fmtNum } from '@/utils/format';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';

const { t } = useLocale();

const props = defineProps({ sub: { type: String, default: 'ingest' } });
const router = useRouter();

/** 跳转到数据底座（已迁到“设备预测性维护 → 数据底座”） */
function openFoundation() {
  router.push('/maintenance/foundation');
}

const D = ref(null);
const err = ref('');

const storeCards = computed(() => {
  const s = D.value.stores || {};
  const my = s.mysql || {}, td = s.tdengine || {}, neo = s.neo4j || {};
  const sup = td.supertables ? Object.keys(td.supertables).length : 0;
  const labels = neo.labels ? Object.keys(neo.labels).length : 0;
  return [
    { name: t('GaussDB 高斯数据库'), value: t('{v} 行', { v: fmtNum(my.rows) }), foot: t('{n} 张表', { n: my.tables || 0 }) },
    { name: t('TDengine 时序库'), value: t('{v} 点', { v: fmtNum(td.readings) }), foot: t('{n} 张超级表', { n: sup }) },
    { name: t('Neo4j 本体图谱'), value: t('{v} 节点', { v: fmtNum(neo.nodes) }), foot: t('{n} 类标签', { n: labels }) },
  ];
});

async function load() {
  D.value = null;
  err.value = '';
  try {
    D.value = await getDataHub(props.sub);
  } catch (e) {
    err.value = t('接口调用失败：') + (e.message || e);
  }
}

watch(() => props.sub, load);
onMounted(load);
</script>
