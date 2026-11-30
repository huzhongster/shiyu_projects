/**
 * 布局高度链的守卫测试。
 *
 * 背景：智能问答的输入框曾经整块看不见。原因不是组件写坏了，而是
 * `html` 没有确定高度 → `body{height:100%}` 与 `#app` / `.home-page` /
 * `.ask` 上的百分比高度全部退化成 `auto` → `.ask__list` 的
 * `flex:1; overflow-y:auto` 永远不触发内部滚动，内容把输入区顶到视口之外，
 * 而 `body{overflow:hidden}` 让页面也无法滚动。
 *
 * 这类回归有三个特点，光靠肉眼守不住：
 * 1. **零报错**。删掉一行 `height: 100%` 不会报错、不会白屏，只是有块东西没了。
 * 2. **自动化点得到**。Playwright 的 click 会 scrollIntoView，而 `overflow:hidden`
 *    的祖先仍是可编程滚动的容器 —— 脚本绿、真人看不见。
 * 3. **只在大内容时暴露**。空会话看不出问题，12 张推荐卡铺开才越界。
 *
 * 所以这里直接把「高度链的每一环」和「添加按钮的服务端」固化成断言。
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const ROOT = new URL('../', import.meta.url);
const read = (rel) => readFileSync(new URL(rel, ROOT), 'utf8');

/**
 * 取出某个选择器的声明体（支持嵌套，按花括号配对）。
 * @param {string} source 样式源码
 * @param {string} selector 选择器（按字面量匹配，**不是**正则）
 * @returns {string|null} 花括号内的文本；找不到返回 null
 */
function extractRule(source, selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const opening = new RegExp(`(?:^|[\\s,}])${escaped}\\s*\\{`, 'm').exec(source);
  if (!opening) return null;
  const start = opening.index + opening[0].length - 1;
  let depth = 0;
  for (let i = start; i < source.length; i += 1) {
    if (source[i] === '{') depth += 1;
    else if (source[i] === '}') {
      depth -= 1;
      if (depth === 0) return source.slice(start + 1, i);
    }
  }
  return null;
}

const dashboard = read('src/assets/css/dashboard.css');
const appVue = read('src/App.vue');
const homeVue = read('src/views/Home.vue');
const askVue = read('src/views/ask/index.vue');
const indexHtml = read('index.html');

test('dashboard.css：html 与 body 都有确定高度（百分比链的起点）', () => {
  const html = extractRule(dashboard, 'html');
  assert.ok(html, 'dashboard.css 里找不到 html 规则');
  assert.match(html, /height:\s*100%/, 'html 必须 height: 100%，否则 body 的 100% 无效');

  const body = extractRule(dashboard, 'body');
  assert.ok(body, 'dashboard.css 里找不到 body 规则');
  assert.match(body, /height:\s*100%/, 'body 必须 height: 100%，min-height 不能替代');
  assert.doesNotMatch(
    body,
    /min-height:\s*100vh/,
    'body 不要再留 min-height: 100vh：它不产生确定高度，只会误导后来人以为已处理',
  );
  assert.match(body, /overflow:\s*hidden/, 'body 保持 overflow: hidden，滚动交给页面内部的列表');
});

test('index.html：样式表到位前 #app 就已经满高（首屏不跳）', () => {
  const inline = extractRule(indexHtml, 'html, body');
  assert.ok(inline, 'index.html 内联样式里找不到 `html, body` 规则');
  assert.match(inline, /height:\s*100%/, '内联 html/body 也要 height: 100%');

  const boot = extractRule(indexHtml, '#app');
  assert.ok(boot, 'index.html 内联样式里找不到 #app 规则');
  assert.match(boot, /height:\s*100%/, '#app 要在 JS 包加载前就撑满');
});

test('App.vue： #app 撑满且可压缩', () => {
  const rule = extractRule(appVue, '#app');
  assert.ok(rule, 'App.vue 里找不到 #app 规则');
  assert.match(rule, /height:\s*100%/);
  assert.match(rule, /min-height:\s*0/, '#app 需要 min-height: 0，否则子元素的 flex 收缩失效');
});

test('Home.vue：外壳两段（.home-page / .content-body）都限制了高度', () => {
  const page = extractRule(homeVue, '.home-page');
  assert.ok(page, 'Home.vue 里找不到 .home-page 规则');
  assert.match(page, /height:\s*100%/, '.home-page 要撑满 #app');
  assert.match(page, /min-height:\s*0/, '.home-page 需要 min-height: 0');

  const body = extractRule(homeVue, '.content-body');
  assert.ok(body, 'Home.vue 里找不到 .content-body 规则');
  assert.match(body, /flex:\s*1/, '.content-body 要吃掉剩余高度');
  assert.match(body, /min-height:\s*0/, '.content-body 需要 min-height: 0，否则子页面拿到 auto 高度');
  assert.match(body, /overflow:\s*hidden/, '.content-body 自管滚动，不许溢出到窗口');
});

test('views/ask：列表内部滚动 + 输入区不可压缩', () => {
  const page = extractRule(askVue, '.ask');
  assert.ok(page, 'views/ask/index.vue 里找不到 .ask 规则');
  assert.match(page, /height:\s*100%/);
  assert.match(page, /min-height:\s*0/, '.ask 需要 min-height: 0');
  assert.match(page, /max-height:\s*100%/, '.ask 不能超过外壳给出的高度');

  const list = extractRule(askVue, '.ask__list');
  assert.ok(list, '找不到 .ask__list 规则');
  assert.match(list, /flex:\s*1/, '消息列表要吃掉剩余高度');
  assert.match(list, /min-height:\s*0/, '消息列表需要 min-height: 0，否则不收缩、永不内部滚动');
  assert.match(list, /overflow-y:\s*auto/, '消息列表必须自己滚，不能靠窗口滚');

  const bottom = extractRule(askVue, '.ask__bottom');
  assert.ok(bottom, '找不到 .ask__bottom 规则');
  assert.match(
    bottom,
    /flex:\s*0\s+0\s+auto|flex-shrink:\s*0/,
    '输入区必须 flex: 0 0 auto，被列表挤掉就等于「没有输入框」',
  );
});

test('views/ask：会话 id 进 URL，路由变化会同步会话状态', () => {
  assert.match(
    askVue,
    /watch\(\s*\(\)\s*=>\s*route\.params\.threadId/,
    '必须有 threadId 的 watcher：组件被复用时不重挂载，只有 watcher 能感知切换',
  );
  assert.match(askVue, /function syncFromRoute\(/, '路由同步要收敛到一个函数，避免两处逻辑走偏');
  assert.match(askVue, /if \(id === chat\.threadId\) return;/, '同 id 变化必须忽略，否则 replace 会打转');

  // 侧栏「添加」/「新对话」按钮走的是事件总线：Home.vue emit，本页必须 on/off 成对出现。
  // on/off 的第二个参数必须是**同一个稳定引用**，否则卸载时 off 不掉，切页再回来
  // 就会重复注册、一次点击连开好几个会话（所以不直接传 startNew，改传包装函数）。
  const onHandler = askVue.match(/bus\.on\('new-ask',\s*([A-Za-z_$][\w$]*)\)/);
  const offHandler = askVue.match(/bus\.off\('new-ask',\s*([A-Za-z_$][\w$]*)\)/);
  assert.ok(onHandler, '必须监听 new-ask，否则「添加」不出新会话');
  assert.ok(offHandler, '卸载时要 off，避免重复注册');
  assert.equal(offHandler[1], onHandler[1], 'on / off 必须用同一个函数引用，否则 off 不掉');
  assert.match(homeVue, /bus\.emit\('new-ask'/, 'Home.vue 的「添加」按钮要发 new-ask');
  assert.match(
    homeVue,
    /@new="startNewAsk"/,
    '侧栏对话历史里的「新对话」按钮要接到 startNewAsk',
  );

  // 一次点击会同时触发路由和事件，新建必须是幂等的，否则会连造两个 id；
  // 但用户主动点按钮（force）时要真的换一个 id，否则按钮看起来没反应。
  assert.match(
    askVue,
    /if \(!force && !chat\.msgs\.length && !chat\.sending && chat\.threadId\)/,
    'startNew 必须幂等：非主动触发时，停在空会话上不要再换一个 id',
  );
  assert.match(
    askVue,
    /function onNewAsk\(payload\)[\s\S]{0,200}startNew\(payload === true \|\| payload\?\.force === true\)/,
    '主动点击要带 force，才能拿到可见反馈',
  );
});

test('store/chat：没发过言的会话不在服务端，别去请求它', () => {
  const store = read('src/store/chat.js');
  assert.match(store, /const unsaved = new Set\(\)/, '要记住本地新建、尚未落库的会话 id');
  assert.match(store, /unsaved\.add\(chat\.threadId\)/, 'newThread 要把新 id 记进清单');
  assert.match(store, /unsaved\.delete\(chat\.threadId\)/, '发问后会话就落库了，要从清单里摘掉');
  assert.match(
    store,
    /if \(unsaved\.has\(threadId\)\) \{/,
    'openThread 命中清单时要在本地清空，不能打一个注定 404 的请求',
  );
  assert.match(
    store,
    /err\?\.status === 404/,
    '刷新后清单会丢，「会话不存在」必须降级成空会话，而不是报错横幅',
  );
});

/**
 * AI 人效详情页「底部展示不完整」的守卫。
 *
 * 这一页的面板都是 `.page-content`（display:grid + overflow-y:auto）的直接子项，
 * 而全局 `.panel` 带 `overflow-x: auto`。这两件事凑在一起会同时引出两个
 * 既不报错、也点不出来、只能靠测量的坑：
 *
 * 1. **面板被压扁。** 滚动容器（overflow 非 visible）作为网格项参与「自动行高」
 *    计算时贡献是 0。于是明细表 / 核算参数只剩 padding：offsetHeight 26px，
 *    而 scrollHeight 分别是 594 / 451 —— 内容被裁在卡片里，看着就是「没加载出来」。
 *    趋势图因为自己写了 `min-height: 23rem` 才侥幸逃过。
 * 2. **面板被横向撑爆。** 滚动容器里的隐式网格列按 `auto` 解析时取的是内容的
 *    max-content 宽度；明细表的 el-table 列宽是固定像素、合计 ~1568px，于是整列
 *    被撑到 1594px，所有子项跟着拉宽，再被 `overflow-x: hidden` 悄悄裁掉 ——
 *    右侧几列既看不见也滚不到。实测 850/1440/1920 三种宽度下都是 1594px。
 *
 * 修法就两条，都必须写在这一页（全局 .panel 动不得，别的页在依赖它）。
 */
test('AI 人效：面板不能被全局 .panel 的 overflow 拖垮', () => {
  const effVue = read('src/views/core/efficiencyAnalysis/index.vue');

  // 前提校验：全局 .panel 仍然是横向滚动容器。哪天它不再是了，本页的覆盖就可以删。
  const panelRule = extractRule(dashboard, '.panel');
  assert.ok(panelRule, 'dashboard.css 里找不到 .panel 规则');
  assert.match(
    panelRule,
    /overflow-x:\s*auto/,
    '全局 .panel 已不再横向滚动 —— 那时可以把本页的 overflow 覆盖一起删掉',
  );

  const content = extractRule(effVue, '.page-content');
  assert.ok(content, 'AI 人效的 .page-content 规则不见了');
  assert.match(
    content,
    /grid-template-columns:\s*minmax\(0,\s*1fr\)/,
    '滚动容器的隐式列会取 max-content 宽度，必须显式钉成 minmax(0, 1fr)',
  );

  const override = extractRule(effVue, '.page-content > .panel');
  assert.ok(override, 'AI 人效页缺少 .page-content > .panel 覆盖');
  assert.match(
    override,
    /overflow:\s*visible/,
    '面板必须是 overflow: visible，否则自己成了滚动容器后被压成只剩 padding',
  );
  assert.doesNotMatch(
    override,
    /overflow(-[xy])?:\s*(auto|scroll|hidden|clip)/,
    '这里不能再把面板变回滚动容器，否则行高又会塌',
  );

  // 敢把 overflow 放开，是因为宽表由 DataTable 自己横向滚，不需要面板兜底。
  const table = extractRule(read('src/components/DataTable.vue'), '.table-shell');
  assert.ok(table, 'DataTable 的 .table-shell 规则不见了');
  assert.match(table, /width:\s*100%/, '明细表外层要撑满面板宽度');
  assert.match(table, /overflow:\s*hidden/, '明细表自己管横向滚动，面板才敢放开 overflow');
});
