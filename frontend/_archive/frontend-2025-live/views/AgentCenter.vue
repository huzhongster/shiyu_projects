<template>
  <div class="agent-page">
    <!-- 技能目录 -->
    <div v-if="mode === 'skills'" class="panel">
      <div class="panel-title">
        {{ t('技能目录（可执行脚本 + SOP 文档）') }}
        <span class="hx-head-ops muted">{{ t('共 {n} 项', { n: skills.length }) }}</span>
      </div>
      <div v-if="error" class="hx-error">{{ error }}</div>
      <table class="tbl">
        <thead>
          <tr>
            <th style="width:220px">{{ t('技能') }}</th>
            <th style="width:90px">{{ t('可执行') }}</th>
            <th>{{ t('说明') }}</th>
            <th style="width:90px"></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="s in skills" :key="s.name">
            <td class="mono">{{ s.name }}</td>
            <td>
              <span class="tag" :class="s.executable ? 'tag-green' : 'tag-gray'">
                {{ s.executable ? t('是') : t('文档') }}
              </span>
            </td>
            <td class="muted">{{ s.description }}</td>
            <td>
              <button v-if="s.executable" class="btn btn-sm" :disabled="runningSkill === s.name"
                      @click="doRunSkill(s.name)">
                {{ runningSkill === s.name ? t('运行中…') : t('运行') }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="skillOut" class="hx-out">
        <div class="hx-subtitle">{{ t('运行输出：') }}{{ skillOut.name }}</div>
        <pre class="hx-pre mono">{{ skillOut.text }}</pre>
      </div>
    </div>

    <!-- 子代理 -->
    <div v-else-if="mode === 'subagents'" class="panel">
      <div class="panel-title">
        {{ t('子代理目录') }}
        <span class="hx-head-ops muted">{{ t('共 {n} 个', { n: subagents.length }) }}</span>
      </div>
      <div v-if="error" class="hx-error">{{ error }}</div>
      <div class="hx-cards">
        <div v-for="a in subagents" :key="a.name" class="hx-card">
          <div class="hx-card-title mono">{{ a.name }}</div>
          <div class="hx-card-desc">{{ a.description }}</div>
          <div class="hx-chips">
            <span v-for="tl in a.tools" :key="'t' + tl" class="tag tag-blue">{{ tl }}</span>
          </div>
          <div v-if="a.skills && a.skills.length" class="hx-chips">
            <span v-for="sk in a.skills" :key="'s' + sk" class="tag tag-green">⌁ {{ sk }}</span>
          </div>
          <div v-if="a.middleware && a.middleware.length" class="hx-chips muted">
            {{ t('中间件：') }}<span v-for="mw in a.middleware" :key="'m' + mw" class="tag tag-gray">{{ mw }}</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 工具目录 -->
    <div v-else-if="mode === 'tools'" class="panel">
      <div class="panel-title">
        {{ t('确定性工具目录') }}
        <span class="hx-head-ops muted">{{ t('共 {n} 个', { n: filteredTools.length }) }}</span>
      </div>
      <div class="search-bar" style="margin-bottom:10px">
        <input v-model="toolFilter" class="search-input" :placeholder="t('按名称或说明过滤')" />
      </div>
      <div class="hx-tool-split">
        <table class="tbl hx-tool-tbl">
          <thead>
            <tr><th style="width:230px">{{ t('工具') }}</th><th>{{ t('摘要') }}</th></tr>
          </thead>
          <tbody>
            <tr v-for="tl in filteredTools" :key="tl.name" :class="{ 'is-active': activeTool && activeTool.name === tl.name }"
                style="cursor:pointer" @click="activeTool = tl">
              <td class="mono">{{ tl.name }}</td>
              <td class="muted">{{ tl.summary }}</td>
            </tr>
          </tbody>
        </table>
        <div class="hx-tool-detail">
          <template v-if="activeTool">
            <div class="hx-subtitle mono">{{ activeTool.name }}</div>
            <div class="muted" style="margin-bottom:8px">{{ activeTool.summary }}</div>
            <div class="hx-subtitle">{{ t('参数') }}</div>
            <table class="tbl">
              <thead><tr><th>{{ t('名称') }}</th><th>{{ t('类型') }}</th></tr></thead>
              <tbody>
                <tr v-for="(arg, key) in activeTool.args || {}" :key="key">
                  <td class="mono">{{ key }}</td>
                  <td class="muted">{{ arg.type || '—' }}</td>
                </tr>
                <tr v-if="!activeTool.args || !Object.keys(activeTool.args).length">
                  <td colspan="2" class="muted">{{ t('无参数') }}</td>
                </tr>
              </tbody>
            </table>
            <div class="hx-subtitle">{{ t('调试调用（JSON 参数）') }}</div>
            <textarea v-model="toolArgs" class="hx-editor mono" spellcheck="false"></textarea>
            <div style="margin-top:8px">
              <button class="btn btn-sm btn-primary" :disabled="callingTool" @click="doCallTool()">
                {{ callingTool ? t('调用中…') : t('调用') }}
              </button>
            </div>
            <div v-if="toolError" class="hx-error">{{ toolError }}</div>
          </template>
          <div v-else class="muted">{{ t('左侧选择工具查看参数并试调用。') }}</div>
        </div>
      </div>
      <div v-if="toolOut" class="hx-out">
        <div class="hx-subtitle">{{ t('返回结果') }}</div>
        <pre class="hx-pre mono">{{ toolOut }}</pre>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 智能体中心：技能目录 / 子代理 / 工具（智能问答已独立为 `#/ask` 页面）。
 *
 * 工具与技能目录都是**真实装配结果**（后端从 subagents 目录扫描得到），
 * 因此这里的条目数会随仓内文件变化，不在前端写死。
 */
import { ref, computed, watch, onMounted } from 'vue';
import { getSkills, getSubagents, getTools, callTool, runSkill } from '@/api/skills';
import { useLocale } from '@/i18n';

const props = defineProps({ sub: { type: String, default: 'skills' } });
const { t } = useLocale();
const mode = computed(() => (['skills', 'subagents', 'tools'].includes(props.sub) ? props.sub : 'skills'));

const skills = ref([]);
const subagents = ref([]);
const tools = ref([]);
const error = ref('');

const runningSkill = ref('');
const skillOut = ref(null);

const toolFilter = ref('');
const activeTool = ref(null);
const toolArgs = ref('{}');
const toolOut = ref('');
const toolError = ref('');
const callingTool = ref(false);

const filteredTools = computed(() => {
  const kw = toolFilter.value.trim().toLowerCase();
  if (!kw) return tools.value;
  return tools.value.filter((tl) =>
    (tl.name || '').toLowerCase().includes(kw) || (tl.summary || '').toLowerCase().includes(kw));
});

async function loadSkills() {
  try { skills.value = await getSkills(); } catch (e) { error.value = t('技能目录加载失败：') + (e.message || e); }
}
async function loadSubagents() {
  try { subagents.value = await getSubagents(); } catch (e) { error.value = t('子代理目录加载失败：') + (e.message || e); }
}
async function loadTools() {
  try { tools.value = await getTools(); } catch (e) { error.value = t('工具目录加载失败：') + (e.message || e); }
}

async function doRunSkill(name) {
  runningSkill.value = name;
  skillOut.value = null;
  error.value = '';
  try {
    const out = await runSkill(name, { argv: [], timeoutS: 120 });
    skillOut.value = { name, text: typeof out === 'string' ? out : JSON.stringify(out, null, 2) };
  } catch (e) {
    error.value = t('技能运行失败：') + (e.message || e);
  } finally {
    runningSkill.value = '';
  }
}

watch(activeTool, (tl) => {
  toolOut.value = '';
  toolError.value = '';
  if (!tl) return;
  // 用参数名生成一份可直接改的 JSON 骨架
  const skeleton = {};
  Object.keys(tl.args || {}).forEach((k) => { skeleton[k] = ''; });
  toolArgs.value = JSON.stringify(skeleton, null, 2);
});

async function doCallTool() {
  if (!activeTool.value) return;
  callingTool.value = true;
  toolOut.value = '';
  toolError.value = '';
  try {
    let payload = {};
    try {
      payload = toolArgs.value.trim() ? JSON.parse(toolArgs.value) : {};
    } catch (e) {
      throw new Error(t('参数不是合法 JSON：') + e.message);
    }
    const out = await callTool(activeTool.value.name, payload);
    toolOut.value = typeof out === 'string' ? out : JSON.stringify(out, null, 2);
  } catch (e) {
    toolError.value = e.message || String(e);
  } finally {
    callingTool.value = false;
  }
}

onMounted(() => {
  if (mode.value === 'skills') loadSkills();
  if (mode.value === 'subagents') loadSubagents();
  if (mode.value === 'tools') loadTools();
});

watch(mode, (v) => {
  error.value = '';
  if (v === 'skills' && !skills.value.length) loadSkills();
  if (v === 'subagents' && !subagents.value.length) loadSubagents();
  if (v === 'tools' && !tools.value.length) loadTools();
});
</script>

<style scoped>
.hx-head-ops { float: right; font-weight: 400; font-size: 12px; }
.hx-error { color: var(--c-danger); font-size: 13px; padding: 8px 0; }
.hx-subtitle { font-size: 13px; font-weight: 600; color: var(--c-text-2); margin: 12px 0 6px; }
.hx-out { margin-top: 14px; }
.hx-pre {
  max-height: 420px; overflow: auto; background: #0f172a; color: #e2e8f0;
  padding: 12px; border-radius: var(--r-md); font-size: 12px; line-height: 18px; white-space: pre-wrap;
}
.hx-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 12px; }
.hx-card { border: 1px solid var(--c-line); border-radius: var(--r-md); padding: 12px; background: var(--c-bg); }
.hx-card-title { font-size: 13px; font-weight: 700; margin-bottom: 6px; color: var(--c-primary); }
.hx-card-desc { font-size: 12.5px; line-height: 19px; color: var(--c-text-2); margin-bottom: 8px; }
.hx-chips { display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 6px; font-size: 11px; }
.hx-tool-split { display: flex; gap: 16px; align-items: flex-start; }
.hx-tool-tbl { width: 46%; flex-shrink: 0; }
.hx-tool-tbl tr.is-active td { background: var(--c-primary-050); }
.hx-tool-detail { flex: 1; min-width: 0; }
.hx-editor {
  width: 100%; min-height: 120px; resize: vertical; padding: 10px;
  border: 1px solid var(--c-line-strong); border-radius: var(--r-md);
  background: #0f172a; color: #e2e8f0; font-size: 12px; line-height: 18px;
}
@media (max-width: 1100px) {
  .hx-tool-split { flex-direction: column; }
  .hx-tool-tbl { width: 100%; }
}
</style>
