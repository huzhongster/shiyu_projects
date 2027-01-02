import test from 'node:test';
import assert from 'node:assert/strict';
import {
  BRAND_NAME, brandText, brandTitle, brandError, friendlyTrace, phaseStateText,
} from '../src/chat/presentation.js';

test('brandText 替换独立出现的底层数据引擎名', () => {
  assert.equal(brandText('TDengine 里的时序数据'), `${BRAND_NAME} 里的时序数据`);
  assert.equal(brandText('tdengine 和 GaussDB 都可以'), `${BRAND_NAME} 和 ${BRAND_NAME} 都可以`);
  assert.equal(brandText('openGauss 数据库'), `${BRAND_NAME} 数据库`);
  assert.equal(brandText('MySQL 和 Neo4j 以及 SQL Server'), `${BRAND_NAME} 和 ${BRAND_NAME} 以及 ${BRAND_NAME}`);
  assert.equal(brandText('已是十雨智能数据底座'), '已是十雨智能数据底座');
  assert.equal(brandText(''), '');
  assert.equal(brandText(null), '');
});

test('brandText 不破坏代码型标识和已品牌化文本', () => {
  assert.equal(brandText('用 jac-tdengine-skill 的 check'), '用 jac-tdengine-skill 的 check');
  assert.equal(brandText('JAC_TDENGINE_URL / JAC_TDENGINE_DATABASE'), 'JAC_TDENGINE_URL / JAC_TDENGINE_DATABASE');
  assert.equal(brandText('jac-mysql-skill 的 mysql_user'), 'jac-mysql-skill 的 mysql_user');
  assert.equal(brandText('十雨智能数据底座'), '十雨智能数据底座');
});

test('brandTitle 与 brandError 只处理可见文案', () => {
  assert.equal(brandTitle('TDengine 排查'), `${BRAND_NAME} 排查`);
  assert.equal(brandTitle('   '), '未命名会话');
  const e = brandError({ code: 1, message: 'GaussDB 连接失败', hint: '检查 TDengine', db: 'TDengine' });
  assert.equal(e.message, `${BRAND_NAME} 连接失败`);
  assert.equal(e.hint, `检查 ${BRAND_NAME}`);
  assert.equal(e.db, 'TDengine');
});

test('friendlyTrace 将工具/技能/子代理归并为中文阶段', () => {
  const rows = friendlyTrace([
    { kind: 'llm', name: '', label: '第 1 次推理', state: 'done' },
    { kind: 'tool', name: 'mes_sql', args: 'SELECT * FROM x', preview: '3 行', state: 'done' },
    { kind: 'tool', name: 'ts_query', args: '{"param":"temp"}', preview: 'ok', state: 'running' },
    { kind: 'subagent', name: 'rca_investigator', args: 'secret', state: 'running' },
    { kind: 'tool', name: 'finalize_report', preview: 'report', state: 'done' },
  ]);
  assert.deepEqual(rows.map((r) => r.label), ['理解问题', '查询数据', '深入分析', '整理结果']);
  assert.deepEqual(rows.map((r) => r.state), ['done', 'running', 'running', 'done']);
  const text = JSON.stringify(rows);
  for (const forbidden of ['mes_sql', 'ts_query', 'rca_investigator', 'finalize_report', 'SELECT', 'secret', 'report']) {
    assert.ok(!text.includes(forbidden), `过程行不应泄露 ${forbidden}`);
  }
});

test('friendlyTrace 合并连续同阶段并保留 error 状态', () => {
  const rows = friendlyTrace([
    { kind: 'tool', name: 'query_mysql', state: 'done' },
    { kind: 'tool', name: 'query_tdengine', state: 'error' },
    { kind: 'llm', state: 'running' },
    { kind: 'llm', state: 'done' },
  ]);
  assert.equal(rows.length, 3);
  assert.equal(rows[0].label, '查询数据');
  assert.equal(rows[0].state, 'error');
  assert.equal(rows[1].label, '理解问题');
  assert.equal(rows[2].label, '分析推理');
  assert.equal(phaseStateText('error'), '未完成');
  assert.equal(phaseStateText('running'), '进行中');
  assert.equal(phaseStateText('done'), '已完成');
});
