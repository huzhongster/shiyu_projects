<template>
  <div class="login-page">
    <div class="login-brand">
      <img
        class="login-brand__mark"
        src="/assets/jac-group-logo.png"
        alt="江汽集团 JAC GROUP"
        width="194"
        height="60"
      />
      <h1 class="login-brand__title">{{ t('app.name') }}</h1>
      <p class="login-brand__sub">{{ t('app.sub') }}</p>
      <ul class="login-brand__points">
        <li>{{ t('auth.point1') }}</li>
        <li>{{ t('auth.point2') }}</li>
        <li>{{ t('auth.point3') }}</li>
      </ul>
    </div>

    <div class="login-card">
      <div class="login-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          class="login-tab"
          :class="{ active: mode === 'login' }"
          :aria-selected="mode === 'login'"
          @click="switchMode('login')"
        >{{ t('auth.login') }}</button>
        <button
          type="button"
          role="tab"
          class="login-tab"
          :class="{ active: mode === 'register' }"
          :aria-selected="mode === 'register'"
          @click="switchMode('register')"
        >{{ t('auth.register') }}</button>
      </div>

      <form class="login-form" @submit.prevent="submit">
        <label class="login-field">
          <span class="login-label">{{ t('auth.username') }}</span>
          <input
            v-model.trim="form.username"
            class="login-input"
            type="text"
            name="username"
            autocomplete="username"
            maxlength="32"
            :placeholder="t('auth.usernamePlaceholder')"
            required
          />
        </label>

        <label v-if="mode === 'register'" class="login-field">
          <span class="login-label">{{ t('auth.displayName') }}</span>
          <input
            v-model.trim="form.displayName"
            class="login-input"
            type="text"
            name="displayName"
            maxlength="64"
            :placeholder="t('auth.displayNamePlaceholder')"
          />
        </label>

        <!-- 暂时隐藏邮箱/手机号填写：目前注册不校验联系方式，后续恢复时把 showContactFields 置 true -->
        <template v-if="mode === 'register' && showContactFields">
          <label class="login-field">
            <span class="login-label">邮箱</span>
            <input v-model.trim="form.email" class="login-input" type="email" name="email" maxlength="128" placeholder="用于验证和找回密码" />
          </label>
          <label class="login-field">
            <span class="login-label">手机号</span>
            <input v-model.trim="form.phone" class="login-input" type="tel" name="phone" maxlength="32" placeholder="与邮箱至少填写一项" />
          </label>
        </template>

        <label class="login-field">
          <span class="login-label">{{ t('auth.password') }}</span>
          <input
            v-model="form.password"
            class="login-input"
            type="password"
            name="password"
            :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
            maxlength="64"
            :placeholder="t('auth.passwordPlaceholder')"
            required
          />
        </label>

        <label v-if="mode === 'register'" class="login-field">
          <span class="login-label">{{ t('auth.confirmPassword') }}</span>
          <input
            v-model="form.confirmPassword"
            class="login-input"
            type="password"
            name="confirmPassword"
            autocomplete="new-password"
            maxlength="64"
            :placeholder="t('auth.confirmPasswordPlaceholder')"
            required
          />
        </label>

        <div class="login-field">
          <span class="login-label">{{ t('auth.captcha') }}</span>
          <div class="login-captcha-row">
            <input
              v-model.trim="form.captchaCode"
              class="login-input login-captcha-input"
              type="text"
              name="captchaAnswer"
              inputmode="text"
              autocomplete="off"
              autocorrect="off"
              autocapitalize="characters"
              spellcheck="false"
              aria-autocomplete="none"
              data-lpignore="true"
              data-1p-ignore="true"
              data-bwignore="true"
              data-dashlane-ignore="true"
              data-form-type="other"
              :maxlength="captcha.length"
              :placeholder="t('auth.captchaPlaceholder')"
              required
            />
            <button
              type="button"
              class="login-captcha-img"
              :title="t('auth.refreshCaptcha')"
              :aria-label="t('auth.refreshCaptcha')"
              @click="refreshCaptcha"
            >
              <img v-if="captcha.image" :src="captcha.image" :alt="t('auth.captcha')" />
              <span v-else>{{ t('auth.captchaLoading') }}</span>
            </button>
          </div>
          <button type="button" class="login-captcha-refresh" @click="refreshCaptcha">
            {{ t('auth.refreshCaptcha') }}
          </button>
        </div>

        <label v-if="mode === 'register' && otpId" class="login-field">
          <span class="login-label">邮箱/短信验证码</span>
          <input v-model.trim="form.otpCode" class="login-input" type="text" name="otpCode" inputmode="numeric" autocomplete="one-time-code" maxlength="8" placeholder="6 位验证码" required />
        </label>

        <label class="login-remember">
          <input v-model="form.remember" type="checkbox" name="remember" />
          <span>{{ t('auth.remember') }}</span>
        </label>

        <p v-if="noticeMessage" class="login-notice" role="status">{{ noticeMessage }}</p>
        <p v-if="errorMessage" class="login-error" role="alert">{{ errorMessage }}</p>

        <button class="login-submit" type="submit" :disabled="loading">
          {{ loading ? t('auth.submitting') : (mode === 'login' ? t('auth.login') : (otpId ? '提交注册' : t('auth.register'))) }}
        </button>

        <p v-if="mode === 'login'" class="login-forgot">
          <router-link to="/forgot-password">忘记密码？</router-link>
        </p>

        <p class="login-switch">
          <template v-if="mode === 'login'">
            {{ t('auth.noAccount') }}
            <button type="button" class="login-link" @click="switchMode('register')">{{ t('auth.goRegister') }}</button>
          </template>
          <template v-else>
            {{ t('auth.hasAccount') }}
            <button type="button" class="login-link" @click="switchMode('login')">{{ t('auth.goLogin') }}</button>
          </template>
        </p>
      </form>
    </div>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { activateDevice, getCaptcha, loginAccount, registerAccountRequest, registerAccountVerify } from '@/api';
import { consumeAuthNotice, setSessionPolicy, setUser } from '@/store/auth';
import { deviceRegistrationPayload } from '@/auth/requestSigner';
import { supportsDeviceProof } from '@/auth/secureContext';
import { useLocale } from '@/i18n';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

// 暂时隐藏注册页的邮箱/手机号填写；恢复时改为 true 即可
const showContactFields = false;

const mode = ref('login');
const loading = ref(false);
const errorMessage = ref('');
const noticeMessage = ref('');
const captcha = reactive({ captchaId: '', image: '', expiresIn: 0, length: 5 });
const otpId = ref('');
const form = reactive({
  username: '',
  password: '',
  confirmPassword: '',
  displayName: '',
  captchaCode: '',
  otpCode: '',
  email: '',
  phone: '',
  remember: false,
});

function targetPath() {
  const raw = route.query.redirect;
  if (typeof raw === 'string' && raw.startsWith('/') && !raw.startsWith('//')) return raw;
  return '/overview';
}

async function refreshCaptcha() {
  try {
    const data = await getCaptcha();
    captcha.captchaId = data.captchaId;
    captcha.image = data.image;
    captcha.expiresIn = data.expiresIn;
    captcha.length = Number(data.length) || 5;
    form.captchaCode = '';
  } catch (e) {
    errorMessage.value = e && e.message ? e.message : t('auth.captchaFailed');
  }
}

function switchMode(next) {
  if (mode.value === next) return;
  mode.value = next;
  errorMessage.value = '';
  form.password = '';
  form.confirmPassword = '';
  form.captchaCode = '';
  form.otpCode = '';
  otpId.value = '';
  refreshCaptcha();
}

async function submit() {
  if (loading.value) return;
  errorMessage.value = '';
  if (!captcha.captchaId) {
    await refreshCaptcha();
  }
  if (mode.value === 'register' && form.password !== form.confirmPassword) {
    errorMessage.value = t('auth.passwordMismatch');
    return;
  }
  loading.value = true;
  try {
    if (mode.value === 'register') {
      if (!otpId.value) {
        const data = await registerAccountRequest({
          username: form.username,
          password: form.password,
          confirmPassword: form.confirmPassword,
          displayName: form.displayName,
          email: form.email,
          phone: form.phone,
          captchaId: captcha.captchaId,
          captchaCode: form.captchaCode,
        });
        if (data && data.pendingApproval) {
          noticeMessage.value = data.message || '注册申请已提交，等待管理员审批并设置角色和有效期';
          mode.value = 'login';
          form.password = '';
          form.confirmPassword = '';
          form.otpCode = '';
          form.captchaCode = '';
          await refreshCaptcha();
          return;
        }
        if (!data || !data.otpId) throw new Error(t('auth.submitFailed'));
        otpId.value = data.otpId;
        noticeMessage.value = '验证码已发送，请查收邮件或短信后提交注册';
        return;
      }
      await registerAccountVerify({ otpId: otpId.value, code: form.otpCode });
      noticeMessage.value = '注册申请已提交，等待管理员审批并设置角色和有效期';
      otpId.value = '';
      mode.value = 'login';
      form.password = '';
      form.confirmPassword = '';
      form.otpCode = '';
      form.captchaCode = '';
      await refreshCaptcha();
      return;
    }

    const canSign = supportsDeviceProof();
    const device = canSign ? await deviceRegistrationPayload() : null;
    const payload = {
      username: form.username,
      password: form.password,
      captchaId: captcha.captchaId,
      captchaCode: form.captchaCode,
      ...(device ? { deviceId: device.deviceId, publicKey: device.publicKey } : {}),
      remember: Boolean(form.remember),
    };
    let data = await loginAccount(payload);
    if (data && data.activationRequired) {
      if (!canSign) throw new Error('当前页面不是安全上下文，无法完成设备验证，请使用 HTTPS 访问');
      data = await activateDevice();
    }
    if (!data || !data.user) throw new Error(t('auth.submitFailed'));
    if (data.sessionPolicy) setSessionPolicy(data.sessionPolicy);
    setUser(data.user);
    if (data.user.passwordChangeRequired) {
      await router.replace('/change-password');
    } else {
      await router.replace(targetPath());
    }
  } catch (e) {
    errorMessage.value = e && e.message ? e.message : t('auth.submitFailed');
    if (!otpId.value) await refreshCaptcha();
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  noticeMessage.value = consumeAuthNotice();
  refreshCaptcha();
});
</script>

<style scoped>
.login-page {
  min-height: 100vh;
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(360px, 440px);
  align-items: center;
  gap: 48px;
  padding: 48px clamp(24px, 6vw, 96px);
  box-sizing: border-box;
  background:
    radial-gradient(900px 520px at 12% 8%, rgba(190, 18, 60, 0.28), transparent 60%),
    radial-gradient(880px 520px at 88% 92%, rgba(37, 99, 235, 0.24), transparent 62%),
    linear-gradient(135deg, #071426 0%, #0b1f3a 48%, #101c33 100%);
  color: #e2e8f0;
}

.login-brand {
  max-width: 560px;
  justify-self: end;
}

.login-brand__mark {
  display: inline-block;
  width: 194px;
  height: 60px;
  border-radius: var(--r-card);
  background: #fff;
  object-fit: contain;
  box-shadow: 0 10px 30px rgba(2, 8, 23, 0.35);
}

.login-brand__title {
  margin: 22px 0 10px;
  font-size: var(--fs-hero);
  line-height: var(--lh-hero);
  font-weight: var(--fw-regular);
  color: #f8fafc;
}

.login-brand__sub {
  margin: 0;
  font-size: var(--fs-body);
  line-height: var(--lh-body);
  color: #94a3b8;
}

.login-brand__points {
  margin: 28px 0 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 12px;
  font-size: 14px;
  color: #cbd5e1;
}

.login-brand__points li {
  display: flex;
  align-items: center;
  gap: 10px;
}

.login-brand__points li::before {
  content: '';
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #f43f5e;
  box-shadow: 0 0 0 4px rgba(244, 63, 94, 0.16);
}

.login-card {
  width: 100%;
  max-width: 440px;
  padding: 30px 30px 26px;
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.97);
  color: #0f172a;
  box-shadow: 0 24px 70px rgba(2, 8, 23, 0.55);
  box-sizing: border-box;
}

.login-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
  padding: 4px;
  border-radius: 10px;
  background: #f1f5f9;
  margin-bottom: 22px;
}

.login-tab {
  height: 38px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #64748b;
  font-size: 14px;
  font-weight: var(--fw-medium);
  cursor: pointer;
  transition: all 0.15s ease;
}

.login-tab.active {
  background: #fff;
  color: #be123c;
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.12);
}

.login-form {
  display: grid;
  gap: 16px;
}

.login-field {
  display: grid;
  gap: 7px;
}

.login-label {
  font-size: 12px;
  font-weight: var(--fw-medium);
  color: #334155;
}

.login-input {
  width: 100%;
  height: 42px;
  padding: 0 12px;
  box-sizing: border-box;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  font-size: 14px;
  color: #0f172a;
  background: #fff;
  outline: none;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.login-input:focus {
  border-color: #e11d48;
  box-shadow: 0 0 0 3px rgba(225, 29, 72, 0.14);
}

.login-captcha-row {
  display: grid;
  grid-template-columns: 1fr 128px;
  gap: 10px;
  align-items: center;
}

.login-captcha-img {
  height: 42px;
  padding: 0;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  background: #f8fafc;
  overflow: hidden;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #64748b;
  font-size: 12px;
}

.login-captcha-img img {
  display: block;
  width: 120px;
  height: 40px;
}

.login-captcha-refresh {
  justify-self: start;
  border: 0;
  padding: 0;
  background: transparent;
  color: #2563eb;
  font-size: 12px;
  cursor: pointer;
}

.login-captcha-refresh:hover {
  text-decoration: underline;
}

.login-remember {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--c-text-tool);
  cursor: pointer;
}

.login-remember input { accent-color: #be123c; }

.login-notice {
  margin: 0;
  padding: 9px 12px;
  border-radius: 8px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  color: #1d4ed8;
  font-size: 12px;
  line-height: 1.45;
}

.login-error {
  margin: 0;
  padding: 9px 12px;
  border-radius: 8px;
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #b91c1c;
  font-size: 12px;
  line-height: 1.45;
}

.login-submit {
  height: 44px;
  margin-top: 2px;
  border: 0;
  border-radius: 9px;
  background: linear-gradient(135deg, #e11d48, #be123c);
  color: #fff;
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.04em;
  cursor: pointer;
  box-shadow: 0 10px 24px rgba(190, 18, 60, 0.28);
  transition: transform 0.12s ease, box-shadow 0.12s ease, opacity 0.12s ease;
}

.login-submit:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow: 0 14px 28px rgba(190, 18, 60, 0.34);
}

.login-submit:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.login-forgot { margin: 0; text-align: right; font-size: 12px; }
.login-forgot a { color: #be123c; text-decoration: none; }
.login-switch {
  margin: 0;
  text-align: center;
  font-size: 12px;
  color: #64748b;
}

.login-link {
  border: 0;
  padding: 0;
  background: transparent;
  color: #2563eb;
  font-size: 12px;
  cursor: pointer;
}

.login-link:hover {
  text-decoration: underline;
}

@media (max-width: 900px) {
  .login-brand__title { font-size: var(--fs-page); line-height: var(--lh-page); }
  .login-page {
    grid-template-columns: 1fr;
    gap: 28px;
    padding: 32px 20px;
    align-content: center;
  }
  .login-brand {
    justify-self: center;
    text-align: center;
  }
  .login-brand__points {
    display: none;
  }
  .login-card {
    justify-self: center;
  }
}
</style>
