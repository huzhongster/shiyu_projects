<template>
  <div class="simple-page">
    <div class="simple-card">
      <h1>找回密码</h1>
      <p class="hint">通过账号绑定的邮箱或手机号验证身份。若未绑定联系方式，请联系系统管理员。</p>
      <label>用户名<input v-model.trim="username" :disabled="step > 1" maxlength="64" /></label>
      <button v-if="step === 1" type="button" :disabled="loading || !username" @click="sendCode">发送验证码</button>

      <template v-if="step >= 2">
        <label>验证码<input v-model.trim="code" inputmode="numeric" autocomplete="one-time-code" maxlength="8" /></label>
        <button v-if="step === 2" type="button" :disabled="loading || !code" @click="verify">验证</button>
      </template>

      <template v-if="step === 3">
        <label>新密码<input v-model="password" type="password" autocomplete="new-password" maxlength="128" /></label>
        <label>确认新密码<input v-model="confirm" type="password" autocomplete="new-password" maxlength="128" /></label>
        <button type="button" :disabled="loading || !password" @click="reset">重置密码</button>
      </template>

      <p v-if="message" class="notice">{{ message }}</p>
      <p v-if="error" class="error">{{ error }}</p>
      <router-link to="/login" class="link">返回登录</router-link>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue';
import { useRouter } from 'vue-router';
import { forgotPassword, resetPassword, verifyResetCode } from '@/api';
import { setAuthNotice } from '@/store/auth';

const router = useRouter();
const step = ref(1);
const loading = ref(false);
const username = ref('');
const otpId = ref('');
const code = ref('');
const resetToken = ref('');
const password = ref('');
const confirm = ref('');
const message = ref('');
const error = ref('');

async function sendCode() {
  error.value = ''; loading.value = true;
  try {
    const data = await forgotPassword(username.value);
    otpId.value = data.otpId; step.value = 2;
    message.value = data.message || '如果账号存在，验证码已发送';
  } catch (e) { error.value = (e && e.message) || '发送失败'; }
  finally { loading.value = false; }
}
async function verify() {
  error.value = ''; loading.value = true;
  try {
    const data = await verifyResetCode(otpId.value, code.value);
    resetToken.value = data.resetToken; step.value = 3; message.value = '验证通过，请设置新密码';
  } catch (e) { error.value = (e && e.message) || '验证码无效'; }
  finally { loading.value = false; }
}
async function reset() {
  error.value = '';
  if (password.value !== confirm.value) { error.value = '两次输入的新密码不一致'; return; }
  loading.value = true;
  try {
    await resetPassword({ resetToken: resetToken.value, newPassword: password.value, confirmPassword: confirm.value });
    setAuthNotice('密码已重置，请使用新密码登录');
    await router.replace('/login');
  } catch (e) { error.value = (e && e.message) || '重置失败'; }
  finally { loading.value = false; }
}
</script>

<style scoped>
.simple-page { min-height: 100vh; display: grid; place-items: center; background: #f3f5f8; padding: 24px; }
.simple-card { width: min(460px, 100%); background: #fff; border-radius: 14px; padding: 28px; display: grid; gap: 14px; box-shadow: 0 8px 30px rgba(15,23,42,.08); }
h1 { margin: 0; font-size: 22px; }
label { display: grid; gap: 6px; font-size: 13px; color: #475569; }
input { height: 40px; padding: 0 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 14px; }
button { height: 42px; border: 0; border-radius: 8px; background: #be123c; color: #fff; font-weight: 700; cursor: pointer; }
button:disabled { opacity: .6; }
.hint { margin: 0; font-size: 12px; color: #64748b; line-height: 1.6; }
.notice { margin: 0; padding: 10px; border-radius: 8px; background: #eff6ff; color: #1d4ed8; font-size: 13px; }
.error { margin: 0; padding: 10px; border-radius: 8px; background: #fef2f2; color: #b91c1c; font-size: 13px; }
.link { text-align: center; color: #475569; font-size: 13px; }
</style>
