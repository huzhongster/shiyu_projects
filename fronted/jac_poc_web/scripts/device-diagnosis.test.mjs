/**
 * 设备时序诊断点位筛选单测：node --test scripts/device-diagnosis.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { diagnosisPoints } from '../src/utils/deviceDiagnosis.js';

test('隐藏轴承温度与无读数点位，保留有读数的其它测点', () => {
  const device = {
    points: [
      { param: 'temp_c', stats: { n: 120 }, guard: { code: 'no_limits' } },
      { param: 'bearing_temp_c', stats: { n: 120 }, guard: { code: 'no_limits' } },
      { param: 'vib_mm_s', stats: { n: 0 }, guard: { code: 'empty' } },
      { param: 'current_a', stats: { n: 80 }, guard: { code: 'no_limits' } },
      { param: 'speed_rpm', stats: {}, guard: { code: 'empty' } },
      { param: 'unbalance_um', stats: { n: 60 }, guard: { code: 'sparse' } },
    ],
  };
  assert.deepEqual(
    diagnosisPoints(device).map((p) => p.param),
    ['temp_c', 'current_a', 'unbalance_um'],
  );
});

test('无 points 或空设备返回空数组', () => {
  assert.deepEqual(diagnosisPoints({}), []);
  assert.deepEqual(diagnosisPoints(null), []);
});
