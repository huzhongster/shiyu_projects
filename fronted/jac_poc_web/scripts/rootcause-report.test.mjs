/**
 * 拧紧根因穿透报告 Vue 转换结构单测：
 * 验证两份 HTML 报告已转换为 Vue 组件、章节折叠齐备、路由内导航不再使用 hash 锚点。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

const M = 'src/components/tightening/rootcause/JmesLeftDoorReport.vue';
const Q = 'src/components/tightening/rootcause/QCoolingBoltReport.vue';
const CSS = 'src/assets/css/tightening-rootcause-report.css';

test('M 车型报告：7 个章节均可折叠，导航为按钮而非 # 锚点', () => {
  const s = read(M);
  assert.match(s, /class="rc-report rc-report--m"/);
  for (let i = 1; i <= 7; i += 1) {
    assert.ok(s.includes(`id="s${i}"`), `缺少章节 s${i}`);
    assert.ok(s.includes(`v-show="open.s${i}"`), `缺少折叠体 s${i}`);
    assert.ok(s.includes(`toggle('s${i}')`), `缺少折叠交互 s${i}`);
  }
  assert.equal((s.match(/class="rc-fold-btn"/g) || []).length, 7);
  assert.ok(s.includes('function expandAll()'));
  assert.ok(s.includes('function collapseAll()'));
  assert.ok(s.includes('scrollIntoView'));
  assert.ok(!s.includes('href="#'), '报告导航不得使用 href="#"，会破坏 hash 路由');
  assert.ok(s.includes("t('全部展开')") && s.includes("t('全部收起')"));
});

test('Q184 报告：6 个章节均可折叠，导航为按钮而非 # 锚点', () => {
  const s = read(Q);
  assert.match(s, /class="rc-report rc-report--q"/);
  for (let i = 1; i <= 6; i += 1) {
    assert.ok(s.includes(`id="a${i}"`), `缺少章节 a${i}`);
    assert.ok(s.includes(`v-show="open.a${i}"`), `缺少折叠体 a${i}`);
    assert.ok(s.includes(`toggle('a${i}')`), `缺少折叠交互 a${i}`);
  }
  assert.equal((s.match(/class="rc-fold-btn"/g) || []).length, 6);
  assert.ok(!s.includes('href="#'));
});

test('报告样式作用域隔离并保留两份报告主题', () => {
  const css = read(CSS);
  assert.ok(css.includes('.rc-report--m'));
  assert.ok(css.includes('.rc-report--q'));
  assert.ok(css.includes('.rc-report .rc-fold-btn'));
  assert.ok(css.includes('.rc-report .rc-sec-head--fold'));
  assert.ok(!/(^|\n)\.panel\s*\{/.test(css), '原报告 .panel 样式必须加 rc- 前缀隔离');
  assert.ok(css.includes('.rc-report--m .rc-panel'));
  assert.ok(css.includes('.rc-report--q .rc-panel'));
});
