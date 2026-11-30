/**
 * 渲染器单测：node --test scripts/markdown.test.mjs
 *
 * 重点覆盖两类风险：
 *   1) 安全 —— 外部内容（工具返回、用户提问片段）绝不能变成活标签；
 *   2) 流式容错 —— 打字机中途的半截标记不能吐出残缺 HTML。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { renderMarkdown, renderInline, escapeHtml } from '../src/utils/markdown.js';

test('escapeHtml 覆盖四个危险字符', () => {
  assert.equal(escapeHtml('a<b>&"c"'), 'a&lt;b&gt;&amp;&quot;c&quot;');
});

test('原始 HTML 被转义，不会变成活标签', () => {
  const html = renderMarkdown('<img src=x onerror=alert(1)>');
  assert.ok(!html.includes('<img'));
  assert.ok(html.includes('&lt;img'));
});

test('脚本注入被转义', () => {
  const html = renderMarkdown('结论：<script>alert(1)</script>');
  assert.ok(!/<script/i.test(html));
});

test('行内粗体 / 斜体 / 删除线', () => {
  const html = renderInline('a **b** c *d* e ~~f~~');
  assert.ok(html.includes('<strong>b</strong>'));
  assert.ok(html.includes('<em>d</em>'));
  assert.ok(html.includes('<del>f</del>'));
});

test('行内代码内部不再解析粗体', () => {
  const html = renderInline('`a**b**c`');
  assert.equal(html, '<code class="md-code">a**b**c</code>');
});

test('行内代码里的尖括号被转义', () => {
  const html = renderInline('`List<String>`');
  assert.equal(html, '<code class="md-code">List&lt;String&gt;</code>');
});

test('链接只认 http(s) 且带 noopener', () => {
  const ok = renderInline('[文档](https://example.com/a?b=1&c=2)');
  assert.ok(ok.includes('href="https://example.com/a?b=1&amp;c=2"'));
  assert.ok(ok.includes('rel="noopener noreferrer"'));
  assert.ok(ok.includes('target="_blank"'));
  // 非 http 协议不生成 a 标签（避免 javascript:）
  const bad = renderInline('[x](javascript:alert(1))');
  assert.ok(!bad.includes('<a '));
});

test('未闭合的 ** 原样输出，不产生半截标签', () => {
  const html = renderInline('正在生成 **结论');
  assert.ok(!html.includes('<strong>'));
  assert.ok(html.includes('**结论'));
});

test('整行加粗提升为小节标题', () => {
  const html = renderMarkdown('**口径与数据范围**\n\n- 表：mes_tightening_result');
  assert.ok(html.includes('<h3 class="md-h md-h2">口径与数据范围</h3>'));
  assert.ok(html.includes('<ul class="md-list">'));
});

test('「结论」小节后的第一段加 md-lead', () => {
  const html = renderMarkdown('**结论**\n\n99.49% 这个数字准确。\n\n## 口径\n\n表：x');
  assert.ok(html.includes('<p class="md-lead">99.49% 这个数字准确。</p>'));
  // 后续段落不再带 lead
  assert.equal((html.match(/md-lead/g) || []).length, 1);
});

test('## 标题映射为带主色条的 md-h2', () => {
  const html = renderMarkdown('## 结论\n\n正文');
  assert.ok(html.includes('<h4 class="md-h md-h2">结论</h4>'));
});

test('段落开头的「**小标题**：」带 md-block 分层', () => {
  const html = renderMarkdown('**能查什么**：总装过站与工步履历。\n\n**限制**：只读。');
  assert.equal((html.match(/<p class="md-block">/g) || []).length, 2);
  // 小标题在段中（不是开头）时不该触发
  assert.ok(renderMarkdown('前缀 **粗体**：后续').startsWith('<p>'));
  // 只有冒号、没有小标题的普通段落也不该触发
  assert.ok(renderMarkdown('口径：表 x').startsWith('<p>'));
});

test('表格：对齐、数字列标记、首列加粗', () => {
  const md = [
    '| 维度 | 数值 | 说明 |',
    '| --- | ---: | :---: |',
    '| 全期 OK | 228,867 | 总计 |',
    '| 分段 | 99.49% | 均值 |',
  ].join('\n');
  const html = renderMarkdown(md);
  assert.ok(html.includes('<div class="md-table-wrap"><table class="tbl md-table">'));
  assert.ok(html.includes('<th class="is-right">数值</th>'));
  assert.ok(html.includes('<th class="is-center">说明</th>'));
  assert.ok(html.includes('<td class="is-num">228,867</td>'));
  assert.ok(html.includes('<td class="is-num">99.49%</td>'));
  // 文字单元格不加 is-num
  assert.ok(html.includes('<td>总计</td>'));
});

test('表格单元格内的行内代码不会被竖线切断', () => {
  const md = ['| 表 | 行数 |', '| --- | --- |', '| `jac_conversation` | 21 |'].join('\n');
  const html = renderMarkdown(md);
  assert.ok(html.includes('<code class="md-code">jac_conversation</code>'));
});

test('有序 / 无序列表与一级嵌套', () => {
  const md = ['1. 先取数', '2. 再判异', '  - 子项 A', '  - 子项 B', '3. 给结论'].join('\n');
  const html = renderMarkdown(md);
  assert.ok(html.includes('<ol class="md-list">'));
  assert.ok(html.includes('<ul class="md-list">'));
  assert.equal((html.match(/<li>/g) || []).length, 5);
});

test('置信度 A/B/C 渲染成彩色徽标', () => {
  assert.ok(renderInline('置信度：A').includes('<span class="md-badge is-a">A</span>'));
  assert.ok(renderInline('置信度：**B**').includes('<span class="md-badge is-b">B</span>'));
  assert.ok(renderInline('置信度: C').includes('<span class="md-badge is-c">C</span>'));
  // 模型两种写法都有：冒号可省，且常包在粗体里
  assert.ok(renderInline('**置信度 A**（全量取数）').includes('<span class="md-badge is-a">A</span>'));
  // 不要误伤「置信度 AB 对比」这类普通表述
  assert.ok(!renderInline('置信度 AB 对比').includes('md-badge'));
});

test('# 文档标题与 ## 小节标题字号分层', () => {
  const html = renderMarkdown('# 整体拧紧合格率\n\n## 一、结论\n\n正文');
  assert.ok(html.includes('<h3 class="md-h md-h1">整体拧紧合格率</h3>'));
  assert.ok(html.includes('<h4 class="md-h md-h2">一、结论</h4>'));
});

test('未闭合的围栏代码容错成完整 pre 块', () => {
  const html = renderMarkdown('正文\n\n```sql\nSELECT 1');
  assert.ok(html.includes('<pre class="md-pre"><code>SELECT 1</code></pre>'));
  assert.ok(html.includes('<p>正文</p>'));
});

test('代码块带语言标签与复制按钮', () => {
  const html = renderMarkdown('```sql\nSELECT 1\n```');
  assert.ok(html.startsWith('<div class="md-fig">'));
  assert.ok(html.includes('<span class="md-fig__lang">sql</span>'));
  assert.ok(html.includes('<button class="md-copy" type="button">'));
  // 没写语言时不能留空标签
  assert.ok(renderMarkdown('```\nx\n```').includes('<span class="md-fig__lang">text</span>'));
});

test('长表默认折叠，短表不折叠', () => {
  const rows = Array.from({ length: 20 }, (_, i) => `| r${i} | ${i} |`);
  const long = renderMarkdown(['| id | n |', '| --- | --- |', ...rows].join('\n'));
  assert.ok(long.includes('<details class="md-fold">'));
  assert.ok(long.includes('共 20 行，点击展开'));
  assert.ok(long.includes('<table class="tbl md-table">'));
  const short = renderMarkdown(['| id | n |', '| --- | --- |', '| a | 1 |'].join('\n'));
  assert.ok(!short.includes('<details'));
  // 导出 / 单测场景可以关掉折叠
  const flat = renderMarkdown(['| id | n |', '| --- | --- |', ...rows].join('\n'), { fold: false });
  assert.ok(!flat.includes('<details'));
});

test('引用与分隔线', () => {
  const html = renderMarkdown('> 注意 P-TMP 双语义\n\n---\n\n尾部');
  assert.ok(html.includes('<blockquote class="md-quote">注意 P-TMP 双语义</blockquote>'));
  assert.ok(html.includes('<hr class="md-hr" />'));
});

test('段内换行保留为 <br>', () => {
  const html = renderMarkdown('第一行\n第二行');
  assert.equal(html, '<p>第一行<br />第二行</p>');
});

test('流式半张表格行降级为段落，不崩', () => {
  const html = renderMarkdown('| 维度 | 数值 |');
  assert.ok(html.includes('<p>'));
  assert.ok(!html.includes('<table'));
});

test('空输入返回空串', () => {
  assert.equal(renderMarkdown(''), '');
  assert.equal(renderMarkdown(null), '');
});
