<template>
  <aside class="sidebar" :class="{ open }">
    <input
      v-model.trim="search"
      class="sidebar-search"
      type="search"
      :placeholder="t('common.search')"
      :aria-label="t('common.search')"
    />

    <nav ref="menuEl" class="menu" :aria-label="t('common.menuAria')">
      <div class="menu-item" v-for="m in visibleMenu" :key="m.id">
        <div
          class="menu-title"
          :class="{ active: view === m.id && !m.children }"
          :title="t(m.titleKey)"
          role="button"
          tabindex="0"
          :aria-current="view === m.id ? 'page' : undefined"
          :aria-expanded="m.children ? isOpen(m) : undefined"
          @click="clickMenu(m)"
          @keydown.enter.prevent="clickMenu(m)"
          @keydown.space.prevent="clickMenu(m)"
        >
          <MenuIcon :name="m.id" />
          <span class="menu-label">{{ t(m.titleKey) }}</span>
          <svg v-if="m.children" class="menu-arrow" :class="{ open: isOpen(m) }" viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M6 3.5 10.5 8 6 12.5" />
          </svg>
        </div>
        <div class="submenu" v-if="m.children && isOpen(m)">
          <div
            class="submenu-item"
            v-for="c in m.children"
            :key="c.id"
            :class="{ active: isSubActive(m, c) }"
            :title="t(c.titleKey)"
            role="button"
            tabindex="0"
            :aria-current="isSubActive(m, c) ? 'page' : undefined"
            @click="clickSub(m, c)"
            @keydown.enter.prevent="clickSub(m, c)"
            @keydown.space.prevent="clickSub(m, c)"
          >
            <span class="dot" aria-hidden="true"></span><span class="submenu-label">{{ t(c.titleKey) }}</span>
          </div>
        </div>
      </div>
      <div v-if="!visibleMenu.length" class="sidebar-empty">{{ t('common.empty') }}</div>
    </nav>
  </aside>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { MENU } from '@/config/menu';
import MenuIcon from './MenuIcon.vue';
import { useLocale } from '@/i18n';

const props = defineProps({
  open: { type: Boolean, default: false },
  view: { type: String, default: '' },
  sub: { type: String, default: '' },
});
const emit = defineEmits(['close']);

const { t } = useLocale();
const route = useRoute();
const router = useRouter();
const search = ref('');
const menuEl = ref(null);

const openMenus = ref(new Set([props.view].filter(Boolean)));

function matches(text, q) {
  return String(text || '').toLowerCase().includes(q);
}

const visibleMenu = computed(() => {
  const q = search.value.toLowerCase();
  if (!q) return MENU;
  return MENU.map((m) => {
    const groupHit = matches(t(m.titleKey), q) || matches(t(m.shortKey || m.titleKey), q);
    const children = (m.children || []).filter((c) => matches(t(c.titleKey), q) || matches(t(c.shortKey || c.titleKey), q));
    if (!groupHit && !children.length) return null;
    return { ...m, children: groupHit ? m.children : children };
  }).filter(Boolean);
});

function isOpen(m) {
  return !!search.value || openMenus.value.has(m.id);
}

function clickMenu(m) {
  if (m.children) {
    const next = new Set(openMenus.value);
    if (next.has(m.id)) next.delete(m.id);
    else next.add(m.id);
    openMenus.value = next;
  }
  emit('close');
  router.push('/' + m.id);
}

function childPath(m, c) {
  return c.to || '/' + m.id + '/' + c.id;
}

function isSubActive(m, c) {
  if (c.to) return route.path === c.to || route.path.startsWith(c.to + '/');
  return props.view === m.id && props.sub === c.id;
}

function clickSub(m, c) {
  emit('close');
  router.push(childPath(m, c));
}

async function scrollActiveMenuIntoView() {
  await nextTick();
  const menu = menuEl.value;
  if (!menu) return;
  const active = menu.querySelector('.menu-title.active, .submenu-item.active');
  if (!active) return;
  const m = menu.getBoundingClientRect();
  const a = active.getBoundingClientRect();
  const contentTop = a.top - m.top + menu.scrollTop;
  const contentBottom = contentTop + a.height;
  let target = menu.scrollTop;
  if (contentBottom <= menu.clientHeight) target = 0;
  else if (contentTop < menu.scrollTop) target = contentTop - 8;
  else if (contentBottom > menu.scrollTop + menu.clientHeight) target = contentBottom - menu.clientHeight + 8;
  if (target !== menu.scrollTop) menu.scrollTop = Math.max(0, target);
}

function activeMenuId() {
  const hit = MENU.find((m) => (m.children || []).some((c) => isSubActive(m, c)));
  return hit ? hit.id : props.view;
}

watch(
  () => [props.view, route.path],
  () => {
    const v = activeMenuId();
    const m = MENU.find((x) => x.id === v);
    if (m?.children && !openMenus.value.has(v)) {
      const next = new Set(openMenus.value);
      next.add(v);
      openMenus.value = next;
    }
  },
  { immediate: true },
);

watch(
  () => [route.path],
  () => { scrollActiveMenuIntoView(); },
  { immediate: true, flush: 'post' },
);
</script>

<style scoped>
.sidebar-empty {
  padding: 12px 8px;
  color: var(--c-text-2);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
</style>
