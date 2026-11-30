/**
 * 推荐卡片的守卫测试。
 *
 * 这五件事光靠肉眼守不住，所以固化成断言：
 * 1. **数量与唯一性** —— 12 条数据、9 张上首页（`hide: true` 的 3 张不进网格），
 *    id/title/prompt 不重复（`:key` 用 id，重了会复用错节点）。
 * 2. **英译存在** —— `t(s.title)` 的入参是变量，`npm run test:i18n` 的正则只认
 *    `t('字面量')`，扫不到这里。漏译不会报错，只会在英文界面静默显示中文。
 * 3. **表名/列名真实** —— 问题会原样发给模型，写错一个字段名模型就开始猜。
 *    这里把 120 条问题里所有拉丁标识符抽出来，逐个对照 `data_dict.json`。
 * 4. **技能真实** —— 每张卡声明的 `skill` 目录必须还在，技能改名时立刻挂掉。
 * 5. **可见卡片的问题要短** —— 二级面板一行一条，长句折行后读起来像需求文档；
 *    上限 80 字（约为早期版本 130 字上限的三分之二）。
 */
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

import { ASK_SUGGESTS, VISIBLE_SUGGESTS } from '../src/config/askSuggests.js';
import enUS from '../src/i18n/locales/en-US.js';

const ROOT = new URL('../../', import.meta.url);
const dictPath = fileURLToPath(new URL('skills/fmg-mes-dict/assets/data_dict.json', ROOT));

/** 业务缩写白名单：不是表名也不是列名，但出现在提问里是合理的 */
const ABBREVIATIONS = new Set([
  'OEE', 'FPY', 'CPK', 'CPK', 'SPC', 'NG', 'OK', 'PACK', 'MES', 'SQL', 'CSV',
  'JSON', 'EOL', 'OCV', 'DCR', 'BOM', 'AGV', 'UPH', 'PPM', 'HSD', 'SOP',
  'KPI', 'LSL', 'USL', 'MDA', 'OP30', 'PP', 'PPK', 'ERP',
]);

const dict = JSON.parse(readFileSync(dictPath, 'utf8'));
const TABLE_NAMES = new Set(dict.map((t) => String(t.table).replace(/^dbo\./, '')));
const COLUMN_NAMES = new Set(dict.flatMap((t) => t.columns.map((c) => c.name)));
/** 同一列名在不同表里大小写可能不一致，比对时统一小写 */
const LOWER = new Set([...TABLE_NAMES, ...COLUMN_NAMES].map((n) => n.toLowerCase()));
const KNOWN = (token) => LOWER.has(token.toLowerCase()) || ABBREVIATIONS.has(token.toUpperCase());

/** 抓 prompt 里的拉丁标识符：OP30 / Cpk / Pack_TestEOL / WeldSunken_Min */
const identifiers = (text) => [...text.matchAll(/[A-Za-z][A-Za-z0-9_]*/g)].map((m) => m[0]);

test('恰好 12 条卡片数据，其中 9 张进首页，id / title 各自唯一，120 条问题不重复', () => {
  assert.equal(ASK_SUGGESTS.length, 12);
  for (const field of ['id', 'title']) {
    const values = ASK_SUGGESTS.map((s) => s[field]);
    assert.equal(new Set(values).size, values.length, `${field} 有重复`);
  }
  for (const s of ASK_SUGGESTS) {
    assert.match(s.id, /^[a-z][a-z0-9]*$/, `id 必须是纯小写 slug：${s.id}`);
  }
  // 首页只渲染 VISIBLE_SUGGESTS：被隐藏的 3 张必须仍旧是「数据在、不展示」
  const hidden = ASK_SUGGESTS.filter((s) => s.hide).map((s) => s.id);
  assert.deepEqual(hidden.sort(), ['cpk', 'dict', 'workorder'], '隐藏了哪些卡要明确固定');
  assert.equal(VISIBLE_SUGGESTS.length, 9, '首页卡片数变了（新增/删除卡片时同步改这里）');
  assert.ok(
    VISIBLE_SUGGESTS.every((s) => !s.hide),
    'VISIBLE_SUGGESTS 里不能混进 hide 的卡片',
  );
  assert.equal(
    VISIBLE_SUGGESTS.map((s) => s.id).join(','),
    ASK_SUGGESTS.filter((s) => !s.hide).map((s) => s.id).join(','),
    '过滤后要保持原顺序，不能重新排序',
  );
  // 跨卡也不能重复：两张卡给出同一句提问，说明业务边界没拉开
  const all = ASK_SUGGESTS.flatMap((s) => s.questions);
  assert.equal(all.length, 120);
  assert.equal(new Set(all).size, 120, '有重复的问题样例');
});

test('每张卡 10 条问题，文案长度受控', () => {
  for (const s of ASK_SUGGESTS) {
    for (const field of ['id', 'title', 'desc', 'skill']) {
      assert.equal(typeof s[field], 'string', `${s.id}.${field} 必须是字符串`);
      assert.ok(s[field].trim(), `${s.id}.${field} 不能为空`);
    }
    assert.ok([...s.title].length <= 14, `${s.id} 标题过长：${s.title}`);
    assert.ok([...s.desc].length <= 28, `${s.id} 描述过长：${s.desc}`);
    assert.equal(s.questions.length, 10, `${s.id} 应该是 10 条常用问题`);

    // 上首页的卡收紧上限：一行一条读得完，别写成一整篇需求。
    const max = s.hide ? 130 : 80;
    for (const q of s.questions) {
      assert.equal(typeof q, 'string', `${s.id} 里有非字符串问题`);
      const n = [...q].length;
      assert.ok(n >= 24, `${s.id} 问题太短（${n} 字）缺少可解析的信息：${q}`);
      assert.ok(n <= max, `${s.id} 问题过长（${n} > ${max}）：${q}`);
      // 这套业务词表是中文的，纯英文提问取数质量会明显下降
      assert.ok(/[\u4e00-\u9fa5]/.test(q), `${s.id} 问题必须含中文：${q}`);
    }
  }
});

test('每条 title 与 desc 都有英文译文', () => {
  const missing = [];
  for (const s of ASK_SUGGESTS) {
    for (const field of ['title', 'desc']) {
      const en = enUS[s[field]];
      // 取词两级回落：查不到就把中文原文当译文，所以「有值」不等于「有译文」
      if (typeof en !== 'string' || !en.trim() || en === s[field]) missing.push(s[field]);
    }
  }
  assert.deepEqual(missing, [], '补到 src/i18n/locales/en-US.part6.js');
});

test('120 条问题里引用的表名与列名都在真实字典中', () => {
  const unknown = [];
  for (const s of ASK_SUGGESTS) {
    for (const q of s.questions) {
      for (const token of identifiers(q)) {
        if (!KNOWN(token)) unknown.push(`${s.id}: ${token}`);
      }
    }
  }
  assert.deepEqual(unknown, [], '字典里没有这些标识符，模型会去猜字段');
});

test('每张卡对应的技能目录都还在', () => {
  for (const s of ASK_SUGGESTS) {
    const skillFile = fileURLToPath(new URL(`skills/${s.skill}/SKILL.md`, ROOT));
    assert.ok(existsSync(skillFile), `技能不存在：${s.skill}（卡片 ${s.id}）`);
  }
});

test('12 张卡覆盖 12 种不同业务类型', () => {
  const ids = new Set(ASK_SUGGESTS.map((s) => s.id));
  assert.equal(ids.size, 12);
  // 领域取样：追溯 / 产能 / 质量 / 元数据 / SPC / 根因 / 涂胶 / 焊接 / 计划 / 物料 / 集成 / 治理
  // 后三类里的元数据、SPC、计划目前 `hide`，数据仍保留以便随时收回首页。
  for (const id of ['trace', 'oee', 'fpy', 'dict', 'cpk', 'rootcause', 'gluing',
    'welding', 'workorder', 'material', 'integration', 'dataquality']) {
    assert.ok(ids.has(id), `缺少业务类型：${id}`);
  }
});
