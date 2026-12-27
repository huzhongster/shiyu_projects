<template>
  <div class="simple-page">
    <form class="simple-card" @submit.prevent="submit">
      <h1>修改密码</h1>
      <p v-if="reason" class="notice">{{ reason }}</p>
      <p class="hint">密码需满足当前账号策略；修改成功后全部会话失效，需要使用新密码重新登录。</p>
      <label>当前密码<input v-model="form.currentPassword" type="password" autocomplete="current-password" required maxlength="128" /></label>
      <label>新密码<input v-model="form.newPassword" type="password" autocomplete="new-password" required maxlength="128" /></label>
      <label>确认新密码<input v-model="form.confirmPassword" type="password" autocomplete="new-password" required maxlength="128" /></label>
      <p v-if="error" class="error">{{ error }}</p>
      <button type="submit" :disabled="loading">{{ loading ? '提交中…' : '修改密码' }}</button>
    </form>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import { changePassword } from '@/api';
import { authState, clearAuth, setAuthNotice } from '@/store/auth';

const router = useRouter();
const form = reactive({ currentPassword: '', newPassword: '', confirmPassword: '' });
const loading = ref(false);
const error = ref('');
const reason = computed(() => authState.user && authState.user.passwordChangeReason
  ? '当前密码已过期或为初始/临时密码，必须修改后才能继续使用系统。' : '');

async function submit() {
  error.value = '';
  if (form.newPassword !== form.confirmPassword) {
    error.value = '两次输入的新密码不一致';
    return;
  }
  loading.value = true;
  try {
    await changePassword({ ...form });
    clearAuth();
    setAuthNotice('密码已修改，请使用新密码重新登录');
    await router.replace('/login');
  } catch (e) {
    error.value = (e && e.message) || '修改密码失败';
  } finally {
    loading.value = false;
  }
}
</script>

<style scoped>
.simple-page { min-height: 100vh; display: grid; place-items: center; background: #f3f5f8; padding: 24px; }
.simple-card { width: min(460px, 100%); background: #fff; border-radius: 14px; padding: 28px; display: grid; gap: 14px; box-shadow: 0 8px 30px rgba(15,23,42,.08); }
.simple-card h1 { margin: 0; font-size: 22px; }
.simple-card label { display: grid; gap: 6px; font-size: 13px; color: #475569; }
.simple-card input { height: 40px; padding: 0 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 14px; }
.simple-card button { height: 42px; border: 0; border-radius: 8px; background: #be123c; color: #fff; font-weight: 700; cursor: pointer; }
.simple-card button:disabled { opacity: .6; }
.hint { margin: 0; font-size: 12px; color: #64748b; line-height: 1.6; }
.notice { margin: 0; padding: 10px; border-radius: 8px; background: #fff7ed; color: #9a3412; font-size: 13px; }
.error { margin: 0; padding: 10px; border-radius: 8px; background: #fef2f2; color: #b91c1c; font-size: 13px; }
</style>
