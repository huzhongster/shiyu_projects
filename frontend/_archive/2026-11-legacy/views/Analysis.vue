<template>
  <div class="analysis-page">
    <!-- 全链路追溯 -->
    <div v-if="mode === 'trace'" class="panel">
      <div class="panel-title">{{ t('电池包 / 模组全链路追溯 SQL 包') }}</div>
      <div class="hx-form">
        <label class="hx-field">
          <span>{{ t('追溯对象') }}</span>
          <select v-model="traceKind" class="filter-select">
            <option value="pack">{{ t('电池包（Pack）') }}</option>
            <option value="module">{{ t('模组（Module）') }}</option>
          </select>
        </label>
        <label class="hx-field hx-field--grow">
          <span>{{ t('条码') }}</span>
          <input v-model="traceCode" class="search-input" :placeholder="t('扫入或输入条码，如 P20261123001')"
                 @keyup.enter="runTrace()" />
        </label>
        <button class="btn btn-primary" :disabled="!traceCode || loading" @click="runTrace()">
          {{ loading ? t('生成中…') : t('生成追溯 SQL 包') }}
        </button>
      </div>
      <div class="hx-caveat">
        {{ t('该接口只生成按顺序执行的 SELECT 包（主档 → 过站 → 工步 → 物料/模组绑定 → 测试 → 操作日志），不执行查询；要取真数据请把 SQL 粘到 SQL 工作台「只读执行」。') }}
      </div>
      <div v-if="error" class="hx-error">{{ error }}</div>
      <ResultBox v-if="result !== null" :value="result" />
    </div>

    <!-- OEE / 看板 / 接口健康 取数包 -->
    <div v-else-if="mode === 'oee'" class="panel">
      <div class="panel-title">{{ t('OEE / 节拍 / 瓶颈 取数包') }}</div>
      <div class="hx-form">
        <label class="hx-field">
          <span>{{ t('起始日期') }}</span>
          <input v-model="startTime" type="date" class="search-input" />
        </label>
        <label class="hx-field">
          <span>{{ t('结束日期') }}</span>
          <input v-model="endTime" type="date" class="search-input" />
        </label>
        <label class="hx-field">
          <span>{{ t('口径') }}</span>
          <select v-model="oeeScope" class="filter-select">
            <option value="oee">{{ t('OEE / 节拍 / 瓶颈') }}</option>
            <option value="dashboard">{{ t('看板 KPI') }}</option>
            <option value="integration">{{ t('接口集成健康') }}</option>
          </select>
        </label>
        <button class="btn btn-primary" :disabled="loading" @click="runOee()">
          {{ loading ? t('生成中…') : t('生成取数包') }}
        </button>
      </div>
      <div v-if="oeeScope === 'dashboard'" class="hx-form" style="margin-top:-4px">
        <label class="hx-field">
          <span>{{ t('业务域') }}</span>
          <select v-model="domain" class="filter-select">
            <option value="quality">{{ t('质量') }}</option>
            <option value="oee">{{ t('产能') }}</option>
            <option value="integration">{{ t('接口') }}</option>
            <option value="trace">{{ t('追溯') }}</option>
            <option value="print">{{ t('打印') }}</option>
          </select>
        </label>
      </div>
      <div v-if="error" class="hx-error">{{ error }}</div>
      <ResultBox v-if="result !== null" :value="result" />
    </div>

    <!-- 一次通过率 -->
    <div v-else-if="mode === 'fpy'" class="panel">
      <div class="panel-title">{{ t('一次通过率（FPY，首测事件口径）') }}</div>
      <div class="hx-form">
        <label class="hx-field">
          <span>{{ t('测试表') }}</span>
          <select v-model="fpyTable" class="filter-select">
            <option v-for="tb in FPY_TABLES" :key="tb" :value="tb">{{ tb }}</option>
          </select>
        </label>
        <label class="hx-field">
          <span>{{ t('起始日期') }}</span>
          <input v-model="startTime" type="date" class="search-input" />
        </label>
        <label class="hx-field">
          <span>{{ t('结束日期') }}</span>
          <input v-model="endTime" type="date" class="search-input" />
        </label>
        <button class="btn btn-primary" :disabled="loading" @click="runFpy()">
          {{ loading ? t('生成中…' ) : t('生成 FPY 查询') }}
        </button>
      </div>
      <div class="hx-caveat">
        {{ t('六张测试表结构兼容但测试目的不同（气密首检 ≠ 批量直通率），因此必须指定单表；一次通过率按电池包的首次测试事件计算，不能对全部事件直接求平均。') }}
      </div>
      <div v-if="error" class="hx-error">{{ error }}</div>
      <ResultBox v-if="result !== null" :value="result" />
    </div>

    <!-- 变更影响 / 迁移脚本 -->
    <div v-else-if="mode === 'ddl'" class="panel">
      <div class="panel-title">{{ t('列变更影响面与迁移脚本骨架') }}</div>
      <div class="hx-form">
        <label class="hx-field">
          <span>{{ t('表名') }}</span>
          <input v-model="ddlTable" class="search-input" :placeholder="t('如 Pack_BatteryScrew')" />
        </label>
        <label class="hx-field hx-field--grow">
          <span>{{ t('列名 / 变更描述') }}</span>
          <input v-model="ddlTarget" class="search-input" :placeholder="t('列名，如 StationNo')" />
        </label>
        <button class="btn" :disabled="!ddlTable || !ddlTarget || loading" @click="runImpact()">
          {{ t('评估影响面') }}
        </button>
      </div>
      <div class="hx-form">
        <label class="hx-field hx-field--grow">
          <span>{{ t('变更描述（生成迁移脚本）') }}</span>
          <input v-model="ddlChange" class="search-input"
                 :placeholder="t('如 add nullable column StationNo nvarchar(32)')" />
        </label>
        <button class="btn btn-primary" :disabled="!ddlTable || !ddlChange || loading" @click="runMigration()">
          {{ t('生成迁移脚本（仅供评审）') }}
        </button>
      </div>
      <div v-if="error" class="hx-error">{{ error }}</div>
      <ResultBox v-if="result !== null" :value="result" />
    </div>
  </div>
</template>

<script setup>
/**
 * 场景分析：四个「只生成 SQL / 代码骨架、不执行」的确定性接口。
 *
 * 对应后端：
 *   POST /api/v1/trace/pack | /trace/module
 *   GET  /api/v1/queries/oee | /queries/dashboard | /queries/integration
 *   POST /api/v1/quality/fpy
 *   POST /api/v1/ddl/impact | /ddl/migration
 */
import { ref, computed, watch, defineComponent, h } from 'vue';
import MarkdownView from '@/components/MarkdownView.vue';
import {
  tracePack, traceModule, getOeeQueries, getDashboardQueries, getIntegrationQueries,
  qualityFpy, ddlImpact, ddlMigration, FPY_TABLES,
} from '@/api/analysis';
import { useLocale } from '@/i18n';

/** 结果渲染：字符串（Markdown / SQL）走 MarkdownView，对象走格式化 JSON */
const ResultBox = defineComponent({
  name: 'ResultBox',
  props: { value: { type: [String, Object, Array, Number], default: null } },
  setup(props) {
    return () => {
      if (typeof props.value === 'string') {
        return h(MarkdownView, { text: props.value });
      }
      return h('pre', { class: 'hx-json mono' }, JSON.stringify(props.value, null, 2));
    };
  },
});

const props = defineProps({ sub: { type: String, default: 'trace' } });
const { t } = useLocale();
const mode = computed(() => (['trace', 'oee', 'fpy', 'ddl'].includes(props.sub) ? props.sub : 'trace'));

const loading = ref(false);
const error = ref('');
const result = ref(null);

// 表单状态（切换子页时保留，回归业务时会用到上次的输入）
const traceKind = ref('pack');
const traceCode = ref('');
const startTime = ref('');
const endTime = ref('');
const oeeScope = ref('oee');
const domain = ref('quality');
const fpyTable = ref(FPY_TABLES[0]);
const ddlTable = ref('');
const ddlTarget = ref('');
const ddlChange = ref('');

function reset() {
  result.value = null;
  error.value = '';
}

async function run(fn) {
  loading.value = true;
  reset();
  try {
    result.value = await fn();
  } catch (e) {
    error.value = e.message || String(e);
  } finally {
    loading.value = false;
  }
}

const range = () => ({ startTime: startTime.value, endTime: endTime.value });

const runTrace = () => run(() => (traceKind.value === 'module'
  ? traceModule(traceCode.value.trim())
  : tracePack(traceCode.value.trim())));

const runOee = () => run(async () => {
  if (oeeScope.value === 'dashboard') return getDashboardQueries(domain.value);
  if (oeeScope.value === 'integration') return getIntegrationQueries(range());
  return getOeeQueries(range());
});

const runFpy = () => run(() => qualityFpy({
  testTable: fpyTable.value,
  startTime: startTime.value,
  endTime: endTime.value,
}));

const runImpact = () => run(() => ddlImpact({ table: ddlTable.value.trim(), column: ddlTarget.value.trim() }));

const runMigration = () => run(() => ddlMigration({ table: ddlTable.value.trim(), change: ddlChange.value.trim() }));

watch(mode, reset);
</script>

<style scoped>
.hx-form { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; margin-bottom: 12px; }
.hx-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--c-text-2); }
.hx-field--grow { flex: 1; min-width: 220px; }
.hx-caveat {
  font-size: 12px; line-height: 20px; color: var(--c-text-2);
  background: var(--c-primary-050); border-left: 3px solid var(--c-primary);
  padding: 8px 12px; border-radius: var(--r-sm); margin-bottom: 12px;
}
.hx-error { color: var(--c-danger); font-size: 13px; padding: 8px 0; }
.hx-json {
  max-height: 520px; overflow: auto; background: #0f172a; color: #e2e8f0;
  padding: 12px; border-radius: var(--r-md); font-size: 12px; line-height: 18px;
}
</style>
