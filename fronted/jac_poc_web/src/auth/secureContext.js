/**
 * 设备签名依赖 WebCrypto（crypto.subtle），仅在安全上下文（HTTPS / localhost）
 * 可用。非安全上下文（私有网络 HTTP）降级为普通 Cookie 会话，不生成签名头。
 */
export function supportsDeviceProof() {
  if (typeof window === 'undefined') return false;
  const secure = window.isSecureContext === true
    || (typeof location !== 'undefined' && (
      location.protocol === 'https:'
      || ['localhost', '127.0.0.1', '::1', '[::1]'].includes(location.hostname)
    ));
  return Boolean(secure && globalThis.crypto && globalThis.crypto.subtle);
}
