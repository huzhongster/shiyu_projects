/**
 * 例行化巡检中心前端的守卫测试。
 *
 * 这个模块没有组件测试框架（项目只用 `node --test`），所以分两层：
 *
 * 1. **可执行的行为测试** —— 参数清洗与摘要都是纯函数，直接 import 真跑；
 * 2. **源码事实断言** —— 那些「写错了不会报错、只会行为变错」的地方，例如
 *    分页接口把 `data` 当对象取（后端 `ok_page` 的 `data` 是**裸数组**）、
 *    告警按钮自己推导状态机、`skipped` 被当成失败染成红色。
 *
 * 为什么专门锁这几条：
 *
 * - `ok_page` 误解一次就是「列表永远空」且控制台零异常；
 * - 告警按钮如果前端自己算，后端 `TRANSITIONS` 一改，界面就会发出必然 409 的
 *   请求，用户看到的是「点了没反应」；
 * - `skipped` 是同槽位幂等命中，标红会让运维以为巡检在报错。
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { clean } from '../src/utils/query.js';
import { paramSummary, PARAM_FIELDS, shortMinute, shortTime } from '../src/views/inspect/params.js';
import { OPERATOR, RUN_STATUS_TEXT, RUN_TAG_TYPE, STATUS_TAG_TYPE } from '../src/views/inspect/constants.js';

const ROOT = new URL('../', import.meta.url);
const read = (rel) => readFileSync(new URL(rel, ROOT), 'utf8');

/** 去掉注释。文档里会正经提到后端 `TRANSITIONS`，不能当代码断言。 */
const stripComments = (source) =>
  source.replace(/<!--[\s\S]*?-->/g, '').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const API = 'src/api/inspect.ts';
const VIEWS = [
  'src/views/inspect/index.vue',
  'src/views/inspect/PlanBoard.vue',
  'src/views/inspect/SchedulerPanel.vue',
  'src/views/inspect/RunLedger.vue',
  'src/views/inspect/AlarmBoard.vue',
  'src/views/inspect/NotifyPanel.vue',
];

/* ── 一、查询参数清洗 ─────────────────────────────────────────── */

test('clean 丢掉空串 / null / undefined', () => {
  assert.deepEqual(clean({ kind: '', level: null, status: undefined, page: 1 }), { page: 1 });
  assert.deepEqual(clean(), {});
  assert.deepEqual(clean(undefined), {});
});

test('clean 保留 0 与 false —— 它们是有效输入', () => {
  // minutes=0 表示「立即解除静默」，notify=false 表示「不发通知」。
  // 被当成空值筛掉会得到完全相反的行为，所以必须单独锁一条。
  assert.deepEqual(clean({ minutes: 0, notify: false, dryRun: false }), { minutes: 0, notify: false, dryRun: false });
});

test('clean 保留空数组与空对象（后端按「传了」处理）', () => {
  assert.deepEqual(clean({ kinds: [], params: {} }), { kinds: [], params: {} });
});

/* ── 二、计划参数摘要 ─────────────────────────────────────────── */

test('paramSummary 按 PARAM_FIELDS 的顺序拼摘要', () => {
  const text = paramSummary('spc', { window_hours: 24, sigma_k: 3, min_points: 15, max_points: 400 });
  assert.equal(text, '窗口(h) 24 · σ倍数 3 · 最少点数 15');
});

test('paramSummary 缺键就跳过，不补默认值', () => {
  // 配置里没有 sigma_k 时，界面上不能凭空出现 3
  assert.equal(paramSummary('spc', { window_hours: 24 }), '窗口(h) 24');
  assert.equal(paramSummary('spc', {}), '—');
});

test('paramSummary 保留 0 值', () => {
  assert.equal(paramSummary('spec_gap', { stale_days: 0 }), '未更新(天) 0');
});

test('paramSummary 只数 targets 个数，不列举', () => {
  const text = paramSummary('spc', { targets: ['Torque', 'GlueWidth', 'WeldDefocus'] });
  assert.equal(text, '3 个目标列');
});

test('paramSummary 未知种类返回占位符而不是抛错', () => {
  assert.equal(paramSummary('nope', { any: 1 }), '—');
  assert.equal(paramSummary(undefined, {}), '—');
  assert.equal(paramSummary('spc'), '—');
});

test('PARAM_FIELDS 覆盖后端 6 个种类', () => {
  assert.deepEqual(Object.keys(PARAM_FIELDS).sort(), ['alarm_repeat', 'cpk', 'downtime', 'plan', 'spc', 'spec_gap']);
});

/* ── 三、时间列 ───────────────────────────────────────────────── */

test('shortTime / shortMinute 去掉年份，空值给占位符', () => {
  assert.equal(shortTime('2026-11-26 17:10:00'), '11-26 17:10:00');
  assert.equal(shortMinute('2026-11-26 17:10:00'), '11-26 17:10');
  assert.equal(shortTime(null), '—');
  assert.equal(shortMinute(''), '—');
  // 长度不够时原样返回，不抛错也不截出乱码
  assert.equal(shortTime('17:10'), '17:10');
});

/* ── 四、状态字典 ─────────────────────────────────────────────── */

test('skipped 用 info 标签，不能染成红色', () => {
  // 同槽位秒点两次必命中 `skipped`，标红等于把幂等成功伪装成故障
  assert.notEqual(RUN_TAG_TYPE.skipped, 'danger');
  assert.equal(RUN_TAG_TYPE.failed, 'danger');
  assert.equal(RUN_TAG_TYPE.ok, 'success');
  assert.ok(RUN_STATUS_TEXT.skipped.includes('跳过'));
});

test('告警状态色仍覆盖完整状态机展示', () => {
  assert.ok(Object.prototype.hasOwnProperty.call(STATUS_TAG_TYPE, '待处理'));
  assert.ok(Object.prototype.hasOwnProperty.call(STATUS_TAG_TYPE, '已闭环'));
});

test('操作人占位符存在（项目还没有登录态）', () => {
  assert.equal(typeof OPERATOR, 'string');
  assert.ok(OPERATOR.length > 0);
});

/* ── 五、接口层源码事实 ───────────────────────────────────────── */

test('列表接口同时容忍裸数组与 `{ items }` 两种 data', () => {
  const source = read(API);
  // `/runs`、`/alarms` 是 `ok_page` 的裸数组
  assert.match(source, /Array\.isArray\(data\)/, 'callPage 不认裸数组');
  // `/plans`、`/runs/latest` 的 data 是对象，只认裸数组会得到「0 行」
  assert.match(source, /Array\.isArray\(data\?\.items\)/, 'callPage 不认 { items }');
  assert.match(source, /data\.items/, 'listPlans 没读 data.items');
  assert.match(source, /data\.kinds/, 'listPlans 没读 data.kinds');
  // 分页信息仍然以 meta 为准
  assert.match(source, /meta\.total/);
});

test('路径里的 id 一律 encodeURIComponent', () => {
  const source = read(API);
  assert.match(source, /plans\/\$\{encodeURIComponent\(taskId\)\}/);
  assert.match(source, /runs\/\$\{encodeURIComponent\(runId\)\}/);
  assert.match(source, /alarms\/\$\{encodeURIComponent\(alarmId\)\}/);
});

test('查询参数用后端要的 snake_case', () => {
  const source = read(API);
  for (const key of ['task_id', 'page_size', 'dry_run', 'enabled_only']) {
    assert.ok(source.includes(key), `${API} 缺少查询键 ${key}`);
  }
});

test('mute 的 minutes 默认 60，但 0 要能透传', () => {
  const source = read(API);
  // `?? 60` 而不是 `|| 60`：后者会把 0 变成 60，静默永远解除不了
  assert.match(source, /minutes: payload\.minutes \?\? 60/);
  assert.doesNotMatch(source, /minutes: payload\.minutes \|\| 60/);
});

test('请求层必须导出 PATCH —— 少一个动词就是「请求根本没发出去」', () => {
  const source = read('src/utils/request.ts');
  // 踩过：`service.patch(...)` 在没有 patch 键时抛 TypeError，被页面 catch 成
  // 「保存失败」，控制台没有一行 [api] 日志，看起来像后端拒绝了。
  assert.match(stripComments(source), /patch:\s*<T = any, D = any>/, 'request.ts 没有导出 patch');
  assert.match(stripComments(source), /request\('PATCH'/, "patch 没有真正发 PATCH");
  // 调用的动词必须存在于包装器上
  const verbs = ['get', 'post', 'put', 'patch', 'delete'];
  for (const verb of verbs) {
    assert.match(stripComments(source), new RegExp(`\\b${verb}:\\s*<T = any`), `包装器缺动词 ${verb}`);
  }
});

test('计划保存失败要显示后端原因，不能只剩一句「保存失败」', () => {
  const source = stripComments(read('src/views/inspect/PlanEditDialog.vue'));
  assert.match(source, /error\?\.msg \|\| error\?\.message/, 'serverError 没有退到 message 兜底');
});

/* ── 六、页面源码事实 ─────────────────────────────────────────── */

test('每个带请求的页面都用请求守卫并卸载时作废', () => {
  for (const file of VIEWS) {
    const source = read(file);
    assert.match(source, /useRequestGuard\(\)/, `${file} 没用请求守卫`);
    assert.match(source, /onBeforeUnmount\(/, `${file} 卸载时没作废在途请求`);
  }
  // 三个板（计划 / 台账 / 告警）是真正发请求的页面
  for (const file of ['src/views/inspect/PlanBoard.vue', 'src/views/inspect/RunLedger.vue', 'src/views/inspect/AlarmBoard.vue']) {
    assert.match(read(file), /guard\.invalidate\(\)/, `${file} 没有 guard.invalidate()`);
  }
});

test('告警按钮只从 nextStatuses 渲染，前端不推导状态机', () => {
  for (const file of ['src/views/inspect/AlarmBoard.vue', 'src/views/inspect/AlarmDrawer.vue']) {
    const source = read(file);
    assert.match(source, /nextStatuses/, `${file} 没用 nextStatuses`);
    // 前端自己写状态机就会出现「点了必然 409」的按钮
    assert.doesNotMatch(stripComments(source), /TRANSITIONS/, `${file} 自己实现了状态机`);
  }
});

test('三个板都用 minmax(0, 1fr) 覆盖网格列（否则宽表撑破布局）', () => {
  for (const file of ['src/views/inspect/PlanBoard.vue', 'src/views/inspect/RunLedger.vue', 'src/views/inspect/AlarmBoard.vue']) {
    assert.match(read(file), /grid-template-columns:\s*minmax\(0,\s*1fr\)/, `${file} 缺少 minmax(0, 1fr)`);
  }
});

test('页面文字用中文原文，不走 t()', () => {
  // `scripts/i18n-check.mjs` 只校验 t() 里的字面量；新页面若用 t('中文')
  // 就必须同步补 en-US 词条，否则门禁失败。这里锁住「不要引入 t()」。
  for (const file of VIEWS) {
    assert.doesNotMatch(stripComments(read(file)), /[^a-zA-Z]t\('/, `${file} 引入了 t()`);
  }
});

test('格式化写在脚本里，不放模板表达式 → 不用 i18n 也一致', () => {
  const source = read('src/views/inspect/PlanBoard.vue');
  assert.match(source, /paramSummary/, '计划板不再展示参数摘要');
});

/* ── 七、路由与菜单接线 ───────────────────────────────────────── */

test('路由注册了巡检壳与三个子页', () => {
  const source = read('src/router/index.js');
  assert.match(source, /path: 'inspect'/, '路由缺 inspect');
  for (const sub of ['plan', 'runs', 'alarms']) {
    assert.match(source, new RegExp(`path: '${sub}'`), `路由缺子页 ${sub}`);
  }
  assert.match(source, /views\/inspect\/index\.vue/);
  assert.match(source, /views\/inspect\/PlanBoard\.vue/);
  assert.match(source, /views\/inspect\/RunLedger\.vue/);
  assert.match(source, /views\/inspect\/AlarmBoard\.vue/);
});

test('侧边栏高亮回落到 /inspect/plan', () => {
  const source = read('src/router/index.js');
  assert.match(source, /to\.path\.startsWith\('\/inspect'\)[\s\S]{0,80}menuPath = '\/inspect\/plan'/);
});

test('菜单项与 i18n 词条配套', () => {
  const menu = read('src/config/menu.ts');
  assert.match(menu, /nameKey: 'menu\.item_inspect'/);
  assert.match(menu, /path: '\/inspect\/plan'/);

  // 华翔的中文界面直接用 name；nameKey 走 CC_OVERRIDES 展开
  const i18n = read('src/i18n/index.js');
  assert.match(i18n, /'menu\.item_inspect': '例行化巡检中心'/);
  assert.match(i18n, /'menu\.item_inspect': 'Routine Inspection Center'/);
});

test('菜单 sortOrder 不重复', () => {
  const menu = read('src/config/menu.ts');
  const orders = [...menu.matchAll(/sortOrder:\s*(\d+)/g)].map((m) => m[1]);
  assert.equal(new Set(orders).size, orders.length, `sortOrder 有重复：${orders.join(',')}`);
});

/* ── 八、巡检中心视觉强调 ─────────────────────────────────────── */

test('三个巡检页签使用高对比按钮，告警闭环页签红色强调', () => {
  const shell = read('src/views/inspect/index.vue');
  assert.match(shell, /class="ins-tab"/);
  assert.match(shell, /is-alarm/);
  assert.match(shell, /alarmPending/);
  assert.match(shell, /linear-gradient\(135deg, #d92d20/);
});

test('红灯 / 判异统一使用红色高对比标签，并保留预警橙色', () => {
  const tag = read('src/views/inspect/InspectLevelTag.vue');
  assert.match(tag, /ins-level-tag--red/);
  assert.match(tag, /background: #c62828/);
  assert.match(tag, /ins-level-tag--abnormal/);
  assert.match(tag, /background: #d92d20/);
  assert.match(tag, /ins-level-tag--warning/);

  for (const file of [
    'src/views/inspect/AlarmBoard.vue',
    'src/views/inspect/AlarmDrawer.vue',
    'src/views/inspect/RunDrawer.vue',
    'src/views/inspect/PlanBoard.vue',
    'src/views/inspect/AlarmActionDialog.vue',
  ]) {
    assert.match(read(file), /InspectLevelTag/, `${file} 没有复用等级高亮组件`);
  }
});

test('告警台账红灯 / 判异整行浅红高亮', () => {
  const board = read('src/views/inspect/AlarmBoard.vue');
  assert.match(board, /alarmRowClass/);
  assert.match(board, /ins-alarm-row--red/);
  assert.match(board, /ins-alarm-row--abnormal/);
});
