/**
 * SPC 控制图参考线构造（纯函数，可脱离 ECharts 单测）。
 *
 * ## 后端的字段契约（`GET /api/v1/spc/package` → `data.limits[point]`）
 *
 * | 字段 | 含义 | 来源 |
 * |---|---|---|
 * | `ucl / cl / lcl` | **规格限** USL / 目标 / LSL | `conf/jac_spec_limits.json` |
 * | `sclUcl / sclCl / sclLcl` | **控制限** 实测均值 ± 3σ_within | 后端按窗口现算 |
 *
 * 注意 `ucl/cl/lcl` 存的是**规格限**（`services/spc.py` 里写死了这个历史契约，
 * `source: "spec"`），服务并不产出 `usl/lsl` 字段。
 *
 * ## 为什么要有这个模块
 *
 * 旧实现直接往 ECharts markLine 里塞 `{ yAxis: L.usl }`，而 `L.usl` 恒为
 * `undefined`。ECharts 的 `MarkLineView.markLineTransform` 会把这种数据判成
 * 「Invalid markLine data」，随后 `markerHelper.dataTransform(undefined)` 抛
 * `TypeError: Cannot read properties of undefined (reading 'coord')`；
 * 异常被 zrender 内部 catch 后只打一条 console.error，**canvas 照样建出来、
 * 坐标轴照样画，就是没有曲线**——用户看到的就是「选了设备没有数据」。
 *
 * 因此这里做两件事：
 *   1. 只用真实存在的字段（`ucl/cl/lcl`），并用 `Number.isFinite` 过滤空值，
 *      保证任何一条线的 `yAxis` 都是有限数；
 *   2. 明确返回「画了几条线」，让单测能钉住数量——字段名写错导致线被过滤掉时
 *      数量会变，测试立刻红。
 */
import { t } from '../i18n/translate.js';

/** 参考线颜色（与 UI 规范主题二一致：控制限红/绿，规格限橙）。 */
export const LINE_COLORS = {
  ucl: '#EA4335',
  cl: '#22C55E',
  lcl: '#EA4335',
  spec: '#FF9800',
};

/** 是否是可用于 `yAxis` 的有限数值（`null` / `undefined` / `NaN` 都算缺值）。 */
export function finiteOrNull(v) {
  if (v === null || v === undefined || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/**
 * 构造一条水平参考线；值为空时返回 `null`（由调用方 `filter(Boolean)` 丢掉），
 * 绝不把 `undefined` 交给 ECharts。
 */
function hLine(v, color, type, text, position) {
  const n = finiteOrNull(v);
  if (n === null) return null;
  return {
    yAxis: n,
    lineStyle: { color, type },
    label: { formatter: text + n, color, position },
  };
}

/**
 * 依据一个点位的 `limits` 生成控制图的参考线。
 *
 * @param {object} limits `data.limits[point]`
 * @returns {{ hasScl: boolean, scl: object[], spec: object[], all: object[] }}
 *   - `scl` 控制限（UCL/CL/LCL），`hasScl=false` 时退化成规格限 USL/目标/LSL；
 *   - `spec` 规格限（仅在 `hasScl` 时另画，避免与控制限混淆）；
 *   - `all` 串起来正好是 ECharts `markLine.data`。
 */
export function spcMarkLines(limits) {
  const L = limits || {};
  const hasScl = [L.sclUcl, L.sclCl, L.sclLcl].every((v) => finiteOrNull(v) !== null);

  const scl = (hasScl
    ? [
        hLine(L.sclUcl, LINE_COLORS.ucl, 'dashed', 'UCL ', 'insideEndTop'),
        hLine(L.sclCl, LINE_COLORS.cl, 'solid', 'CL ', 'insideEndTop'),
        hLine(L.sclLcl, LINE_COLORS.lcl, 'dashed', 'LCL ', 'insideEndTop'),
      ]
    : [
        // 退化路径：窗口内样本不足，算不出控制限 —— 仍然画出规格限，
        // 但标签写 USL/LSL，不冒充 UCL/LCL。
        hLine(L.ucl, LINE_COLORS.spec, 'dotted', t('USL '), 'insideEndTop'),
        hLine(L.cl, LINE_COLORS.cl, 'dotted', t('目标 '), 'insideEndTop'),
        hLine(L.lcl, LINE_COLORS.spec, 'dotted', t('LSL '), 'insideEndTop'),
      ]).filter(Boolean);

  // 规格限在 marks 里只存在于 `ucl/cl/lcl` 三个字段 —— 没有 usl/lsl。
  const spec = (hasScl
    ? [
        hLine(L.ucl, LINE_COLORS.spec, 'dotted', 'USL ', 'insideEndBottom'),
        hLine(L.lcl, LINE_COLORS.spec, 'dotted', 'LSL ', 'insideEndBottom'),
      ]
    : []).filter(Boolean);

  return { hasScl, scl, spec, all: [...scl, ...spec] };
}
