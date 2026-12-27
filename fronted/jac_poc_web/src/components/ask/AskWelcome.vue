<template>
  <section class="ask-welcome">
    <!-- ── 一级：欢迎 + 热门问题 + 9 个场景卡片 ── -->
    <template v-if="!card">
      <div class="ask-welcome__hero">
        <span class="ask-welcome__logo">AI</span>
        <h2 class="ask-welcome__title">{{ heroTitle }}</h2>
        <p class="ask-welcome__desc">{{ brandText(heroDesc) }}</p>
        <ul v-if="caps.length" class="ask-welcome__caps">
          <li v-for="c in caps" :key="c" class="ask-welcome__cap">{{ brandText(c) }}</li>
        </ul>
      </div>

      <!-- 热门问题：由 /qa/suggestions 按当前数据实时生成，点一下只填输入框 -->
      <div v-if="hot.length" class="ask-welcome__hot">
        <div class="ask-welcome__hot-head">
          <span class="ask-welcome__hot-dot" aria-hidden="true"></span>
          <span class="ask-welcome__hot-title">{{ t('热门问题') }}</span>
          <span class="ask-welcome__hot-tip">{{ t('按当前数据实时生成') }}</span>
        </div>
        <div class="ask-welcome__hot-list">
          <button
            v-for="(q, i) in hot"
            :key="q.id || i"
            type="button"
            class="ask-welcome__hot-item"
            :disabled="disabled"
                        :title="brandText(q.text)"
            @click="pick(q.text)"
          >
            <span class="ask-welcome__hot-text">{{ brandText(q.text) }}</span>
            <span v-if="q.reason" class="ask-welcome__hot-reason">{{ brandText(q.reason) }}</span>
          </button>
        </div>
      </div>

      <div class="ask-welcome__grid">
        <button
          v-for="s in cards"
          :key="s.id"
          type="button"
          class="ask-welcome__card"
          :disabled="disabled"
          @click="open(s)"
        >
          <span class="ask-welcome__card-icon" aria-hidden="true">{{ s.icon }}</span>
          <span class="ask-welcome__card-title">{{ brandText(t(s.title)) }}</span>
          <span class="ask-welcome__card-desc">{{ brandText(t(s.desc)) }}</span>
          <span class="ask-welcome__card-more">
            {{ t('{n} 个常用问题', { n: s.questions.length }) }} <i aria-hidden="true">›</i>
          </span>
        </button>
      </div>
    </template>

    <!-- ── 二级：某个场景的 10 个常用问题 ── -->
    <div v-else class="ask-welcome__panel">
      <div class="ask-welcome__panel-head">
        <button type="button" class="ask-welcome__back" @click="close">
          <i aria-hidden="true">‹</i> {{ t('返回全部场景') }}
        </button>
        <div class="ask-welcome__panel-main">
          <div class="ask-welcome__panel-title">
            <span class="ask-welcome__card-icon" aria-hidden="true">{{ card.icon }}</span>
            {{ brandText(t(card.title)) }}
          </div>
          <div class="ask-welcome__panel-desc">{{ brandText(t(card.desc)) }}</div>
        </div>
        <div class="ask-welcome__panel-count">
          {{ t('{n} 条常用问题', { n: card.questions.length }) }}
        </div>
      </div>
      <ol class="ask-welcome__qlist">
        <li v-for="(q, i) in card.questions" :key="q">
          <button type="button" class="ask-welcome__q" :disabled="disabled" @click="pick(q)">
            <span class="ask-welcome__q-no">{{ i + 1 }}</span>
            <span class="ask-welcome__q-text">{{ brandText(q) }}</span>
          </button>
        </li>
      </ol>
    </div>
  </section>
</template>

<script setup>
/**
 * 欢迎区（对话为空时占满主体）。
 *
 * 两层结构：
 * - 一级：品牌头 + 「热门问题」（后端按当前数据实时算）+ 9 个场景卡片；
 * - 二级：点卡片进入该场景的 10 个常用问题列表，Esc 或「返回全部场景」退回。
 *
 * 交互约定：**点问题只填输入框，不直接发送**。用户经常要在问句里改个批次号
 * 再发，直接发送会让人不得不点停止再重打一遍。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';

import { getMeta, getQaHealth, getQaSuggests } from '@/api';
import { VISIBLE_GLOBAL_SUGGESTS, VISIBLE_SUGGESTS } from '@/config/askSuggests';
import { useLocale } from '@/i18n';
import { brandText } from '@/chat/presentation';

const props = defineProps({
  disabled: { type: Boolean, default: false },
  variant: { type: String, default: 'equipment' },
});
const emit = defineEmits(['pick']);

const { t } = useLocale();

const isGlobal = computed(() => props.variant === 'global');
const cards = computed(() => (isGlobal.value ? VISIBLE_GLOBAL_SUGGESTS : VISIBLE_SUGGESTS));
const heroTitle = computed(() => (
  isGlobal.value
    ? t('涂装质量与制造全链路智能问答')
    : t('涂装车间工艺质量智能问答')
));
const heroDesc = computed(() => (
  isGlobal.value
    ? t('覆盖统一质量数据底座、过程质量追溯、四维根因分析、质量智能质检赋能、供应商质量画像与风险预警、质量数据存证与追溯、设备预测性维护、协同整改闭环管理、例行巡检中心、本体知识库与全AI智能问答等业务场景。')
    : t('围绕十雨智能数据底座的设备时序：查测点、看趋势、做越限/抖动/野值/漂移检测，再做设备异常根因诊断。')
));
const card = ref(null);
const hot = ref([]);
const caps = ref([]);

/** 「{n} 张真实表」这类容量标签，取不到就整块不显示（不编数字） */
const hotCount = computed(() => hot.value.length);

function open(s) {
  card.value = s;
}

function close() {
  card.value = null;
}

function pick(text) {
  // 展示与输入框统一使用品牌化后的业务问法，不把底层引擎名带回对话。
  const q = brandText(String(text || '').trim());
  if (q) emit('pick', q);
}

/** Esc 退出一级（不影响其他快捷键；输入框里的 Esc 由 Composer 自己处理） */
function onKey(e) {
  if (e.key === 'Escape' && card.value) close();
}

watch(() => props.variant, () => {
  card.value = null;
});

async function loadHot() {
  try {
    const data = await getQaSuggests({ limit: 6 });
    const items = Array.isArray(data) ? data : (data && data.items) || [];
    hot.value = items.filter((q) => q && q.text).slice(0, 6);
  } catch {
    hot.value = []; // 推荐问句失败不打扰用户：静态卡片已经够用
  }
}

async function loadCaps() {
  const list = [];
  const [meta, health] = await Promise.allSettled([getMeta(), getQaHealth()]);
  if (meta.status === 'fulfilled' && meta.value) {
    const stores = meta.value.stores || {};
    const tables = stores.mysql && stores.mysql.tables;
    if (tables) list.push(t('{n} 张真实表', { n: tables }));
    const points = meta.value.points && meta.value.points.n;
    if (points) list.push(t('{n} 个工艺参数点', { n: points }));
    const skills = Array.isArray(meta.value.skills) ? meta.value.skills.length : 0;
    if (skills) list.push(t('{n} 个技能', { n: skills }));
  }
  if (health.status === 'fulfilled' && health.value) {
    const tools = health.value.tools;
    if (tools) list.push(t('{n} 个确定性工具', { n: tools }));
    const subs = health.value.subagents;
    if (subs) list.push(t('{n} 个子代理', { n: subs }));
    const model = health.value.llm && health.value.llm.model;
    if (model) list.push(model);
  }
  caps.value = list;
}

onMounted(() => {
  window.addEventListener('keydown', onKey);
  loadHot();
  loadCaps();
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey);
});

defineExpose({ close, hotCount });
</script>

<style scoped>
.ask-welcome {
  max-width: 1180px;
  margin: 0 auto;
  padding: 8px 12px 24px;
}

/* ---------- 品牌头 ---------- */
.ask-welcome__hero {
  padding: 24px 0 8px;
}
.ask-welcome__logo {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border-radius: var(--r-md);
  background: var(--c-brand);
  color: #fff;
  font-family: var(--font-num);
  font-size: var(--fs-md);
  font-weight: 700;
  letter-spacing: 0.5px;
}
.ask-welcome__title {
  margin-top: 14px;
  font-size: var(--fs-xl);
  font-weight: 400;
  line-height: 1.35;
  color: var(--c-text-1);
}
.ask-welcome__desc {
  max-width: 620px;
  margin-top: 8px;
  font-size: var(--fs-body);
  line-height: 1.7;
  color: var(--c-text-2);
}
.ask-welcome__caps {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 14px;
  list-style: none;
}
.ask-welcome__cap {
  padding: 2px 8px;
  border: 1px solid var(--c-line-strong);
  border-radius: 10px;
  background: var(--c-bg);
  color: var(--c-text-3);
  font-family: var(--font-num);
  font-size: var(--fs-sm);
}

/* ---------- 热门问题 ---------- */
.ask-welcome__hot {
  margin-top: 22px;
}
.ask-welcome__hot-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
}
.ask-welcome__hot-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--c-warning);
}
.ask-welcome__hot-title {
  font-size: var(--fs-sm);
  font-weight: 700;
  color: var(--c-text-1);
}
.ask-welcome__hot-tip {
  font-size: var(--fs-sm);
  color: var(--c-text-3);
}
.ask-welcome__hot-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.ask-welcome__hot-item {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  max-width: 100%;
  padding: 6px 12px;
  border: 1px solid var(--c-line-strong);
  border-radius: 16px;
  background: var(--c-bg);
  color: var(--c-text-2);
  font: inherit;
  font-size: var(--fs-sm);
  text-align: left;
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s, background 0.15s;
}
.ask-welcome__hot-item:hover:not(:disabled) {
  color: var(--c-primary);
  border-color: var(--c-primary-light);
  background: var(--c-primary-050);
}
.ask-welcome__hot-item:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.ask-welcome__hot-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 460px;
}
.ask-welcome__hot-reason {
  flex: 0 0 auto;
  padding: 0 6px;
  border-radius: 8px;
  background: var(--c-warning-bg);
  color: var(--c-warning);
  font-size: var(--fs-xs);
}

/* ---------- 场景卡片 ---------- */
.ask-welcome__grid {
  display: grid;
  /* 9 张场景卡固定 3×3；不再用 auto-fill，否则 1680/1366 会变成 4/4/1 */
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-top: 20px;
}
.ask-welcome__card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  min-height: 150px;
  padding: 14px 16px;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-lg);
  background: var(--c-bg);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s, transform 0.15s;
}
.ask-welcome__card:hover:not(:disabled) {
  border-color: var(--c-primary-light);
  box-shadow: 0 4px 14px rgba(17, 17, 17, 0.06);
  transform: translateY(-1px);
}
.ask-welcome__card:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.ask-welcome__card-icon {
  font-size: var(--fs-md);
  line-height: 1;
}
.ask-welcome__card-title {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
  font-size: var(--fs-body);
  font-weight: 700;
  color: var(--c-text-1);
}
.ask-welcome__card-desc {
  font-size: var(--fs-sm);
  line-height: 1.6;
  color: var(--c-text-2);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.ask-welcome__card-more {
  margin-top: auto;
  font-size: var(--fs-sm);
  color: var(--c-text-3);
}
.ask-welcome__card-more i {
  font-style: normal;
  margin-left: 2px;
}

/* 九宫格在窄屏降级，避免 3 列把文字压成不可读的窄条 */
@media (max-width: 1100px) {
  .ask-welcome__grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 560px) {
  .ask-welcome__grid { grid-template-columns: 1fr; }
}

/* ---------- 二级：问题列表 ---------- */
.ask-welcome__panel {
  padding-top: 18px;
}
.ask-welcome__panel-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--c-line);
}
.ask-welcome__back {
  flex: 0 0 auto;
  min-height: 28px;
  padding: 0 10px;
  border: 1px solid var(--c-line-strong);
  border-radius: 14px;
  background: var(--c-bg);
  color: var(--c-text-2);
  font: inherit;
  font-size: var(--fs-sm);
  cursor: pointer;
}
.ask-welcome__back:hover {
  color: var(--c-primary);
  border-color: var(--c-primary-light);
  background: var(--c-primary-050);
}
.ask-welcome__back i {
  font-style: normal;
  margin-right: 2px;
}
.ask-welcome__panel-main {
  flex: 1;
  min-width: 0;
}
.ask-welcome__panel-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-md);
  font-weight: 700;
  color: var(--c-text-1);
}
.ask-welcome__panel-desc {
  margin-top: 4px;
  font-size: var(--fs-sm);
  line-height: 1.6;
  color: var(--c-text-2);
}
.ask-welcome__panel-count {
  flex: 0 0 auto;
  font-size: var(--fs-sm);
  color: var(--c-text-3);
}
.ask-welcome__qlist {
  margin-top: 8px;
  list-style: none;
}
.ask-welcome__q {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  padding: 10px 8px;
  border: 0;
  border-bottom: 1px dashed var(--c-line);
  background: transparent;
  font: inherit;
  font-size: var(--fs-body);
  color: var(--c-text-1);
  text-align: left;
  cursor: pointer;
}
.ask-welcome__q:hover:not(:disabled) {
  background: var(--c-primary-050);
  color: var(--c-primary);
}
.ask-welcome__q:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.ask-welcome__q-no {
  flex: 0 0 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--c-bg-fill);
  color: var(--c-text-3);
  font-family: var(--font-num);
  font-size: var(--fs-sm);
  line-height: 20px;
  text-align: center;
}
.ask-welcome__q-text {
  flex: 1;
  min-width: 0;
  line-height: 1.6;
}
</style>
