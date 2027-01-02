/**
 * 设备时序诊断点位筛选（纯函数）。
 *
 * - `bearing_temp_c` 是离线合成补充列，实时 MQTT 入库链路恒写 NULL，本视图不展示；
 * - 无读数（`stats.n === 0` 或 `guard.code === 'empty'`）的点位也不展示，避免空白曲线。
 */
export function diagnosisPoints(device) {
  const pts = (device && device.points) || [];
  return pts.filter((p) => {
    if (!p || p.param === 'bearing_temp_c') return false;
    if (p.guard && p.guard.code === 'empty') return false;
    if (p.stats && p.stats.n != null && Number(p.stats.n) <= 0) return false;
    return true;
  });
}
