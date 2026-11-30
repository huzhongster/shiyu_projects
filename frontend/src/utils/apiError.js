/**
 * 把各种「错误长相」压成一套字段，供 `HxErrorState` / 消息提示统一渲染。
 *
 * 后端统一信封是 `{code, message, data:null, error:{code, symbol, message, hint, detail}}`，
 * `http.js` 已经把它摊进 `ApiError` 的 `code/hint/detail` 上；但页面里也常捕获到
 * 纯 string、`TypeError`、SSE 的 `{code,message,hint}` 事件。这个函数对三类都成立。
 *
 * 关键约定（踩过的坑）：**绝不把 hint 拼进 message**。hint 是排障提示（「检查查询
 * 串」），拼进去会让正文变噪；它在 UI 上是另起一行的次要文本。
 */
export function describeError(err) {
  if (!err) return { message: '', hint: '', code: '', symbol: '', detail: '', status: 0 };

  if (typeof err === 'string') {
    return { message: err, hint: '', code: '', symbol: '', detail: '', status: 0 };
  }

  const payload = (err.payload && typeof err.payload === 'object' && err.payload) || {};
  const inner = (payload.error && typeof payload.error === 'object' && payload.error) || {};
  const raw = err.raw && typeof err.raw === 'object' ? err.raw : {};

  const message =
    err.message || inner.message || raw.message || payload.message || '请求失败';
  const hint = inner.hint || raw.hint || err.hint || '';
  const codeRaw = inner.code ?? raw.code ?? err.code;
  const symbol = inner.symbol || raw.symbol || '';
  const status = Number(err.status || 0) || 0;
  const detail = inner.detail ?? raw.detail ?? err.detail ?? '';

  return {
    message: String(message),
    hint: String(hint || ''),
    // code 为 0 是成功码，展示成 "0" 会误导，因此只在非 0 时给出
    code: codeRaw == null || codeRaw === 0 ? '' : String(codeRaw),
    symbol: String(symbol || ''),
    detail: typeof detail === 'string' ? detail : JSON.stringify(detail),
    status,
  };
}

/** SSE `error` 事件的载荷 → 同构对象（它没有 status/url，只有 code/message/hint） */
export function describeStreamError(ev) {
  return describeError({
    message: (ev && ev.message) || '流式请求出错',
    code: ev && ev.code,
    hint: ev && ev.hint,
    status: 200,
  });
}
