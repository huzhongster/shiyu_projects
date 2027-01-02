import { onBeforeUnmount, reactive } from 'vue';

/**
 * 受保护媒体（图片等）的 Object URL 缓存。
 *
 * 浏览器 `<img src="/api/v1/...">` 不会自动携带 localStorage 里的 Bearer Token，
 * 启用登录鉴权后会被 401 拦截。这里统一通过带令牌的 fetch 取 Blob，再生成
 * objectURL 交给 `<img>`；组件卸载时统一 revoke，避免内存泄漏。
 */
export function useAuthedMedia() {
  const state = reactive({});
  const pending = new Map();

  function disposeKey(key) {
    const cur = state[key];
    if (cur && cur.url) {
      try { URL.revokeObjectURL(cur.url); } catch { /* 忽略 */ }
    }
    delete state[key];
    pending.delete(key);
  }

  function clear() {
    for (const key of Object.keys(state)) disposeKey(key);
    pending.clear();
  }

  async function load(key, loader, { force = false } = {}) {
    if (!key) return '';
    if (!force && state[key] && state[key].url) return state[key].url;
    if (!force && pending.has(key)) return pending.get(key);
    if (force) disposeKey(key);

    state[key] = { url: '', loading: true, error: '' };
    const p = Promise.resolve()
      .then(loader)
      .then((blob) => {
        const url = URL.createObjectURL(blob);
        state[key] = { url, loading: false, error: '' };
        return url;
      })
      .catch((e) => {
        state[key] = { url: '', loading: false, error: (e && e.message) || String(e) };
        return '';
      })
      .finally(() => {
        if (pending.get(key) === p) pending.delete(key);
      });
    pending.set(key, p);
    return p;
  }

  function url(key) {
    return (state[key] && state[key].url) || '';
  }

  function error(key) {
    return (state[key] && state[key].error) || '';
  }

  function has(key) {
    return Boolean(state[key]);
  }

  onBeforeUnmount(clear);

  return { state, load, url, error, has, disposeKey, clear };
}
