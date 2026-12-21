import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { bodyDigest, canonicalMessage, pathAndQuery } from '../src/auth/requestSigner.js';

test('bodyDigest 与标准 SHA-256 base64url 一致', async () => {
  const body = '{"hello":"世界"}';
  const expected = createHash('sha256').update(body, 'utf8').digest('base64url');
  assert.equal(await bodyDigest(body), expected);
  assert.equal(await bodyDigest(undefined),
    createHash('sha256').update('').digest('base64url'));
});

test('canonicalMessage 与服务端字段顺序一致', () => {
  const msg = canonicalMessage('post', '/api/v1/x', 'a=1&b=2', '1700000000000',
    'nonce_abc', 'digest_xyz');
  assert.equal(msg,
    'JAC-REQ-V1\nPOST\n/api/v1/x\na=1&b=2\n1700000000000\nnonce_abc\ndigest_xyz');
});

test('pathAndQuery 保留编码与查询顺序', () => {
  globalThis.window = { location: { origin: 'https://example.test' } };
  const { path, query } = pathAndQuery('/api/v1/a%20b?x=1&y=%E4%B8%AD');
  assert.equal(path, '/api/v1/a%20b');
  assert.equal(query, 'x=1&y=%E4%B8%AD');
});
