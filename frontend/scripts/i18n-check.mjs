/**
 * 中英双语文案一致性检查：`npm run test:i18n`
 *
 * 校验三件事：
 *   1. zh-CN 与 en-US 的**语义键**树结构一致（app/menu/title/sub/common/unit/enum…）
 *   2. 源码里 `t('中文…')` 的每一句，都能在 en-US 的扁平字典里找到英文
 *   3. 带参数的文案 `{name}` / `{n}` 在两侧数量与名字一致（英文漏了参数就渲染成空白）
 *
 * 退出码非 0 表示有缺失，可直接挂到 CI。
 * 附加用法：
 *   node scripts/i18n-check.mjs --missing   # 只打印缺失的中文原文（一行一条）
 *   node scripts/i18n-check.mjs --json      # 机器可读结果
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SRC = path.join(ROOT, 'src');
const { default: zh } = await import(path.join(SRC, 'i18n/locales/zh-CN.js'));
const { default: en } = await import(path.join(SRC, 'i18n/locales/en-US.js'));

const args = new Set(process.argv.slice(2));

/* ── 1. 键树对比 ─────────────────────────────────────────── */
function flatten(obj, prefix = '', out = {}) {
  for (const [k, v] of Object.entries(obj || {})) {
    if (v && typeof v === 'object' && !Array.isArray(v)) flatten(v, prefix ? prefix + '.' + k : k, out);
    else out[prefix ? prefix + '.' + k : k] = v;
  }
  return out;
}

const flatZh = flatten(zh);
const flatEn = flatten(en);

/** zh-CN 故意只放语义键；扁平的中文原句只存在于 en-US（中文侧缺键=回退原文） */
const zhKeys = new Set(Object.keys(flatZh));
const enKeys = new Set(Object.keys(flatEn));
const missingInEn = [...zhKeys].filter((k) => !enKeys.has(k)).sort();
const extraInEn = [...enKeys].filter((k) => !zhKeys.has(k) && !/[\u4e00-\u9fa5]/.test(k)).sort();

/** 提取 `{name}` 形式的占位符 */
const paramsOf = (s) => [...String(s).matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

const paramMismatch = [];
for (const [k, v] of Object.entries(flatEn)) {
  if (!zhKeys.has(k)) continue;
  const a = paramsOf(flatZh[k]).join(',');
  const b = paramsOf(v).join(',');
  if (a !== b) paramMismatch.push({ key: k, zh: flatZh[k], en: v, zhParams: a, enParams: b });
}

/* ── 2. 源码里的中文原句 ─────────────────────────────────── */
const CJK = /[\u4e00-\u9fa5]/;
const files = [];
(function walk(dir) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) {
      if (e.name === 'i18n') continue;   // 字典自身不参与扫描
      walk(p);
    } else if (/\.(vue|js)$/.test(e.name)) files.push(p);
  }
})(SRC);

/** 源码字面量里的转义要还原成运行时的真实字符，否则 `\n` 会和字典键对不上 */
const unescapeLiteral = (s) =>
  s.replace(/\\(n|t|r|\\|'|")/g, (m, c) => ({ n: '\n', t: '\t', r: '\r', '\\': '\\', "'": "'", '"': '"' })[c]);

/** 收集 `t('…')` / `t("…")` / `tr('中文','English')` 里出现的中文原句 */
const used = new Map();   // zh 原文 -> [相对文件:行]
let trCount = 0;
for (const file of files) {
  const src = fs.readFileSync(file, 'utf8');
  const rel = path.relative(ROOT, file);
  const lineOf = (idx) => src.slice(0, idx).split('\n').length;
  // 必须整文件扫：`t(\n  '中文…',\n  { … })` 这种换行写法，按行扫会被漏掉。
  for (const m of src.matchAll(/\btr\s*\(\s*(['"])((?:(?!\1).)*?[\u4e00-\u9fa5](?:(?!\1).)*?)\1\s*,\s*(['"])((?:(?!\3).)*?)\3/g)) {
    trCount += 1;
    if (!m[4].trim()) push(unescapeLiteral(m[2]), rel + ':' + lineOf(m.index));
  }
  for (const m of src.matchAll(/\bt\(\s*(['"])((?:(?!\1).)*?[\u4e00-\u9fa5](?:(?!\1).)*)\1/g)) {
    push(unescapeLiteral(m[2]), rel + ':' + lineOf(m.index));
  }
}

function push(key, where) {
  if (!used.has(key)) used.set(key, []);
  const list = used.get(key);
  if (list.length < 3 && !list.includes(where)) list.push(where);
}

const untranslated = [];
for (const [key, where] of used) {
  if (!(key in flatEn)) untranslated.push({ key, where });
}
untranslated.sort((a, b) => (a.key < b.key ? -1 : 1));

/* ── 3. 输出 ────────────────────────────────────────────── */
if (args.has('--missing')) {
  for (const u of untranslated) console.log(u.key);
  process.exit(0);
}
if (args.has('--json')) {
  console.log(JSON.stringify({ missingInEn, extraInEn, paramMismatch, untranslated, trCount }, null, 2));
  process.exit(0);
}

let failed = false;
const fail = (msg) => { failed = true; console.error('✗ ' + msg); };

if (missingInEn.length) fail(`en-US 缺少 ${missingInEn.length} 个语义键：${missingInEn.slice(0, 8).join(', ')}${missingInEn.length > 8 ? ' …' : ''}`);
if (paramMismatch.length) {
  fail(`占位符不一致 ${paramMismatch.length} 处`);
  for (const p of paramMismatch.slice(0, 10)) console.error(`  · ${p.key}  zh:{${p.zhParams}} en:{${p.enParams}}`);
}
if (untranslated.length) {
  fail(`有 ${untranslated.length} 条中文文案没有英文翻译`);
  for (const u of untranslated.slice(0, 30)) console.error(`  · ${u.key}   (${u.where[0]})`);
  if (untranslated.length > 30) console.error(`  … 其余 ${untranslated.length - 30} 条用 --missing 查看`);
}
if (extraInEn.length) console.warn(`! en-US 有 ${extraInEn.length} 个 zh-CN 没有的语义键：${extraInEn.slice(0, 8).join(', ')}`);

if (!failed) {
  console.log(`✓ i18n 检查通过：语义键 ${zhKeys.size} 组 · 中文原句 ${used.size} 条 · tr() 内联 ${trCount} 条`);
}
process.exit(failed ? 1 : 0);
