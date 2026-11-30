/**
 * 查询参数清洗 —— 空值不发给后端。
 *
 * ## 为什么单独抽出来
 *
 * 「筛选条件没选」在前端是 `''` / `null` / `undefined`，直接塞进 query 会变成
 * `?kind=`。后端拿到空串要么当成 `kind == ''` 去筛（结果恒为 0 条），要么得靠
 * 每个接口自己判断「空串等于没传」。两边都写一遍判断，迟早不一致。
 *
 * 规则只有一条：**`undefined` / `null` / `''` 丢掉，其它原样保留**。
 * `false` 和 `0` 是合法值，不能被当成空 —— 例如 `notify=false`（不发通知）和
 * `minutes=0`（立即解除静默）都是有效输入，被筛掉就会得到相反的行为。
 */

/** @param {Record<string, any>} [params] @returns {Record<string, any>} */
export function clean(params = {}) {
  const out = {};
  for (const [key, value] of Object.entries(params || {})) {
    if (value === undefined || value === null || value === '') continue;
    out[key] = value;
  }
  return out;
}
