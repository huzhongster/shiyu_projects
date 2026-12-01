<template>
  <div v-if="T">
    <div class="panel mb14" v-if="sub === 'backward'">
      <div class="panel-title">{{ t('反向追溯（VIN → 零件 → 批次 → T1/T2/T3 → 设备）') }}</div>
      <div class="search-bar">
        <input v-model="vinInput" class="search-input" :placeholder="t('输入 VIN，如 {v}', { v: vinExample })"
               @keyup.enter="searchVin" :aria-label="t('VIN 查询')" />
        <button class="btn btn-sm btn-primary" @click="searchVin">{{ t('common.query') }}</button>
      </div>
      <template v-if="vehResult">
        <div class="kv-grid mb14">
          <div><span class="k">VIN：</span><span class="v" style="font-family:var(--font-num)">{{ vehResult.vin }}</span></div>
          <div><span class="k">{{ t('配置/颜色：') }}</span><span class="v">{{ v(vehResult.vehicle, 'config') }} · {{ v(vehResult.vehicle, 'color') }}</span></div>
          <div><span class="k">{{ t('生产日期：') }}</span><span class="v">{{ v(vehResult.vehicle, 'produce_date') }}</span></div>
          <div><span class="k">{{ t('NOK 记录：') }}</span>
            <span class="v" :style="{ color: vehResult.stats.nok ? 'var(--alarm)' : 'var(--ok)' }">
              {{ vehResult.stats.nok }} / {{ t('{n} 点', { n: vehResult.stats.points }) }}</span></div>
        </div>
        <div class="chain">
          <div class="chain-step" v-for="(s, i) in vehResult.steps" :key="i">
            <div class="chain-node-icon" :class="{ danger: String(s.desc || '').indexOf('NG') >= 0 }">{{ iconOf(s.level) }}</div>
            <div class="chain-body"><span class="t">{{ s.name }}</span>
              <span style="color:var(--text-dim)">　{{ s.level }} · {{ s.desc }}</span></div>
          </div>
          <div class="chain-step" v-if="vehResult.equipment.length"><div class="chain-node-icon">{{ t('备') }}</div>
            <div class="chain-body"><span class="t">{{ t('关联设备 {n} 台', { n: vehResult.equipment.length }) }}</span>
              <span style="color:var(--text-dim)">　{{ vehResult.equipment.join(' / ') }}</span></div></div>
          <div class="chain-step" v-if="vehResult.defects.length"><div class="chain-node-icon danger">{{ t('陷') }}</div>
            <div class="chain-body"><span class="t">{{ t('关联缺陷事件 {n} 条', { n: vehResult.defects.length }) }}</span>
              <span style="color:var(--text-dim)">　{{ defectText(vehResult.defects) }}</span></div></div>
        </div>
        <table class="tbl" style="margin-top:12px">
          <thead><tr><th>{{ t('拧紧点') }}</th><th>{{ t('零件') }}</th><th>{{ t('工位') }}</th><th>{{ t('工具') }}</th><th>{{ t('时间') }}</th><th>{{ t('扭矩') }}</th><th>{{ t('目标') }}</th><th>{{ t('状态') }}</th></tr></thead>
          <tbody>
            <tr v-for="(p, i) in vehResult.points.slice(0, 20)" :key="i" :class="{ 'row-alarm': p.status !== 'OK' }">
              <td>{{ p.point }}</td><td>{{ p.part }}</td><td>{{ p.station }}</td><td>{{ p.tool }}</td>
              <td>{{ p.time }}</td><td style="font-family:var(--font-num)">{{ p.torque }}</td>
              <td style="font-family:var(--font-num)">{{ p.target }}</td>
              <td><span class="tag" :class="p.status === 'OK' ? 'tag-green' : 'tag-red'">{{ p.status }}</span></td>
            </tr>
          </tbody>
        </table>
        <div v-if="vehResult.points.length > 20" style="color:var(--text-dim);font-size:var(--fs-sm);margin-top:8px">
          {{ t('仅展示前 20 个拧紧点，共 {n} 个', { n: vehResult.points.length }) }}</div>
      </template>
      <div v-else-if="searchErr" class="desc-box" style="color:var(--alarm)">{{ searchErr }}</div>
      <div v-else-if="searched" class="desc-box" style="color:var(--text-dim)">{{ t('未找到该 VIN，请核对后重试（示例：{v}）', { v: vinExample }) }}</div>
    </div>

    <div class="panel mb14" v-if="sub === 'forward'">
      <div class="panel-title">{{ t('正向追溯（批次 → 受影响车辆清单）') }}</div>
      <div class="search-bar">
        <select v-model="lotSel" class="search-input" style="width:280px" :aria-label="t('选择批次')" @change="loadLot">
          <option v-for="l in T.lots" :key="l.lot" :value="l.lot">{{ l.lot }} · {{ l.material }}</option>
        </select>
        <span class="tag" :class="lotDetail && lotDetail.info.flag === 'NG' ? 'tag-red' : 'tag-green'" style="min-height:34px">
          {{ lotDetail ? (lotDetail.info.flag === 'NG' ? t('问题批次') : t('合格批次')) : '—' }}</span>
        <span class="tag tag-blue" style="min-height:34px">{{ t('批次涉及车辆 {n} 台', { n: lotDetail ? lotDetail.stats.vehicles : 0 }) }}</span>
        <span class="tag tag-blue" style="min-height:34px">{{ t('拧紧记录 {n} 条', { n: lotDetail ? lotDetail.info.records : 0 }) }}</span>
      </div>
      <div v-if="lotDetail" class="chain mb14">
        <div class="chain-step" v-for="(c, i) in chainOf(lotDetail)" :key="i">
          <div class="chain-node-icon" :class="{ danger: c[2] === 'warn' }">{{ i === 0 ? t('批') : t('供') }}</div>
          <div class="chain-body"><span class="t">{{ c[0] }}</span>
            <span style="color:var(--text-dim)">　{{ c[1] }}</span></div>
        </div>
      </div>
      <table class="tbl">
        <thead><tr><th>VIN</th><th>{{ t('配置') }}</th><th>{{ t('生产日期') }}</th><th>{{ t('班次') }}</th><th>{{ t('NOK / 总点') }}</th><th>{{ t('状态') }}</th></tr></thead>
        <tbody>
          <tr v-for="row in lotVehicles" :key="row.vin" :class="{ 'row-alarm': row.nok > 0 }">
            <td style="font-family:var(--font-num)">{{ row.vin }}</td><td>{{ row.config }}</td>
            <td>{{ row.date }}</td><td>{{ row.shift }}</td>
            <td :style="{ color: row.nok ? 'var(--alarm)' : 'inherit' }">{{ row.nok }} / {{ row.total }}</td>
            <td><span class="tag" :class="row.nok ? 'tag-red' : 'tag-green'">{{ row.nok ? t('有 NOK 记录') : t('正常下线') }}</span></td>
          </tr>
        </tbody>
      </table>
      <div v-if="!lotVehicles.length" style="color:var(--text-dim);font-size:var(--fs-sm);margin-top:8px">{{ t('该批次暂无整车记录') }}</div>
    </div>

    <div class="panel" v-if="sub === 'chain'">
      <div class="panel-title">{{ t('追溯链路记录与上链存证') }}</div>
      <table class="tbl">
        <thead><tr><th>{{ t('追溯ID') }}</th><th>{{ t('方向') }}</th><th>{{ t('追溯起点') }}</th><th>{{ t('零部件') }}</th><th>{{ t('批次') }}</th><th>{{ t('设备') }}</th><th>{{ t('结论') }}</th><th>{{ t('状态') }}</th></tr></thead>
        <tbody><tr v-for="lk in T.links" :key="lk.id">
          <td>{{ lk.id }}</td><td>{{ t(lk.direction) }}</td><td>{{ lk.start }}</td><td>{{ lk.part }}</td>
          <td style="font-family:var(--font-num)">{{ lk.lot }}</td><td>{{ lk.equipment }}</td>
          <td style="max-width:280px">
            <span v-if="lk.resultRedacted" style="color:var(--text-dim)">{{ t('需管理员权限（X-Role: admin）') }}</span>
            <span v-else>{{ lk.result || '—' }}</span>
          </td>
          <td><span class="tag" :class="lk.status === '已确认' ? 'tag-red' : 'tag-blue'">{{ tEnum('status', lk.status) }}</span></td>
        </tr></tbody>
      </table>
    </div>
  </div>
  <div v-else-if="err" class="panel">
    <div class="panel-title">{{ t('追溯数据加载失败') }}</div>
    <div style="color:var(--text-dim)">{{ err }}</div>
  </div>
  <div v-else class="panel" style="color:var(--text-dim)">{{ t('追溯数据加载中…') }}</div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue';
import { getTracePackage, traceByVin, traceByLot } from '@/api';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';

const { t } = useLocale();

defineProps({ sub: { type: String, default: 'backward' } });

const T = ref(null);
const err = ref('');
const vinInput = ref('');
const vehResult = ref(null);
const searched = ref(false);
const searchErr = ref('');
const lotSel = ref('');
const lotDetail = ref(null);

const vinExample = computed(() => (T.value && T.value.vehicles[0] ? T.value.vehicles[0].vin : ''));
const lotVehicles = computed(() => (lotDetail.value ? lotDetail.value.vehicles : []));
const v = (o, k) => (o && o[k] != null ? o[k] : '—');
const ICONS = { 车辆: '车', 物料批次: '批', 供应商: '供', 设备: '备', 缺陷: '陷' };
const iconOf = (level) => (ICONS[level] ? t(ICONS[level]) : '·');
const chainOf = (d) => (d.chain || []).map((s) => String(s).split('|'));
const defectText = (list) =>
  list.map((x) => (typeof x === 'string' ? x : [x.code, x.name, x.part].filter(Boolean).join(' '))).join('、');

async function searchVin() {
  const vin = (vinInput.value || '').trim();
  if (!vin) return;
  searched.value = true;
  searchErr.value = '';
  vehResult.value = null;
  try {
    const r = await traceByVin(vin);
    vehResult.value = r && r.found ? r : null;
  } catch (e) {
    searchErr.value = t('追溯接口失败：') + (e.message || e);
  }
}

async function loadLot() {
  if (!lotSel.value) return;
  try {
    lotDetail.value = await traceByLot(lotSel.value);
  } catch (e) {
    err.value = t('批次追溯接口失败：') + (e.message || e);
  }
}

onMounted(async () => {
  try {
    T.value = await getTracePackage();
    vinInput.value = T.value.vehicles[0] ? T.value.vehicles[0].vin : '';
    lotSel.value = T.value.lots[0] ? T.value.lots[0].lot : '';
    await Promise.all([searchVin(), loadLot()]);
  } catch (e) {
    err.value = t('追溯接口失败：') + (e.message || e);
  }
});
</script>
