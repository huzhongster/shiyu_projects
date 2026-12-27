import { computed, ref } from 'vue';
import { getTighteningFilters } from '@/api';
import { t } from '@/i18n';

/**
 * 拧紧分析页的公共状态：筛选项（枪 / 指标 / 粒度）+ 当前查询窗口。
 *
 * ## 两个必须踩住的坑
 *
 * 1. **默认枪不能写死**。本库有 500+ 个 `Tool.SerialNumber`，`/filters` 只返回
 *    结果数前 30 把；写死某个序列号在别的环境会直接 404。
 * 2. **默认窗口由后端给**。`filters.defaults.end` = `MAX(ResultDateTime)`，
 *    因为测试库最新数据停在 2026-12-10，用 `new Date()` 当右端点会查到空窗口。
 *
 * 各子页的取数逻辑差异很大（series / cpk+spc / stats / detail），所以这里只管
 * 状态，不发业务请求。
 */
export function useTighteningFilters({ defaultMetric = 'all' } = {}) {
  const filters = ref(null);
  const error = ref('');
  const busy = ref(false);
  const serial = ref('');
  const toolKeyword = ref('');
  const metric = ref(defaultMetric);
  /** 由子组件 TightRangeBar 抛出：`{hours}` 或 `{start,end}` + bucket + status */
  const query = ref({ hours: 24, bucket: 'raw', status: 'all' });
  /** 后端回执的 `range` 格式化后的可读文本 */
  const rangeText = ref('');

  const tools = computed(() => (filters.value && filters.value.tools) || []);
  const visibleTools = computed(() => {
    const kw = toolKeyword.value.trim().toLowerCase();
    if (!kw) return tools.value;
    return tools.value.filter((x) => x.serial === serial.value || [
      x.serial, x.name, x.ip, x.unitName, x.toolIdentifier, x.latestJobNo, x.primaryLabel, x.secondaryLabel,
    ].some((v) => String(v || '').toLowerCase().includes(kw)));
  });
  const metrics = computed(() => (filters.value && filters.value.metrics) || []);
  const buckets = computed(() => (filters.value && filters.value.buckets) || []);
  const dataWindow = computed(() => (filters.value && filters.value.dataWindow) || {});
  /** 单次取数上限（后端 series.maxRawRows），0 表示后端未告知 */
  const maxRawRows = computed(() => Number(
    (filters.value && filters.value.limits && filters.value.limits.maxRawRows) || 0
  ));

  const metricMeta = computed(() => {
    const map = {};
    metrics.value.forEach((m) => { map[m.key] = m; });
    return map;
  });

  const toolName = computed(() => {
    const hit = tools.value.find((x) => x.serial === serial.value);
    return hit ? hit.name : '';
  });

  async function loadFilters() {
    busy.value = true;
    error.value = '';
    try {
      const f = await getTighteningFilters();
      filters.value = f;
      const list = (f && f.tools) || [];
      const wanted = (f && f.defaults && f.defaults.serial) || '';
      if (!serial.value) {
        serial.value = list.some((x) => x.serial === wanted)
          ? wanted
          : (list[0] ? list[0].serial : '');
      }
      if (f && f.defaults && f.defaults.bucket && !query.value.bucket) {
        query.value.bucket = f.defaults.bucket;
      }
    } catch (e) {
      filters.value = null;
      error.value = t('拧紧筛选项加载失败：') + (e && e.message ? e.message : e);
    } finally {
      busy.value = false;
    }
  }

  /** 后端回执里的 `{start, end, hours, source}` → 一句话 */
  function setRange(r) {
    if (!r || !r.start) { rangeText.value = ''; return; }
    const hrs = Number(r.hours);
    const dur = Number.isFinite(hrs)
      ? (hrs >= 24 ? t('{n} 天', { n: (hrs / 24).toFixed(1) }) : t('{n} 小时', { n: hrs.toFixed(1) }))
      : '';
    rangeText.value = `${r.start} ~ ${r.end}${dur ? `（${dur}）` : ''}`;
  }

  return {
    filters, error, busy, serial, metric, query, rangeText,
    tools, visibleTools, toolKeyword, metrics, buckets, dataWindow, metricMeta, toolName, maxRawRows,
    loadFilters, setRange,
  };
}
