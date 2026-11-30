/**
 * 生产运营两页的**交互缺陷守卫**测试（F1~F6）。
 *
 * 这批 bug 的共同点：控制台零报错、接口零异常，只是「页面安静地显示错的东西」。
 * 光靠肉眼回归很容易漏，所以把「修复后必须成立的源码事实」钉在这里：
 *
 * - F1 请求时序：筛选连点时，旧响应不能覆盖新状态
 * - F2 报警码防抖：只有报警码输入框等 300ms，下拉立刻生效
 * - F3 建议失败可见：接口挂了不能长得像「规则没触发」
 * - F4 加载中不出空态：`v-if` 必须含 `loading ||`，空态才有 `!loading`
 * - F5 门禁值：`ready` 且真给了值才显示（与 CaliberDrawer 同一规则）
 * - F6 工单抽屉：高亮工位时标题写明「全线」，不假装筛过行
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { useRequestGuard } from '../src/views/production/useRequestGuard.js';

const ROOT = new URL('../', import.meta.url);
const read = (rel) => readFileSync(new URL(rel, ROOT), 'utf8');

const PROD = 'src/views/production/';

// --------------------------------------------------------------------------- //
// F1 请求时序守卫                                                              //
// --------------------------------------------------------------------------- //
test('请求守卫只让最后一个 token 生效', () => {
  const guard = useRequestGuard();

  const first = guard.begin();
  const second = guard.begin();

  assert.equal(guard.isCurrent(first), false, '被后发请求顶掉，旧 token 必须失效');
  assert.equal(guard.isCurrent(second), true);
});

test('token 单调递增，不会复用', () => {
  const guard = useRequestGuard();
  const tokens = Array.from({ length: 20 }, () => guard.begin());

  assert.equal(new Set(tokens).size, tokens.length, 'token 复用会让旧响应复活');
  for (let i = 1; i < tokens.length; i += 1) {
    assert.ok(tokens[i] > tokens[i - 1], `token 必须递增：${tokens}`);
  }
});

test('invalidate 之后所有在途请求都算过期', () => {
  const guard = useRequestGuard();
  const inflight = guard.begin();

  guard.invalidate();

  assert.equal(guard.isCurrent(inflight), false, '组件卸载后不该再写状态');
});

test('两个守卫互相独立，互不判过期', () => {
  const board = useRequestGuard();
  const advice = useRequestGuard();

  const boardToken = board.begin();
  advice.begin();

  assert.equal(board.isCurrent(boardToken), true, '建议刷新不能把板子请求判成过期');
});

/** 五个 loader 都必须用过守卫，漏一个就等于该面板还在被旧响应覆盖。 */
const GUARDED = [
  ['planAchievement/index.vue', 'planAchievement/index.vue'],
  ['downtimeAnalysis/index.vue', 'downtimeAnalysis/index.vue'],
  ['planAchievement/OrderDrawer.vue', 'planAchievement/OrderDrawer.vue'],
  ['downtimeAnalysis/EventDrawer.vue', 'downtimeAnalysis/EventDrawer.vue'],
];

test('所有并发 loader 都挂了请求守卫', () => {
  for (const [label, rel] of GUARDED) {
    const source = read(`${PROD}${rel}`);
    assert.match(source, /useRequestGuard/, `${label} 没引入守卫`);
    assert.match(source, /[Gg]uard\.isCurrent\(/, `${label} 没有 isCurrent 判定`);
    assert.match(source, /onBeforeUnmount\(/, `${label} 卸载时没有 invalidate`);
  }
});

test('停机页两个接口各用各的守卫', () => {
  const source = read(`${PROD}downtimeAnalysis/index.vue`);

  assert.match(source, /const boardGuard = useRequestGuard\(\)/);
  assert.match(source, /const adviceGuard = useRequestGuard\(\)/);
});

// --------------------------------------------------------------------------- //
// F2 报警码防抖                                                                //
// --------------------------------------------------------------------------- //
test('EventDrawer 只对报警码防抖，下拉立刻生效', () => {
  const source = read(`${PROD}downtimeAnalysis/EventDrawer.vue`);

  // 防抖定时器必须真的存在，并且卸载时清掉，否则会往已卸载组件里写状态
  assert.match(source, /setTimeout\(/, '没有防抖定时器');
  assert.match(source, /clearTimeout\(/, '定时器没清，卸载后会写已销毁状态');
  assert.match(source, /codeTimer/, '防抖状态变量丢了');

  // 「只有 code 变了」这个判断必须在，否则所有筛选都被延迟 300ms
  assert.match(source, /next\.code !== prev\.code/);
  for (const field of ['station', 'kind', 'severity', 'group']) {
    assert.match(
      source,
      new RegExp(`next\\.${field} === prev\\.${field}`),
      `下拉 ${field} 必须走立即分支`
    );
  }
});

test('EventDrawer 打开抽屉时不重复请求', () => {
  const source = read(`${PROD}downtimeAnalysis/EventDrawer.vue`);

  // 重置筛选会触发 watcher，必须用 opening 标记排掉那一次多余请求
  assert.match(source, /opening/);
  assert.match(source, /if \(!props\.modelValue \|\| opening\) return/);
});

// --------------------------------------------------------------------------- //
// F3 建议失败必须可见                                                          //
// --------------------------------------------------------------------------- //
test('建议接口失败会显示错误而不是空态', () => {
  const page = read(`${PROD}downtimeAnalysis/index.vue`);
  const panel = read(`${PROD}downtimeAnalysis/AdvicePanel.vue`);

  assert.match(page, /adviceError/, '父组件没有独立的建议错误状态');
  assert.match(page, /:error="adviceError"/, '错误没有传给面板');
  assert.match(panel, /error\?:/, '面板没有声明 error prop');
  assert.match(panel, /!loading && !error/, '空态没排除出错的情况');
  assert.match(panel, /@click="emit\('retry'\)"/, '没有重试入口');
});

// --------------------------------------------------------------------------- //
// F4 加载中不能渲染空态                                                        //
// --------------------------------------------------------------------------- //
/**
 * 每个面板「加载中也要渲染内容容器」的锚点。
 *
 * 用 `loading ||` 而不是给空态加 `!loading`：`v-else` 天然取反，
 * 一处改动同时保证「加载中有容器」+「空态只在真查完空时出现」。
 */
const F4_CONTAINERS = [
  ['planAchievement/PlanTrend.vue', /v-if="loading \|\| trend\.length"/],
  ['downtimeAnalysis/DtTrend.vue', /v-if="loading \|\| trend\.length"/],
  ['downtimeAnalysis/ParetoPanel.vue', /v-if="loading \|\| current\.length"/],
  ['downtimeAnalysis/GatePanel.vue', /v-if="loading \|\| rows\.length"/],
  ['downtimeAnalysis/RepeatFaults.vue', /v-if="loading \|\| items\.length"/],
  ['downtimeAnalysis/BucketBars.vue', /v-if="loading \|\| rows\.length"/],
  ['downtimeAnalysis/DtStationTable.vue', /v-if="!loading"/],
  ['planAchievement/OrderDrawer.vue', /v-if="!loading"/],
  ['downtimeAnalysis/EventDrawer.vue', /v-if="!loading"/],
];

test('加载中的面板一律渲染容器，不渲染空态', () => {
  for (const [label, pattern] of F4_CONTAINERS) {
    const source = read(`${PROD}${label}`);
    assert.match(source, pattern, `${label} 的空态在加载中就会亮出来`);
  }
});

test('汇总数字在加载中显示 — 而不是 0', () => {
  // 「0 条 / 0 s」会被读成「真的没有停机」，是同一类误读
  const headers = [
    'downtimeAnalysis/BucketBars.vue',
    'downtimeAnalysis/ClassificationPanel.vue',
    'downtimeAnalysis/DtStationTable.vue',
    'downtimeAnalysis/RepeatFaults.vue',
    'planAchievement/PlanTrend.vue',
  ];
  for (const rel of headers) {
    const source = read(`${PROD}${rel}`);
    assert.match(source, /<template v-if="loading">—<\/template>/, `${rel} 加载中仍显示 0`);
  }
});

test('缺 loading 属性的面板已经补上', () => {
  const needsProp = [
    'downtimeAnalysis/BucketBars.vue',
    'downtimeAnalysis/ClassificationPanel.vue',
    'downtimeAnalysis/GatePanel.vue',
    'downtimeAnalysis/RepeatFaults.vue',
  ];
  for (const rel of needsProp) {
    const source = read(`${PROD}${rel}`);
    assert.match(source, /loading\?: boolean/, `${rel} 没声明 loading prop`);
  }
});

test('抽屉与风险表的计数在加载中也不显示 0', () => {
  const drawer = read(`${PROD}planAchievement/OrderDrawer.vue`);
  assert.match(drawer, /v-if="loading">窗口内 —</, '工单抽屉加载中仍显示「窗口内 0 张」');

  const risk = read(`${PROD}planAchievement/RiskList.vue`);
  assert.match(risk, /loading \? '—' : items\.length/, '未到期计数没做加载态');
  assert.match(risk, /loading \? '—' : overdue\.length/, '已逾期计数没做加载态');
});

test('停机页把 loading 传给了每个面板', () => {
  const source = read(`${PROD}downtimeAnalysis/index.vue`);
  for (const tag of ['BucketBars', 'ClassificationPanel', 'RepeatFaults', 'GatePanel']) {
    assert.match(
      source,
      new RegExp(`<${tag}[^>]*:loading="loading"`, 's'),
      `${tag} 没拿到 loading`
    );
  }
});

// --------------------------------------------------------------------------- //
// F5 门禁值显隐规则                                                            //
// --------------------------------------------------------------------------- //
test('门禁值只在 ready 且有值时显示', () => {
  const gate = read(`${PROD}downtimeAnalysis/GatePanel.vue`);

  assert.match(gate, /import \{ decimalText \} from '@\/config\/production'/);
  assert.match(gate, /gate\.status !== 'ready'/, '没有判就绪状态');
  assert.match(gate, /gate\.value === null/, '没有判空值');
  assert.doesNotMatch(
    gate,
    /gt-head__value mono prod-dash">—/,
    '表头仍然硬编码 —，与 CaliberDrawer 的口径不一致'
  );
});

test('门禁值的口径说明不再自称「一律显示 —」', () => {
  const gate = read(`${PROD}downtimeAnalysis/GatePanel.vue`);

  assert.doesNotMatch(gate, /`value` 一律显示/, '注释还在描述旧行为');
  assert.match(gate, /proxyValue/, '必须写清连代理值也不显示');
});

// --------------------------------------------------------------------------- //
// F6 工单抽屉文案                                                              //
// --------------------------------------------------------------------------- //
test('高亮工位时工单抽屉标题写明全线', () => {
  const source = read(`${PROD}planAchievement/OrderDrawer.vue`);

  assert.match(
    source,
    /highlightStation \? '工单明细 · 全线' : '工单明细'/,
    '标题会让用户以为表格筛过工位'
  );
  // 不能真的按工位过滤行 —— 四个工位参与同一批工单，过滤只会得到空表
  assert.doesNotMatch(source, /rows\.value\.filter\([^)]*station/, '不允许按工位过滤行');
});
