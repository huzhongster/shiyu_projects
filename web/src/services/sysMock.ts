/**
 * SYS 系统配置的本地演示数据。
 *
 * 字段名与后端 `/api/v1/*`（system 模块）的返回结构严格一致（camelCase），
 * 仅在「后端不可达」的离线演示模式下使用。
 */

import { PRODUCT_NAME } from '@/app/brand'

export type MockResource =
  | 'tenant'
  | 'features'
  | 'depts'
  | 'teams'
  | 'users'
  | 'roles'
  | 'auditLogs'
  | 'loginLogs'
  | 'notificationRules'
  | 'notificationChannels'
  | 'ipRules'
  | 'userIpPolicies'
  | 'notifications'

type Row = Record<string, unknown>

const STAMP = '2026-10-28T09:30:00+08:00'

function audit(id: number): Row {
  return {
    id,
    tenantId: 1,
    status: 'ACTIVE',
    createdAt: STAMP,
    updatedAt: STAMP,
    version: 1,
    remark: null,
  }
}

function seed(): Record<Exclude<MockResource, 'tenant'>, Row[]> {
  return {
    features: [
      { ...audit(1), featureCode: 'USER_ACCOUNT', name: '账号数', enabled: true, quota: 50, used: 6, expireAt: null, configured: true },
      { ...audit(2), featureCode: 'SMS', name: '短信余量', enabled: true, quota: 1000, used: 320, expireAt: null, configured: true },
      { ...audit(3), featureCode: 'PRODUCTION', name: '生产管理', enabled: true, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(4), featureCode: 'MASTER_DATA', name: '基础数据', enabled: true, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(5), featureCode: 'STOCK', name: '库存管理', enabled: true, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(6), featureCode: 'PURCHASE', name: '采购管理', enabled: false, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(7), featureCode: 'SALES', name: '销售管理', enabled: false, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(8), featureCode: 'QUALITY', name: '质量与设备', enabled: true, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(9), featureCode: 'REPORT', name: '报表看板', enabled: true, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(10), featureCode: 'CFG', name: '自定义配置', enabled: true, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(11), featureCode: 'MOBILE', name: '移动端', enabled: true, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(12), featureCode: 'PDA', name: 'PDA 终端', enabled: false, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(13), featureCode: 'SCREEN', name: '车间大屏', enabled: false, quota: null, used: 0, expireAt: null, configured: true },
      { ...audit(14), featureCode: 'OPEN_API', name: '开放接口', enabled: false, quota: null, used: 0, expireAt: null, configured: true },
    ],
    depts: [
      { ...audit(1), parentId: null, code: 'D01', name: '工厂', level: 1, levelPath: '/1/', leaderUserId: null, sortNo: 1 },
      { ...audit(2), parentId: 1, code: 'D0101', name: '生产部', level: 2, levelPath: '/1/2/', leaderUserId: 2, sortNo: 1 },
      { ...audit(3), parentId: 1, code: 'D0102', name: '仓储部', level: 2, levelPath: '/1/3/', leaderUserId: 4, sortNo: 2 },
      { ...audit(4), parentId: 1, code: 'D0103', name: '质检部', level: 2, levelPath: '/1/4/', leaderUserId: 5, sortNo: 3 },
    ],
    teams: [
      { ...audit(1), code: 'T01', name: '一号班组', deptId: 2, leaderEmployeeId: null },
      { ...audit(2), code: 'T02', name: '二号班组', deptId: 2, leaderEmployeeId: null },
    ],
    users: [
      { ...audit(1), account: 'admin', name: '系统管理员', phone: null, email: null, identity: 'ADMIN', employeeNo: null, employeeId: null, deptId: null, teamId: null, loginScope: 'WEB', defaultDevice: 'WEB', failedCount: 0, lockedUntil: null, lastLoginAt: STAMP, lastLoginIp: '127.0.0.1', pwdUpdatedAt: STAMP, roleIds: [1] },
      { ...audit(2), account: 'manager', name: '李主管', phone: '13900000001', email: null, identity: 'EMPLOYEE', employeeNo: 'E001', employeeId: 1, deptId: 2, teamId: 1, loginScope: 'WEB', defaultDevice: 'WEB', failedCount: 0, lockedUntil: null, lastLoginAt: STAMP, lastLoginIp: '127.0.0.1', pwdUpdatedAt: STAMP, roleIds: [2] },
      { ...audit(3), account: 'worker', name: '张三', phone: '13900000002', email: null, identity: 'EMPLOYEE', employeeNo: 'E002', employeeId: 2, deptId: 2, teamId: 1, loginScope: 'MOBILE', defaultDevice: 'MOBILE', failedCount: 0, lockedUntil: null, lastLoginAt: STAMP, lastLoginIp: '127.0.0.1', pwdUpdatedAt: STAMP, roleIds: [3] },
      { ...audit(4), account: 'keeper', name: '赵六', phone: null, email: null, identity: 'EMPLOYEE', employeeNo: null, employeeId: null, deptId: 3, teamId: null, loginScope: 'WEB', defaultDevice: 'WEB', failedCount: 0, lockedUntil: null, lastLoginAt: null, lastLoginIp: null, pwdUpdatedAt: STAMP, roleIds: [4] },
      { ...audit(5), account: 'qc', name: '王五', phone: null, email: null, identity: 'EMPLOYEE', employeeNo: 'E003', employeeId: 3, deptId: 4, teamId: null, loginScope: 'WEB', defaultDevice: 'WEB', failedCount: 2, lockedUntil: null, lastLoginAt: null, lastLoginIp: null, pwdUpdatedAt: STAMP, roleIds: [5] },
    ],
    roles: [
      { ...audit(1), code: 'R1', name: '厂长/管理员', isBuiltin: true, isAdmin: true, defaultDevice: 'WEB', dataScope: { type: 'ALL' }, sortNo: 1 },
      { ...audit(2), code: 'R2', name: '生产主管', isBuiltin: true, isAdmin: false, defaultDevice: 'WEB', dataScope: { type: 'DEPT_AND_CHILDREN' }, sortNo: 2 },
      { ...audit(3), code: 'R3', name: '车间工人', isBuiltin: true, isAdmin: false, defaultDevice: 'MOBILE', dataScope: { type: 'SELF' }, sortNo: 3 },
      { ...audit(4), code: 'R4', name: '仓管员', isBuiltin: true, isAdmin: false, defaultDevice: 'WEB', dataScope: { type: 'DEPT' }, sortNo: 4 },
      { ...audit(5), code: 'R5', name: '质检员', isBuiltin: true, isAdmin: false, defaultDevice: 'WEB', dataScope: { type: 'DEPT' }, sortNo: 5 },
    ],
    auditLogs: [
      { id: 1, tenantId: 1, userId: 1, userName: '系统管理员', module: 'work_order', action: 'create', entity: 'work_order', entityId: 12, summary: '新建工单 GD202610280012', payload: { code: 'GD202610280012' }, ip: '127.0.0.1', traceId: 'mock-trace-1', result: 'SUCCESS', createdAt: STAMP, updatedAt: STAMP },
      { id: 2, tenantId: 1, userId: 1, userName: '系统管理员', module: 'system', action: 'update', entity: 'role', entityId: 2, summary: '更新角色权限 生产主管', payload: { codes: ['work_order:view'] }, ip: '127.0.0.1', traceId: 'mock-trace-2', result: 'SUCCESS', createdAt: STAMP, updatedAt: STAMP },
      { id: 3, tenantId: 1, userId: 3, userName: '张三', module: 'work_report', action: 'create', entity: 'work_report', entityId: 88, summary: '报工 12 件', payload: { goodQty: 12 }, ip: '10.0.0.31', traceId: 'mock-trace-3', result: 'FAIL', createdAt: STAMP, updatedAt: STAMP },
    ],
    loginLogs: [
      { id: 3, tenantId: 1, userId: 1, account: 'admin', action: 'LOGIN', success: 1, reason: null, ip: '127.0.0.1', userAgent: 'Chrome/126', device: 'WEB', createdAt: STAMP, updatedAt: STAMP },
      { id: 2, tenantId: 1, userId: 3, account: 'worker', action: 'LOGIN', success: 0, reason: '密码错误', ip: '10.0.0.31', userAgent: 'Mozilla/5.0 (Linux; Android 13)', device: 'MOBILE', createdAt: STAMP, updatedAt: STAMP },
      { id: 1, tenantId: 1, userId: 2, account: 'manager', action: 'LOGOUT', success: 1, reason: null, ip: '10.0.0.12', userAgent: 'Chrome/126', device: 'WEB', createdAt: STAMP, updatedAt: STAMP },
    ],
    notificationRules: [
      { ...audit(1), code: 'NR-01', name: '工单下达（站内信）', event: 'work_order.dispatched', channel: 'INBOX', receivers: { roles: ['R1'], users: [] }, template: '工单下达：{title}', enabled: true },
      { ...audit(2), code: 'NR-02', name: '工单下达（微信）', event: 'work_order.dispatched', channel: 'WECHAT', receivers: { roles: ['R1'], users: [] }, template: '工单下达：{title}', enabled: true },
      { ...audit(3), code: 'NR-03', name: '工单逾期（站内信）', event: 'work_order.delayed', channel: 'INBOX', receivers: { roles: ['R1', 'R2'], users: [] }, template: '工单逾期：{title}', enabled: true },
      { ...audit(4), code: 'NR-04', name: '工单逾期（短信）', event: 'work_order.delayed', channel: 'SMS', receivers: { roles: ['R2'], users: [] }, template: '工单逾期：{title}', enabled: false },
      { ...audit(5), code: 'NR-05', name: '不良超阈值（站内信）', event: 'work_report.defect_rate', channel: 'INBOX', receivers: { roles: ['R5'], users: [] }, template: '不良率告警：{title}', enabled: true },
      { ...audit(6), code: 'NR-06', name: '库存低于下限（邮件）', event: 'stock.below_safety', channel: 'EMAIL', receivers: { roles: ['R4'], users: [] }, template: '库存预警：{title}', enabled: false },
    ],
    notificationChannels: [
      { ...audit(1), code: 'INBOX', name: '站内信', enabled: true, provider: null, required: ['retentionDays'], configured: true, config: { retentionDays: '90' } },
      { ...audit(2), code: 'WECHAT', name: '企业微信', enabled: true, provider: '企业微信应用', required: ['corpId', 'agentId', 'secret'], configured: false, config: { corpId: '', agentId: '', secret: '', agentName: PRODUCT_NAME } },
      { ...audit(3), code: 'SMS', name: '短信', enabled: true, provider: '阿里云短信', required: ['provider', 'signName', 'templateCode'], configured: true, config: { provider: '阿里云短信', signName: '草莓工业', templateCode: 'SMS_2024001' } },
      { ...audit(4), code: 'EMAIL', name: '邮件', enabled: false, provider: 'SMTP', required: ['smtpHost', 'smtpPort', 'fromAddr'], configured: false, config: { smtpHost: '', smtpPort: '465', username: '', password: '', fromName: PRODUCT_NAME, ssl: 'true' } },
    ],
    ipRules: [
      { ...audit(1), name: '内网白名单', ruleType: 'ALLOW', cidrs: ['127.0.0.1', '10.0.0.0/8', '192.168.0.0/16'], scope: 'ALL', enabled: true },
      { ...audit(2), name: '供应商只读区段', ruleType: 'DENY', cidrs: ['203.0.113.0/24'], scope: 'API', enabled: false },
    ],
    userIpPolicies: [
      { ...audit(1), userId: 1, ipRuleId: 1, bindIps: ['127.0.0.1'], enabled: true },
    ],
    notifications: [
      { id: 2, tenantId: 1, userId: 1, category: 'WORK_ORDER', title: '工单 GD202610280012 已下达', content: '请及时安排生产', level: 'INFO', bizType: 'work_order', bizId: 12, link: '/wo/WO-01', isRead: 0, readAt: null, createdAt: STAMP, updatedAt: STAMP },
      { id: 1, tenantId: 1, userId: 1, category: 'SYSTEM', title: `欢迎使用${PRODUCT_NAME}`, content: '请先在初始化向导中完成工厂资料', level: 'SUCCESS', bizType: null, bizId: null, link: '/sys/SYS-08', isRead: 1, readAt: STAMP, createdAt: STAMP, updatedAt: STAMP },
    ],
  }
}

const store = seed()

/** 单例对象型资源：工厂信息。 */
export const mockTenant = {
  id: 1,
  tenantId: 1,
  code: 'F001',
  name: '演示工厂',
  industry: '金属加工',
  contactName: '张厂长',
  contactPhone: '13800000000',
  timezone: 'Asia/Shanghai',
  status: 'ACTIVE',
  createdAt: STAMP,
  updatedAt: STAMP,
  remark: null,
  subscription: {
    id: 1,
    tenantId: 1,
    planCode: 'PROFESSIONAL',
    status: 'ACTIVE',
    startDate: '2026-01-01',
    endDate: '2027-01-01',
    createdAt: STAMP,
    updatedAt: STAMP,
  },
  remainingDays: 64,
  features: [] as Row[],
}

/** 通知发送全局设置（免打扰时段）。 */
export const mockNotificationSetting = {
  enabled: true,
  startTime: '22:00',
  endTime: '07:00',
  channels: ['WECHAT', 'SMS', 'EMAIL'],
  remark: '免打扰时段内只发送站内信',
}

/** 初始化向导：离线模式下按 mock 数据推导进度。 */
export const mockInitSteps = [
  { key: 'factory', title: '工厂资料', desc: '补充工厂名称、所属行业与联系人', done: true, doneCount: 3, totalCount: 3, link: '/sys/SYS-01' },
  { key: 'dept', title: '部门与班组', desc: '建立部门层级，建议按工序命名', done: true, doneCount: 4, totalCount: 1, link: '/sys/SYS-02' },
  { key: 'user', title: '账号与角色', desc: '创建账号并分配角色权限', done: true, doneCount: 5, totalCount: 1, link: '/sys/SYS-03' },
  { key: 'role', title: '角色权限', desc: '配置角色的功能权限与字段级权限', done: true, doneCount: 5, totalCount: 1, link: '/sys/SYS-04' },
  { key: 'customField', title: '自定义字段', desc: '为工单、报工等实体补充专属字段', done: true, doneCount: 5, totalCount: 1, link: '/cfg/CFG-01' },
  { key: 'numberRule', title: '编码规则', desc: '设置工单号、报工单号等生成规则', done: true, doneCount: 1, totalCount: 1, link: '/cfg/CFG-03' },
  { key: 'layout', title: '详情页布局', desc: '按角色定制详情页字段分组', done: true, doneCount: 5, totalCount: 1, link: '/cfg/CFG-02' },
  { key: 'notify', title: '消息通知', desc: '开启关键事件的通知通道', done: true, doneCount: 6, totalCount: 1, link: '/sys/SYS-06' },
]

function matchKeyword(row: Row, keyword: string): boolean {
  if (!keyword) return true
  return Object.values(row).some(
    (value) => typeof value === 'string' && value.toLowerCase().includes(keyword),
  )
}

export function mockList(resource: MockResource, params: Record<string, unknown> = {}): Row[] {
  if (resource === 'tenant') return [mockTenant as unknown as Row]
  const rows = store[resource as Exclude<MockResource, 'tenant'>]
  const keyword = typeof params.keyword === 'string' ? params.keyword.trim().toLowerCase() : ''
  const filters = ['status', 'channel', 'event', 'ruleType', 'scope', 'module', 'identity', 'account']
  return rows.filter((row) => {
    if (!matchKeyword(row, keyword)) return false
    return filters.every((key) => {
      const wanted = params[key]
      if (wanted === undefined || wanted === null || wanted === '') return true
      return String(row[key] ?? '') === String(wanted)
    })
  })
}

export function mockGet(resource: MockResource, id: number): Row | undefined {
  if (resource === 'tenant') return mockTenant as unknown as Row
  return store[resource as Exclude<MockResource, 'tenant'>].find((row) => Number(row.id) === id)
}

export function mockSave(resource: MockResource, payload: Row): Row {
  if (resource === 'tenant') {
    Object.assign(mockTenant, payload)
    return mockTenant as unknown as Row
  }
  const rows = store[resource as Exclude<MockResource, 'tenant'>]
  const id = typeof payload.id === 'number' ? payload.id : 0
  if (id) {
    const index = rows.findIndex((row) => Number(row.id) === id)
    const current = rows[index]
    if (current) {
      const next = { ...current, ...payload, id, updatedAt: STAMP }
      rows[index] = next
      return next
    }
  }
  const maxId = rows.reduce((max, row) => Math.max(max, Number(row.id) || 0), 0)
  const created = { ...audit(maxId + 1), ...payload, id: maxId + 1 }
  rows.push(created)
  return created
}

export function mockRemove(resource: MockResource, id: number): void {
  if (resource === 'tenant') return
  const rows = store[resource as Exclude<MockResource, 'tenant'>]
  const index = rows.findIndex((row) => Number(row.id) === id)
  if (index >= 0) rows.splice(index, 1)
}

/** 离线模式下的部门树（按 `parentId` 组装）。 */
export function mockDeptTree(): Row[] {
  const rows = store.depts
  const build = (parentId: number | null): Row[] =>
    rows
      .filter((row) => (row.parentId ?? null) === parentId)
      .sort((a, b) => Number(a.sortNo ?? 0) - Number(b.sortNo ?? 0))
      .map((row) => ({ ...row, children: build(Number(row.id)) }))
  return build(null)
}

export function mockFeatureToggle(featureCode: string, payload: Row): Row {
  const row = store.features.find((item) => item.featureCode === featureCode)
  if (row) {
    if (payload.enabled !== undefined) row.enabled = Boolean(payload.enabled)
    if (payload.quota !== undefined) row.quota = payload.quota
    if (payload.used !== undefined) row.used = payload.used
    row.updatedAt = STAMP
    return row
  }
  const maxId = store.features.reduce((max, item) => Math.max(max, Number(item.id) || 0), 0)
  const created = { ...audit(maxId + 1), featureCode, ...payload, configured: true }
  store.features.push(created)
  return created
}
