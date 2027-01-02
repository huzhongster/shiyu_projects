/**
 * 附件工具单测：node --test scripts/attachment.test.mjs
 *
 * 这些函数在「文件还没离开浏览器」时就决定用户看到什么：
 *   - 后缀/大小判错 → 用户白等一次上传；
 *   - 限额与后端不一致 → 前端放行、后端 400，体验更差。
 * 所以断言要和 `conf/attachment_limits.json` + 后端 `services/attachment.py` 对齐。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ACCEPT,
  DEFAULT_LIMITS,
  extOf,
  fileKind,
  formatBytes,
  kindIcon,
  kindLabel,
  toChip,
  validateFiles,
} from '../src/utils/attachment.js';

/* 造一个够用的 File 替身：validateFiles / toChip 只读 name / size */
function fake(name, size = 1024) {
  return { name, size };
}

test('extOf 只取最后一段后缀，且小写', () => {
  assert.equal(extOf('a.PDF'), '.pdf');
  assert.equal(extOf('数据.质检.XLSX'), '.xlsx');
  assert.equal(extOf('/tmp/x/y.png'), '.png');
  assert.equal(extOf('C:\\tmp\\x.docx'), '.docx');
  // 归档包只算 .gz，与后端 Path(name).suffix 一致
  assert.equal(extOf('dump.tar.gz'), '.gz');
  // 隐藏文件 / 无后缀
  assert.equal(extOf('.env'), '');
  assert.equal(extOf('README'), '');
  assert.equal(extOf(''), '');
});

test('fileKind 区分图片与文档，未知后缀返回空串', () => {
  for (const n of ['a.png', 'a.JPG', 'a.jpeg', 'a.webp', 'a.bmp']) {
    assert.equal(fileKind(n), 'image', n + ' 应识别为图片');
  }
  for (const n of ['a.pdf', 'a.docx', 'a.xlsx', 'a.txt', 'a.md', 'a.csv', 'a.json', 'a.log']) {
    assert.equal(fileKind(n), 'document', n + ' 应识别为文档');
  }
  assert.equal(fileKind('a.exe'), '');
  assert.equal(fileKind('a'), '');
  // 白名单可以被后端下发的 limits 覆盖
  assert.equal(fileKind('a.pdf', { allowedExts: ['.pdf'] }), 'document');
  assert.equal(fileKind('a.png', { allowedExts: ['.pdf'] }), '');
});

test('formatBytes 用 1024 进制、保留一位小数', () => {
  assert.equal(formatBytes(0), '0 B');
  assert.equal(formatBytes(-1), '0 B');
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(1024), '1.0 KB');
  assert.equal(formatBytes(1536), '1.5 KB');
  assert.equal(formatBytes(20 * 1024 * 1024), '20.0 MB');
  assert.equal(formatBytes(1024 ** 3), '1.0 GB');
  // 极值不炸成 NaN
  assert.equal(formatBytes(undefined), '0 B');
  assert.equal(formatBytes('abc'), '0 B');
});

test('kindLabel / kindIcon 对未知类型有兜底', () => {
  assert.equal(kindLabel('image'), '图片');
  assert.equal(kindLabel('document'), '文档');
  assert.equal(kindLabel(''), '文档');
  assert.equal(kindIcon('image'), '🖼');
  assert.equal(kindIcon('document'), '📄');
});

test('ACCEPT 与 DEFAULT_LIMITS.allowedExts 同源', () => {
  assert.equal(ACCEPT.split(',').join('|'), DEFAULT_LIMITS.allowedExts.join('|'));
});

test('validateFiles 正常放行，并按 dtype 报拒绝原因', () => {
  const { ok, rejected } = validateFiles([
    fake('a.xlsx'), fake('b.png'), fake('c.exe'), fake('d.pdf'),
  ]);
  assert.deepEqual(ok.map((f) => f.name), ['a.xlsx', 'b.png', 'd.pdf']);
  assert.equal(rejected.length, 1);
  assert.equal(rejected[0].name, 'c.exe');
  assert.match(rejected[0].reason, /不支持的格式/);
});

test('validateFiles 图片与文档用不同的大小上限', () => {
  const mb = 1024 * 1024;
  const limits = { maxMb: 20, maxImageMb: 5 };
  const big = validateFiles([fake('big.png', 6 * mb)], limits);
  assert.equal(big.ok.length, 0);
  assert.match(big.rejected[0].reason, /超过 5MB/);

  // 同一尺寸的 pdf 在 20MB 以内，应当放行
  const doc = validateFiles([fake('big.pdf', 6 * mb)], limits);
  assert.equal(doc.ok.length, 1);

  // 超过文档上限
  const tooBig = validateFiles([fake('huge.pdf', 21 * mb)], limits);
  assert.equal(tooBig.ok.length, 0);
  assert.match(tooBig.rejected[0].reason, /超过 20MB/);
});

test('validateFiles 单次上限 = maxFiles - 已有数量', () => {
  const { ok, rejected } = validateFiles(
    [fake('c.pdf'), fake('d.pdf')],
    { existing: [fake('a.pdf'), fake('b.pdf')], maxFiles: 3 },
  );
  assert.equal(ok.length, 1);
  assert.equal(rejected.length, 1);
  assert.match(rejected[0].reason, /最多 3 个附件/);
});

test('validateFiles 同名文件静默忽略（不报错也不重复上传）', () => {
  const { ok, rejected } = validateFiles([fake('a.pdf')], { existing: [fake('a.pdf')] });
  assert.equal(ok.length, 0);
  assert.equal(rejected.length, 0);
});

test('validateFiles 容忍空入参与空元素', () => {
  const empty = validateFiles(null);
  assert.equal(empty.ok.length, 0);
  assert.equal(empty.rejected.length, 0);
  const mixed = validateFiles([null, fake(''), fake('a.txt')]);
  assert.deepEqual(mixed.ok.map((f) => f.name), ['a.txt']);
});

test('toChip 把后端 dto 映射成展示字段', () => {
  const chip = toChip({
    attachmentId: 'att-1', name: 'a.xlsx', kind: 'document',
    bytes: 2048, status: 'ready', previewUrl: '/api/v1/attachments/att-1/content',
  });
  assert.deepEqual(chip, {
    id: 'att-1',
    name: 'a.xlsx',
    kind: 'document',
    size: '2.0 KB',
    status: 'ready',
    error: '',
    previewUrl: '/api/v1/attachments/att-1/content',
  });
});

test('toChip 缺字段时用后缀推断类型而不是崩', () => {
  const chip = toChip({ name: 'b.png' });
  assert.equal(chip.kind, 'image');
  assert.equal(chip.id, '');
  assert.equal(chip.size, '0 B');
  const none = toChip(null);
  assert.equal(none.name, '未命名');
  assert.equal(none.kind, 'document');
});

test('toChip 保留解析失败原因', () => {
  const chip = toChip({ attachmentId: 'att-2', name: 'x.xlsx', status: 'failed', error: 'zip 校验失败' });
  assert.equal(chip.status, 'failed');
  assert.equal(chip.error, 'zip 校验失败');
});
