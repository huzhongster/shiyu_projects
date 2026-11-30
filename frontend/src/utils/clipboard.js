/**
 * 剪贴板写入（带非安全上下文回退）。
 *
 * `navigator.clipboard` 只在**安全上下文**（https 或 localhost）可用；本项目常被
 * 内网 IP + http 打开（例如 http://10.0.0.8:5175），这时 API 是 `undefined`，
 * 直接调会抛 TypeError。回退到隐藏 textarea + `execCommand('copy')`，这是唯一
 * 在 http 下还能用的路径（已废弃但浏览器仍实现）。
 *
 * 返回 Promise<boolean>：调用方据此决定提示成功还是失败，不要静默。
 */
export async function copyText(text) {
  const value = String(text == null ? '' : text);
  if (!value) return false;

  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      /* 权限被拒时继续走回退路径 */
    }
  }

  try {
    const ta = document.createElement('textarea');
    ta.value = value;
    ta.setAttribute('readonly', '');
    // 必须真实插入 DOM 且可获得焦点，否则 select() 无效；
    // 用 fixed + 透明而不是 display:none（display:none 的节点选不中）
    ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0;pointer-events:none';
    document.body.appendChild(ta);
    ta.select();
    ta.setSelectionRange(0, value.length);
    const ok = !!(document.execCommand && document.execCommand('copy'));
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}
