/**
 * 运行时校验：把真实字典装进翻译内核，断言「切到英文后真的出英文」。
 *
 * `i18n-check.mjs` 检查的是**静态完整性**（key 是否齐全、占位符是否对齐）；
 * 本文件检查**取词行为**（两级 key 回落、插值、枚举映射、兜底不透出 key）。
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  registerMessages, setCurrentLang, getCurrentLang, normalizeLang,
  lookup, format, t, tr, isEnglish, SUPPORTED_LANGS,
} from '../src/i18n/translate.js';
import zhCN from '../src/i18n/locales/zh-CN.js';
import enUS from '../src/i18n/locales/en-US.js';
import { tEnum, hasEnum } from '../src/i18n/enums.js';

registerMessages('zh-CN', zhCN);
registerMessages('en-US', enUS);

/** 每个用例后回到中文，避免用例间相互污染 */
const withLang = (lang, fn) => {
  setCurrentLang(lang);
  try {
    return fn();
  } finally {
    setCurrentLang('zh-CN');
  }
};

test('normalizeLang：宽松归一与非法值回落', () => {
  assert.deepEqual(SUPPORTED_LANGS, ['zh-CN', 'en-US']);
  assert.equal(normalizeLang('en'), 'en-US');
  assert.equal(normalizeLang('EN-us'), 'en-US');
  assert.equal(normalizeLang('english'), 'en-US');
  assert.equal(normalizeLang('zh'), 'zh-CN');
  assert.equal(normalizeLang(''), 'zh-CN');
  assert.equal(normalizeLang(undefined), 'zh-CN');
  assert.equal(normalizeLang(null), 'zh-CN');
});

test('语义 key：中英各出各的', () => {
  withLang('zh-CN', () => {
    assert.equal(t('menu.overview'), '总览驾驶舱');
    assert.equal(t('app.sub'), zhCN.app.sub);          // 副标题随部署文案变，跟着字典走
    assert.ok(t('app.sub').length > 0);
    assert.equal(isEnglish(), false);
  });
  withLang('en-US', () => {
    assert.equal(t('menu.overview'), 'Overview Cockpit');
    assert.equal(t('menu.alarm'), 'Alarm Center');
    assert.notEqual(t('app.sub'), zhCN.app.sub);       // 英文必须真的换了皮
    assert.equal(isEnglish(), true);
  });
});

test('中文原文 key：中文回落原串，英文走扁平区', () => {
  // 视图里直接以中文原句作 key（菜单/标题走语义 key，见上一条用例）
  const source = 'NOK {n} 条';
  assert.equal(withLang('zh-CN', () => t(source)), source);
  assert.equal(withLang('en-US', () => t(source, { n: 3 })), '3 NOK records');
});

test('缺词时回落 key 本身，绝不返回 undefined / 裸露语义 key', () => {
  assert.equal(withLang('zh-CN', () => t('不存在的键')), '不存在的键');
  assert.equal(withLang('en-US', () => t('不存在的键')), '不存在的键');
  // 语义 key 在两边都必须命中字典
  for (const lang of SUPPORTED_LANGS) {
    withLang(lang, () => {
      for (const key of ['menu.spc', 'title.trace', 'common.close']) {
        const value = t(key);
        assert.notEqual(value, key, `${lang} 缺 ${key}`);
      }
    });
  }
});

test('format：具名插值，缺参原样保留', () => {
  assert.equal(format('共 {n} 条', { n: 12 }), '共 12 条');
  assert.equal(format('共 {n} 条', {}), '共 {n} 条');
  assert.equal(format('共 {n} 条'), '共 {n} 条');
  assert.equal(format('{a}-{b}', { a: 1, b: 2 }), '1-2');
});

test('t：插值参数透传，占位符在中英两边都对齐', () => {
  // 带占位符的文案都在扁平区（中文原句作 key），挑一条最典型的验证
  const key = '24h：执行 {a} 次 · 失败 {b} 次 · 新增命中 {c}';
  const params = { a: 1, b: 2, c: 3 };

  setCurrentLang('zh-CN');
  assert.equal(t(key, params), '24h：执行 1 次 · 失败 2 次 · 新增命中 3');

  setCurrentLang('en-US');
  const enText = t(key, params);
  assert.equal(enText, '24h: 1 runs · 2 failed · 3 new hits');
  assert.deepEqual(enText.match(/\{\w+\}/g) || [], [], '英文侧不应残留占位符');

  setCurrentLang('zh-CN');
});

test('tr：二选一', () => {
  assert.equal(withLang('zh-CN', () => tr('中文', 'English')), '中文');
  assert.equal(withLang('en-US', () => tr('中文', 'English')), 'English');
});

test('lookup：整串优先于点号下钻，非法路径返回 undefined', () => {
  assert.equal(lookup('zh-CN', 'menu.overview'), '总览驾驶舱');
  assert.equal(lookup('zh-CN', 'menu.nope'), undefined);
  assert.equal(lookup('zh-CN', 'menu'), undefined); // 中间节点不是字符串
  // 未支持语言被归一为中文（有字典），所以仍能取到词
  assert.equal(lookup('fr-FR', 'menu.overview'), '总览驾驶舱');
  assert.equal(lookup('en-US', 'NOK {n} 条'), '{n} NOK records');
});

test('tEnum：中文原值不动，英文环境翻显示值，未知值原样返回', () => {
  // 页面里真实用到的枚举必须全部登记，否则英文界面会露出中文
  const required = {
    level: ['全部', '红灯', '判异', '预警'],
    dim: ['参数层', '硬件层', '工况层', '运维层'],
  };
  for (const [group, values] of Object.entries(required)) {
    for (const value of values) {
      assert.equal(hasEnum(group, value), true, `enum.${group}.${value} 未翻译`);
    }
  }
  // 未知枚举：两种语言都原样返回
  assert.equal(withLang('zh-CN', () => tEnum('level', '未登记的等级')), '未登记的等级');
  assert.equal(withLang('en-US', () => tEnum('level', '未登记的等级')), '未登记的等级');
  // 空值回落占位符
  assert.equal(tEnum('level', ''), '—');
  assert.equal(tEnum('level', null, 'N/A'), 'N/A');
  assert.equal(tEnum('level', '  '), '—');

  // 已登记枚举（字典里确实有），中文原样、英文变化
  const group = Object.keys(enUS.enum || {}).find((g) => Object.keys(enUS.enum[g]).length > 0);
  assert.ok(group, 'en-US.enum 应有登记项');
  const value = Object.keys(enUS.enum[group])[0];
  assert.equal(hasEnum(group, value), true);
  assert.equal(withLang('zh-CN', () => tEnum(group, value)), value);
  assert.equal(withLang('en-US', () => tEnum(group, value)), enUS.enum[group][value]);
});

test('英文字典不含中文字符（除刻意保留的专有名词白名单）', () => {
  // Placeholder: 若确实需要保留中文（如客户名），在此登记并在报告中说明。
  const allow = new Set();

  const walk = (node, path, out) => {
    for (const [k, v] of Object.entries(node)) {
      const p = path ? `${path}.${k}` : k;
      if (typeof v === 'string') out.push([p, v]);
      else if (v && typeof v === 'object') walk(v, p, out);
    }
    return out;
  };

  const cjk = /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/;
  const offenders = walk(enUS, '', [])
    .filter(([, v]) => cjk.test(v))
    .map(([p]) => p)
    .filter((p) => !allow.has(p));

  assert.deepEqual(offenders, [], `en-US 仍有中文：${offenders.slice(0, 10).join(', ')}`);
});

test('中文原文 key 覆盖：所有 zh 语义文案在英文侧都有对应（防止半截翻译）', () => {
  const walk = (node, path, out) => {
    for (const [k, v] of Object.entries(node)) {
      const p = path ? `${path}.${k}` : k;
      if (typeof v === 'string') out.push(p);
      else if (v && typeof v === 'object') walk(v, p, out);
    }
    return out;
  };
  const missing = walk(zhCN, '', []).filter((p) => lookup('en-US', p) === undefined);
  assert.deepEqual(missing, [], `en-US 缺：${missing.join(', ')}`);
});
