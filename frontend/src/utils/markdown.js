/**
 * 极简 Markdown → HTML 渲染器（零依赖）
 *
 * 为什么不用 marked：本项目的答案文本来自我们自己的 Agent，语法子集很窄
 * （四段式骨架 + 表格 + 行内代码 + 列表 + 加粗），自研可以做到
 *   1) 只覆盖实际出现的语法，样式完全吃 dashboard.css 的主题变量；
 *   2) 先整体转义、再生成我们自己认识的标签，天然没有 XSS 面
 *      （不解析 HTML 块、不允许 raw html、链接只认 http(s)）；
 *   3) 流式容错：未闭合的围栏 / 加粗 / 半张表格行都能安全降级成文本，
 *      不会在打字机过程中吐出半截标签。
 *
 * 支持：
 *   围栏代码 ``` / ~~~（可未闭合）、# ~ ####、**整行加粗**（当作小节标题）、
 *   表格（对齐 + 数字列标记）、有序/无序列表（缩进一级嵌套）、> 引用、--- 分隔线、
 *   段落（行内换行 <br>）、行内代码、**粗体**、*斜体*、~~删除~~、[文本](http 链接)
 *
 * 语义增强：`置信度：A|B|C` 渲染成彩色徽标；「结论」小节后的第一段加高亮底纹；
 * 代码块包成 `.md-fig`（语言标签 + 复制按钮）；超过 `DEFAULT_FOLD_ROWS` 行的表格
 * 折叠进 `<details>`，避免几十行明细把结论顶出屏幕。
 *
 * 不支持（答案里不会出现，出现则按纯文本安全输出）：
 *   嵌套表格、脚注、HTML 块、数学公式。
 */

import { t } from '../i18n/translate.js';

const ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' };

/** HTML 转义。所有落到 HTML 里的文本都必须先过这里。 */
export function escapeHtml(s) {
  return String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ESC_MAP[c]);
}

/* ------------------------------------------------------------------ */
/* 行内                                                                */
/* ------------------------------------------------------------------ */

/** 粗体 / 斜体 / 删除线 / 链接 / 置信度徽标。入参是「尚未转义」的纯文本。 */
function inlineEmphasis(raw) {
  let out = escapeHtml(raw);

  // 链接：只认 http(s)，协议白名单从源头上堵住 javascript: 之类
  out = out.replace(
    /\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g,
    (_m, label, url) => '<a class="md-a" href="' + url + '" target="_blank" rel="noopener noreferrer">' + label + '</a>',
  );

  // 粗体先于斜体：`**x**` 处理完就不再残留 *，斜体规则不会误吃
  // (?!\s) / [^\s] 保证 `**` 后紧跟空格时按字面输出，容忍流式未闭合
  out = out.replace(/\*\*(?!\s)([^\n]*?[^\s])\*\*/g, '<strong>$1</strong>');
  out = out.replace(/__(?!\s)([^\n]*?[^\s])__/g, '<strong>$1</strong>');
  out = out.replace(/(^|[^*\w])\*(?!\s)([^*\n]+?)\*(?!\*)/g, '$1<em>$2</em>');
  out = out.replace(/~~([^~\n]+)~~/g, '<del>$1</del>');

  // 置信度徽标：答案里写作「置信度：A」「置信度 A」「置信度：**A**」（粗体已先变成 <strong>）
  // 冒号可有可无（模型两种都写），右侧加边界避免吃掉「置信度 AB 对比」这类表述
  out = out.replace(/置信度[ \t]*[：:]?[ \t]*(?:<strong>)?([ABC])(?:<\/strong>)?(?![A-Za-z0-9])/g, (_m, lvl) => {
    const cls = lvl === 'A' ? 'is-a' : lvl === 'B' ? 'is-b' : 'is-c';
    return t('置信度：') + '<span class="md-badge ' + cls + '">' + lvl + '</span>';
  });

  return out;
}

/**
 * 行内渲染：先把 `代码 span` 切出来（内部不再解析任何标记），剩下的才走强调规则。
 * 这样 `**` 出现在代码里不会被当成粗体。
 */
export function renderInline(raw) {
  const text = String(raw == null ? '' : raw);
  const parts = [];
  const re = /`([^`\n]+)`/g;
  let last = 0;
  let m;
  while ((m = re.exec(text))) {
    if (m.index > last) parts.push({ code: false, s: text.slice(last, m.index) });
    parts.push({ code: true, s: m[1] });
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push({ code: false, s: text.slice(last) });
  if (!parts.length) parts.push({ code: false, s: text });

  return parts
    .map((p) => (p.code ? '<code class="md-code">' + escapeHtml(p.s) + '</code>' : inlineEmphasis(p.s)))
    .join('');
}

/* ------------------------------------------------------------------ */
/* 块级：表格                                                          */
/* ------------------------------------------------------------------ */

const SEP_CELL = /^:?-{2,}:?$/;

function isTableSeparator(line) {
  const s = String(line || '').trim();
  if (!s.includes('-')) return false;
  const cells = splitCells(s);
  return cells.length > 0 && cells.every((c) => SEP_CELL.test(c.replace(/\s+/g, '')));
}

/**
 * 按 `|` 切单元格，但跳过行内代码里的竖线（`a|b` 这种代码内容不能被切碎）。
 * 首尾的裸 `|` 是边框，去掉。
 */
function splitCells(line) {
  const s = String(line || '').trim();
  const cells = [];
  let buf = '';
  let inCode = false;
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (ch === '\\' && s[i + 1] === '|') { buf += '|'; i++; continue; }
    if (ch === '`') { inCode = !inCode; buf += ch; continue; }
    if (ch === '|' && !inCode) { cells.push(buf); buf = ''; continue; }
    buf += ch;
  }
  cells.push(buf);
  // 去掉首尾空单元（对应行首/行尾的裸边框）
  if (cells.length && cells[0].trim() === '') cells.shift();
  if (cells.length && cells[cells.length - 1].trim() === '') cells.pop();
  return cells.map((c) => c.trim());
}

/** 数字单元格（含百分号 / 常见单位）：右对齐 + 等宽，表格扫读时列才对得齐 */
const NUMERIC = /^[-+]?[0-9][0-9,.]*\s*(%|‰|℃|ms|s|pp|台|条|个|次|分|天|万|N·m)?$/;

function cellClass(text) {
  return NUMERIC.test(text.replace(/[*_~`]/g, '').trim()) ? ' class="is-num"' : '';
}

function alignClass(spec) {
  const s = String(spec || '').trim();
  const left = s.startsWith(':');
  const right = s.endsWith(':');
  if (left && right) return ' class="is-center"';
  if (right) return ' class="is-right"';
  return '';
}

function renderTable(header, aligns, rows, opts) {
  const { fold = true, foldRows = DEFAULT_FOLD_ROWS } = opts || {};
  const th = header.map((c, i) => '<th' + alignClass(aligns[i]) + '>' + renderInline(c) + '</th>').join('');
  const body = rows
    .map((cells) => {
      const tds = header.map((_h, i) => '<td' + cellClass(cells[i] || '') + '>' + renderInline(cells[i] || '') + '</td>');
      return '<tr>' + tds.join('') + '</tr>';
    })
    .join('');
  const table =
    '<table class="tbl md-table">' +
    '<thead><tr>' + th + '</tr></thead>' +
    (body ? '<tbody>' + body + '</tbody>' : '') +
    '</table>';
  // 长表默认折叠：答案里出现几十行明细时，整页会被一张表顶到看不见结论
  if (fold && rows.length > foldRows) {
    return (
      '<details class="md-fold">' +
      '<summary class="md-fold__sum">' +
      escapeHtml(t('共 {n} 行，点击展开', { n: rows.length })) +
      '</summary>' +
      '<div class="md-table-wrap">' + table + '</div>' +
      '</details>'
    );
  }
  return '<div class="md-table-wrap">' + table + '</div>';
}

/* ------------------------------------------------------------------ */
/* 块级：列表                                                          */
/* ------------------------------------------------------------------ */

const LIST_ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

function listToHtml(items) {
  if (!items.length) return '';
  const base = items[0].indent;
  let html = '';
  let cur = null;
  let buf = [];
  let i = 0;

  const flush = () => {
    if (!buf.length || !cur) return;
    html += '<' + cur + ' class="md-list">' + buf.join('') + '</' + cur + '>';
    buf = [];
  };

  while (i < items.length) {
    const it = items[i];
    if (it.indent > base) {
      // 收集一段更深的条目，递归成子列表，挂到上一个 <li> 里
      const sub = [];
      while (i < items.length && items[i].indent > base) { sub.push(items[i]); i++; }
      const inner = listToHtml(sub);
      if (buf.length) buf[buf.length - 1] = buf[buf.length - 1].replace(/<\/li>$/, inner + '</li>');
      else html += inner;
      continue;
    }
    const want = it.ordered ? 'ol' : 'ul';
    if (cur !== want) { flush(); cur = want; }
    buf.push('<li>' + renderInline(it.text) + '</li>');
    i++;
  }
  flush();
  return html;
}

/* ------------------------------------------------------------------ */
/* 主流程                                                             */
/* ------------------------------------------------------------------ */

const HEADING = /^(#{1,6})\s+(.*?)\s*#*\s*$/;
/** LLM 最常用的「伪标题」：整行就是一个 **小节名**（如 `**结论**`） */
const PSEUDO_HEADING = /^\s*\*\*([^*\n]{1,24})\*\*\s*[：:]?\s*$/;
const HRULE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;
const QUOTE = /^\s*>\s?/;
const FENCE = /^\s*(```|~~~)\s*([\w+#.-]*)\s*$/;
/** 段落开头的「**小标题**：」——模型最常用的一行式小节，给了它层次才能扫读 */
const PARA_LEAD = /^\s*\*\*(?!\s)[^*\n]{1,20}[^\s*]\*\*\s*[：:]/;

/** 超过这么多行就折叠（答案里的明细表没人逐行读） */
export const DEFAULT_FOLD_ROWS = 15;

function isBlockStart(line) {
  return (
    FENCE.test(line) ||
    HEADING.test(line) ||
    PSEUDO_HEADING.test(line) ||
    HRULE.test(line) ||
    QUOTE.test(line) ||
    LIST_ITEM.test(line) ||
    /^\s*\|/.test(line)
  );
}

/**
 * 把 Markdown 文本渲染成 HTML 字符串。
 * @param {string} src
 * @param {{fold?: boolean, foldRows?: number}} [options]
 *   `fold` 关闭后长表不折叠（单测 / 导出场景要完整表）
 * @returns {string} 可直接 v-html 的 HTML
 */
export function renderMarkdown(src, options) {
  const opts = { fold: true, foldRows: DEFAULT_FOLD_ROWS, ...(options || {}) };
  const text = String(src == null ? '' : src).replace(/\r\n?/g, '\n');
  const lines = text.split('\n');
  const out = [];
  let i = 0;
  let leadPending = false;   // 上一个块是「结论」小节标题 → 下一段做主结论高亮

  while (i < lines.length) {
    const line = lines[i];

    // 空行
    if (!line.trim()) { i++; continue; }

    // 围栏代码（未闭合时容错：剩余全部归入代码块）
    const fence = FENCE.exec(line);
    if (fence) {
      const marker = fence[1];
      const lang = fence[2] || '';
      const body = [];
      i++;
      while (i < lines.length && !new RegExp('^\\s*' + marker + '\\s*$').test(lines[i])) {
        body.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;   // 跳过收尾围栏
      // 代码块带标题栏：语言名 + 一键复制。按钮文案由 MarkdownView 做事件委派，
      // 点击时从同级的 <pre><code> 里取原始文本（不靠 data-* 传内容，避开转义问题）。
      out.push(
        '<div class="md-fig">' +
        '<div class="md-fig__bar">' +
        '<span class="md-fig__lang">' + escapeHtml(lang || 'text') + '</span>' +
        '<button class="md-copy" type="button">' + escapeHtml(t('复制')) + '</button>' +
        '</div>' +
        '<pre class="md-pre"><code>' + escapeHtml(body.join('\n')) + '</code></pre>' +
        '</div>',
      );
      leadPending = false;
      continue;
    }

    // # 标题
    const h = HEADING.exec(line);
    if (h) {
      const lvl = Math.min(4, h[1].length);
      const tag = 'h' + Math.min(6, lvl + 2);
      out.push('<' + tag + ' class="md-h md-h' + lvl + '">' + renderInline(h[2]) + '</' + tag + '>');
      leadPending = /结论/.test(h[2]);
      i++;
      continue;
    }

    // **伪标题**
    const ph = PSEUDO_HEADING.exec(line);
    if (ph) {
      out.push('<h3 class="md-h md-h2">' + renderInline(ph[1]) + '</h3>');
      leadPending = /结论/.test(ph[1]);
      i++;
      continue;
    }

    // 表格：本行含 | 且下一行是分隔行
    if (line.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const header = splitCells(line);
      const aligns = splitCells(lines[i + 1]);
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(splitCells(lines[i]));
        i++;
      }
      out.push(renderTable(header, aligns, rows, opts));
      leadPending = false;
      continue;
    }

    // 分隔线
    if (HRULE.test(line)) {
      out.push('<hr class="md-hr" />');
      leadPending = false;
      i++;
      continue;
    }

    // 引用
    if (QUOTE.test(line)) {
      const bufLines = [];
      while (i < lines.length && QUOTE.test(lines[i])) {
        bufLines.push(lines[i].replace(QUOTE, ''));
        i++;
      }
      out.push('<blockquote class="md-quote">' + bufLines.map((l) => renderInline(l)).join('<br />') + '</blockquote>');
      leadPending = false;
      continue;
    }

    // 列表（收集连续条目，缩进交给 listToHtml 递归）
    if (LIST_ITEM.test(line)) {
      const items = [];
      while (i < lines.length && LIST_ITEM.test(lines[i])) {
        const m = LIST_ITEM.exec(lines[i]);
        items.push({ indent: m[1].replace(/\t/g, '  ').length, ordered: /\d/.test(m[2]), text: m[3] });
        i++;
      }
      out.push(listToHtml(items));
      leadPending = false;
      continue;
    }

    // 段落：吃到空行或下一个块开始为止；同一段内的换行保留成 <br>
    const para = [];
    while (i < lines.length && lines[i].trim() && !(para.length && isBlockStart(lines[i]))) {
      para.push(lines[i]);
      i++;
    }
    // 三种段落形态：结论段（高亮）> 「小标题：正文」（左侧竖线分层）> 普通段落
    const cls = leadPending
      ? ' class="md-lead"'
      : (PARA_LEAD.test(para[0]) ? ' class="md-block"' : '');
    out.push('<p' + cls + '>' + para.map((l) => renderInline(l)).join('<br />') + '</p>');
    leadPending = false;
  }

  return out.join('');
}

/** 答案里是否还有 Markdown 结构（给单测 / 调试用） */
export function looksLikeMarkdown(src) {
  return /(\*\*|^\s*[#>|]|\n\s*[-*+]\s|\n\s*\d+[.)]\s)/m.test(String(src || ''));
}

export default renderMarkdown;
