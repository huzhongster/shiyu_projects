/**
 * 浏览器设备密钥：ECDSA P-256，私钥不可导出，存储在 IndexedDB。
 *
 * 会话 Cookie 是 HttpOnly，脚本拿不到也不应该拿到；请求签名使用这把
 * 设备私钥。公钥随登录提交，服务端在设备激活时验证一次持有权。
 */
const DB_NAME = 'jac_auth_v2';
const STORE = 'keys';
const KEY_ID = 'device';
const DEVICE_ID_LS = 'jac_device_id';

let cached = null;
let pending = null;

function openDb() {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('当前浏览器不支持安全设备密钥（IndexedDB 不可用）'));
      return;
    }
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE);
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error('无法打开设备密钥存储'));
  });
}

function idbGet(db, key) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, 'readonly');
    const req = tx.objectStore(STORE).get(key);
    req.onsuccess = () => resolve(req.result || null);
    req.onerror = () => reject(req.error || new Error('读取设备密钥失败'));
  });
}

function idbPut(db, key, value) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, 'readwrite');
    tx.objectStore(STORE).put(value, key);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error || new Error('保存设备密钥失败'));
  });
}

async function generateIdentity() {
  if (!globalThis.crypto || !globalThis.crypto.subtle) {
    throw new Error('当前页面不是安全上下文，无法生成设备密钥；请使用 HTTPS');
  }
  const pair = await crypto.subtle.generateKey(
    { name: 'ECDSA', namedCurve: 'P-256' },
    false,
    ['sign', 'verify'],
  );
  const jwk = await crypto.subtle.exportKey('jwk', pair.publicKey);
  const raw = new Uint8Array(16);
  crypto.getRandomValues(raw);
  const deviceId = 'dev_' + Array.from(raw, (b) => b.toString(16).padStart(2, '0')).join('');
  const identity = {
    deviceId,
    privateKey: pair.privateKey,
    publicKeyJwk: { kty: 'EC', crv: 'P-256', x: jwk.x, y: jwk.y },
  };
  return identity;
}

export async function getDeviceIdentity() {
  if (cached) return cached;
  if (pending) return pending;
  pending = (async () => {
    const db = await openDb();
    let identity = await idbGet(db, KEY_ID);
    if (!identity || !identity.privateKey || !identity.deviceId || !identity.publicKeyJwk) {
      identity = await generateIdentity();
      await idbPut(db, KEY_ID, identity);
    }
    try { localStorage.setItem(DEVICE_ID_LS, identity.deviceId); } catch { /* 忽略 */ }
    cached = identity;
    return identity;
  })();
  try {
    return await pending;
  } finally {
    pending = null;
  }
}

export function clearLegacyTokenStorage() {
  try {
    localStorage.removeItem('jac_auth_token');
    localStorage.removeItem('jac_auth_user');
  } catch { /* 隐私模式忽略 */ }
}
