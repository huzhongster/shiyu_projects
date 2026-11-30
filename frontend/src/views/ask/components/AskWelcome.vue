<template>
  <div class="ask-welcome">
    <div v-if="!active" class="ask-welcome__hero">
      <span class="ask-welcome__logo">AI</span>
      <h2 class="ask-welcome__title">{{ t('AI智能驾驶舱') }}</h2>
      <p class="ask-welcome__desc">
        {{ t('用自然语言问峰梅 MES：全链路追溯、OEE 口径、一次通过率、CPK 过程能力、NG 根因、涂胶焊接参数、工单物料、接口健康、数据质量。答案里的表名列名都来自真实字典核实，不猜。') }}
      </p>
      <div v-if="caps.length" class="ask-welcome__caps">
        <span v-for="c in caps" :key="c" class="ask-welcome__cap">{{ c }}</span>
      </div>
    </div>

    <!-- 二级：一张卡展开后的 10 条常用问题。点中哪条，哪条才回填输入框。 -->
    <div v-if="active" class="ask-welcome__panel">
      <div class="ask-welcome__panel-head">
        <button class="ask-welcome__back" type="button" @click="close">
          <span class="ask-welcome__back-arrow" aria-hidden="true">‹</span>
          {{ t('返回全部场景') }}
        </button>
        <div class="ask-welcome__panel-title">
          <span class="ask-welcome__panel-name">{{ t(active.title) }}</span>
          <span class="ask-welcome__panel-desc">{{ t(active.desc) }}</span>
        </div>
        <span class="ask-welcome__panel-count">
          {{ t('{n} 条常用问题', { n: active.questions.length }) }}
        </span>
      </div>

      <ol class="ask-welcome__qlist">
        <li v-for="(q, i) in active.questions" :key="q">
          <button class="ask-welcome__q" type="button" @click="pick(q)">
            <span class="ask-welcome__q-no" aria-hidden="true">{{ i + 1 }}</span>
            <span class="ask-welcome__q-text">{{ q }}</span>
          </button>
        </li>
      </ol>
    </div>

    <div v-else class="ask-welcome__grid">
      <button
        v-for="s in VISIBLE_SUGGESTS"
        :key="s.id"
        class="ask-welcome__card"
        type="button"
        @click="open(s)"
      >
        <span class="ask-welcome__card-title">
          {{ t(s.title) }}
          <span class="ask-welcome__card-arrow" aria-hidden="true">›</span>
        </span>
        <span class="ask-welcome__card-desc">{{ t(s.desc) }}</span>
      </button>
    </div>
  </div>
</template>

<script setup>
/**
 * 空会话的欢迎区。
 *
 * 能力数字（表数 / 工具数 / 子代理数）**读接口**，不写死。旧版把
 * 「37 个子代理 + 30 个技能 + 54 个工具 + 92 张表」硬编码在文案里，
 * 后端加一个工具，这句话就开始撒谎。
 *
 * 推荐卡片本身放在 `@/config/askSuggests`，那里零依赖、可被 node 测试直接校验
 * （卡片里的表名列名必须真实存在，见 `scripts/ask-suggests.test.mjs`）。
 * 配置里有 `hide: true` 的卡片不进首页（字典 / SPC / 工单三类目前隐藏），
 * 所以这里只渲染 `VISIBLE_SUGGESTS`。
 *
 * 交互是两级：点一张卡展开该业务的 10 条常用问题 → 点中某条才回填
 * 输入框（不发发送）。一张卡能问的东西早就超过 10 种，卡片直接发第一条等于
 * 替用户猜需求。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { VISIBLE_SUGGESTS } from '@/config/askSuggests';
import { getMeta } from '@/api/system';
import { useLocale } from '@/i18n';

const emit = defineEmits(['pick']);

const { t } = useLocale();
const meta = ref(null);
/** 当前展开的卡片；null = 停在一级的卡片列表 */
const active = ref(null);

function open(card) {
  active.value = card;
}

function close() {
  active.value = null;
}

/** 点中一条问题：回填输入框，并把视图退回一级，下一次进来重新选。 */
function pick(question) {
  active.value = null;
  emit('pick', question);
}

/** 二级面板上按 Esc 回一级；没展开卡片时完全不拦截 Esc。 */
function onKeydown(e) {
  if (e.key === 'Escape' && active.value) {
    e.preventDefault();
    close();
  }
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown);
  getMeta()
    .then((m) => { meta.value = m; })
    .catch(() => { meta.value = null; });         // 拿不到就不显示数字，不编
});

onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown));

const caps = computed(() => {
  const m = meta.value;
  if (!m) return [];
  const list = [];
  if (m.tables) list.push(t('{n} 张真实表', { n: m.tables }));
  if (m.tools) list.push(t('{n} 个确定性工具', { n: m.tools }));
  if (m.skills) list.push(t('{n} 个技能', { n: m.skills }));
  if (m.subagents) list.push(t('{n} 个子代理', { n: m.subagents }));
  if (m.llm?.model) list.push(m.llm.model);
  return list;
});
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.ask-welcome {
  // 卡片要在 900px 高的窗口里全部露出来，所以纵向间距比只有 4 张卡时更紧。
  // 再放宽一档，最后一行就会被输入框截掉。
  padding: 28px 0 20px;

  &__hero { text-align: center; }

  // 品牌红（--c-brand）而不是主色蓝：这个方块是品牌标，不是可点操作。
  &__logo {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    border-radius: var(--r-md);
    background: var(--c-brand);
    color: var(--c-on-primary);
    font-weight: 700;
    font-size: var(--fs-md);
    letter-spacing: 0.5px;
  }

  &__title {
    margin: 12px 0 6px;
    font-size: var(--fs-xl);
    font-weight: 400;
    color: var(--c-text-1);
  }

  &__desc {
    max-width: 620px;
    margin: 0 auto;
    color: var(--c-text-2);
    font-size: var(--fs-sm);
    line-height: 1.7;
  }

  &__caps {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 8px;
    margin-top: 12px;
  }

  // 与 App.vue 顶栏的能力标签视觉对齐。不能复用 `.hx-chip`：那个规则在
  // App.vue 的 `<style scoped>` 里，作用不到本组件。
  &__cap {
    display: inline-flex;
    align-items: center;
    padding: 3px 10px;
    border: 1px solid var(--c-line-strong);
    border-radius: 999px;
    background: var(--c-bg-subtle, transparent);
    color: var(--c-text-3);
    font-size: var(--fs-xs);
    line-height: 1.6;
  }

  // 12 张卡在 860px 容器里排 3 列；窄屏 auto-fill 自然降列，不需要额外断点。
  &__grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
    gap: 10px;
    margin-top: 20px;
  }

  &__card {
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding: 12px 14px;
    border: 1px solid var(--c-line-strong);
    border-radius: var(--r-lg);
    background: var(--c-bg);
    text-align: left;
    cursor: pointer;
    transition: border-color 0.15s, box-shadow 0.15s, transform 0.15s;
    @include focus-ring;

    &:hover {
      border-color: var(--c-primary);
      box-shadow: 0 2px 10px rgba(71, 143, 220, 0.12);
    }
  }

  &__card-title {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    color: var(--c-text-1);
    font-size: var(--fs-md);
    font-weight: 500;
  }

  &__card-desc { color: var(--c-text-3); font-size: var(--fs-xs); line-height: 1.6; }

  // 卡片右上角的 › —— 告诉用户「这张卡还能点进去」，又不像加一行说明那样占高度。
  &__card-arrow {
    flex: none;
    color: var(--c-text-3);
    font-weight: 400;
    transition: transform 0.15s, color 0.15s;
  }

  &__card:hover &__card-arrow { color: var(--c-primary); transform: translateX(2px); }

  // 二级面板：用一张卡的 10 条常用问题替换掉 12 张卡的网格。
  &__panel { margin-top: 8px; }

  &__panel-head {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    padding-bottom: 12px;
    border-bottom: 1px solid var(--c-line);
  }

  &__back {
    flex: none;
    display: inline-flex;
    align-items: center;
    gap: 2px;
    padding: 4px 10px;
    border: 1px solid var(--c-line-strong);
    border-radius: 999px;
    background: transparent;
    color: var(--c-text-2);
    font-size: var(--fs-xs);
    cursor: pointer;
    transition: border-color 0.15s, color 0.15s;
    @include focus-ring;

    &:hover { border-color: var(--c-primary); color: var(--c-primary); }
  }

  &__back-arrow { font-size: var(--fs-md); line-height: 1; }

  &__panel-title { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  &__panel-name { color: var(--c-text-1); font-size: var(--fs-md); font-weight: 500; }
  &__panel-desc { color: var(--c-text-3); font-size: var(--fs-xs); line-height: 1.6; }
  &__panel-count { flex: none; margin-left: auto; color: var(--c-text-3); font-size: var(--fs-xs); }

  &__qlist {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin: 14px 0 0;
    padding: 0;
    list-style: none;
  }

  &__q {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    width: 100%;
    padding: 10px 14px;
    border: 1px solid var(--c-line);
    border-radius: var(--r-md);
    background: var(--c-bg);
    text-align: left;
    cursor: pointer;
    transition: border-color 0.15s, background 0.15s;
    @include focus-ring;

    &:hover {
      border-color: var(--c-primary);
      background: var(--c-bg-subtle, transparent);
    }
  }

  &__q-no {
    flex: none;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    height: 20px;
    border-radius: 50%;
    background: var(--c-bg-subtle, rgba(0, 0, 0, 0.04));
    color: var(--c-text-3);
    font-size: var(--fs-xs);
    font-variant-numeric: tabular-nums;
  }

  &__q-text { color: var(--c-text-1); font-size: var(--fs-sm); line-height: 1.6; }
}
</style>
