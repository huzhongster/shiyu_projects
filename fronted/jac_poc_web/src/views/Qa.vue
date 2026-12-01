<template>
  <div class="qa-page">
    <!-- 左栏：历史会话（后端 jac_agent.jac_conversation，跨浏览器保留） -->
    <aside class="qa-sessions">
      <div class="qa-sessions__head">
        <span class="qa-sessions__title">{{ t('历史会话') }}</span>
        <button class="btn btn-primary qa-sessions__new" type="button" @click="newChat">{{ t('＋ 新会话') }}</button>
      </div>
      <input v-model="sessionKeyword" class="search-input qa-sessions__search"
             :placeholder="t('搜索标题，回车查询…')" :aria-label="t('搜索历史会话')"
             @keyup.enter="loadSessions()" @input="onSearchInput" />
      <div v-if="sessions.length" class="qa-sessions__list">
        <div v-for="s in sessions" :key="s.threadId" class="qa-session"
             :class="{ 'is-active': s.threadId === threadId, 'is-editing': s.threadId === editingId }"
             @click="openSession(s)">
          <input v-if="s.threadId === editingId" v-model="editingTitle"
                 class="qa-session__edit" type="text" maxlength="80"
                 :aria-label="t('会话标题')" @click.stop
                 @keyup.enter="commitRename(s)" @keyup.esc="cancelRename" @blur="commitRename(s)" />
          <div v-else class="qa-session__title" :title="s.title">{{ s.title }}</div>
          <div class="qa-session__meta">
            <span>{{ fmtWhen(s.updatedAt) }}</span>
            <span class="qa-session__sep">·</span>
            <span>{{ t('{n} 轮', { n: s.turnCount }) }}</span>
            <span v-if="s.lastStatus && s.lastStatus !== 'ok'" class="qa-session__bad">{{ s.lastStatus }}</span>
          </div>
          <div class="qa-session__ops" @click.stop>
            <button class="qa-session__op" type="button" :title="t('重命名')" @click="startRename(s)">✎</button>
            <button class="qa-session__op" type="button" :title="t('导出 Markdown')" @click="exportSession(s, 'md')">⤓</button>
            <button class="qa-session__op" type="button" :title="t('导出 JSON')" @click="exportSession(s, 'json')">{ }</button>
            <button class="qa-session__op qa-session__op--danger" type="button" :title="t('删除会话')"
                    @click="askRemove(s)">✕</button>
          </div>
        </div>
      </div>
      <div v-else class="qa-sessions__empty">
        {{ sessionLoading ? t('加载中…') : (sessionError || t('暂无历史会话，提问后自动归档')) }}
      </div>
      <div v-if="sessionTip" class="qa-sessions__tip" :class="{ 'is-bad': sessionTipBad }">{{ sessionTip }}</div>
    </aside>

    <!-- 右栏：对话区 -->
    <div class="panel chat-wrap">
      <div class="panel-title">
        {{ t('AI智能问答（支持多轮追问，基于本体知识库与追溯数据）') }}
        <span v-if="threadId" class="qa-thread mono">{{ shortThread }}</span>
      </div>
    <div class="chat-suggests">
      <button class="suggest-chip" v-for="s in suggests" :key="s" @click="send(s)">{{ s }}</button>
    </div>
    <div class="chat-list" ref="listEl">
      <div class="chat-msg" v-for="(m, i) in msgs" :key="i"
           :class="[m.role, { 'is-done': m.role === 'bot' && !m.streaming && !!m.meta }]">
        <!-- 执行过程：流式中自动展开（工具/技能/子 Agent 实时涌入），答完自动收起成一行 -->
        <div v-if="m.role === 'bot' && (m.streaming || (m.steps && m.steps.length))" class="chat-proc">
          <button class="chat-proc__head" type="button" @click="toggleProc(m)">
            <span class="chat-proc__caret" :class="{ 'is-open': m.procOpen }">▸</span>
            <span class="chat-proc__title">{{ t('执行过程') }}</span>
            <span class="chat-proc__count">{{ t('{n} 步', { n: (m.steps || []).length }) }}</span>
            <span v-if="m.streaming" class="chat-proc__live">{{ m.live || t('启动中…') }}</span>
            <span v-else class="chat-proc__sum">{{ procSummary(m) }}</span>
          </button>
          <ol v-if="m.procOpen" class="chat-proc__body">
            <li v-for="(s, j) in (m.steps || [])" :key="j" class="chat-proc__step"
                :class="['is-' + s.status, 'k-' + s.kind, { 'is-child': s.depth }]">
              <button class="chat-proc__row" type="button" @click="toggleStep(s)">
                <span class="chat-proc__ico">{{ stepIcon(s) }}</span>
                <span class="chat-proc__kind">{{ kindLabel(s.kind) }}</span>
                <span class="chat-proc__name">{{ s.name }}</span>
                <span class="chat-proc__label">{{ stepLabel(s) }}</span>
                <span class="chat-proc__ms">{{ s.ms != null ? fmtMs(s.ms) : '' }}</span>
                <span v-if="s.input || s.output" class="chat-proc__more">{{ s.open ? '▾' : '▸' }}</span>
              </button>
              <div v-if="s.open" class="chat-proc__detail">
                <div v-if="s.input" class="chat-proc__io"><b>{{ t('入参') }}</b><code>{{ s.input }}</code></div>
                <div v-if="s.output" class="chat-proc__io"><b>{{ t('返回') }}</b><code>{{ s.output }}</code></div>
              </div>
            </li>
          </ol>
        </div>
        <div v-if="m.role === 'user' || m.welcome" class="chat-bubble" style="white-space:pre-wrap">{{ m.text }}</div>
        <!-- AI 回答按 Markdown 渲染：小节标题 / 表格 / 列表 / 代码 / 置信度徽标 -->
        <div v-else class="chat-bubble chat-answer" :class="{ 'is-streaming': m.streaming }">
          <MarkdownView :text="m.text" :streaming="!!m.streaming" />
          <button v-if="m.text && !m.streaming" class="chat-copy" type="button"
                  :title="t('复制回答（Markdown 原文）')" @click.stop="copyAnswer(m)">{{ t('⧉ 复制') }}</button>
        </div>
        <!-- 用户消息里的附件：图片出缩略图，文档出可点开的 chip -->
        <div v-if="m.files && m.files.length" class="chat-msg__files">
          <component v-for="f in m.files" :is="f.url ? 'a' : 'span'" :key="f.id || f.name"
                     class="chat-file chat-file--sent" :class="{ 'is-img': f.kind === 'image' }"
                     :href="f.url || undefined" :target="f.url ? '_blank' : undefined"
                     rel="noopener" :title="f.name">
            <img v-if="f.kind === 'image' && f.url" :src="f.url" :alt="f.name" loading="lazy" />
            <span v-else class="chat-file__ico">{{ fileIcon(f.kind) }}</span>
            <span class="chat-file__name">{{ f.name }}</span>
            <span class="chat-file__size">{{ f.size }}</span>
          </component>
        </div>
        <div v-if="m.meta" class="chat-meta">{{ m.meta }}</div>
      </div>
    </div>

    <!-- 待发送附件（先上传再提问：发送时只带 attachmentId，不重复传文件） -->
    <div v-if="pending.length" class="chat-files">
      <div v-for="(p, i) in pending" :key="p.key" class="chat-file"
           :class="{ 'is-img': p.kind === 'image', 'is-bad': p.status === 'failed', 'is-loading': p.status === 'uploading' }">
        <img v-if="p.kind === 'image' && p.thumb" :src="p.thumb" :alt="p.name" />
        <span v-else class="chat-file__ico">{{ fileIcon(p.kind) }}</span>
        <span class="chat-file__name" :title="p.name">{{ p.name }}</span>
        <span class="chat-file__size">{{ p.size }}</span>
        <span v-if="p.status === 'uploading'" class="chat-file__state">{{ t('解析中…') }}</span>
        <span v-else-if="p.status === 'failed'" class="chat-file__state is-bad" :title="p.error">{{ t('失败') }}</span>
        <button class="chat-file__del" type="button" :title="t('移除附件')" @click="removePending(i)">✕</button>
      </div>
    </div>

    <div class="chat-input-bar" :class="{ 'is-drag': dragging }"
         @dragover.prevent="onDragOver" @dragleave.prevent="onDragLeave" @drop.prevent="onDrop">
      <button class="chat-attach" type="button" :disabled="sending" :title="t('添加附件（图片走多模态识别，文档自动解析）')"
              :aria-label="t('添加附件')" @click="pickFiles">📎</button>
      <input ref="fileEl" class="chat-file-input" type="file" multiple :accept="ACCEPT"
             :aria-label="t('选择附件')" @change="onPick" />
      <input v-model="input" class="chat-input" :placeholder="inputHint"
             @keyup.enter="send()" @paste="onPaste" :aria-label="t('问答输入')" />
      <button v-if="!sending" class="btn btn-primary" @click="send()" style="min-width:96px">{{ t('发送') }}</button>
      <button v-else class="btn btn-alarm" @click="stop()" style="min-width:96px">{{ t('停止') }}</button>
      <div v-if="dragging" class="chat-drop">{{ t('松开即上传：图片（多模态识别）或文档（自动解析）') }}</div>
    </div>
    </div>

    <!-- 删除二次确认（页面内对话框：部分内嵌浏览器禁用原生 window.confirm） -->
    <div v-if="confirmTarget" class="qa-modal" @click.self="cancelRemove">
      <div class="qa-modal__box" role="dialog" aria-modal="true" :aria-label="t('删除会话确认')">
        <div class="qa-modal__title">{{ t('删除会话') }}</div>
        <div class="qa-modal__text">
          {{ t('「{title}」及其全部消息将被永久删除，不可恢复。', { title: confirmTarget.title }) }}
        </div>
        <div class="qa-modal__ops">
          <button class="btn" type="button" @click="cancelRemove">{{ t('取消') }}</button>
          <button class="btn btn-alarm" type="button" :disabled="removing" @click="doRemove">
            {{ removing ? t('删除中…') : t('确认删除') }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from 'vue';
import MarkdownView from '@/components/MarkdownView.vue';
import {
  askQuestion,
  askQuestionStream,
  getQaSuggests,
  getQaHealth,
  getConversations,
  getConversation,
  renameConversation,
  deleteConversation,
  downloadConversation,
  uploadAttachments,
  deleteAttachment,
  attachmentUrl,
} from '@/api';
import {
  ACCEPT,
  DEFAULT_LIMITS,
  fileKind as fileKindOf,
  formatBytes,
  kindIcon as fileIcon,
  toChip,
  validateFiles,
} from '@/utils/attachment';
import { useLocale } from '@/i18n';

const { t } = useLocale();

const msgs = ref([]);
const input = ref('');
const listEl = ref(null);
const suggests = ref([]);
const sending = ref(false);
const health = ref(null);

/* 会话历史（左栏） */
const sessions = ref([]);          // [{threadId,title,turnCount,lastStatus,updatedAt,...}]
const sessionKeyword = ref('');
const sessionLoading = ref(false);
const sessionError = ref('');
const sessionTip = ref('');
const sessionTipBad = ref(false);
const editingId = ref('');         // 正在就地重命名的会话 id
const editingTitle = ref('');
const confirmTarget = ref(null);   // 待确认删除的会话
const threadId = ref('');          // 当前会话 id；空 = 新会话（首问时生成）
let searchTimer = null;

const shortThread = computed(() =>
  threadId.value ? (threadId.value.length > 14 ? threadId.value.slice(0, 14) + '…' : threadId.value) : '');

let ctrl = null;          // 当前流的 AbortController（停止按钮用）
let lastScroll = 0;

/* ============ 附件（图片走多模态 / 文档走解析器） ============
 * 交互取舍：**选完就上传**，发送时只带 attachment_id。
 * 理由：xlsx/pdf 解析 + 视觉模型识别要几秒钟，若等点「发送」才开始，
 * 用户会以为卡住；先传先解析，提问时正文已经准备好，体感是即时的。
 */
const pending = ref([]);        // [{key,file,name,kind,size,thumb,status,id,error,dto}]
const dragging = ref(false);
const fileEl = ref(null);
const limits = ref({ ...DEFAULT_LIMITS });

const uploading = computed(() => pending.value.some((p) => p.status === 'uploading'));
const readyFiles = computed(() => pending.value.filter((p) => p.id && p.status === 'ready'));

const inputHint = computed(() => {
  if (sending.value) return t('流式生成中，可点右侧停止…');
  if (uploading.value) return t('附件解析中，稍候即可发送…');
  if (readyFiles.value.length) return t('可补充问题后回车发送（不填则默认让 AI 分析附件）…');
  return t('输入问题，回车发送…可上传图片 / Word / Excel / PDF');
});

function pickFiles() {
  if (sending.value) return;
  if (fileEl.value) fileEl.value.click();
}

function onPick(e) {
  const input = e && e.target;
  handleFiles(input && input.files);
  if (input) input.value = '';       // 允许再次选同一个文件（change 才会再触发）
}

let dragTimer = null;
function onDragOver() {
  if (sending.value) return;
  dragging.value = true;
  clearTimeout(dragTimer);           // 子元素间移动会连续 leave/over，用定时器去抖
}

function onDragLeave() {
  clearTimeout(dragTimer);
  dragTimer = setTimeout(() => { dragging.value = false; }, 160);
}

function onDrop(e) {
  dragging.value = false;
  clearTimeout(dragTimer);
  const dt = e && e.dataTransfer;
  handleFiles(dt && dt.files);
}

/** 粘贴图片（截图直接 Ctrl+V）：只取 clipboard 里的文件项 */
function onPaste(e) {
  const items = (e && e.clipboardData && e.clipboardData.items) || [];
  const files = [];
  for (const it of items) {
    if (it.kind !== 'file') continue;
    const f = it.getAsFile();
    // 截图常常没有扩展名，补一个 .png，否则后端判不出类型
    if (f && !f.name) files.push(new File([f], 'paste-' + Date.now() + '.png', { type: f.type }));
    else if (f) files.push(f);
  }
  if (files.length) {
    e.preventDefault();              // 有附件时不要往输入框里粘贴文件名
    handleFiles(files);
  }
}

async function handleFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const { ok, rejected } = validateFiles(files, { existing: pending.value, ...limits.value });
  for (const r of rejected) flash(`${r.name}：${r.reason}`, true);
  if (!ok.length) return;

  const tid = threadId.value || newThreadId();
  threadId.value = tid;              // 先把会话 id 定下来，附件才归属到同一个会话

  const batch = ok.map((file) => {
    const kind = fileKindOf(file.name) || 'document';
    return {
      key: 'p-' + Math.random().toString(36).slice(2, 9),
      file,
      name: file.name,
      kind,
      size: formatBytes(file.size),
      thumb: kind === 'image' ? URL.createObjectURL(file) : '',
      status: 'uploading',
      id: '',
      error: '',
      dto: null,
    };
  });
  pending.value.push(...batch);
  // 注意：push 进去的是原始对象，直接改它不会触发视图更新（ref 数组里读出来才是
  // reactive proxy）。所以把刚入列的那几项按 proxy 取回来再交给上传流程。
  const live = pending.value.slice(pending.value.length - batch.length);
  await uploadBatch(live, tid);
}

async function uploadBatch(batch, tid) {
  const fd = new FormData();
  for (const p of batch) fd.append('files', p.file, p.name);
  fd.append('thread_id', tid);

  const take = (name) =>
    batch.find((p) => p.name === name && p.status === 'uploading')
    || batch.find((p) => p.status === 'uploading');

  try {
    const data = await uploadAttachments(fd);
    if (data && data.limits) limits.value = { ...limits.value, ...data.limits };
    for (const dto of (data && data.items) || []) {
      const target = take(dto.name);
      if (!target) continue;
      target.id = dto.attachmentId || '';
      target.dto = dto;
      target.status = dto.status === 'failed' ? 'failed' : 'ready';
      target.error = dto.error || '';
      if (target.status === 'failed') {
        flash(t('{name}：解析失败（{reason}）', { name: target.name, reason: target.error || t('原因未知') }), true);
      }
    }
    for (const r of (data && data.rejected) || []) {
      const target = take(r.name);
      if (target) {
        target.status = 'failed';
        target.error = r.reason || t('上传失败');
      }
      flash(t('{name}：{reason}', { name: r.name, reason: r.reason || t('上传失败') }), true);
    }
  } catch (e) {
    for (const p of batch) {
      if (p.status !== 'uploading') continue;
      p.status = 'failed';
      p.error = e.message || t('上传失败');
    }
    flash(t('附件上传失败：') + (e.message || e), true);
  } finally {
    for (const p of batch) {
      if (p.status === 'uploading') { p.status = 'failed'; p.error = p.error || t('未返回结果'); }
    }
  }
}

function releaseThumb(p) {
  if (p && p.thumb) {
    try { URL.revokeObjectURL(p.thumb); } catch { /* 已释放 */ }
    p.thumb = '';
  }
}

function removePending(i) {
  const p = pending.value[i];
  if (!p) return;
  releaseThumb(p);
  pending.value.splice(i, 1);
  // 已入库但用户不要了：顺手删掉，别在库里留孤儿记录（前端不阻塞等待）
  if (p.id) deleteAttachment(p.id).catch(() => {});
}

function clearPending() {
  for (const p of pending.value) releaseThumb(p);
  pending.value = [];
}

/** 气泡 chip：图片给可点开的原图，文档给下载链接 */
function chipsOf(list) {
  return (list || []).map((x) => {
    const dto = x.dto || x;
    const chip = toChip(dto);
    return {
      ...chip,
      name: chip.name || x.name,
      size: chip.size || x.size,
      url: attachmentUrl(dto),
    };
  });
}

const WELCOME = computed(() => t('可直接用自然语言提问：批次追溯、拧紧滑牙根因、标定漂移、设备温度预警、供应商风险、Cpk 与合格率、整改闭环。\n下方推荐问题由后端根据当前数据实时生成。\n\n回答采用流式输出：正文逐字出现；工具 / 技能 / 子 Agent 的调用过程在「执行过程」里实时滚动，答完自动收起，点一下可再展开。'));

async function scrollBottom(force) {
  const now = Date.now();
  // token 帧可能几十毫秒一个，节流到 ~10fps，避免每帧都触发一次布局
  if (!force && now - lastScroll < 100) return;
  lastScroll = now;
  await nextTick();
  if (listEl.value) listEl.value.scrollTop = listEl.value.scrollHeight;
}

/** 多轮上下文：只带最近 3 轮（6 条）问答，欢迎语不算历史 */
function buildHistory() {
  return msgs.value
    .filter((m) => !m.welcome && m.text && !m.streaming)
    .slice(-6)
    .map((m) => ({ role: m.role === 'user' ? 'user' : 'assistant', content: m.text }));
}

function stop() {
  if (ctrl) ctrl.abort();
}

/** 复制回答。走剪贴板 API，非安全上下文（http 内网 IP）回退到 textarea + execCommand。 */
async function copyAnswer(m) {
  const text = String((m && m.text) || '');
  if (!text) return;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand && document.execCommand('copy');
      document.body.removeChild(ta);
      if (!ok) throw new Error(t('浏览器不允许写入剪贴板'));
    }
    flash(t('已复制回答（Markdown 原文）'));
  } catch (e) {
    flash(t('复制失败：') + (e.message || e), true);
  }
}

/* ============ 执行过程时间线 ============ */

const KIND_LABEL = { tool: '工具', skill: '技能', subagent: '子Agent', llm: '推理', attach: '附件' };

/** 去掉「正在…」「…」这类进行时修饰：已完成的步骤读起来是在陈述，不是在等待 */
function humanLabel(s) {
  return String(s || '')
    .replace(/^正在/, '')
    .replace(/(\.\.\.|…)+$/, '')
    .trim();
}

function stepLabel(s) {
  return s.status === 'run' ? s.label : humanLabel(s.label);
}

function kindLabel(kind) {
  return KIND_LABEL[kind] ? t(KIND_LABEL[kind]) : kind;
}

function stepIcon(s) {
  if (s.status === 'run') return '◐';
  if (s.status === 'done') return '✓';
  if (s.status === 'stop') return '■';
  return '×';
}

function fmtMs(ms) {
  const n = Number(ms) || 0;
  return n >= 1000 ? (n / 1000).toFixed(1) + 's' : Math.round(n) + 'ms';
}

function pushStep(view, step) {
  view.steps.push({
    kind: 'tool', name: '', raw: '', label: '', status: 'run',
    at: null, ms: null, input: '', output: '', depth: 0, open: false,
    ...step,
  });
}

/**
 * 把结束事件落到对应的步骤上。
 * 同一轮里可能有多个同名工具并行（两个 mes_sql），框架的 run_id 区分不了，
 * 所以按「最早一个还在跑的同名 / 同 raw 步骤」先进先出配对，
 * 再用两边都带的 at_ms（请求绝对偏移）相减，得到这一步真实的墙钟耗时。
 */
function closeStep(view, { raw, name, status, ms, at, output }) {
  let hit = null;
  for (const s of view.steps) {
    if (s.status !== 'run') continue;
    if (raw && s.raw !== raw) continue;
    if (name && s.name !== name) continue;
    if (!hit || (s.at ?? Infinity) < (hit.at ?? Infinity)) hit = s;
  }
  if (!hit) return null;
  hit.status = status || 'done';
  let cost = ms;
  if (at != null && hit.at != null) cost = Math.max(0, at - hit.at);
  if (cost != null) hit.ms = cost;
  if (output) hit.output = output;
  return hit;
}

function markRunning(view, status) {
  for (const s of view.steps) if (s.status === 'run') s.status = status;
}

/**
 * 收掉还在跑的「推理」步骤。
 * on_chat_model_start 是在调模型前一刻触发的，所以这一段的真实耗时 =
 * 下一条事件的 at_ms − 本条的 at_ms（到下一条事件出现、模型才“交卷”）。
 * 不这样做就只能显示「等到 130ms 时开始推理」，读起来像推理只花了 130ms。
 */
function settleLlm(view, at) {
  for (const s of view.steps) {
    if (s.kind !== 'llm' || s.status !== 'run') continue;
    s.status = 'done';
    if (at != null && s.at != null) s.ms = Math.max(0, at - s.at);
  }
}

function procSummary(m) {
  const steps = m.steps || [];
  const n = (k) => steps.filter((s) => s.kind === k).length;
  const total = steps.reduce((a, s) => a + (Number(s.ms) || 0), 0);
  const bits = [
    n('attach') ? t('{n} 附件', { n: n('attach') }) : '',
    n('tool') ? t('{n} 工具', { n: n('tool') }) : '',
    n('skill') ? t('{n} 技能', { n: n('skill') }) : '',
    n('subagent') ? t('{n} 子Agent', { n: n('subagent') }) : '',
    n('llm') ? 'LLM ' + t('{n} 轮', { n: n('llm') }) : '',
    total ? fmtMs(total) : '',
  ].filter(Boolean);
  return bits.length ? bits.join(' · ') : t('无工具调用');
}

function toggleProc(m) {
  m.procOpen = !m.procOpen;
  m.procTouched = true;          // 用户手动开合过，收尾时就不再自动收起
  scrollBottom(true);
}

function toggleStep(s) {
  if (!s.input && !s.output) return;
  s.open = !s.open;
}

/* ============ 会话历史（左栏，读写 /api/v1/conversations） ============ */

function newThreadId() {
  // 与后端 core.chat_runtime.resolve_thread_id 对齐：前端给 id 就沿用，
  // 这样新会话在首问之前就有稳定标识，刷新左栏时不会重复建会话。
  return 'web-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8);
}

/** 后端时间统一 'YYYY-MM-DD HH:mm:ss' → 左栏显示 'MM-DD HH:mm' */
function fmtWhen(s) {
  const str = String(s || '');
  return str.length >= 16 ? str.slice(5, 16) : str;
}

function flash(text, bad) {
  sessionTip.value = text || '';
  sessionTipBad.value = !!bad;
  if (!text) return;
  const mine = text;
  setTimeout(() => { if (sessionTip.value === mine) sessionTip.value = ''; }, 3600);
}

async function loadSessions() {
  sessionLoading.value = true;
  try {
    const data = await getConversations({
      keyword: sessionKeyword.value.trim() || undefined,
      page_size: 50,
    });
    sessions.value = Array.isArray(data) ? data : (data && data.items) || [];
    sessionError.value = '';
  } catch (e) {
    sessionError.value = t('会话列表加载失败：') + (e.message || e);
  } finally {
    sessionLoading.value = false;
  }
}

function onSearchInput() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadSessions, 300);   // 防抖：别每敲一个字打一次库
}

/** 把归档的 toolCalls / subagents 还原成「执行过程」步骤（默认收起） */
function stepsFromStored(m) {
  const steps = [];
  for (const name of m.toolCalls || []) {
    steps.push({
      kind: 'tool', raw: name, name: String(name), label: t('已调用'), status: 'done',
      at: null, ms: null, input: '', output: '', depth: 0, open: false,
    });
  }
  for (const [name, out] of Object.entries(m.subagents || {})) {
    steps.push({
      kind: 'subagent', raw: 'task', name: String(name), label: t('子 Agent 已完成'), status: 'done',
      at: null, ms: null, input: '',
      output: String(out == null ? '' : out).slice(0, 800), depth: 0, open: false,
    });
  }
  return steps;
}

function newChat() {
  if (sending.value) stop();
  threadId.value = '';
  clearPending();
  msgs.value = [];
  msgs.value.push({ role: 'bot', text: WELCOME.value, welcome: true });
  flash('');
}

async function openSession(s) {
  if (sending.value) stop();
  if (s.threadId === threadId.value) return;
  try {
    const data = await getConversation(s.threadId);
    const conv = (data && data.conversation) || {};
    const list = (data && data.messages) || [];
    threadId.value = conv.threadId || s.threadId;
    msgs.value = [];
    if (!list.length) msgs.value.push({ role: 'bot', text: WELCOME.value, welcome: true });
    for (const m of list) {
      const when = fmtWhen(m.createdAt);
      if (m.role === 'user') {
        msgs.value.push({
          role: 'user', text: m.content, savedAt: m.createdAt,
          files: Array.isArray(m.attachments) ? chipsOf(m.attachments) : [],
        });
      } else if (m.role === 'assistant' || m.role === 'ai') {
        const steps = stepsFromStored(m);
        msgs.value.push({
          role: 'bot', text: m.content, streaming: false, live: '',
          steps, procOpen: false, procTouched: false, savedAt: m.createdAt,
          meta: [t('历史归档'), when, steps.length ? t('{n} 步', { n: steps.length }) : ''].filter(Boolean).join(' · '),
        });
      }
    }
    await scrollBottom(true);
  } catch (e) {
    flash(t('会话加载失败：') + (e.message || e), true);
  }
}

/** 重命名：列表内就地编辑（不用 window.prompt，内嵌浏览器/演示端可能禁用原生弹窗） */
function startRename(s) {
  editingId.value = s.threadId;
  editingTitle.value = s.title;
  nextTick(() => {
    const el = document.querySelector('.qa-session__edit');
    if (el) { el.focus(); el.select(); }
  });
}

function cancelRename() {
  editingId.value = '';
  editingTitle.value = '';
}

let renameCommitting = false;
async function commitRename(s) {
  if (editingId.value !== s.threadId || renameCommitting) return;
  const title = String(editingTitle.value || '').trim();
  renameCommitting = true;
  try {
    if (!title || title === s.title) { cancelRename(); return; }
    await renameConversation(s.threadId, title);
    s.title = title;
    editingId.value = '';
    flash(t('已重命名'));
  } catch (e) {
    flash(t('重命名失败：') + (e.message || e), true);
  } finally {
    renameCommitting = false;
  }
}

async function exportSession(s, fmt) {
  const suffix = fmt === 'json' ? 'json' : 'md';
  try {
    const { filename } = await downloadConversation(
      s.threadId, suffix, (s.title || 'conversation') + '.' + suffix,
    );
    flash(t('已导出：') + filename);
  } catch (e) {
    flash(t('导出失败：') + (e.message || e), true);
  }
}

/** 删除：页面内二次确认（同 rename 的理由，避免依赖原生 confirm） */
function askRemove(s) {
  confirmTarget.value = s;
}

function cancelRemove() {
  confirmTarget.value = null;
}

const removing = ref(false);
async function doRemove() {
  const s = confirmTarget.value;
  if (!s || removing.value) return;
  removing.value = true;
  try {
    await deleteConversation(s.threadId, { hard: 1 });
    sessions.value = sessions.value.filter((x) => x.threadId !== s.threadId);
    if (s.threadId === threadId.value) newChat();
    confirmTarget.value = null;
    flash(t('会话已删除'));
  } catch (e) {
    flash(t('删除失败：') + (e.message || e), true);
  } finally {
    removing.value = false;
  }
}

async function send(text) {
  if (sending.value) return;
  if (uploading.value) { flash(t('附件还在解析中，请稍候…'), true); return; }
  const ready = readyFiles.value;
  const typed = (text != null ? text : input.value).trim();
  // 只传了附件没写问题也算一次有效提问：默认让 AI 先做一份附件分析
  const q = typed || (ready.length ? t('请分析我上传的附件') : '');
  if (!q) return;
  const ids = ready.map((p) => p.id).filter(Boolean);
  const files = chipsOf(ready);
  const history = buildHistory();          // 先把历史快照下来，本轮提问不进 history
  const tid = threadId.value || newThreadId();
  threadId.value = tid;
  msgs.value.push({ role: 'user', text: q, files });
  input.value = '';
  clearPending();                          // 附件已随消息发出，输入区清空
  sending.value = true;

  msgs.value.push({
    role: 'bot', text: '', streaming: true, live: t('正在连接问答引擎…'),
    steps: [], procOpen: true, procTouched: false, meta: '',
  });
  const view = msgs.value[msgs.value.length - 1];   // 拿响应式代理，直接改它
  await scrollBottom(true);

  const t0 = performance.now();
  let engine = '';
  let aborted = false;
  let persisted = true;              // 后端如实告知本轮是否写入归档库
  ctrl = new AbortController();

  try {
    await askQuestionStream(
      { question: q, history, thread_id: tid, attachments: ids.length ? ids : undefined },
      {
        signal: ctrl.signal,
        onEvent: (ev) => {
          switch (ev.type) {
            case 'status':
              if (ev.thread_id) threadId.value = ev.thread_id;   // 后端裁决后的会话 id 为准
              view.live = ev.message || t('处理中…');
              break;
            case 'log': {
              // LLM 推理轮次：本轮从 chat_model_start 起算，下一条事件到达时收口
              const at = Number(ev.at_ms) || 0;
              settleLlm(view, at);
              pushStep(view, {
                kind: 'llm', raw: 'llm', name: '', label: ev.message || t('LLM 推理'),
                status: 'run', at,
              });
              view.live = ev.message || t('模型推理中…');
              break;
            }
            case 'tool_start': {
              const skill = String(ev.skill || '').trim();
              const isSkill = !!skill || ev.tool_name === 'run_skill';
              const shown = skill || ev.tool_name || 'tool';
              settleLlm(view, ev.at_ms);
              pushStep(view, {
                kind: isSkill ? 'skill' : 'tool',
                name: shown,
                raw: ev.tool_name || 'tool',
                at: ev.at_ms,
                label: ev.message || t('正在调用 {name}…', { name: shown }),
                input: String(ev.input || ''),
                depth: Number(ev.depth) || 0,
              });
              view.live = ev.message || t('正在调用 {name}…', { name: shown });
              scrollBottom(false);
              break;
            }
            case 'tool_end':
              closeStep(view, {
                raw: ev.tool_name || 'tool', ms: ev.elapsed_ms, at: ev.at_ms, output: ev.output,
              });
              view.live = t('正在整理检索结果…');
              break;
            case 'subagent_start':
              settleLlm(view, ev.at_ms);
              pushStep(view, {
                kind: 'subagent', name: ev.subagent_name || 'subagent', raw: 'task',
                at: ev.at_ms,
                label: ev.message || t('正在委派子 Agent「{name}」…', { name: ev.subagent_name || '' }),
              });
              view.live = ev.message || t('正在委派子 Agent…');
              break;
            case 'subagent_end':
              closeStep(view, {
                raw: 'task', name: ev.subagent_name,
                ms: ev.elapsed_ms, at: ev.at_ms, output: ev.output,
              });
              view.live = t('正在汇总子 Agent 结论…');
              break;
            case 'attachment_parse': {
              // 后端在 status 之后立刻推「附件解析结果」，让用户先看到「读到了什么」
              settleLlm(view, ev.at_ms);
              pushStep(view, {
                kind: 'attach',
                name: ev.name || t('附件'),
                raw: 'attach',
                at: ev.at_ms,
                status: ev.status === 'failed' ? 'stop' : 'done',
                label: ev.message || t('已解析 {name}', { name: ev.name || t('附件') }),
                output: ev.status === 'failed'
                  ? String(ev.message || t('解析失败'))
                  : [ev.format, ev.rows ? t('{n} 行', { n: ev.rows }) : '', ev.chars ? t('{n} 字符', { n: ev.chars }) : '']
                    .filter(Boolean).join(' · '),
              });
              view.live = ev.message || t('附件解析完成');
              scrollBottom(false);
              break;
            }
            case 'token':
              // 增量正文：直接 append 即打字机效果
              view.text += ev.content || '';
              scrollBottom(false);
              break;
            case 'full_text':
              // 后端裁决后的完整答复（多段工具调用时取最完整那段），以它为准
              view.text = ev.text || '';
              break;
            case 'done':
              // done 的 elapsed_ms 是请求总耗时（绝对偏移），用它收掉最后一段推理
              engine = ev.engine || '';
              if (ev.thread_id) threadId.value = ev.thread_id;
              if (ev.persisted === false) persisted = false;
              settleLlm(view, Number(ev.elapsed_ms) || null);
              break;
            case 'error':
              throw new Error(ev.message || t('流式问答失败'));
            default:
              break;
          }
        },
      },
    );
  } catch (e) {
    aborted = e && (e.name === 'AbortError' || /取消/.test(e.message || ''));
    if (!aborted && !view.text) {
      // 流式链路不可用（网关不支持 SSE / 501 等）→ 退回同步接口，功能不降级
      try {
        const r = await askQuestion(q, {
          history, thread_id: tid, attachments: ids.length ? ids : undefined,
        });
        view.text = r.answer || t('（后端未返回答案）');
        engine = r.engine || '';
        if (r.persisted === false) persisted = false;
      } catch (e2) {
        view.text = t('问答服务不可用：') + (e2.message || e2);
      }
    } else if (!aborted) {
      view.text += '\n\n' + t('（流式中断：{msg}）', { msg: e.message || e });
    }
  } finally {
    ctrl = null;
    sending.value = false;
    view.streaming = false;
    view.live = '';                                  // 收尾必须清掉“正在…”，否则会被当成还没答完
    const ms = Math.round(performance.now() - t0);
    settleLlm(view, ms);                             // 异常 / 中途中止时也要给最后一段推理收口
    markRunning(view, aborted ? 'stop' : 'done');     // 没等到 end 事件的步骤也要有终态
    // 答完自动收起：过程留在原地可查，但不占版面；用户自己开合过就尊重用户
    if (!view.procTouched) view.procOpen = false;
    if (aborted) view.text = (view.text || '') + '\n\n' + t('（已停止生成）');
    const toolN = view.steps.filter((s) => s.kind === 'tool' || s.kind === 'skill').length;
    const subN = view.steps.filter((s) => s.kind === 'subagent').length;
    view.meta = [
      engine === 'agent' ? t('Agent 推理') : engine === 'fallback' ? t('SQL 兜底') : '',
      toolN ? t('工具 {n} 次', { n: toolN }) : '',
      subN ? t('子Agent {n} 个', { n: subN }) : '',
      ms + ' ms',
      t('流式'),
      persisted ? t('已归档') : t('未归档'),
    ].filter(Boolean).join(' · ');
    await scrollBottom(true);
    if (!persisted) flash(t('本轮问答未写入归档库（会话列表可能不完整）'), true);
    loadSessions();                    // 轮次 / 标题 / 时间都会变，静默刷新左栏
  }
}

onMounted(async () => {
  msgs.value.push({ role: 'bot', text: WELCOME.value, welcome: true });
  loadSessions();
  try {
    const [s, h] = await Promise.all([getQaSuggests(), getQaHealth()]);
    suggests.value = (s && s.items ? s.items : []).map((x) => x.text);
    health.value = h;
    if (h && h.agent === false) {
      msgs.value.push({ role: 'bot', text: t('注意：后端问答当前处于 SQL 兜底模式（未启用 Agent）。'), meta: 'health' });
    }
  } catch (e) {
    msgs.value.push({ role: 'bot', text: t('推荐问题加载失败：') + (e.message || e) });
  }
});

onBeforeUnmount(() => {
  clearTimeout(searchTimer);
  clearTimeout(dragTimer);
  for (const p of pending.value) releaseThumb(p);
  // 离开页面时断开流，避免后台继续跑完整个 Agent 链路
  if (ctrl) ctrl.abort();
});
</script>
