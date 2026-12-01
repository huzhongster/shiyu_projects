<script setup lang="ts">
/**
 * 无权限页（403）。
 *
 * 出现的唯一场景：菜单已经按权限隐藏，用户仍然手敲 URL / 旧书签进来了。
 * 这里**明确说清楚**缺哪个权限码 —— 既不假装有数据（旧行为：渲染演示数据），
 * 也不留一片空白（用户会以为是加载失败）。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppButton from '@/components/ui/AppButton.vue'
import AppEmpty from '@/components/ui/AppEmpty.vue'
import { firstAvailablePath, permissionForPage } from '@/app/permissions'
import { currentUser } from '@/stores/session'

const route = useRoute()
const router = useRouter()

/** 守卫把被拦页面的 ID 与权限码放在 query 里 */
const blockedPage = computed(() => String(route.query.page ?? ''))
const blockedTitle = computed(() => String(route.query.title ?? ''))
const requiredCode = computed(
  () => String(route.query.need ?? '') || permissionForPage(blockedPage.value) || '',
)

const who = computed(() => currentUser.value?.name ?? currentUser.value?.account ?? '当前账号')

/** 回「当前角色第一个能进的页面」，而不是固定首页（角色可能连首页看板都没权限） */
const homePath = computed(() => firstAvailablePath())

function goHome(): void {
  void router.replace(homePath.value)
}
</script>

<template>
  <main class="forbidden">
    <AppEmpty
      type="forbidden"
      title="当前账号没有访问这个页面的权限"
      :description="`${who} 缺少${requiredCode ? `权限码 ${requiredCode}` : '所需权限'}。需要访问请让管理员在「系统配置 › 角色权限」里开通。`"
    >
      <template #default>
        <p v-if="blockedTitle" class="forbidden__target">
          被拦截的页面：{{ blockedTitle }}<span v-if="blockedPage"> （{{ blockedPage }}）</span>
        </p>
        <AppButton @click="goHome">返回可访问页面</AppButton>
      </template>
    </AppEmpty>
  </main>
</template>

<style scoped>
.forbidden {
  display: grid;
  min-height: 100%;
  place-items: center;
  background: var(--canvas);
}

.forbidden__target {
  margin: 0 0 var(--gap-3);
  color: var(--text-2);
  font-size: var(--fs-2);
}
</style>
