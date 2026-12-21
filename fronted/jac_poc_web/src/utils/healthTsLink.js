/**
 * 设备健康度 → 时序点位深链解析（纯函数）。
 *
 * 健康度接口的 `equipment` 形如 `SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1`，
 * 而时序点位使用 `d_{区域小写}_{末段设备小写}` 形式的实体 ID（如
 * `d_spmt02_eau102fan061_ma1`）；少量特殊设备（@SYSTEM、中文名循环泵）需要按
 * 设备编号/名称 + 工位在点位清单里反查。解析出 `entity|param` 后即可让
 * `/maintenance/foundation` 直接打开该设备的时序曲线，而不是停在数据源总览。
 */
const PARAM_LABELS = {
  bearing_temp_c: '轴承温度',
  vib_mm_s: '振动速度',
  temp_c: '绕组温度',
  current_a: '主电流',
  speed_rpm: '转速',
  unbalance_um: '不平衡量',
  bearing_index: '轴承指数',
};

/** 把 `/ts/points` 的分组结构拍平成设备列表 */
export function flattenEquipDevices(payload) {
  const out = [];
  for (const group of payload?.groups || []) {
    for (const device of group?.devices || []) {
      out.push({
        ...device,
        group: device.group || group.group,
        groupLabel: device.groupLabel || group.label || group.group,
      });
    }
  }
  return out;
}

const norm = (v) => String(v || '').trim().toLowerCase();

function paramCandidates(metric) {
  const text = String(metric || '');
  const params = [];
  if (text.includes('轴承温度') || text.includes('温度')) params.push('bearing_temp_c');
  if (text.includes('振动')) params.push('vib_mm_s');
  if (text.includes('电流')) params.push('current_a');
  if (text.includes('转速')) params.push('speed_rpm');
  if (text.includes('不平衡')) params.push('unbalance_um');
  if (text.includes('轴承指标') || text.includes('轴承指数')) params.push('bearing_index');
  if (text.includes('绕组')) params.push('temp_c');
  return params;
}

/** 给定健康度行与拍平后的时序设备，返回 `{entity,param,key,deviceCode}`；未命中返回 null */
export function resolveHealthTsTarget(row, devices) {
  if (!row || !Array.isArray(devices) || !devices.length) return null;
  const segs = String(row.equipment || '').trim().split('/').map((s) => s.trim()).filter(Boolean);
  const area = segs[0] || '';
  const device = segs[segs.length - 1] || '';
  const stationPath = segs.length > 1 ? segs[1] : '';

  let hit = null;
  // 1) 标准设备：区域 + 末段设备编码直接推导实体 ID
  if (area && device && !device.startsWith('@') && /^[A-Za-z0-9_-]+$/.test(device)) {
    const guess = `d_${area.toLowerCase()}_${device.toLowerCase()}`;
    hit = devices.find((d) => d.entity === guess) || null;
  }

  // 2) 特殊设备（@SYSTEM、中文名称泵）：按设备编号/名称 + 工位反查
  if (!hit) {
    const wantDevice = norm(device);
    const wantStation = norm(stationPath);
    const byDevice = devices.filter((d) => (
      norm(d.deviceCode) === wantDevice || norm(d.name) === wantDevice
    ));
    hit = byDevice.find((d) => !wantStation || !d.station || norm(d.station) === wantStation)
      || byDevice.find((d) => !wantStation || !d.station || norm(d.station).includes(wantStation) || wantStation.includes(norm(d.station)))
      || byDevice[0]
      || null;
  }
  if (!hit) return null;

  const params = (hit.points || []).map((p) => p.param).filter(Boolean);
  const wanted = paramCandidates(row.metric).find((p) => params.includes(p));
  const param = wanted
    || ['vib_mm_s', 'bearing_temp_c'].find((p) => params.includes(p))
    || params[0]
    || null;
  if (!param) return null;

  return {
    entity: hit.entity,
    deviceCode: hit.deviceCode || hit.name || device,
    station: hit.station || '',
    name: hit.name || '',
    param,
    paramLabel: PARAM_LABELS[param] || param,
    key: `${hit.entity}|${param}`,
  };
}

/** 兜底：不依赖点位接口的实体 ID 推导（标准设备才可用） */
export function guessHealthTsTarget(row) {
  const segs = String(row?.equipment || '').trim().split('/').map((s) => s.trim()).filter(Boolean);
  const area = segs[0] || '';
  const device = segs[segs.length - 1] || '';
  if (!area || !device || device.startsWith('@') || !/^[A-Za-z0-9_-]+$/.test(device)) return null;
  const entity = `d_${area.toLowerCase()}_${device.toLowerCase()}`;
  const param = paramCandidates(row?.metric)[0] || 'bearing_temp_c';
  return { entity, param, key: `${entity}|${param}` };
}
