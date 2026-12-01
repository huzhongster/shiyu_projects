/**
 * 系统配置（`/api/v1/*` system 模块）的类型化封装。
 *
 * 字段名与后端响应严格一致；后端不可达时回落到 `sysMock.ts` 的演示数据，
 * 写操作同样落到内存演示库，保证离线也能点通。
 */

import { PRODUCT_NAME } from '@/app/brand'
import { http } from './http'
import type { AccountState } from '@/stores/account'
import {
  mockDeptTree,
  mockFeatureToggle,
  mockGet,
  mockInitSteps,
  mockList,
  mockNotificationSetting,
  mockRemove,
  mockSave,
  mockTenant,
} from './sysMock'
import type { MockResource } from './sysMock'
import { withFallback } from './resilient'

export type Query = Record<string, unknown>

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export interface AuditFields {
  id: number
  tenantId?: number
  status?: string
  createdAt?: string
  updatedAt?: string
  version?: number
  remark?: string | null
}

/* ------------------------------------------------------------------ 工厂 / 订阅 */
export interface Subscription {
  id: number
  tenantId: number
  planCode: string
  status: string
  startDate: string
  endDate: string
  createdAt?: string
  updatedAt?: string
}

export interface TenantFeature {
  id: number
  tenantId: number
  featureCode: string
  /** 后端下发的功能中文名（`/tenant/features` 才有） */
  name?: string
  enabled: boolean
  quota: number | null
  used: number
  expireAt: string | null
  configured?: boolean
  createdAt?: string
  updatedAt?: string
}

export interface TenantOverview {
  id: number
  code: string
  name: string
  industry: string | null
  contactName: string | null
  contactPhone: string | null
  timezone: string | null
  status: string
  remark: string | null
  createdAt?: string
  updatedAt?: string
  subscription: Subscription | null
  remainingDays: number
  features: TenantFeature[]
}

/* ------------------------------------------------------------------ 部门 / 班组 */
export interface Dept extends AuditFields {
  parentId: number | null
  code: string
  name: string
  level?: number
  levelPath?: string
  leaderUserId: number | null
  sortNo?: number
  children?: Dept[]
}

export interface Team extends AuditFields {
  code: string
  name: string
  deptId: number | null
  leaderEmployeeId: number | null
}

/* ------------------------------------------------------------------ 用户 / 角色 */
export interface SysUser extends AuditFields {
  account: string
  name: string
  phone: string | null
  email: string | null
  identity: string
  employeeNo: string | null
  employeeId: number | null
  deptId: number | null
  teamId: number | null
  loginScope: string
  defaultDevice: string
  failedCount?: number
  lockedUntil?: string | null
  lastLoginAt?: string | null
  lastLoginIp?: string | null
  pwdUpdatedAt?: string | null
  /** 账号失效时间；`null` = 永久有效 */
  expireAt?: string | null
  expireSetBy?: number | null
  expireSetAt?: string | null
  /** 后端下发的有效期状态（含文案，前端不再重复拼） */
  accountState?: AccountState
  roleIds?: number[]
}

export interface Role extends AuditFields {
  code: string
  name: string
  isBuiltin: boolean
  isAdmin: boolean
  defaultDevice: string
  dataScope: { type: string; deptIds?: number[] } | null
  sortNo?: number
  permissions?: string[]
  fieldPermissions?: FieldPermission[]
}

export interface FieldPermission {
  entity: string
  field: string
  access: string
}

export interface PermissionAction {
  action: string
  code: string
}

export interface PermissionModule {
  module: string
  name: string
  actions: PermissionAction[]
}

/* ------------------------------------------------------------------ 日志 */
export interface AuditLog {
  id: number
  tenantId?: number
  userId: number | null
  userName: string | null
  module: string
  action: string
  entity: string | null
  entityId: number | null
  summary: string | null
  payload: unknown
  ip: string | null
  traceId: string | null
  result: string
  createdAt: string
  updatedAt?: string
}

export interface LoginLog {
  id: number
  tenantId?: number
  userId: number | null
  account: string | null
  action: string
  success: number | boolean
  reason: string | null
  ip: string | null
  userAgent: string | null
  device: string | null
  createdAt: string
  updatedAt?: string
}

/* ------------------------------------------------------------------ 通知 / IP */
export interface NotificationRule extends AuditFields {
  code: string
  name: string
  event: string
  channel: string
  receivers: { roles?: (string | number)[]; users?: number[] } | null
  template: string | null
  enabled: boolean
}

/** 通知通道接入配置（企业微信应用 / 短信服务商 / SMTP 邮件 / 站内信策略）。 */
export interface NotificationChannel extends AuditFields {
  code: string
  name: string
  enabled: boolean
  provider: string | null
  config: Record<string, string>
  required: string[]
  configured: boolean
}

/** 外部通道发送测试的结果。 */
export interface ChannelTestResult {
  code: string
  status: string
  httpStatus?: number | null
  error?: string | null
  message?: string | null
}

/** 一条外部通道投递记录（企业微信 / 短信 / 邮件）。 */
export interface NotificationDelivery {
  id: number
  channel: string
  event: string
  eventName: string
  title: string
  target: string | null
  status: string
  httpStatus: number | null
  error: string | null
  attempts: number
  bizType: string | null
  bizId: number | null
  createdAt: string
}

/** 通知发送的全局设置（免打扰）。 */
export interface NotificationSetting {
  enabled: boolean
  startTime: string
  endTime: string
  channels: string[]
  remark?: string | null
}

export interface IpRule extends AuditFields {  name: string
  ruleType: string
  cidrs: string[] | null
  scope: string
  enabled: boolean
}

export interface UserIpPolicy extends AuditFields {
  userId: number
  ipRuleId: number | null
  bindIps: string[] | null
  enabled: boolean
}

export interface Notification {
  id: number
  category: string
  title: string
  content: string | null
  level: string
  bizType: string | null
  bizId: number | null
  link: string | null
  isRead: number | boolean
  readAt: string | null
  createdAt: string
}

/* ------------------------------------------------------------------ 初始化向导 */
export interface InitStep {
  key: string
  title: string
  desc: string
  done: boolean
  doneCount: number
  totalCount: number
  link: string
}

export interface InitStatus {
  steps: InitStep[]
  doneCount: number
  totalCount: number
  percent: number
}

type Payload = Record<string, unknown>

/* ------------------------------------------------------------------ 通用封装 */
const RESOURCES: Record<string, MockResource> = {
  depts: 'depts',
  teams: 'teams',
  users: 'users',
  roles: 'roles',
  'audit-logs': 'auditLogs',
  'login-logs': 'loginLogs',
  'notification-rules': 'notificationRules',
  'ip-rules': 'ipRules',
  'user-ip-policies': 'userIpPolicies',
  notifications: 'notifications',
}

function resourceOf(path: string): MockResource {
  const key = path.replace(/^\//, '').split('?')[0] ?? ''
  return RESOURCES[key] ?? 'users'
}

function paged<T>(path: string) {
  return (query: Query = {}): Promise<PageData<T>> =>
    withFallback(
      () => http.get<PageData<T>>(path, { query: { page: 1, pageSize: 200, ...query } }),
      () => {
        const rows = mockList(resourceOf(path), query) as unknown as T[]
        return { list: rows, total: rows.length, page: 1, pageSize: rows.length, totalPages: 1 }
      },
    )
}

function create<T>(path: string) {
  return (payload: Payload): Promise<T> =>
    withFallback(
      () => http.post<T>(path, payload),
      () => mockSave(resourceOf(path), payload) as unknown as T,
    )
}

function update<T>(path: string) {
  return (id: number, payload: Payload): Promise<T> =>
    withFallback(
      () => http.put<T>(`${path}/${id}`, payload),
      () => mockSave(resourceOf(path), { ...payload, id }) as unknown as T,
    )
}

function remove(path: string) {
  return (id: number): Promise<void> =>
    withFallback(
      async () => {
        await http.delete<unknown>(`${path}/${id}`)
      },
      () => {
        mockRemove(resourceOf(path), id)
      },
    )
}

function detail<T>(path: string) {
  return (id: number): Promise<T> =>
    withFallback(
      () => http.get<T>(`${path}/${id}`),
      () => (mockGet(resourceOf(path), id) ?? {}) as unknown as T,
    )
}

/* ------------------------------------------------------------------ 工厂信息 */
export const tenantApi = {
  overview: (): Promise<TenantOverview> =>
    withFallback(
      () => http.get<TenantOverview>('/tenant'),
      () => ({ ...mockTenant, features: mockList('features') }) as unknown as TenantOverview,
    ),
  update: (payload: Payload): Promise<TenantOverview> =>
    withFallback(
      () => http.put<TenantOverview>('/tenant', payload),
      () => mockSave('tenant', payload) as unknown as TenantOverview,
    ),
  features: (): Promise<{ list: TenantFeature[]; total: number }> =>
    withFallback(
      () => http.get<{ list: TenantFeature[]; total: number }>('/tenant/features'),
      () => {
        const rows = mockList('features') as unknown as TenantFeature[]
        return { list: rows, total: rows.length }
      },
    ),
  setFeature: (featureCode: string, payload: Payload): Promise<TenantFeature> =>
    withFallback(
      () => http.put<TenantFeature>(`/tenant/features/${featureCode}`, payload),
      () => mockFeatureToggle(featureCode, payload) as unknown as TenantFeature,
    ),
}

/* ------------------------------------------------------------------ 部门 / 班组 */
export const deptsApi = {
  list: paged<Dept>('/depts'),
  tree: (): Promise<Dept[]> =>
    withFallback(
      () => http.get<Dept[]>('/depts/tree'),
      () => mockDeptTree() as unknown as Dept[],
    ),
  detail: detail<Dept>('/depts'),
  create: create<Dept>('/depts'),
  update: update<Dept>('/depts'),
  remove: remove('/depts'),
}

export const teamsApi = {
  list: paged<Team>('/teams'),
  detail: detail<Team>('/teams'),
  create: create<Team>('/teams'),
  update: update<Team>('/teams'),
  remove: remove('/teams'),
}

/* ------------------------------------------------------------------ 用户 */
export const usersApi = {
  list: paged<SysUser>('/users'),
  detail: detail<SysUser>('/users'),
  create: create<SysUser>('/users'),
  update: update<SysUser>('/users'),
  remove: remove('/users'),
  assignRoles: (id: number, roleIds: number[]): Promise<unknown> =>
    withFallback(
      () => http.put<unknown>(`/users/${id}/roles`, { roleIds }),
      () => mockSave('users', { id, roleIds }),
    ),
  setStatus: (id: number, status: string): Promise<unknown> =>
    withFallback(
      () => http.put<unknown>(`/users/${id}/status`, { status }),
      () => mockSave('users', { id, status }),
    ),
  /** 设置失效日期（`expireAt: null` = 恢复永久有效） */
  setExpire: (id: number, expireAt: string | null, reason?: string): Promise<unknown> =>
    withFallback(
      () => http.put<unknown>(`/users/${id}/expire`, { expireAt, reason }),
      () => mockSave('users', { id, expireAt }),
    ),
  /** 续费：顺延 `days` 天，或直接指定 `expireAt` */
  renew: (
    id: number,
    payload: { days?: number; expireAt?: string | null; reason?: string },
  ): Promise<unknown> =>
    withFallback(
      () => http.post<unknown>(`/users/${id}/renew`, payload),
      () => mockSave('users', { id, ...payload }),
    ),
  /** 批量设置 / 顺延：`mode` 为 `SET`（覆盖）或 `EXTEND`（顺延） */
  batchExpire: (payload: {
    userIds: number[]
    mode?: 'SET' | 'EXTEND'
    expireAt?: string | null
    days?: number
    reason?: string
  }): Promise<{ updated: number; userIds: number[]; errors: unknown[] }> =>
    withFallback(
      () => http.post<{ updated: number; userIds: number[]; errors: unknown[] }>(
        '/users/batch-expire',
        payload,
      ),
      () => ({ updated: payload.userIds.length, userIds: payload.userIds, errors: [] }),
    ),
}

/* ------------------------------------------------------------------ 角色 */
export const rolesApi = {
  list: paged<Role>('/roles'),
  detail: detail<Role>('/roles'),
  create: create<Role>('/roles'),
  update: update<Role>('/roles'),
  remove: remove('/roles'),
  catalog: (): Promise<PermissionModule[]> =>
    withFallback(
      () => http.get<PermissionModule[]>('/roles/permission-catalog'),
      () => [],
    ),
  setPermissions: (id: number, codes: string[]): Promise<{ codes: string[] }> =>
    withFallback(
      () => http.put<{ codes: string[] }>(`/roles/${id}/permissions`, { codes }),
      () => ({ codes }),
    ),
  setFieldPermissions: (id: number, items: FieldPermission[]): Promise<unknown> =>
    withFallback(
      () => http.put<unknown>(`/roles/${id}/field-permissions`, { fieldPermissions: items }),
      () => ({ success: true }),
    ),
}

/* ------------------------------------------------------------------ 日志 */
export const auditLogsApi = {
  list: paged<AuditLog>('/audit-logs'),
  loginLogs: paged<LoginLog>('/login-logs'),
}

/* ------------------------------------------------------------------ 通知规则 / 站内信 */
export const notificationRulesApi = {
  list: paged<NotificationRule>('/notification-rules'),
  create: create<NotificationRule>('/notification-rules'),
  update: update<NotificationRule>('/notification-rules'),
  remove: remove('/notification-rules'),
}

export const notificationsApi = {
  list: paged<Notification>('/notifications'),
  unreadCount: async (): Promise<{ count: number }> => {
    const res = await withFallback(
      () => http.get<{ unread?: number; count?: number }>('/notifications/unread-count'),
      () => ({ count: mockList('notifications').filter((row) => !row.isRead).length }),
    )
    return { count: res.unread ?? res.count ?? 0 }
  },
  markRead: (ids: number[]): Promise<unknown> =>
    withFallback(
      () => http.put<unknown>('/notifications/read', { ids }),
      () => {
        ids.forEach((id) => mockSave('notifications', { id, isRead: 1 }))
        return { success: true }
      },
    ),
}

/* ------------------------------------------------------------------ 通知通道配置 */
const SECRET_MASK = '******'

/** 通道配置项（前端定义的表单字段，key 与后端 `config` 一致）。 */
export interface ChannelField {
  key: string
  label: string
  placeholder?: string
  hint?: string
  secret?: boolean
  options?: { label: string; value: string }[]
}

/** 每个通道的接入表单字段。 */
export const CHANNEL_FIELDS: Record<string, ChannelField[]> = {
  INBOX: [
    { key: 'retentionDays', label: '消息保留天数', placeholder: '90', hint: '超期站内信自动清理' },
  ],
  WECHAT: [
    {
      key: 'mode',
      label: '接入方式',
      placeholder: 'ROBOT',
      hint: '群机器人 Webhook 最省事（推荐）；自建应用需要企业 ID + AgentId + Secret',
      options: [
        { label: '群机器人（Webhook）', value: 'ROBOT' },
        { label: '自建应用', value: 'APP' },
      ],
    },
    {
      key: 'webhookUrl',
      label: '群机器人 Webhook',
      placeholder: 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…',
      hint: '企业微信群 → 添加群机器人 → 复制 Webhook 地址',
    },
    { key: 'corpId', label: '企业 ID（CorpId）', placeholder: 'ww1234567890abcdef', hint: '企业微信后台 → 我的企业 → 企业 ID' },
    { key: 'agentId', label: '应用 AgentId', placeholder: '1000002', hint: '自建应用的 AgentId' },
    { key: 'secret', label: '应用 Secret', placeholder: '未配置时请填写', secret: true, hint: '仅首次填写，保存后不再回显' },
    { key: 'agentName', label: '应用名称', placeholder: PRODUCT_NAME },
  ],
  SMS: [
    { key: 'provider', label: '短信服务商', placeholder: '阿里云短信' },
    { key: 'accessKeyId', label: 'AccessKeyId', placeholder: 'LTAI5t******' },
    { key: 'accessKeySecret', label: 'AccessKeySecret', placeholder: '未配置时请填写', secret: true },
    { key: 'signName', label: '短信签名', placeholder: '草莓工业' },
    { key: 'templateCode', label: '模板 Code', placeholder: 'SMS_2024001' },
  ],
  EMAIL: [
    { key: 'smtpHost', label: 'SMTP 服务器', placeholder: 'smtp.exmail.qq.com' },
    { key: 'smtpPort', label: '端口', placeholder: '465' },
    { key: 'fromAddr', label: '发件人地址', placeholder: 'mes@example.com' },
    { key: 'username', label: '登录账号', placeholder: 'mes@example.com' },
    { key: 'password', label: '登录密码 / 授权码', placeholder: '未配置时请填写', secret: true },
    { key: 'ssl', label: '使用 SSL', placeholder: 'true', options: [{ label: '启用', value: 'true' }, { label: '关闭', value: 'false' }] },
    { key: 'fromName', label: '发件人名称', placeholder: PRODUCT_NAME },
  ],
}

function mockChannelDefault(code: string): NotificationChannel {
  const fields = CHANNEL_FIELDS[code] ?? []
  return {
    id: 90 + Object.keys(CHANNEL_FIELDS).indexOf(code),
    code,
    name: channelLabel(code),
    enabled: false,
    provider: null,
    config: {},
    required: fields.filter((field) => field.key !== 'agentName').map((field) => field.key),
    configured: false,
  }
}

export const notificationChannelsApi = {
  list: (): Promise<{ list: NotificationChannel[]; total: number }> =>
    withFallback(
      () => http.get<{ list: NotificationChannel[]; total: number }>('/notification-channels'),
      () => {
        const list = mockList('notificationChannels') as unknown as NotificationChannel[]
        return { list, total: list.length }
      },
    ),
  update: (code: string, payload: Payload): Promise<NotificationChannel> =>
    withFallback(
      () => http.put<NotificationChannel>(`/notification-channels/${code}`, payload),
      () => {
        const rows = mockList('notificationChannels') as unknown as NotificationChannel[]
        const current = rows.find((row) => row.code === code) ?? mockChannelDefault(code)
        const config: Record<string, string> = { ...(current.config ?? {}) }
        const incoming = (payload.config ?? {}) as Record<string, unknown>
        Object.entries(incoming).forEach(([key, value]) => {
          if (value === SECRET_MASK) return
          if (value === null || String(value).trim() === '') delete config[key]
          else config[key] = String(value)
        })
        const next: NotificationChannel = {
          ...current,
          enabled: payload.enabled === undefined ? current.enabled : Boolean(payload.enabled),
          provider: payload.provider === undefined ? current.provider : String(payload.provider || '') || null,
          config,
        }
        next.configured = (next.required ?? []).every(
          (field) => String(config[field] ?? '').trim() !== '',
        )
        mockSave('notificationChannels', { ...next, id: next.id })
        return next
      },
    ),
}

/** 向某个通道发一条测试消息，验证连通性。 */
export const notificationChannelTestApi = {
  run: (code: string): Promise<ChannelTestResult> =>
    withFallback(
      () => http.post<ChannelTestResult>(`/notification-channels/${code}/test`, {}),
      () => ({
        code,
        status: 'NOT_IMPLEMENTED',
        httpStatus: null,
        error: '离线演示模式不会真实外发',
        message: '离线演示模式：投递已跳过',
      }),
    ),
}

/** 外部通道投递日志（企业微信 / 短信 / 邮件）。 */
export const notificationDeliveriesApi = {
  list: (params: Payload = {}): Promise<{ list: NotificationDelivery[]; total: number }> =>
    withFallback(
      () => http.get<{ list: NotificationDelivery[]; total: number }>('/notification-deliveries', { query: params }),
      () => {
        const now = new Date().toISOString()
        const list: NotificationDelivery[] = [
          { id: 3, channel: 'WECHAT', event: 'andon.created', eventName: '安灯上报', title: 'CNC-03 设备异常待处理', target: '生产群', status: 'SKIPPED', httpStatus: null, error: '通道未配置 Webhook', attempts: 1, bizType: 'ANDON', bizId: 1021, createdAt: now },
          { id: 2, channel: 'SMS', event: 'wo.delayed', eventName: '工单超期', title: 'WO-20241108-0007 已超期 1 天', target: '13800000000', status: 'NOT_IMPLEMENTED', httpStatus: null, error: '短信服务商未接入', attempts: 1, bizType: 'WORK_ORDER', bizId: 7, createdAt: now },
          { id: 1, channel: 'EMAIL', event: 'system.test', eventName: '通道测试', title: '邮件通道测试', target: 'mes@example.com', status: 'SUCCESS', httpStatus: 200, error: null, attempts: 1, bizType: null, bizId: null, createdAt: now },
        ]
        return { list, total: list.length }
      },
    ),
}

/** 免打扰等发送设置（离线模式用内存对象兜底）。 */
let mockSettingState: NotificationSetting = { ...mockNotificationSetting, channels: [...mockNotificationSetting.channels] }

export const notificationSettingApi = {
  get: (): Promise<NotificationSetting> =>
    withFallback(
      () => http.get<NotificationSetting>('/notification-setting'),
      () => ({ ...mockSettingState, channels: [...mockSettingState.channels] }),
    ),
  update: (payload: Payload): Promise<NotificationSetting> =>
    withFallback(
      () => http.put<NotificationSetting>('/notification-setting', payload),
      () => {
        mockSettingState = {
          ...mockSettingState,
          enabled: payload.enabled === undefined ? mockSettingState.enabled : Boolean(payload.enabled),
          startTime: String(payload.startTime ?? mockSettingState.startTime),
          endTime: String(payload.endTime ?? mockSettingState.endTime),
          channels: Array.isArray(payload.channels)
            ? (payload.channels as string[]).map((item) => String(item).toUpperCase())
            : mockSettingState.channels,
        }
        return { ...mockSettingState, channels: [...mockSettingState.channels] }
      },
    ),
}

/* ------------------------------------------------------------------ IP 限制 */
export const ipRulesApi = {
  list: paged<IpRule>('/ip-rules'),
  detail: detail<IpRule>('/ip-rules'),
  create: create<IpRule>('/ip-rules'),
  update: update<IpRule>('/ip-rules'),
  remove: remove('/ip-rules'),
}

export const userIpPoliciesApi = {
  list: paged<UserIpPolicy>('/user-ip-policies'),
  create: create<UserIpPolicy>('/user-ip-policies'),
  update: update<UserIpPolicy>('/user-ip-policies'),
  remove: remove('/user-ip-policies'),
}

/* ------------------------------------------------------------------ 初始化向导 */
export const initApi = {
  status: (): Promise<InitStatus> =>
    withFallback(
      () => http.get<InitStatus>('/init-status'),
      () => {
        const steps = mockInitSteps
        const doneCount = steps.filter((step) => step.done).length
        return {
          steps,
          doneCount,
          totalCount: steps.length,
          percent: Math.round((doneCount / steps.length) * 100),
        }
      },
    ),
}

/* ------------------------------------------------------------------ 展示辅助 */
export function toRows<T extends object>(rows: T[]): Record<string, unknown>[] {
  return rows as unknown as Record<string, unknown>[]
}

/** 后端 ISO 时间裁成 `YYYY-MM-DD HH:mm`。 */
export function formatDateTime(value: unknown): string {
  if (typeof value !== 'string' || !value) return '-'
  const text = value.replace('T', ' ')
  return text.length >= 16 ? text.slice(0, 16) : text
}

/** 只取日期部分 `YYYY-MM-DD`。 */
export function formatDate(value: unknown): string {
  if (typeof value !== 'string' || !value) return '-'
  return value.slice(0, 10)
}

/** 功能模块中文名（后端已下发 `name` 时优先用它）。 */
export const FEATURE_LABELS: Record<string, string> = {
  USER_ACCOUNT: '账号数',
  SMS: '短信余量',
  PRODUCTION: '生产管理',
  MASTER_DATA: '基础数据',
  STOCK: '库存管理',
  PURCHASE: '采购管理',
  SALES: '销售管理',
  QUALITY: '质量与设备',
  REPORT: '报表看板',
  CFG: '自定义配置',
  MOBILE: '移动端',
  PDA: 'PDA 终端',
  SCREEN: '车间大屏',
  OPEN_API: '开放接口',
}

export function featureLabel(code: string, name?: string): string {
  return name || FEATURE_LABELS[code] || code
}

export const CHANNEL_LABELS: Record<string, string> = {
  INBOX: '站内信',
  WECHAT: '企业微信',
  SMS: '短信',
  EMAIL: '邮件',
}

export function channelLabel(code: string): string {
  return CHANNEL_LABELS[code] || code
}

export const IDENTITY_LABELS: Record<string, string> = {
  ADMIN: '管理员',
  MANAGER: '管理者',
  EMPLOYEE: '员工',
}

export function identityLabel(code: string): string {
  return IDENTITY_LABELS[code] || code
}

export const DATA_SCOPE_LABELS: Record<string, string> = {
  ALL: '全部数据',
  DEPT: '本部门',
  DEPT_AND_CHILDREN: '本部门及下级',
  SELF: '仅本人',
}

export function dataScopeLabel(code: string | undefined): string {
  return (code && DATA_SCOPE_LABELS[code]) || code || '未设置'
}
