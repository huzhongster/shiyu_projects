<template>
  <header class="topbar">
    <button class="menu-toggle" type="button" :aria-label="t('common.openMenu')" @click="$emit('toggle-sidebar')">☰</button>

    <img
      class="topbar-logo"
      src="/assets/jac-group-logo.png"
      alt="江汽集团 JAC GROUP"
      width="97"
      height="30"
    />

    <nav class="topbar-tabs" :aria-label="t('topbar.quickNav')">
      <router-link
        v-for="tab in tabs"
        :key="tab.id"
        class="topbar-tab"
        :class="{ active: tab.match(view) }"
        :to="tab.to"
        :title="t(tab.titleKey)"
        :aria-current="tab.match(view) ? 'page' : undefined"
      >
        <span class="topbar-tab-dot"></span>{{ t(tab.labelKey) }}
      </router-link>
    </nav>

    <div class="topbar-right">
      <LangSwitch />
      <span class="topbar-clock">{{ clock }}</span>
      <button class="topbar-tool alarm-bell" type="button" :aria-label="t('topbar.alarmAria')" :title="badgeTitle" @click="$emit('open-alarm')">
        <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M3.4 11.2h9.2l-1.2-1.7V6.6a3.4 3.4 0 0 0-6.8 0v2.9l-1.2 1.7z" />
          <path d="M6.6 12.8a1.5 1.5 0 0 0 2.8 0" />
        </svg>
        <span class="alarm-badge">{{ alarmCount }}</span>
      </button>
      <router-link v-if="canManageUsers" class="topbar-help" to="/admin/users">账号管理</router-link>
      <router-link v-if="canReadLogs" class="topbar-help" to="/audit/logs">安全日志</router-link>
      <router-link class="topbar-help" to="/change-password">修改密码</router-link>
      <span class="topbar-admin" :title="userName">{{ userName }}</span>
      <button
        class="topbar-tool topbar-logout"
        type="button"
        :disabled="loggingOut"
        :title="t('auth.logout')"
        @click="handleLogout"
      >{{ loggingOut ? t('auth.loggingOut') : t('auth.logout') }}</button>
      <router-link class="topbar-help" to="/qa">{{ t('topbar.help') }}</router-link>
    </div>
  </header>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useRouter } from 'vue-router';
import LangSwitch from '@/components/LangSwitch.vue';
import { logoutAccount } from '@/api';
import { clearAuth, currentDisplayName, hasPermission } from '@/store/auth';
import { useLocale } from '@/i18n';

defineProps({
  view: { type: String, default: '' },
  clock: { type: String, default: '' },
  alarmCount: { type: Number, default: 0 },
  badgeTitle: { type: String, default: '' },
});
defineEmits(['toggle-sidebar', 'open-alarm']);

const { t } = useLocale();
const router = useRouter();
const loggingOut = ref(false);
const userName = computed(() => currentDisplayName() || t('topbar.admin'));
const canManageUsers = computed(() => hasPermission('account:manage'));
const canReadLogs = computed(() => hasPermission('logs:read'));

async function handleLogout() {
  if (loggingOut.value) return;
  loggingOut.value = true;
  try {
    await logoutAccount();
  } catch {
    // 会话已失效也照常清理本地登录态
  } finally {
    clearAuth();
    loggingOut.value = false;
    router.replace('/login');
  }
}

const tabs = [
  { id: 'overview', to: '/overview', labelKey: 'topbar.overview', titleKey: 'menu.overview', match: (v) => v === 'overview' },
  { id: 'quality', to: '/spc/chart', labelKey: 'topbar.quality', titleKey: 'menu.spc', match: (v) => v === 'spc' },
  { id: 'equipment', to: '/maintenance/workshop', labelKey: 'topbar.equipment', titleKey: 'menu.maintenance', match: (v) => v === 'maintenance' },
];
</script>
