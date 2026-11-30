/**
 * 附件工具单测：node --test scripts/attachment.test.mjs
 *
 * 这些函数在「文件还没离开浏览器」时就决定用户看到什么：
 *   - 后缀/大小判错 → 用户白等一次上传；
 *   - 限额与后端不一致 → 前端放行、后端 400，体验更差。
 * 所以断言要和 `conf/attachment_limits.json` + 后端 `core/attachment_store.py` 对齐。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ACCEPT,
  DEFAULT_LIMITS,
  acceptAttr,
  extOf,
  fileKind,
  formatBytes,
  kindIcon,
  kindLabel,
  limitsFromApi,
  progressPercent,
  toChip,
  validateFiles,
  normalizeAttachment,
  attachmentRef,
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
  // 后端已支持图片视觉解析，默认白名单就包含 png/jpg/jpeg
  for (const n of ['a.png', 'a.JPG', 'a.jpeg', 'a.webp', 'a.bmp', 'a.gif']) {
    assert.equal(fileKind(n), 'image', n + ' 应识别为图片');
  }
  for (const n of ['a.pdf', 'a.docx', 'a.xlsx', 'a.xls', 'a.pptx', 'a.ppt', 'a.txt', 'a.md', 'a.csv', 'a.json', 'a.log']) {
    assert.equal(fileKind(n), 'document', n + ' 应识别为文档');
  }
  assert.equal(fileKind('a.exe'), '');
  assert.equal(fileKind('a'), '');
  // 白名单可以被后端下发的 limits 覆盖（不含图片时仍按文档/拒绝处理）
  assert.equal(fileKind('a.pdf', { allowedExts: ['.pdf'] }), 'document');
  assert.equal(fileKind('a.txt', { allowedExts: ['.pdf'] }), '');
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
  assert.ok(ACCEPT.includes('.pptx') && ACCEPT.includes('.ppt'), 'PPT/PPTX 必须可选');
});

test('progressPercent 把 0~1 比率换成百分数（曾被直接当百分数渲染成「1%」）', () => {
  assert.equal(progressPercent(0), 0);
  assert.equal(progressPercent(0.01), 1);
  assert.equal(progressPercent(0.5), 50);
  assert.equal(progressPercent(0.999), 100);
  assert.equal(progressPercent(1), 100);
  // 越界 / 非法值不许渲染出 NaN% 或负数
  assert.equal(progressPercent(1.5), 100);
  assert.equal(progressPercent(-0.2), 0);
  assert.equal(progressPercent(NaN), 0);
  assert.equal(progressPercent(undefined), 0);
  assert.equal(progressPercent('abc'), 0);
});

test('validateFiles 正常放行，并按 dtype 报拒绝原因', () => {
  const { ok, rejected } = validateFiles([
    fake('a.xlsx'), fake('b.docx'), fake('c.exe'), fake('d.pdf'),
  ]);
  assert.deepEqual(ok.map((f) => f.name), ['a.xlsx', 'b.docx', 'd.pdf']);
  assert.equal(rejected.length, 1);
  assert.equal(rejected[0].name, 'c.exe');
  assert.match(rejected[0].reason, /不支持的格式/);
});

test('validateFiles 优先用后端给的转换建议', () => {
  const { rejected } = validateFiles([fake('老格式.doc')], {
    hints: { '.doc': '请另存为 .docx 或 .txt 再上传' },
  });
  assert.equal(rejected.length, 1);
  assert.match(rejected[0].reason, /另存为/);
});

test('validateFiles 图片与文档用不同的大小上限', () => {
  const mb = 1024 * 1024;
  const limits = { maxMb: 20, maxImageMb: 5, allowedExts: ['.png', '.pdf'] };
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

test('limitsFromApi 把后端 snake_case 快照收口成前端限额', () => {
  const limits = limitsFromApi({
    code: 0,
    data: {
      allowed_extensions: ['.csv', '.XLSX', 'junk', '.pdf'],
      max_file_bytes: 20971520,
      max_files_per_request: 4,
      max_images_per_request: 6,
      max_documents_per_request: 7,
      rejected_with_hint: { '.doc': '请另存为 .docx' },
    },
  });
  assert.deepEqual(limits.allowedExts, ['.csv', '.xlsx', '.pdf']);
  assert.equal(limits.maxMb, 20);
  assert.equal(limits.maxFiles, 4);
  assert.equal(limits.maxImageFiles, 6);
  assert.equal(limits.maxDocFiles, 7);
  assert.equal(limits.hints['.doc'], '请另存为 .docx');
  // accept 由限额推导，不是另写一份
  assert.equal(acceptAttr(limits), '.csv,.xlsx,.pdf');
});

test('limitsFromApi 字段缺失/接口报错时保留兜底值', () => {
  for (const payload of [null, undefined, {}, { code: 500, data: null }]) {
    const limits = limitsFromApi(payload);
    assert.deepEqual(limits.allowedExts, DEFAULT_LIMITS.allowedExts);
    assert.equal(limits.maxMb, DEFAULT_LIMITS.maxMb);
    assert.equal(limits.maxFiles, DEFAULT_LIMITS.maxFiles);
    assert.equal(limits.maxImageFiles, DEFAULT_LIMITS.maxImageFiles);
    assert.equal(limits.maxDocFiles, DEFAULT_LIMITS.maxDocFiles);
  }
  // 非数字的异常值不能把上限压成 0（会把上传彻底锁死）
  const weird = limitsFromApi({ max_file_bytes: 0, max_files_per_request: -1 });
  assert.ok(weird.maxMb > 0);
  assert.ok(weird.maxFiles > 0);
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

test('validateFiles 允许同名文件（后端会自动加后缀）', () => {
  const { ok, rejected } = validateFiles([fake('a.pdf')], { existing: [fake('a.pdf')] });
  assert.deepEqual(ok.map((f) => f.name), ['a.pdf']);
  assert.equal(rejected.length, 0);

  const batch = validateFiles([fake('截图.png'), fake('截图.png')]);
  assert.equal(batch.ok.length, 2);
  assert.equal(batch.rejected.length, 0);
});

test('validateFiles 图片/文档分别计数，各自配额与总数同时生效', () => {
  const limits = { maxFiles: 4, maxImageFiles: 2, maxDocFiles: 2, maxMb: 100, maxImageMb: 10 };
  const { ok, rejected } = validateFiles(
    [
      fake('i1.png'), fake('i2.png'), fake('i3.png'),
      fake('d1.pdf'), fake('d2.pdf'), fake('d3.pdf'),
    ],
    limits,
  );
  assert.deepEqual(ok.map((f) => f.name), ['i1.png', 'i2.png', 'd1.pdf', 'd2.pdf']);
  assert.match(rejected[0].reason, /图片最多 2 张/);
  assert.match(rejected[1].reason, /文档最多 2 个/);
});

test('validateFiles 总数上限独立于图片/文档配额', () => {
  const limits = { maxFiles: 3, maxImageFiles: 10, maxDocFiles: 10 };
  const { ok, rejected } = validateFiles(
    [fake('a.pdf'), fake('b.pdf'), fake('c.pdf'), fake('d.pdf')],
    limits,
  );
  assert.equal(ok.length, 3);
  assert.equal(rejected.length, 1);
  assert.match(rejected[0].reason, /最多 3 个附件/);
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
    ref: 'att-1',
    name: 'a.xlsx',
    kind: 'document',
    format: '',
    size: '2.0 KB',
    status: 'ready',
    error: '',
    summaryLine: '',
    previewUrl: '/api/v1/attachments/att-1/content',
  });
});

test('toChip 缺字段时用后缀推断类型而不是崩', () => {
  const chip = toChip({ name: 'b.xlsx' });
  assert.equal(chip.kind, 'document');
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


test('normalizeAttachment 兼容旧字符串与新的 file_id DTO', () => {
  const legacy = normalizeAttachment('20261124-165012-exp_demo.csv');
  assert.equal(legacy.name, '20261124-165012-exp_demo.csv');
  assert.equal(legacy.ref, '20261124-165012-exp_demo.csv');
  assert.equal(legacy.kind, 'document');

  const image = normalizeAttachment({
    file_id: 'f-1', name: '现场.png', kind: 'image', format: 'image',
    parseStatus: 'ready', summaryLine: '图片 · 1 张', bytes: 2048,
  });
  assert.equal(image.file_id, 'f-1');
  assert.equal(image.ref, 'f-1');
  assert.equal(image.kind, 'image');
  assert.equal(image.parseStatus, 'ready');
  assert.equal(image.size, 2048);

  // 旧记录的 kind 是解析类型（table/pdf），要转成 format 而不是当成文件大类
  const oldDto = normalizeAttachment({ name: 'a.xlsx', kind: 'table', chars: 12 });
  assert.equal(oldDto.kind, 'document');
  assert.equal(oldDto.format, 'table');
});

test('attachmentRef 优先 file_id，回退 stored_name / 文件名', () => {
  assert.equal(attachmentRef({ file_id: 'f-1', name: 'a.pdf' }), 'f-1');
  assert.equal(attachmentRef({ stored_name: 'x-2026.pdf', name: 'a.pdf' }), 'x-2026.pdf');
  assert.equal(attachmentRef('legacy.csv'), 'legacy.csv');
  assert.equal(attachmentRef(null), '');
});

test('limitsFromApi 读取图片限额', () => {
  const limits = limitsFromApi({
    allowed_extensions: ['.png', '.pdf'],
    max_file_bytes: 20 * 1024 * 1024,
    max_image_bytes: 8 * 1024 * 1024,
    max_files_per_request: 6,
    max_images_per_request: 3,
    max_documents_per_request: 4,
  });
  assert.equal(limits.maxMb, 20);
  assert.equal(limits.maxImageMb, 8);
  assert.equal(limits.maxFiles, 6);
  assert.equal(limits.maxImageFiles, 3);
  assert.equal(limits.maxDocFiles, 4);
  assert.deepEqual(limits.allowedExts, ['.png', '.pdf']);
});
