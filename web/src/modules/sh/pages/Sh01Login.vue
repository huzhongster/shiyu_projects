<script setup lang="ts">
/**
 * SH-01 登录页。
 *
 * 独立布局（`layout: 'none'`），不套 AppShell，因此整页自绘背景与表单。
 *
 * 登录成功后：
 * - 令牌与刷新令牌写入 `services/auth.ts`（accessToken 走 sessionStorage，
 *   refreshToken 走 localStorage），会话权限同步进 `stores/session`；
 * - 按 `?redirect=` 回跳原始地址，没有就回默认首页；
 * - 开发环境还会记住账号，让热更新后的自动登录继续可用。
 *
 * 页面上同时给出 6 个演示角色的快捷填充，评审 / 培训时不用背账号。
 */
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { PRODUCT_NAME, PRODUCT_TAGLINE } from '@/app/brand'
import { firstAvailablePath } from '@/app/permissions'
import { ApiError } from '@/services/http'
import {
  currentLoginUser,
  loginWithPassword,
  registerTenant,
  registerUser,
  tenantCode,
} from '@/services/auth'
import { useAppStore } from '@/app/store'

const route = useRoute()
const router = useRouter()
const store = useAppStore()

const form = ref({
  tenantCode: tenantCode(),
  account: '',
  password: '',
})

const loading = ref(false)
const error = ref('')
const showPassword = ref(false)
const accountInput = ref<HTMLInputElement | null>(null)
const passwordInput = ref<HTMLInputElement | null>(null)

/** 演示角色：与后端 `cli.seed` 里的账号一一对应 */
const demoAccounts = [
  { account: 'admin', password: 'Admin@123', name: '系统管理员', scope: '全部权限' },
  { account: 'planner', password: 'Aa123456', name: '计划员', scope: '工单 / 排产' },
  { account: 'worker', password: 'Aa123456', name: '操作工', scope: '报工 / 我的任务' },
  { account: 'keeper', password: 'Aa123456', name: '仓管员', scope: '库存 / 领退料' },
  { account: 'qc', password: 'Aa123456', name: '质检员', scope: '检验 / 报废' },
  { account: 'finance', password: 'Aa123456', name: '财务', scope: '工资 / 报表' },
]

const redirectTarget = computed(() => {
  const raw = route.query.redirect
  const value = Array.isArray(raw) ? raw[0] : raw
  if (typeof value === 'string' && value.startsWith('/') && !value.startsWith('//')) return value
  // 落地页要跟着权限走：写死 `/wo/WO-01` 会让没有 `work_order:view` 的角色
  // （自助注册的车间工人 R3、仓管员、质检员）一登录就扑到无权限页。
  // 与根路径 `/` 的默认落地保持同一套规则（见 `app/permissions.firstAvailablePath`）。
  return firstAvailablePath('/wo/WO-01')
})

const canSubmit = computed(
  () => Boolean(form.value.account.trim() && form.value.password) && !loading.value,
)

/* --------------------------------------------------------------- 注册模式 */
/**
 * 同一张卡片切换「登录 / 开户」，**不新增页面 ID**：SH-01 依旧只有一个页面定义，
 * 因此路由表、页面元数据、权限菜单都不用改；`?mode=register` 让 E2E 能直接深链。
 */
type CardMode = 'login' | 'register'
const mode = ref<CardMode>(route.query.mode === 'register' ? 'register' : 'login')
const isRegister = computed(() => mode.value === 'register')
/** 注册模式的第二种形态：员工用工厂编码加入已有工厂（不发令牌，需再登录一次） */
const isJoin = ref(false)

const reg = ref({
  tenantName: '',
  industry: '金属加工',
  tenantCode: '',
  name: '',
  account: '',
  password: '',
  confirm: '',
})
const regLoading = ref(false)
const regError = ref('')
const regNotice = ref('')

/** 与后端 `cli.INDUSTRY_MATRIX` 的六个行业保持一致（此处只做下拉选项，可自由填其他值） */
const industries = ['金属加工', '注塑', '服装纺织', '电子装配', '食品饮料', '化工']

/**
 * 前端预校验与后端 `check_password_strength` 对齐（8–20 位、字母+数字），
 * 避免把明显不合规的请求打到后端再报 40001。
 */
const canRegister = computed(() => {
  const v = reg.value
  if (regLoading.value) return false
  if (!v.name.trim() || v.account.trim().length < 3 || !v.password) return false
  if (v.password !== v.confirm) return false
  if (v.password.length < 8 || v.password.length > 20) return false
  if (!/[A-Za-z]/.test(v.password) || !/\d/.test(v.password)) return false
  return isJoin.value ? Boolean(v.tenantCode.trim()) : Boolean(v.tenantName.trim())
})

function syncModeQuery(next: CardMode): void {
  const query = { ...route.query }
  if (next === 'register') query.mode = 'register'
  else delete query.mode
  void router.replace({ query })
}

function toRegister(): void {
  mode.value = 'register'
  error.value = ''
  regError.value = ''
  regNotice.value = ''
  syncModeQuery('register')
}

function toLogin(): void {
  mode.value = 'login'
  regError.value = ''
  syncModeQuery('login')
}

function setJoin(value: boolean): void {
  isJoin.value = value
  regError.value = ''
  regNotice.value = ''
}

/** 注册失败文案：错误码语义与登录页分开，避免把「密码错误」提示给开户的人。 */
function describeRegisterError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === 40307) return err.message || '当前环境未开放自助开户，请联系管理员'
    if (err.code === 40901) return '该租户号或账号已被占用，请换一个'
    if (err.code === 40001 || err.code === 40002) return err.message || '提交的信息不完整或格式不符'
    if (err.code === 40401) {
      return `工厂「${reg.value.tenantCode || 'F001'}」不存在或已停用，请向管理员确认工厂编码`
    }
    if (err.code === 42901 || err.code === 42903) return '操作过于频繁，请稍后再试'
    if (err.code === -1) return '无法连接后端服务，请确认服务已启动'
    if (err.message) return err.message
  }
  return err instanceof Error && err.message ? err.message : '开户失败，请稍后重试'
}

async function submitRegister(): Promise<void> {
  if (!canRegister.value) return
  regLoading.value = true
  regError.value = ''
  regNotice.value = ''
  try {
    if (isJoin.value) {
      const result = await registerUser({
        tenantCode: reg.value.tenantCode,
        account: reg.value.account,
        name: reg.value.name,
        password: reg.value.password,
      })
      // 员工自助注册只开号不发令牌，因此引导回登录态
      regNotice.value = `账号 ${result.user?.account ?? reg.value.account} 已开通（角色 ${result.roleCode ?? 'R3'}），请用该账号登录`
      form.value.tenantCode = (result.tenantCode ?? reg.value.tenantCode).toUpperCase()
      form.value.account = result.user?.account ?? reg.value.account
      form.value.password = ''
      mode.value = 'login'
      syncModeQuery('login')
      void nextTick(() => passwordInput.value?.focus())
      return
    }
    const result = await registerTenant({
      tenantName: reg.value.tenantName,
      industry: reg.value.industry,
      tenantCode: reg.value.tenantCode,
      name: reg.value.name,
      account: reg.value.account,
      password: reg.value.password,
    })
    store.userName = currentLoginUser()?.name ?? reg.value.name
    store.notify(`开户成功：${result.tenant?.name ?? reg.value.tenantName}`, 'success')
    await router.replace(redirectTarget.value)
  } catch (err) {
    regError.value = describeRegisterError(err)
  } finally {
    regLoading.value = false
  }
}

function fillDemo(item: (typeof demoAccounts)[number]): void {
  form.value.account = item.account
  form.value.password = item.password
  error.value = ''
  void nextTick(() => passwordInput.value?.focus())
}

/**
 * 登录失败文案。
 *
 * 错误码与后端 `app/core/errors.py` 严格对应，别再把不同语义的码合并：
 * 40104 = 账号或密码不正确，40105 = 锁定，40106 = 停用，40201 = 账号已到期。
 * 40201 单独提示，因为这不是「凭据错误」，用户需要去续费而不是重新输密码。
 */
function describeError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === 40104) return '账号或密码不正确，请重新输入'
    if (err.code === 40101 || err.code === 40102) return '登录状态已失效，请重新登录'
    if (err.code === 40103) return '登录凭据无效，请重新登录'
    if (err.code === 40105) return '账号已锁定，请联系管理员解锁'
    if (err.code === 40106) return '账号已停用，请联系管理员'
    if (err.code === 40401) {
      return `工厂「${form.value.tenantCode || 'F001'}」不存在或已停用，请检查租户号（演示环境为 F001）`
    }
    if (err.code === 40201) return '账号已到期，请联系管理员续费后登录'
    if (err.code === -1) return '无法连接后端服务，请确认服务已启动'
    if (err.message) return err.message
  }
  return err instanceof Error && err.message ? err.message : '登录失败，请稍后重试'
}

async function submit(): Promise<void> {
  if (!canSubmit.value) return
  loading.value = true
  error.value = ''
  try {
    await loginWithPassword({
      tenantCode: form.value.tenantCode,
      account: form.value.account,
      password: form.value.password,
    })
    store.userName = currentLoginUser()?.name ?? form.value.account
    store.notify('登录成功', 'success')
    await router.replace(redirectTarget.value)
  } catch (err) {
    error.value = describeError(err)
    form.value.password = ''
    void nextTick(() => passwordInput.value?.focus())
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void nextTick(() => accountInput.value?.focus())
})
</script>

<template>
  <div class="login">
    <div class="login__glow login__glow--a" aria-hidden="true" />
    <div class="login__glow login__glow--b" aria-hidden="true" />

    <section class="login__intro">
      <div class="login__brand">
        <span class="login__logo" aria-hidden="true">草</span>
        <div>
          <h1 class="login__title">{{ PRODUCT_NAME }}</h1>
          <p class="login__tagline">{{ PRODUCT_TAGLINE }}</p>
        </div>
      </div>

      <ul class="login__points">
        <li>
          <strong>工单到报工一条线</strong>
          <span>排产 · 派工 · 报工 · 入库，状态机驱动，节点可追溯</span>
        </li>
        <li>
          <strong>库存与质量同源</strong>
          <span>领退料、完工入库、报废出库共用一本台账</span>
        </li>
        <li>
          <strong>开工即用的行业模板</strong>
          <span>离散制造 / 流程加工 / 项目型装配，切换行业不换系统</span>
        </li>
      </ul>

      <p class="login__version">v1.0 · 演示环境</p>
    </section>

    <section class="login__panel">
      <form v-if="!isRegister" class="login__card" novalidate @submit.prevent="submit">
        <header class="login__card-head">
          <h2>登录</h2>
          <p>使用工厂账号进入生产协同台</p>
        </header>

        <p v-if="regNotice" class="login__notice" role="status">{{ regNotice }}</p>
        <p v-if="error" class="login__error" role="alert" data-testid="login-error">{{ error }}</p>

        <label class="login__field">
          <span class="login__label">租户号</span>
          <input
            v-model.trim="form.tenantCode"
            class="login__input"
            type="text"
            autocomplete="organization"
            placeholder="例如 F001"
            data-testid="login-tenant"
          />
        </label>

        <label class="login__field">
          <span class="login__label">账号</span>
          <input
            ref="accountInput"
            v-model.trim="form.account"
            class="login__input"
            type="text"
            autocomplete="username"
            placeholder="请输入账号"
            data-testid="login-account"
          />
        </label>

        <label class="login__field">
          <span class="login__label">密码</span>
          <span class="login__password">
            <input
              ref="passwordInput"
              v-model="form.password"
              class="login__input"
              :type="showPassword ? 'text' : 'password'"
              autocomplete="current-password"
              placeholder="请输入密码"
              data-testid="login-password"
            />
            <button
              class="login__eye"
              type="button"
              :aria-label="showPassword ? '隐藏密码' : '显示密码'"
              @click="showPassword = !showPassword"
            >
              {{ showPassword ? '隐藏' : '显示' }}
            </button>
          </span>
        </label>

        <button class="login__submit" type="submit" :disabled="!canSubmit" data-testid="login-submit">
          {{ loading ? '正在登录…' : '登录' }}
        </button>

        <div class="login__demo">
          <p class="login__demo-title">演示角色（点击填充）</p>
          <div class="login__demo-grid">
            <button
              v-for="item in demoAccounts"
              :key="item.account"
              class="login__demo-item"
              type="button"
              :class="{ 'is-active': form.account === item.account }"
              @click="fillDemo(item)"
            >
              <strong>{{ item.name }}</strong>
              <span>{{ item.scope }}</span>
            </button>
          </div>
        </div>

        <p class="login__hint">
          演示租户 <b>{{ form.tenantCode || 'F001' }}</b>，管理员账号
          <b>admin / Admin@123</b>；其余角色口令均为 <b>Aa123456</b>。
        </p>

        <p class="login__switch">
          还没有工厂账号？
          <button type="button" class="login__link" data-test="to-register" @click="toRegister">
            免费开户
          </button>
        </p>
      </form>

      <form v-else class="login__card" novalidate @submit.prevent="submitRegister">
        <header class="login__card-head">
          <h2>{{ isJoin ? '加入工厂' : '免费开户' }}</h2>
          <p>
            {{
              isJoin
                ? '输入管理员给你的工厂编码，开通一个车间工人账号'
                : '建一座属于你的工厂，含试用期与开箱即用的基础资料'
            }}
          </p>
        </header>

        <div class="login__seg" role="tablist">
          <button
            type="button"
            role="tab"
            :class="{ 'is-active': !isJoin }"
            :aria-selected="!isJoin"
            data-test="seg-new"
            @click="setJoin(false)"
          >
            新建工厂
          </button>
          <button
            type="button"
            role="tab"
            :class="{ 'is-active': isJoin }"
            :aria-selected="isJoin"
            data-test="seg-join"
            @click="setJoin(true)"
          >
            加入已有工厂
          </button>
        </div>

        <p v-if="regNotice" class="login__notice" role="status">{{ regNotice }}</p>
        <p v-if="regError" class="login__error" role="alert">{{ regError }}</p>

        <template v-if="!isJoin">
          <label class="login__field">
            <span class="login__label">工厂名称</span>
            <input
              v-model.trim="reg.tenantName"
              class="login__input"
              type="text"
              data-test="reg-tenant-name"
              placeholder="例如 星辰精密制造"
            />
          </label>

          <div class="login__row">
            <label class="login__field">
              <span class="login__label">行业</span>
              <select v-model="reg.industry" class="login__input login__select">
                <option v-for="item in industries" :key="item" :value="item">{{ item }}</option>
              </select>
            </label>
            <label class="login__field">
              <span class="login__label">租户号（可空）</span>
              <input
                v-model.trim="reg.tenantCode"
                class="login__input"
                type="text"
                placeholder="留空自动生成"
              />
            </label>
          </div>
        </template>

        <label v-else class="login__field">
          <span class="login__label">工厂编码</span>
          <input
            v-model.trim="reg.tenantCode"
            class="login__input"
            type="text"
            data-test="reg-tenant-code"
            placeholder="向管理员索取，演示环境为 F001"
          />
        </label>

        <label class="login__field">
          <span class="login__label">{{ isJoin ? '姓名' : '管理员姓名' }}</span>
          <input
            v-model.trim="reg.name"
            class="login__input"
            type="text"
            data-test="reg-name"
            placeholder="请输入真实姓名"
          />
        </label>

        <div class="login__row">
          <label class="login__field">
            <span class="login__label">账号</span>
            <input
              v-model.trim="reg.account"
              class="login__input"
              type="text"
              autocomplete="username"
              data-test="reg-account"
              placeholder="字母数字，3~50 位"
            />
          </label>
          <label class="login__field">
            <span class="login__label">密码</span>
            <input
              v-model="reg.password"
              class="login__input"
              :type="showPassword ? 'text' : 'password'"
              autocomplete="new-password"
              data-test="reg-password"
              placeholder="8~20 位，字母+数字"
            />
          </label>
        </div>

        <label class="login__field">
          <span class="login__label">确认密码</span>
          <input
            v-model="reg.confirm"
            class="login__input"
            :type="showPassword ? 'text' : 'password'"
            autocomplete="new-password"
            data-test="reg-confirm"
            placeholder="再输入一次密码"
          />
        </label>

        <button class="login__submit" type="submit" :disabled="!canRegister">
          {{ regLoading ? '正在提交…' : isJoin ? '创建员工账号' : '开户并进入系统' }}
        </button>

        <p class="login__switch">
          已有账号？
          <button type="button" class="login__link" data-test="to-login" @click="toLogin">
            返回登录
          </button>
        </p>
      </form>
    </section>
  </div>
</template>

<style scoped>
.login {
  position: relative;
  min-height: 100vh;
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr);
  background: radial-gradient(120% 120% at 12% 10%, #2A1608 0%, #140C06 48%, #080503 100%);
  color: #F3EDE8;
  /* 开户表单比登录表单高，窄屏下允许纵向滚动，否则会被裁掉 */
  overflow-x: hidden;
  overflow-y: auto;
}

.login__glow {
  position: absolute;
  border-radius: 50%;
  filter: blur(90px);
  pointer-events: none;
}

.login__glow--a {
  width: 520px;
  height: 520px;
  top: -180px;
  left: -140px;
  background: rgba(242, 104, 31, 0.28);
}

.login__glow--b {
  width: 460px;
  height: 460px;
  right: -160px;
  bottom: -200px;
  background: rgba(0, 134, 255, 0.16);
}

/* ------------------------------------------------------------- 左：介绍 */
.login__intro {
  position: relative;
  z-index: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: var(--sp-8);
  padding: 64px clamp(32px, 6vw, 96px);
}

.login__brand {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
}

.login__logo {
  width: 52px;
  height: 52px;
  border-radius: 14px;
  display: grid;
  place-items: center;
  font-size: 24px;
  font-weight: 700;
  color: #2B1405;
  background: linear-gradient(135deg, #FA8C4B, #F2681F);
  box-shadow: 0 12px 30px rgba(242, 104, 31, 0.32);
}

.login__title {
  margin: 0;
  font-size: clamp(22px, 2.4vw, 30px);
  letter-spacing: 0.5px;
}

.login__tagline {
  margin: 6px 0 0;
  font-size: 14px;
  color: rgba(232, 242, 238, 0.62);
}

.login__points {
  display: flex;
  flex-direction: column;
  gap: var(--sp-5);
  margin: 0;
  padding: 0;
  list-style: none;
}

.login__points li {
  position: relative;
  padding-left: 22px;
}

.login__points li::before {
  content: '';
  position: absolute;
  left: 0;
  top: 8px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--brand-500);
  box-shadow: 0 0 0 4px rgba(242, 104, 31, 0.16);
}

.login__points strong {
  display: block;
  font-size: 15px;
  font-weight: 600;
}

.login__points span {
  display: block;
  margin-top: 4px;
  font-size: 13px;
  line-height: 1.7;
  color: rgba(232, 242, 238, 0.58);
}

.login__version {
  margin: 0;
  font-size: 12px;
  letter-spacing: 1px;
  color: rgba(232, 242, 238, 0.38);
}

/* --------------------------------------------------------------- 右：表单 */
.login__panel {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px clamp(20px, 4vw, 64px);
}

.login__card {
  width: 100%;
  max-width: 420px;
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  padding: 36px 32px 28px;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.97);
  color: var(--text-1);
  box-shadow: 0 24px 70px rgba(0, 0, 0, 0.45);
}

.login__card-head h2 {
  margin: 0;
  font-size: 22px;
}

.login__card-head p {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--text-3);
}

.login__error {
  margin: 0;
  padding: 10px 12px;
  border-radius: 8px;
  font-size: 13px;
  color: var(--danger);
  background: var(--danger-soft);
  border: 1px solid rgba(255, 45, 45, 0.24);
}

.login__notice {
  margin: 0;
  padding: 10px 12px;
  border-radius: 8px;
  font-size: 13px;
  color: var(--brand-ink);
  background: var(--brand-50);
  border: 1px solid rgba(242, 104, 31, 0.24);
}

/* 登录 / 开户 底部切换链接 */
.login__switch {
  margin: 0;
  font-size: 13px;
  color: var(--text-3);
  text-align: center;
}

.login__link {
  padding: 0;
  border: none;
  background: transparent;
  font-size: 13px;
  font-weight: 600;
  color: var(--brand-ink);
  cursor: pointer;
}

.login__link:hover {
  text-decoration: underline;
}

/* 注册模式的「新建工厂 / 加入已有工厂」分段控件 */
.login__seg {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px;
  padding: 4px;
  border-radius: 10px;
  background: var(--fill-2);
}

.login__seg button {
  height: 34px;
  border: none;
  border-radius: 8px;
  background: transparent;
  font-size: 13px;
  color: var(--text-2);
  cursor: pointer;
  transition: background 0.16s ease, color 0.16s ease, box-shadow 0.16s ease;
}

.login__seg button.is-active {
  background: #fff;
  color: var(--brand-ink);
  font-weight: 600;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.12);
}

/* 一行两列（行业+租户号、账号+密码） */
.login__row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-3);
}

.login__select {
  appearance: none;
  padding-right: 28px;
  background-image: linear-gradient(45deg, transparent 50%, var(--text-3) 50%),
    linear-gradient(135deg, var(--text-3) 50%, transparent 50%);
  background-position: calc(100% - 16px) 18px, calc(100% - 11px) 18px;
  background-size: 5px 5px, 5px 5px;
  background-repeat: no-repeat;
}

.login__field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.login__label {
  font-size: 13px;
  color: var(--text-2);
}

.login__input {
  width: 100%;
  height: 42px;
  padding: 0 12px;
  border-radius: 8px;
  border: 1px solid var(--border-control);
  background: #fff;
  font-size: 14px;
  color: var(--text-1);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.login__input:focus {
  outline: none;
  border-color: var(--brand-500);
  box-shadow: 0 0 0 3px rgba(242, 104, 31, 0.16);
}

.login__password {
  position: relative;
  display: block;
}

.login__password .login__input {
  padding-right: 62px;
}

.login__eye {
  position: absolute;
  right: 6px;
  top: 50%;
  transform: translateY(-50%);
  height: 30px;
  padding: 0 8px;
  border: none;
  border-radius: 6px;
  background: transparent;
  font-size: 12px;
  color: var(--brand-ink);
  cursor: pointer;
}

.login__eye:hover {
  background: var(--brand-50);
}

.login__submit {
  height: 44px;
  margin-top: 4px;
  border: none;
  border-radius: 10px;
  background: linear-gradient(135deg, #F2681F, #D9540F);
  color: #fff;
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 2px;
  cursor: pointer;
  transition: transform 0.12s ease, box-shadow 0.16s ease, opacity 0.16s ease;
  box-shadow: 0 10px 24px rgba(242, 104, 31, 0.28);
}

.login__submit:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow: 0 14px 28px rgba(242, 104, 31, 0.34);
}

.login__submit:disabled {
  opacity: 0.55;
  cursor: not-allowed;
  box-shadow: none;
}

.login__demo {
  margin-top: 6px;
  padding-top: var(--sp-4);
  border-top: 1px dashed var(--line-strong);
}

.login__demo-title {
  margin: 0 0 10px;
  font-size: 12px;
  color: var(--text-3);
}

.login__demo-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.login__demo-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--line-strong);
  background: var(--fill-2);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.16s ease, background 0.16s ease;
}

.login__demo-item strong {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-1);
}

.login__demo-item span {
  font-size: 11px;
  color: var(--text-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.login__demo-item:hover {
  border-color: var(--brand-500);
  background: var(--brand-50);
}

.login__demo-item.is-active {
  border-color: var(--brand-500);
  background: var(--brand-50);
  box-shadow: 0 0 0 2px rgba(242, 104, 31, 0.12);
}

.login__hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
  color: var(--text-3);
}

.login__hint b {
  color: var(--text-2);
  font-weight: 600;
}

@media (max-width: 1024px) {
  .login {
    grid-template-columns: minmax(0, 1fr);
  }

  .login__intro {
    display: none;
  }
}

@media (max-width: 480px) {
  .login__card {
    padding: 26px 20px 22px;
  }

  .login__row {
    grid-template-columns: minmax(0, 1fr);
  }

  .login__demo-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
