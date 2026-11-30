<template>
  <div class="lv-eq">
    <div class="lv-toolbar">
      <el-input v-model="keyword" class="lv-toolbar__search" :placeholder="t('搜索设备编号 / 工位')" clearable />
      <el-radio-group v-model="scope" size="small">
        <el-radio-button value="all">{{ t('全部') }}</el-radio-button>
        <el-radio-button value="offline">{{ t('仅离线') }}</el-radio-button>
        <el-radio-button value="auto">{{ t('仅自动') }}</el-radio-button>
      </el-radio-group>
      <span class="lv-toolbar__hit">
        {{ t('命中 {n} / {total}', { n: rows.length, total: devices.length }) }}
      </span>
      <el-button text @click="reset">{{ t('重置') }}</el-button>

      <span class="lv-toolbar__sum">
        <span class="tag tag-green">{{ t('在线 {n}', { n: summary.online }) }}</span>
        <span class="tag tag-red">{{ t('离线 {n}', { n: summary.offline }) }}</span>
        <span class="tag tag-blue">{{ t('自动 {n}', { n: summary.auto }) }}</span>
      </span>
    </div>

    <section class="panel">
      <div class="panel-title">
        {{ t('设备状态') }}
        <span class="lv-sub">{{ t('每台设备取最新一条状态记录；在线与否看 IsOutLine') }}</span>
      </div>

      <table v-if="rows.length" class="tbl">
        <thead>
          <tr>
            <th>{{ t('设备') }}</th>
            <th>{{ t('工位') }}</th>
            <th>{{ t('在线') }}</th>
            <th>{{ t('模式') }}</th>
            <th>{{ t('MES 管控') }}</th>
            <th class="is-num">{{ t('型号') }}</th>
            <th>{{ t('状态时刻') }}</th>
            <th class="is-num">{{ t('距锚点') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="d in rows" :key="d.code" :class="{ 'row-alarm': d.state === 'offline' }">
            <td class="mono">{{ d.code }}</td>
            <td>
              <button type="button" class="lv-link mono" @click="openStation(d.station)">
                {{ d.station || '—' }}
              </button>
            </td>
            <td>
              <span class="tag" :class="stateTag(d.state)">{{ stateLabel(d.state) }}</span>
            </td>
            <td>{{ d.auto == null ? '—' : d.auto ? t('自动') : t('手动') }}</td>
            <td>{{ d.mes_control == null ? '—' : d.mes_control ? t('是') : t('否') }}</td>
            <td class="is-num">{{ d.model == null ? '—' : d.model }}</td>
            <td class="mono lv-muted">{{ fmtStamp(d.at, { withSeconds: true }) }}</td>
            <td class="is-num lv-muted">{{ d.age_s == null ? '—' : t('{age}前', { age: fmtAge(d.age_s) }) }}</td>
          </tr>
        </tbody>
      </table>

      <HxEmpty
        v-else
        icon="search"
        :text="t('没有匹配的设备')"
        :desc="t('清空搜索框或把筛选切回「全部」。')"
      />
    </section>

    <p class="lv-foot">
      {{
        t('口径：Pack_EquipmentStatus 按 EquipmentCode 取最新一条，IsOutLine=1 记离线、0 记在线、NULL 记未知；OnlineMode 在该库里取值 0~9 且分布均匀，不是状态枚举，因此不展示。')
      }}
    </p>
  </div>
</template>

<script setup>
/**
 * 设备状态：24 台设备的最新状态表。
 *
 * 刻意**不展示 `OnlineMode`** —— 实测它在本库里 0..9 均匀分布且含 NULL，
 * 不是状态枚举，展示出来只会误导。
 */
import { computed, ref } from 'vue';
import { useRouter } from 'vue-router';
import { useLocale } from '@/i18n';
import HxEmpty from '@/components/ui/HxEmpty.vue';
import { fmtAge, fmtStamp } from '@/utils/liveFormat';

const props = defineProps({
  snapshot: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  windowMin: { type: Number, default: 1440 },
});

const { t } = useLocale();
const router = useRouter();

const keyword = ref('');
const scope = ref('all');

const devices = computed(() => (props.snapshot && props.snapshot.devices) || []);

const summary = computed(() => {
  const out = { online: 0, offline: 0, auto: 0 };
  for (const d of devices.value) {
    if (d.state === 'online') out.online += 1;
    else if (d.state === 'offline') out.offline += 1;
    if (d.auto === true) out.auto += 1;
  }
  return out;
});

const rows = computed(() => {
  const kw = keyword.value.trim().toUpperCase();
  return devices.value
    .filter((d) => {
      if (scope.value === 'offline' && d.state !== 'offline') return false;
      if (scope.value === 'auto' && d.auto !== true) return false;
      if (!kw) return true;
      return (
        String(d.code || '').toUpperCase().includes(kw) ||
        String(d.station || '').toUpperCase().includes(kw)
      );
    })
    /* 离线优先，其次按工位、设备号 —— 看板第一眼应该看到坏的那几台 */
    .slice()
    .sort(
      (a, b) =>
        Number(b.state === 'offline') - Number(a.state === 'offline') ||
        String(a.station || '').localeCompare(String(b.station || '')) ||
        String(a.code || '').localeCompare(String(b.code || ''))
    );
});

const stateLabel = (s) => (s === 'online' ? t('在线') : s === 'offline' ? t('离线') : t('未知'));
const stateTag = (s) => (s === 'online' ? 'tag-green' : s === 'offline' ? 'tag-red' : 'tag-gray');

const reset = () => {
  keyword.value = '';
  scope.value = 'all';
};

const openStation = (code) => {
  if (!code) return;
  router.push({ path: '/live/stations', query: { code } });
};
</script>

<style scoped>
.lv-eq {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.lv-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  padding: 10px 12px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.lv-toolbar__search {
  width: 20rem;
  max-width: 100%;
}

.lv-toolbar__hit {
  font-size: 12px;
  color: var(--c-text-2);
}

.lv-toolbar__sum {
  display: flex;
  gap: 6px;
  margin-left: auto;
}

.lv-sub {
  margin-left: 8px;
  font-size: 12px;
  font-weight: 400;
  color: var(--c-text-3);
}

.lv-muted {
  color: var(--c-text-3);
}

.lv-link {
  padding: 0;
  font: inherit;
  color: var(--c-primary);
  background: none;
  border: none;
  cursor: pointer;
}

.lv-link:hover {
  text-decoration: underline;
}

.is-num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.lv-foot {
  margin: 0;
  padding: 10px 12px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--c-text-2);
  background: var(--c-bg-fill);
  border-radius: var(--r-md);
}
</style>
