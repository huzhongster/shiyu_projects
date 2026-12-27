/**
 * 请求签名（与 services/auth_crypto.py::canonical_request 逐字节一致）。
 *
 * JAC-REQ-V1
 * METHOD
 * /path
 * raw-query
 * timestamp-ms
 * nonce
 * body-sha256-base64url
 */
import { getDeviceIdentity } from './deviceKey.js';

const CLOCK_KEY = 'jac_clock_offset_ms';
let clockOffsetMs = (() => {
  try {
    const n = Number(localStorage.getItem(CLOCK_KEY) || 0);
    return Number.isFinite(n) ? n : 0;
  } catch { return 0; }
})();

export function updateServerClock(serverTimeMs) {
  const n = Number(serverTimeMs);
  if (Number.isFinite(n) && n > 0) {
    clockOffsetMs = n - Date.now();
    try { localStorage.setItem(CLOCK_KEY, String(Math.round(clockOffsetMs))); } catch { /* 忽略 */ }
  }
}

function b64url(bytes) {
  let bin = '';
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  for (let i = 0; i < arr.length; i += 1) bin += String.fromCharCode(arr[i]);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
}

function randomNonce() {
  const raw = new Uint8Array(24);
  crypto.getRandomValues(raw);
  return b64url(raw);
}

async function bytesOfBody(body) {
  if (body == null) return new Uint8Array(0);
  if (typeof body === 'string') return new TextEncoder().encode(body);
  if (body instanceof Blob) return new Uint8Array(await body.arrayBuffer());
  if (body instanceof ArrayBuffer) return new Uint8Array(body);
  if (ArrayBuffer.isView(body)) return new Uint8Array(body.buffer, body.byteOffset, body.byteLength);
  return new TextEncoder().encode(String(body));
}

export async function bodyDigest(body) {
  const raw = await bytesOfBody(body);
  const digest = await crypto.subtle.digest('SHA-256', raw);
  return b64url(new Uint8Array(digest));
}

export function pathAndQuery(url) {
  const u = new URL(url, window.location.origin);
  return { path: u.pathname || '/', query: u.search.replace(/^\?/, '') };
}

export function canonicalMessage(method, path, query, timestamp, nonce, digest) {
  return [
    'JAC-REQ-V1',
    String(method || 'GET').toUpperCase(),
    path,
    query,
    timestamp,
    nonce,
    digest,
  ].join('\n');
}

export async function signedHeaders(method, url, body) {
  const identity = await getDeviceIdentity();
  const { path, query } = pathAndQuery(url);
  const timestamp = String(Date.now() + clockOffsetMs);
  const nonce = randomNonce();
  const digest = await bodyDigest(body);
  const canonical = canonicalMessage(method, path, query, timestamp, nonce, digest);
  const sig = await crypto.subtle.sign(
    { name: 'ECDSA', hash: 'SHA-256' },
    identity.privateKey,
    new TextEncoder().encode(canonical),
  );
  return {
    'X-JAC-Device': identity.deviceId,
    'X-JAC-Timestamp': timestamp,
    'X-JAC-Nonce': nonce,
    'X-JAC-Body-SHA256': digest,
    'X-JAC-Signature': b64url(new Uint8Array(sig)),
  };
}

export async function deviceRegistrationPayload() {
  const identity = await getDeviceIdentity();
  return { deviceId: identity.deviceId, publicKey: identity.publicKeyJwk };
}
