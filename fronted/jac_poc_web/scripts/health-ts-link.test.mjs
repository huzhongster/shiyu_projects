/**
 * 健康度 → 时序点位深链解析单测：node --test scripts/health-ts-link.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  flattenEquipDevices,
  guessHealthTsDevice,
  guessHealthTsTarget,
  resolveHealthTsDevice,
  resolveHealthTsTarget,
} from '../src/utils/healthTsLink.js';

const PAYLOAD = {
  groups: [
    {
      group: '面漆喷房排风',
      label: '面漆喷房排风',
      devices: [
        {
          entity: 'd_spmt02_eau102fan061_ma1',
          deviceCode: 'EAU102FAN061_MA1',
          name: 'EAU102FAN061_MA1',
          station: 'SPMT02-RCP01-VSE01',
          points: [{ param: 'bearing_temp_c' }, { param: 'vib_mm_s' }],
        },
        {
          entity: 'd_spmt02_system',
          deviceCode: '@SYSTEM',
          name: '@SYSTEM',
          station: 'SPMT02-RCP02-VSE01',
          points: [{ param: 'bearing_temp_c' }, { param: 'current_a' }],
        },
      ],
    },
    {
      group: '前处理电泳',
      label: '前处理电泳',
      devices: [
        {
          entity: 'p_08f93212',
          deviceCode: '超滤循环泵2',
          name: '超滤循环泵2',
          station: 'ED01-RCP02-VSE01',
          points: [{ param: 'vib_mm_s' }, { param: 'bearing_temp_c' }],
        },
      ],
    },
  ],
};

const devices = flattenEquipDevices(PAYLOAD);

test('标准设备：按区域 + 末段设备编码解析实体，按指标映射参数', () => {
  const hit = resolveHealthTsTarget(
    { equipment: 'SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1', metric: '轴承温度 ℃' },
    devices,
  );
  assert.equal(hit.entity, 'd_spmt02_eau102fan061_ma1');
  assert.equal(hit.param, 'bearing_temp_c');
  assert.equal(hit.key, 'd_spmt02_eau102fan061_ma1|bearing_temp_c');

  const vib = resolveHealthTsTarget(
    { equipment: 'SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1', metric: '振动 mm/s' },
    devices,
  );
  assert.equal(vib.param, 'vib_mm_s');
  assert.equal(vib.key, 'd_spmt02_eau102fan061_ma1|vib_mm_s');
});

test('@SYSTEM 设备按工位匹配，不退化成总览', () => {
  const hit = resolveHealthTsTarget(
    { equipment: 'SPMT02/SPMT02-RCP02-VSE01/@SYSTEM', metric: '振动 mm/s' },
    devices,
  );
  assert.equal(hit.entity, 'd_spmt02_system');
  // 该设备没有振动测点，跳过空列 bearing_temp_c，回退到存在读数的电流测点
  assert.equal(hit.param, 'current_a');
});

test('中文名称设备按设备名 + 工位匹配', () => {
  const hit = resolveHealthTsTarget(
    { equipment: 'ED01/ED01-RCP02-VSE01/超滤循环泵2', metric: '振动 mm/s' },
    devices,
  );
  assert.equal(hit.entity, 'p_08f93212');
  assert.equal(hit.param, 'vib_mm_s');
});

test('兜底推导只在标准设备上生成实体 key，未知设备返回 null', () => {
  assert.deepEqual(
    guessHealthTsTarget({ equipment: 'SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1', metric: '振动 mm/s' }),
    {
      entity: 'd_spmt02_eau102fan061_ma1',
      param: 'vib_mm_s',
      key: 'd_spmt02_eau102fan061_ma1|vib_mm_s',
    },
  );
  const noMetric = guessHealthTsTarget({ equipment: 'SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1' });
  assert.notEqual(noMetric.param, 'bearing_temp_c');
  assert.equal(guessHealthTsTarget({ equipment: 'SPMT02/SPMT02-RCP02-VSE01/@SYSTEM' }), null);
  assert.equal(resolveHealthTsTarget({ equipment: 'X/Y/Z' }, devices), null);
});

test('设备级解析：返回实体与设备信息，不再依赖健康行指标', () => {
  const hit = resolveHealthTsDevice(
    { equipment: 'SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1', metric: '轴承温度 ℃' },
    devices,
  );
  assert.equal(hit.entity, 'd_spmt02_eau102fan061_ma1');
  assert.equal(hit.deviceCode, 'EAU102FAN061_MA1');
  assert.equal(hit.station, 'SPMT02-RCP01-VSE01');
  assert.equal(hit.groupLabel, '面漆喷房排风');

  const special = resolveHealthTsDevice(
    { equipment: 'SPMT02/SPMT02-RCP02-VSE01/@SYSTEM' },
    devices,
  );
  assert.equal(special.entity, 'd_spmt02_system');

  assert.deepEqual(
    guessHealthTsDevice({ equipment: 'SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1' }),
    {
      entity: 'd_spmt02_eau102fan061_ma1',
      deviceCode: 'EAU102FAN061_MA1',
      station: 'SPMT02-RCP01-VSE01',
      name: 'EAU102FAN061_MA1',
    },
  );
  assert.equal(guessHealthTsDevice({ equipment: 'SPMT02/SPMT02-RCP02-VSE01/@SYSTEM' }), null);
});
