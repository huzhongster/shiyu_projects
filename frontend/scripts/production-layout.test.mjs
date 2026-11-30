/**
 * 生产运营两页的版式守卫测试。
 *
 * 背景：Bug #3 —— 详情页「底部展示不完整」，肉眼零报错、控制台零异常，
 * 根因是**滚动容器 + 隐式网格列**：
 *
 * 1. `.prod-grid` 没写 `minmax(0, 1fr)` 时，隐式列按内容最大宽度解析，
 *    宽表会把整列撑开，右侧被 `overflow-x: hidden` 直接裁掉；
 * 2. `.prod-panel` 自己写 `overflow` 后变成滚动容器，父级网格把它的自动
 *    行高算成 0，卡片被压成只剩 padding。
 *
 * 这两条都不会报错，只会「少一块东西」，所以死锁在样式源码里。
 */
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import test from 'node:test';

const ROOT = new URL('../', import.meta.url);
const read = (rel) => readFileSync(new URL(rel, ROOT), 'utf8');

/** 去掉注释，避免注释里出现的 `overflow` 被当成声明。 */
function stripComments(source) {
  return source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
}

/** 取出某个选择器的声明体（花括号配对，支持嵌套）。 */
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

/** 递归列出某个目录下所有 .vue 文件（相对 `src/views/production`）。 */
function listVue(rel = 'src/views/production') {
  const base = new URL(`${rel}/`, ROOT);
  const found = [];
  for (const entry of readdirSync(base)) {
    const full = new URL(entry, base);
    if (statSync(full).isDirectory()) {
      found.push(...listVue(`${rel}/${entry}`));
    } else if (entry.endsWith('.vue')) {
      found.push(`${rel}/${entry}`);
    }
  }
  return found;
}

const shared = stripComments(read('src/views/production/shared.scss'));
const views = listVue();

test('shared.scss：.prod-page 是完整的高度链（flex 列 + 不滚动）', () => {
  const rule = extractRule(shared, '.prod-page');
  assert.ok(rule, '找不到 .prod-page');
  assert.match(rule, /height:\s*100%/, '必须是 100%，min-height 不能替代');
  assert.match(rule, /min-height:\s*0/, '缺 min-height:0，flex 子项不会收缩');
  assert.match(rule, /display:\s*flex/);
  assert.match(rule, /flex-direction:\s*column/);
  assert.match(rule, /overflow:\s*hidden/);
});

test('shared.scss：.prod-grid 显式 minmax(0,1fr) 且自己滚动', () => {
  const rule = extractRule(shared, '.prod-grid');
  assert.ok(rule, '找不到 .prod-grid');
  assert.match(
    rule,
    /grid-template-columns:\s*minmax\(0,\s*1fr\)/,
    '隐式列会按内容宽度解析，宽表会把整页撑开再被裁掉',
  );
  assert.match(rule, /overflow-y:\s*auto/);
  assert.match(rule, /overflow-x:\s*hidden/);
  assert.match(rule, /min-height:\s*0/);
  assert.match(rule, /flex:\s*1/);
});

test('shared.scss：.prod-panel 不能自己当滚动容器', () => {
  const rule = extractRule(shared, '.prod-panel');
  assert.ok(rule, '找不到 .prod-panel');
  // 只允许不写 overflow；写成 auto/scroll 会让父级网格把行高算成 0
  assert.doesNotMatch(
    rule,
    /overflow(-[xy])?\s*:/,
    '.prod-panel 写了 overflow，它会变成滚动容器并把行高塌成 0',
  );
});

test('shared.scss：.prod-split 在窄屏退化成单列', () => {
  const rule = extractRule(shared, '.prod-split');
  assert.ok(rule, '找不到 .prod-split');
  assert.match(rule, /minmax\(0,\s*2fr\)\s*minmax\(0,\s*1fr\)/);
  assert.match(rule, /@media\s*\(max-width:\s*1100px\)/, '缺窄屏断点');
  assert.match(rule, /grid-template-columns:\s*minmax\(0,\s*1fr\)/);
});

test('三个生产页面都挂在 .prod-page 上并用 .prod-grid 承载内容', () => {
  // 质量运营是独立的质量页（.qa-page），不套用计划/停机的 .prod-grid 布局。
  const pages = views.filter(
    (rel) => rel.endsWith('index.vue') && !rel.includes('/quality/'),
  );
  assert.equal(pages.length, 3, `应有三张页面，实际 ${pages.length}`);

  for (const rel of pages) {
    const source = read(rel);
    assert.match(source, /class="[^"]*prod-page/, `${rel} 根节点缺 .prod-page`);
    assert.match(source, /class="[^"]*prod-grid/, `${rel} 缺 .prod-grid 内容列`);

    // 卡片墙是「页面自己滚动」的另一种形态（没有筛选条），不强制用 shared.scss
    const isCardWall = rel === 'src/views/production/index.vue';
    if (isCardWall) continue;

    assert.match(
      source,
      /production\/shared(\.scss)?['"]\s*as\s*\*/,
      `${rel} 没引入 shared.scss`,
    );
    // 筛选条样式只在 shared.scss 里定义一次，页面侧只需挂类名
    assert.match(source, /class="[^"]*prod-filter-bar/, `${rel} 缺 .prod-filter-bar`);
  }
});

test('质量运营页有独立的 .qa-page 布局和两级筛选条', () => {
  const source = read('src/views/production/quality/index.vue');
  assert.match(source, /class="[^"]*qa-page/);
  assert.match(source, /class="[^"]*qa-filter/);
  assert.match(source, /class="[^"]*qa-subfilter/);
});

test('shared.scss：筛选条固定高度，不被内容挤扁', () => {
  const rule = extractRule(shared, '.prod-filter-bar');
  assert.ok(rule, '找不到 .prod-filter-bar');
  assert.match(rule, /flex:\s*0\s+0\s+auto/, '筛选条没写 flex:0 0 auto');
  assert.match(rule, /flex-wrap:\s*wrap/, '窄屏下筛选条要能换行，否则横向溢出');
});

test('详情页路由的返回按钮存在（子应用不能变成死胡同）', () => {
  for (const rel of views.filter((item) => item.endsWith('index.vue'))) {
    const source = read(rel);
    if (!source.includes('production/index')) continue; // 卡片墙本身不需要返回
    assert.match(
      source,
      /router\.(push|replace)\(\s*['"]\/production\/index['"]\s*\)|back\(/,
      `${rel} 没有回到卡片墙的出口`,
    );
  }
});
