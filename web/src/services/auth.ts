/**
 * 演示环境自动登录：CFG 配置页需要 `config:*` 权限，
 * 后端登录返回的 `accessToken` 存 sessionStorage，刷新页面后仍可用。
 *
 * 生产环境接入正式登录页时，只需替换 `credentials()` 与 `ensureLogin()`，
 * 其余模块无需改动。
 */

import { ApiError, getAccessToken, request, setAccessToken, setAuthBootstrap, setReauthHook } from './http'
import { applySession, clearSession } from '../stores/session'
import { resetAccountState, setAccountState } from '../stores/account'
import type { AccountState } from '../stores/account'

interface LoginUser {
  id?: number
  account?: string
  name?: string
  roleCode?: string
  /** 多个角色时后端下发数组（`_user_profile.roleCodes`） */
  roleCodes?: string[]
  identity?: string
  employeeId?: number | null
  employeeNo?: string | null
  deptId?: number | null
  teamId?: number | null
  isAdmin?: boolean
  dataScope?: Record<string, unknown>
  /** 账号有效期状态（后端 `_user_profile` 下发） */
  accountState?: AccountState
  /** 所属工厂编码 / 名称（后端 `_with_tenant` 补齐，任何角色都能拿到） */
  tenantCode?: string
  tenantName?: string
}

export interface LoginResult {
  accessToken: string
  refreshToken?: string
  expiresIn?: number
  user?: LoginUser
  permissions?: string[]
  fieldPermissions?: Record<string, string[]>
  dataScope?: Record<string, unknown>
}

const DEV_TENANT = import.meta.env.VITE_DEMO_TENANT ?? 'F001'
const DEV_ACCOUNT = import.meta.env.VITE_DEMO_ACCOUNT ?? 'admin'
const DEV_PASSWORD = import.meta.env.VITE_DEMO_PASSWORD ?? 'Admin@123'

/** 刷新令牌放在 localStorage：accessToken 只活一个 session，刷新令牌要跨标签页 */
const REFRESH_KEY = 'cfg.auth.refresh'
const TENANT_KEY = 'cfg.demo.tenant'

export interface LoginInput {
  account: string
  password: string
  tenantCode?: string
}

let currentUser: LoginUser | null = null
let pending: Promise<void> | null = null

export function currentLoginUser(): LoginUser | null {
  return currentUser
}

function readLocal(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeLocal(key: string, value: string | null): void {
  try {
    if (value === null) window.localStorage.removeItem(key)
    else window.localStorage.setItem(key, value)
  } catch {
    // 无痕模式 / 配额不足：令牌只保留在内存里，刷新页面即需重新登录。
  }
}

/** 当前默认租户号（登录页可覆盖）。 */
export function tenantCode(): string {
  return readLocal(TENANT_KEY) ?? DEV_TENANT
}

function setRefreshToken(token: string | null | undefined): void {
  writeLocal(REFRESH_KEY, token ? String(token) : null)
}

/** 是否还留着可用的刷新令牌（登录页用它决定要不要自动续期）。 */
export function hasSession(): boolean {
  return Boolean(getAccessToken() || readLocal(REFRESH_KEY))
}

/** 把登录响应落地：令牌 + 会话（角色 / 权限 / 数据范围）。 */
function applyLogin(result: LoginResult): void {
  if (!result?.accessToken) throw new ApiError(40101, '登录失败：未返回访问令牌', null)
  setAccessToken(result.accessToken)
  setRefreshToken(result.refreshToken)
  currentUser = result.user ?? null
  applySession({
    user: result.user ?? null,
    permissions: result.permissions ?? [],
    fieldPermissions: result.fieldPermissions ?? {},
    dataScope: result.dataScope ?? result.user?.dataScope ?? {},
  })
  // 登录响应带着有效期状态：外壳横幅与 40201 拦截都读这里
  setAccountState(result.user?.accountState)
}

function credentials(): Record<string, unknown> | null {
  // 开发环境用固定的演示账号自动登录，保证 `npm run dev` 打开即用；
  // 生产构建下没有内置口令，只能走 SH-01 登录页或刷新令牌。
  const account = import.meta.env.DEV ? (readLocal('cfg.demo.account') ?? DEV_ACCOUNT) : null
  const password = import.meta.env.DEV ? (readLocal('cfg.demo.password') ?? DEV_PASSWORD) : null
  if (!account || !password) return null
  return { tenantCode: tenantCode(), account, password }
}

/** 用刷新令牌续期，避免用户每次刷新页面都要重新输密码。 */
async function doRefresh(): Promise<void> {
  const token = readLocal(REFRESH_KEY)
  if (!token) throw new ApiError(40101, '未登录，请先登录后再访问', null)
  const result = await request<LoginResult>('POST', '/auth/refresh', {
    body: { refreshToken: token },
    retryOnAuth: false,
  })
  applyLogin(result)
}

async function doLogin(): Promise<void> {
  const payload = credentials()
  if (!payload) {
    await doRefresh()
    return
  }
  const result = await request<LoginResult>('POST', '/auth/login', { body: payload, retryOnAuth: false })
  applyLogin(result)
}

/**
 * 账号密码登录（SH-01 登录页调用）。
 *
 * 成功后顺带记住租户号；开发环境还会记住账号口令，让热更新后的自动登录仍然可用。
 */
export async function loginWithPassword(input: LoginInput): Promise<LoginResult> {
  const body = {
    tenantCode: (input.tenantCode ?? '').trim() || tenantCode(),
    account: input.account.trim(),
    password: input.password,
  }
  const result = await request<LoginResult>('POST', '/auth/login', { body, retryOnAuth: false })
  applyLogin(result)
  writeLocal(TENANT_KEY, body.tenantCode)
  if (import.meta.env.DEV) {
    writeLocal('cfg.demo.account', body.account)
    writeLocal('cfg.demo.password', body.password)
  }
  return result
}

/** 自助开户入参（后端 `POST /tenants/register`）。 */
export interface RegisterTenantInput {
  /** 工厂名称，必填 */
  tenantName: string
  /** 行业，选填，落库到 `tenant.industry` */
  industry?: string
  /** 租户号，留空由后端按 `F###` 规则生成 */
  tenantCode?: string
  /** 管理员姓名，必填 */
  name: string
  account: string
  password: string
}

export interface RegisterTenantResult extends LoginResult {
  tenant?: {
    id?: number
    code?: string
    name?: string
    industry?: string
    status?: string
    trialDays?: number
    expireAt?: string
  }
  registered?: Record<string, unknown>
}

/**
 * 免费开户（SH-01 注册模式调用）。
 *
 * 后端在同一个事务里建好工厂、部门、角色权限、试用订阅、能力开关、通知与基础资料，
 * 并**直接下发可用会话**，所以开户成功后不需要再登录一次；
 * 同时把新工厂的租户号记进 localStorage，退出后回到登录页时租户号已经填好。
 */
export async function registerTenant(
  input: RegisterTenantInput,
): Promise<RegisterTenantResult> {
  const body = {
    tenantName: input.tenantName.trim(),
    industry: (input.industry ?? '').trim() || undefined,
    tenantCode: (input.tenantCode ?? '').trim().toUpperCase() || undefined,
    // `adminName` / `contactName` 是后端的规范键；`name` 一并带上，方便旧版本后端
    // 至少能识别出姓名，不至于把用户填的真名丢成默认值。
    adminName: input.name.trim(),
    contactName: input.name.trim(),
    name: input.name.trim(),
    account: input.account.trim(),
    password: input.password,
  }
  const result = await request<RegisterTenantResult>('POST', '/tenants/register', {
    body,
    retryOnAuth: false,
  })
  applyLogin(result)
  const code = result.tenant?.code ?? body.tenantCode
  if (code) writeLocal(TENANT_KEY, code)
  return result
}

/** 员工自助注册入参（后端 `POST /auth/register`，加入已有工厂）。 */
export interface RegisterUserInput {
  tenantCode: string
  account: string
  name: string
  password: string
  deptId?: number
}

export interface RegisterUserResult {
  user?: { id?: number; account?: string; name?: string }
  roleCode?: string
  tenantCode?: string
  expireAt?: string
}

/**
 * 员工自助注册：只开账号、不发令牌（固定发 `R3` 车间工人角色），
 * 因此调用方拿到返回后要引导用户回到登录态重新登录一次。
 */
export async function registerUser(input: RegisterUserInput): Promise<RegisterUserResult> {
  const body = {
    tenantCode: input.tenantCode.trim().toUpperCase(),
    account: input.account.trim(),
    name: input.name.trim(),
    password: input.password,
    deptId: input.deptId,
  }
  return request<RegisterUserResult>('POST', '/auth/register', { body, retryOnAuth: false })
}

/** 确保已登录（幂等，并发安全）。 */
export async function ensureLogin(): Promise<void> {
  if (getAccessToken()) return
  if (!pending) {
    pending = doLogin().finally(() => {
      pending = null
    })
  }
  await pending
}

export function logout(): void {
  setAccessToken(null)
  setRefreshToken(null)
  currentUser = null
  clearSession()
  resetAccountState()
  // 开发环境把记住的演示账号清成空串（而不是删掉键），否则 `?? DEV_ACCOUNT`
  // 会回落成内置账号，下一次 ensureLogin() 又静悄悄把用户登回去。
  writeLocal('cfg.demo.account', '')
  writeLocal('cfg.demo.password', '')
}

setReauthHook(async () => {
  try {
    await doLogin()
    return true
  } catch {
    return false
  }
})

setAuthBootstrap(ensureLogin)
