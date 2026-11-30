<template>
  <div class="up">
    <div v-if="err" class="up__err">{{ err }}</div>

    <section class="up__card">
      <div class="up__title">{{ tr('计费规则', 'Billing rules') }}</div>
      <div class="up__prose">
        <p>
          {{ tr('每次模型调用按 token 计量：输入 token 与输出 token 分别计价，缓存命中的输入 token 按折扣单价计。', 'Each model call is metered by tokens: prompt and completion tokens are priced separately, and cache-hit prompt tokens use a discounted rate.') }}
        </p>
        <p>
          {{ tr('单价单位为「元 / 百万 token」，取自 conf/usage_pricing.json；未在表中的模型回落到默认单价。', 'Rates are in CNY per million tokens, read from conf/usage_pricing.json; models absent from the table fall back to the default rate.') }}
        </p>
        <p>
          {{ tr('页面上的费用是「按当前价格表估算」，不是账单口径；改价只影响之后产生的记录，不回溯历史。', 'Costs shown here are estimates under the current price table, not invoices. Price changes apply only to new records, never retroactively.') }}
        </p>
      </div>
      <div v-if="note" class="up__note">{{ note }}</div>
    </section>

    <section class="up__card">
      <div class="up__title">{{ tr('模型单价表', 'Model prices') }}</div>
      <div class="up__sub">
        {{ tr('计量单位：', 'Unit:') }}{{ unitLabel }} · {{ tr('币种：', 'Currency:') }}{{ currency }}
      </div>
      <div v-if="!configured" class="up__warn">
        {{ tr('conf/usage_pricing.json 里的单价还是空的：填上每百万 token 的输入/输出单价后，本页与用量概览的费用才有意义。当前费用统一按 0 计，不做猜测。', 'Unit prices in conf/usage_pricing.json are still empty. Fill in the per-million-token input/output prices to make costs meaningful; until then all costs are shown as 0 rather than guessed.') }}
      </div>
      <el-table v-else :data="rows" size="small" border stripe :empty-text="tr('暂无数据', 'No data')" max-height="420">
        <el-table-column :label="tr('模型', 'Model')" min-width="220">
          <template #default="{ row }">
            <span class="up__model">{{ row.model }}</span>
            <el-tag v-if="row.is_default" size="small" type="info" effect="plain" class="up__tag">
              {{ tr('默认', 'default') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="tr('输入', 'Input')" align="right" min-width="120">
          <template #default="{ row }">{{ rate(row.input) }}</template>
        </el-table-column>
        <el-table-column :label="tr('输出', 'Output')" align="right" min-width="120">
          <template #default="{ row }">{{ rate(row.output) }}</template>
        </el-table-column>
        <el-table-column :label="tr('缓存命中', 'Cache hit')" align="right" min-width="120">
          <template #default="{ row }">{{ rate(row.cache_hit) }}</template>
        </el-table-column>
      </el-table>
    </section>
  </div>
</template>

<script setup>
/**
 * 计费规则（长城「Agent 用量 / 计费规则」）。
 *
 * 「按当前价格表估算，不是账单」这句必须留着 —— 人效/用量两类数字都是估算，
 * 少了这句就会被当成财务口径。
 */
import { computed, onMounted, ref } from 'vue';
import { getUsagePricing } from '@/api/usageV2';
import { tr } from '@/i18n/translate';

const err = ref('');
const currency = ref('CNY');
const unit = ref('per_1m_tokens');
const models = ref([]);
const defaultRates = ref({});
const note = ref('');
const configured = ref(true);

const rows = computed(() => {
  const list = [...models.value];
  const hasDefault = list.some((row) => row.is_default);
  if (!hasDefault && defaultRates.value) {
    list.push({ model: tr('其他（默认）', 'Others (default)'), is_default: true, ...defaultRates.value });
  }
  return list;
});

const unitLabel = computed(() =>
  unit.value === 'per_1m_tokens'
    ? tr('元 / 百万 token', 'CNY per 1M tokens')
    : unit.value
);

function rate(value) {
  return `${Number(value || 0).toFixed(2)}`;
}

async function load() {
  err.value = '';
  try {
    const body = await getUsagePricing();
    const data = body.data || {};
    currency.value = data.currency || 'CNY';
    unit.value = data.unit || 'per_1m_tokens';
    models.value = Array.isArray(data.models) ? data.models : [];
    defaultRates.value = data.default || {};
    note.value = data.note || '';
    configured.value = data.configured !== false;
  } catch (error) {
    err.value = error?.message || tr('获取数据失败', 'Failed to load data');
  }
}

onMounted(load);

defineExpose({ refresh: load });
</script>

<style scoped>
.up__err {
  margin-bottom: 12px;
  padding: 8px 12px;
  background: var(--c-danger-bg);
  border: 1px solid #F3B5AF;
  border-radius: var(--r-md);
  color: var(--c-danger);
  font-size: 13px;
}

.up__card {
  padding: 14px 16px 16px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.up__card + .up__card {
  margin-top: 12px;
}

.up__title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-title);
}

.up__sub {
  margin: 4px 0 10px;
  font-size: 12px;
  color: var(--c-text-2);
}

.up__prose {
  margin-top: 8px;
  font-size: 13px;
  line-height: 1.75;
  color: var(--c-text-1);
}

.up__prose p {
  margin: 0 0 6px;
}

.up__note {
  margin-top: 8px;
  padding: 8px 12px;
  background: var(--c-primary-050);
  border: 1px dashed var(--c-primary-light);
  border-radius: var(--r-md);
  font-size: 12px;
  color: var(--c-text-2);
}

/* 口径提示配色与人效页的「口径说明」保持一致：琥珀底 + 左侧色条。 */
.up__warn {
  padding: 10px 12px;
  background: #fffaf1;
  border-left: 3px solid #d48a17;
  border-radius: 4px;
  font-size: 12px;
  line-height: 1.7;
  color: #775019;
}

.up__model {
  font-family: 'JetBrains Mono', 'SFMono-Regular', Consolas, monospace;
  font-size: 12px;
}

.up__tag {
  margin-left: 8px;
}
</style>
