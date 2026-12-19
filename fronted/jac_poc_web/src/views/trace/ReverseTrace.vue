<template>
  <div class="panel mb14">
    <div class="panel-title">{{ t('反向追溯（VIN → 物料 → 批次 → T1/T2/T3 → 设备）') }}</div>

    <div class="search-bar rv-search-bar">
      <input
        v-model="vinInput"
        class="search-input rv-input"
        list="rv-vinlist"
        :placeholder="t('输入 VIN 或车身号，例如 LJ1H6B3U5TH105016')"
        :aria-label="t('VIN 查询')"
        autocomplete="off"
        spellcheck="false"
        @keyup.enter="query"
      />
      <datalist id="rv-vinlist">
        <option v-for="k in keys" :key="'v-' + k" :value="VIN_DATA[k].vin">{{ k }} · {{ nokOf(k) }} NOK</option>
        <option v-for="k in keys" :key="'k-' + k" :value="k" />
      </datalist>
      <button type="button" class="btn btn-sm btn-primary" @click="query">{{ t('common.query') }}</button>
      <button type="button" class="btn btn-sm" @click="reset">{{ t('common.reset') }}</button>
    </div>

    <div class="rv-demos">
      <span class="rv-demos-label">{{ t('示例 VIN：') }}</span>
      <button
        v-for="k in keys"
        :key="k"
        type="button"
        class="rv-chip"
        :class="{ on: currentKey === k }"
        @click="pick(k)"
      >
        {{ k }} <b>{{ nokOf(k) }} NOK</b>
      </button>
    </div>

    <div v-if="errMsg" class="desc-box rv-err">{{ errMsg }}</div>

    <template v-if="currentKey">
      <div class="rv-meta">
        <div class="rv-meta-item">
          <span class="k">VIN:</span>
          <span class="v mono">{{ cur.vin }}</span>
          <span class="rv-meta-sub">{{ t('车身号 {k}', { k: currentKey }) }}</span>
        </div>
        <div class="rv-meta-item">
          <span class="k">{{ t('配置/颜色:') }}</span>
          <span class="v">{{ t('M 车型 X6M · 左前门总成') }}</span>
          <span class="rv-meta-sub">{{ t('源表无配置/颜色') }}</span>
        </div>
        <div class="rv-meta-item">
          <span class="k">{{ t('生产日期:') }}</span>
          <span class="v">—</span>
          <span class="rv-meta-sub">{{ t('JMES 无时间戳（快照 2026-12-10）') }}</span>
        </div>
        <div class="rv-meta-item">
          <span class="k">{{ t('NOK 记录:') }}</span>
          <span class="v rv-nok">{{ t('{nok} / {total} 点', { nok: curNok, total: cur.recs.length }) }}</span>
        </div>
      </div>

      <div class="rv-timeline">
        <div
          v-for="n in nodes"
          :key="n.id"
          class="rv-node"
          :class="{ open: openIds.includes(n.id) }"
          @click="toggleNode(n.id)"
        >
          <div class="rv-badge" :class="n.badgeTone ? 'rv-badge--' + n.badgeTone : ''">{{ n.badge }}</div>
          <div class="rv-node-body">
            <div class="rv-node-line">
              <span class="rv-node-main" :class="{ mono: n.mainMono }">{{ n.main }}</span>
              <span v-if="n.label" class="tag tag-gray rv-node-label">{{ n.label }}</span>
              <span class="rv-node-sub">{{ n.sub }}</span>
              <span v-if="n.status" class="rv-node-status" :class="n.toneCls">· {{ n.status }}</span>
            </div>
            <div v-if="openIds.includes(n.id)" class="rv-node-detail" @click.stop>
              <TraceRecTable v-if="n.detail.kind === 'recs'" :recs="n.detail.recs" />
              <dl v-else class="rv-kv">
                <template v-for="(row, i) in n.detail.rows" :key="i">
                  <dt>{{ row[0] }}</dt>
                  <dd><TraceRich :parts="row[1]" /></dd>
                </template>
              </dl>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="rv-foot">
      <p>
        <b>{{ t('样例说明：') }}</b>
        {{
          t(
            '本页为「质量数据存证与追溯 · 反向追溯」界面样例，数据结构为「车 → 批 → 供 → 备」。车/批/供/备节点数据来自空间内 拧紧JMES数据.xlsx（6,801 条 / 2,262 VIN）、左前车门 BOM（4,869 行）、检验完成台账.xls（8,516 行）与三张 T1 月度指标；T2/T3 无系统字段，统一标注「待穿透」，未编造供应商名称。',
          )
        }}
      </p>
      <p>
        <b>{{ t('交互：') }}</b>
        {{
          t('输入或点选上方示例 VIN 后点「查询」；点击任意节点行可展开明细（拧紧记录 / 批次台账 / 供应商指标）。')
        }}
      </p>
    </div>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue';
import { useLocale } from '@/i18n';
import TraceRich from './TraceRich.vue';
import TraceRecTable from './TraceRecTable.vue';
import { VIN_DATA, DEMO_FIXED, NODE_DETAIL, STATION_CODES } from './traceSampleData';

const { t } = useLocale();

const keys = Object.keys(VIN_DATA);
const nokOf = (k) => VIN_DATA[k].recs.filter((r) => !r.ok).length;

const vinInput = ref(VIN_DATA.JTV0012841.vin);
const currentKey = ref('JTV0012841');
const errMsg = ref('');
const openIds = ref([]);

const cur = computed(() => VIN_DATA[currentKey.value] || VIN_DATA.JTV0012841);
const curNok = computed(() => cur.value.recs.filter((r) => !r.ok).length);

const stationRecs = (recs, code) => recs.filter((r) => r.station === code);
const uniqBatches = (recs) => [...new Set(recs.map((r) => r.batch))].join('/');

const nodes = computed(() => {
  const key = currentKey.value;
  if (!key) return [];
  const recs = VIN_DATA[key].recs;
  const hinge = stationRecs(recs, STATION_CODES.HINGE);
  const lim = stationRecs(recs, STATION_CODES.LIMITER);
  const nH = hinge.filter((r) => !r.ok).length;
  const nL = lim.filter((r) => !r.ok).length;
  const list = [];

  list.push({
    id: 'veh',
    badge: '车',
    badgeTone: nH + nL > 0 ? 'ng' : '',
    main: `${key} / ${VIN_DATA[key].vin}`,
    mainMono: true,
    sub: t('车辆 · VIN · 拧紧点 {n} 个', { n: recs.length }),
    status: '',
    toneCls: '',
    detail: { kind: 'recs', recs },
  });

  // ---- 铰链分支 ----
  list.push({
    id: 'hingeLot',
    badge: '批',
    badgeTone: 'ng',
    main: DEMO_FIXED.hingeLot.main,
    mainMono: true,
    label: DEMO_FIXED.hingeLot.label,
    sub: DEMO_FIXED.hingeLot.sub,
    status: DEMO_FIXED.hingeLot.status,
    toneCls: DEMO_FIXED.hingeLot.tone,
    detail: { kind: 'kv', rows: NODE_DETAIL.hingeLot },
  });
  list.push({
    id: 'hingeT1',
    badge: '供',
    badgeTone: '',
    main: DEMO_FIXED.hingeT1.main,
    mainMono: false,
    sub: DEMO_FIXED.hingeT1.sub,
    status: DEMO_FIXED.hingeT1.status,
    toneCls: DEMO_FIXED.hingeT1.tone,
    detail: { kind: 'kv', rows: NODE_DETAIL.hingeT1 },
  });
  list.push({
    id: 'hingeT2',
    badge: '供',
    badgeTone: 'warn',
    main: DEMO_FIXED.hingeT2.main,
    mainMono: false,
    sub: DEMO_FIXED.hingeT2.sub,
    status: DEMO_FIXED.hingeT2.status,
    toneCls: DEMO_FIXED.hingeT2.tone,
    detail: { kind: 'kv', rows: NODE_DETAIL.hingeT2 },
  });
  list.push({
    id: 'hingeT3',
    badge: '供',
    badgeTone: 'warn',
    main: DEMO_FIXED.hingeT3.main,
    mainMono: false,
    sub: DEMO_FIXED.hingeT3.sub,
    status: t('待穿透'),
    toneCls: 'warn',
    detail: { kind: 'kv', rows: NODE_DETAIL.hingeT3 },
  });
  list.push({
    id: 'hingeDev',
    badge: '备',
    badgeTone: nH > 0 ? 'ng' : '',
    main: `${STATION_CODES.HINGE} · JOB 11 · ${t('程序组 {b}', { b: uniqBatches(hinge) })}`,
    mainMono: true,
    sub: t('设备 · 固定铰链锁紧螺栓到车身（左）· 拧紧工位'),
    status: t('{n} 点 / {nok} NOK', { n: hinge.length, nok: nH }),
    toneCls: nH > 0 ? 'ng' : 'ok',
    detail: { kind: 'recs', recs: hinge },
  });

  // ---- 限位器分支 ----
  list.push({
    id: 'limLot',
    badge: '批',
    badgeTone: '',
    main: DEMO_FIXED.limLot.main,
    mainMono: true,
    label: DEMO_FIXED.limLot.label,
    sub: DEMO_FIXED.limLot.sub,
    status: DEMO_FIXED.limLot.status,
    toneCls: DEMO_FIXED.limLot.tone,
    detail: { kind: 'kv', rows: NODE_DETAIL.limLot },
  });
  list.push({
    id: 'limT1',
    badge: '供',
    badgeTone: '',
    main: DEMO_FIXED.limT1.main,
    mainMono: false,
    sub: DEMO_FIXED.limT1.sub,
    status: DEMO_FIXED.limT1.status,
    toneCls: DEMO_FIXED.limT1.tone,
    detail: { kind: 'kv', rows: NODE_DETAIL.limT1 },
  });
  list.push({
    id: 'limT2',
    badge: '供',
    badgeTone: 'warn',
    main: DEMO_FIXED.limT2.main,
    mainMono: false,
    sub: DEMO_FIXED.limT2.sub,
    status: DEMO_FIXED.limT2.status,
    toneCls: DEMO_FIXED.limT2.tone,
    detail: { kind: 'kv', rows: NODE_DETAIL.limT2 },
  });
  list.push({
    id: 'fastener',
    badge: '供',
    badgeTone: 'warn',
    main: DEMO_FIXED.fastener.main,
    mainMono: true,
    sub: DEMO_FIXED.fastener.sub,
    status: DEMO_FIXED.fastener.status,
    toneCls: DEMO_FIXED.fastener.tone,
    detail: { kind: 'kv', rows: NODE_DETAIL.fastener },
  });
  list.push({
    id: 'limDev',
    badge: '备',
    badgeTone: nL > 0 ? 'ng' : '',
    main: `${STATION_CODES.LIMITER} · JOB 11 · ${t('程序组 {b}', { b: uniqBatches(lim) })}`,
    mainMono: true,
    sub: t('设备 · 固定左门限位器到车身 · 拧紧工位'),
    status: t('{n} 点 / {nok} NOK', { n: lim.length, nok: nL }),
    toneCls: nL > 0 ? 'ng' : 'ok',
    detail: { kind: 'recs', recs: lim },
  });

  return list;
});

function toggleNode(id) {
  const i = openIds.value.indexOf(id);
  if (i >= 0) openIds.value.splice(i, 1);
  else openIds.value.push(id);
}

function render(key) {
  currentKey.value = key;
  vinInput.value = VIN_DATA[key].vin;
  errMsg.value = '';
  openIds.value = [];
}

function query() {
  const raw = vinInput.value.trim().toUpperCase().replace(/\s+/g, '');
  if (!raw) {
    errMsg.value = t('请输入 VIN 或车身号');
    return;
  }
  const key = keys.find((k) => k.toUpperCase() === raw || VIN_DATA[k].vin.toUpperCase() === raw);
  if (!key) {
    const list = keys.map((k) => `${k}（${nokOf(k)} NOK）`).join('、');
    errMsg.value = t('样例仅内置 5 台异常 VIN，未找到「{raw}」。可查询：{list}', { raw, list });
    return;
  }
  render(key);
}

function pick(key) {
  vinInput.value = VIN_DATA[key].vin;
  render(key);
}

function reset() {
  vinInput.value = '';
  errMsg.value = '';
  render('JTV0012841');
}
</script>

<style scoped>
.rv-search-bar { justify-content: flex-start; margin-bottom: 12px; }
.rv-input { width: 420px; max-width: 100%; min-height: 40px; }
.rv-demos {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 16px;
  font-size: var(--fs-aux);
}
.rv-demos-label { color: var(--c-text-3); }
.rv-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 28px;
  padding: 0 10px;
  border-radius: 4px;
  border: 1px solid var(--c-control-line);
  background: var(--c-surface);
  color: var(--c-text-2);
  font-family: var(--font-num);
  font-size: var(--fs-aux);
  cursor: pointer;
}
.rv-chip b { color: var(--c-danger); font-weight: 700; }
.rv-chip.on {
  background: var(--c-primary-050);
  border-color: var(--c-primary);
  color: var(--c-primary-dark);
}
.rv-err { color: var(--c-danger); margin-bottom: 16px; }
.rv-meta {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px 24px;
  padding: 12px 16px;
  margin-bottom: 16px;
  border-radius: var(--r-card);
  background: var(--c-primary-050);
  border-left: 3px solid var(--c-primary);
  font-size: var(--fs-body);
}
.rv-meta-item { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 6px; }
.rv-meta-item .k { color: var(--c-text-2); }
.rv-meta-item .v { color: var(--c-text-1); font-weight: 500; }
.rv-meta-item .mono { font-family: var(--font-num); }
.rv-meta-sub { width: 100%; font-size: var(--fs-aux); color: var(--c-text-3); line-height: var(--lh-aux); }
.rv-nok { color: var(--c-danger); }
.rv-timeline { padding-left: 4px; }
.rv-node {
  position: relative;
  display: flex;
  gap: 12px;
  padding: 0 0 16px;
  cursor: pointer;
}
.rv-node::before {
  content: '';
  position: absolute;
  left: 15px;
  top: 32px;
  bottom: 0;
  width: 1px;
  background: var(--c-line);
}
.rv-node:last-child::before { display: none; }
.rv-badge {
  flex: 0 0 32px;
  width: 32px;
  height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: var(--c-primary-100);
  border: 1px solid var(--c-primary-light);
  color: var(--c-primary-dark);
  font-size: var(--fs-aux);
  font-weight: 500;
}
.rv-badge--ng { background: var(--c-danger-bg); border-color: var(--c-danger); color: var(--c-brand); }
.rv-badge--warn { background: var(--c-warning-bg); border-color: var(--c-warning); color: var(--c-warning); }
.rv-node-body { flex: 1; min-width: 0; padding-top: 4px; }
.rv-node-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0 8px;
  font-size: var(--fs-body);
  line-height: 22px;
}
.rv-node-main { font-weight: 500; color: var(--c-text-1); }
.rv-node-main.mono { font-family: var(--font-num); font-weight: 700; }
.rv-node-label { min-height: 22px; font-size: var(--fs-note); }
.rv-node-sub { color: var(--c-text-3); font-size: var(--fs-aux); }
.rv-node-status { font-size: var(--fs-aux); font-weight: 500; color: var(--c-text-2); }
.rv-node-status.ng { color: var(--c-danger); }
.rv-node-status.ok { color: var(--c-success); }
.rv-node-status.warn { color: var(--c-warning); }
.rv-node-detail {
  display: none;
  margin-top: 8px;
  padding: 8px 0;
  cursor: default;
}
.rv-node.open .rv-node-detail { display: block; }
.rv-kv {
  display: grid;
  grid-template-columns: 140px minmax(0, 1fr);
  gap: 6px 16px;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  padding: 12px 16px;
  border-radius: var(--r-card);
  background: var(--c-line);
}
.rv-kv dt { color: var(--c-text-2); }
.rv-kv dd { color: var(--c-text-1); }
.rv-foot {
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--c-line);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--c-text-2);
}
.rv-foot p { margin-bottom: 6px; }
.rv-foot p:last-child { margin-bottom: 0; }
.rv-foot b { color: var(--c-text-1); font-weight: 500; }
@media (max-width: 1100px) {
  .rv-meta { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
