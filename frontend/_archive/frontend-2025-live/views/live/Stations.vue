<template>
  <StationDetailPanel
    v-if="code"
    :key="code"
    :code="code"
    :window-min="windowMin"
    @back="closeDetail"
  />

  <div v-else class="lv-st">
    <div class="lv-toolbar">
      <el-input
        v-model="keyword"
        class="lv-toolbar__search"
        :placeholder="t('搜索工位编号 / 名称')"
        clearable
      />
      <el-switch v-model="onlyActive" :active-text="t('仅看有工序')" />
      <span class="lv-toolbar__hit">
        {{ t('命中 {n} / {total}', { n: filtered.length, total: stations.length }) }}
      </span>
      <el-button text @click="reset">{{ t('重置') }}</el-button>
    </div>

    <div v-if="filtered.length" class="lv-st__grid">
      <StationCard v-for="s in filtered" :key="s.code" :station="s" @open="openDetail" />
    </div>
    <HxEmpty
      v-else
      icon="search"
      :text="t('没有匹配的工位')"
      :desc="t('清空搜索框或关掉「仅看有工序」。')"
    />
  </div>
</template>

<script setup>
/**
 * 工位状态：12 个工位一目了然，点卡片下钻。
 *
 * 下钻用 **`?code=` 查询参数**而不是第三个路由段：`/live/stations/ST001` 会和
 * 侧边栏的子应用高亮打架（面包屑会变成 ST001），查询参数既能分享链接又不影响
 * 菜单匹配。
 */
import { computed, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useLocale } from '@/i18n';
import StationCard from '@/components/live/StationCard.vue';
import StationDetailPanel from '@/components/live/StationDetailPanel.vue';
import HxEmpty from '@/components/ui/HxEmpty.vue';

const props = defineProps({
  snapshot: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  windowMin: { type: Number, default: 1440 },
});

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const keyword = ref('');
const onlyActive = ref(false);

const code = computed(() => {
  const c = route.query.code;
  return typeof c === 'string' && c ? c.toUpperCase() : '';
});

const stations = computed(() => (props.snapshot && props.snapshot.stations) || []);

const filtered = computed(() => {
  const kw = keyword.value.trim().toUpperCase();
  return stations.value.filter((s) => {
    if (onlyActive.value && !Number(s.steps)) return false;
    if (!kw) return true;
    return String(s.code || '').toUpperCase().includes(kw) || String(s.name || '').toUpperCase().includes(kw);
  });
});

const reset = () => {
  keyword.value = '';
  onlyActive.value = false;
};

const openDetail = (station) => router.push({ path: route.path, query: { code: station.code } });
const closeDetail = () => router.push({ path: route.path });
</script>

<style scoped>
.lv-st {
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
  width: 22rem;
  max-width: 100%;
}

.lv-toolbar__hit {
  font-size: 12px;
  color: var(--c-text-2);
}

.lv-st__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(196px, 1fr));
  gap: 10px;
}
</style>
