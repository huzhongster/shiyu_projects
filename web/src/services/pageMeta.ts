import type { PageKind } from '@/types/schema'

/**
 * 88 个页面的运行期元数据。
 *
 * 设计约束：`pages/_engine/SchemaPage.vue` 与 88 个 `modules/*‍/definitions.ts` 保持零改动，
 * 因此「页面 → 资源 / 接口 / 路由」的对应关系集中收敛到本文件。
 *
 * `resource` 与 `listEndpoint` 严格对齐 `backend/docs/02_接口总览与规范.md` 的 88 页索引表；
 * `listEndpoint` 仅作契约参考与注释用途，mock 阶段不发起真实请求。
 */
export interface PageMeta {
  /** 页面 ID，例如 `WO-01` */
  id: string
  kind: PageKind
  /** mock 集合名 / 后端资源名 */
  resource: string
  /** 中文业务名 */
  label: string
  /** 模块 key，例如 `wo` */
  module: string
  /** 路由前缀，例如 `/wo` */
  pathPrefix: string
  /** 页面路由，例如 `/wo/WO-01` */
  path: string
  /** 列表接口（契约参考） */
  listEndpoint: string
  /** 详情/写接口（契约参考） */
  itemEndpoint: string
  /** 显式的新建落点（仅少数确有独立表单页的模块） */
  createTarget?: string
  /** 显式的详情落点 */
  viewTarget?: string
  /** 显式的编辑落点 */
  editTarget?: string
}

/** [页面 ID, 页面类型, 资源名, 中文名] */
const PAGES: Array<[string, PageKind, string, string]> = [
  // 基础数据
  ['BAS-01', 'L', 'units', '单位'],
  ['BAS-02', 'L', 'products', '产品定义'],
  ['BAS-03', 'D', 'bom', '物料清单'],
  ['BAS-04', 'L', 'processes', '工序'],
  ['BAS-05', 'F', 'routes', '工艺路线'],
  ['BAS-06', 'L', 'defect-items', '不良品项'],
  ['BAS-07', 'L', 'warehouses', '仓库与库位'],
  ['BAS-08', 'L', 'employees', '员工档案'],
  ['BAS-09', 'L', 'pay-schemes', '绩效工资配置'],
  ['BAS-10', 'L', 'customers', '客户档案'],
  ['BAS-11', 'L', 'suppliers', '供应商档案'],
  ['BAS-12', 'L', 'price-lists', '客户价目表'],
  ['BAS-13', 'C', 'import-jobs', '数据导入中心'],
  ['BAS-14', 'C', 'employee-skills', '员工技能矩阵'],
  // 生产工单
  ['WO-01', 'L', 'work-orders', '工单'],
  ['WO-02', 'F', 'work-orders', '创建工单'],
  ['WO-03', 'F', 'work-orders', '工单编辑'],
  ['WO-04', 'D', 'work-orders', '工单详情'],
  ['WO-05', 'L', 'tasks', '任务'],
  ['WO-06', 'C', 'tasks', '派工与改派'],
  ['WO-07', 'C', 'work-orders', '流转卡与标签打印'],
  ['WO-08', 'C', 'work-orders', '工单导入与导出'],
  ['WO-09', 'L', 'outsource-orders', '委外单'],
  // 领退料落地为「出/入库单」，不再沿用 work-orders，否则通用提交会误建工单
  ['WO-10', 'F', 'stock-orders', '领料退料'],
  // 报工与工资
  ['RPT-01', 'L', 'work-reports', '报工列表'],
  ['RPT-02', 'F', 'work-reports', '创建报工'],
  ['RPT-03', 'L', 'work-reports', '报工审批'],
  ['RPT-04', 'C', 'work-reports', '报工冲销'],
  ['RPT-05', 'L', 'wage-adjustments', '工资调整单'],
  // 库存
  ['INV-01', 'L', 'stock-balances', '库存余额'],
  ['INV-02', 'L', 'stock-orders', '入库单'],
  ['INV-03', 'L', 'stock-orders', '出库单'],
  ['INV-04', 'L', 'stock-orders', '调拨单'],
  ['INV-05', 'L', 'stocktakes', '盘点单'],
  ['INV-06', 'L', 'stock-orders', '调整单'],
  ['INV-07', 'L', 'stock-txns', '库存收发明细'],
  ['INV-08', 'L', 'stock-summary', '进销存汇总'],
  ['INV-09', 'R', 'stock-kitting', '齐套计算'],
  ['INV-10', 'L', 'stock-alerts', '库存预警'],
  ['INV-11', 'L', 'stock-aging', '库存账龄分析'],
  ['INV-12', 'L', 'stock-batches', '批次与效期'],
  ['INV-13', 'C', 'label-print', '标签打印'],
  // 采购 / 销售
  ['PUR-01', 'L', 'purchase-orders', '采购订单'],
  ['PUR-02', 'L', 'purchase-receipts', '采购收货'],
  ['PUR-03', 'L', 'purchase-returns', '采购退货'],
  ['PUR-04', 'L', 'purchase-items', '采购明细'],
  ['PUR-05', 'L', 'purchase-replenishment', '智能补货'],
  ['PUR-06', 'L', 'purchase-fulfillment', '采购履约'],
  ['PUR-07', 'R', 'mrp-runs', 'MRP 运算'],
  ['PUR-08', 'L', 'mrp-suggestions', '采购建议'],
  ['SAL-01', 'L', 'sales-orders', '销售订单'],
  ['SAL-02', 'L', 'shipments', '销售发货'],
  ['SAL-03', 'L', 'sales-fulfillment', '履约助手'],
  ['SAL-04', 'L', 'sales-items', '销售明细'],
  ['SAL-05', 'L', 'sales-returns', '销售退货'],
  ['SAL-06', 'L', 'price-lists', '客户价目表'],
  ['SAL-07', 'L', 'quotations', '报价单'],
  ['SAL-08', 'L', 'quotation-workbench', '报价工作台'],
  // 财务成本
  ['FIN-01', 'L', 'finance-invoices', '应收账款'],
  ['FIN-02', 'L', 'finance-invoices', '应付账款'],
  ['FIN-03', 'L', 'finance-settlements', '收付款核销'],
  ['FIN-04', 'R', 'finance-aging', '账龄分析'],
  ['FIN-05', 'L', 'finance-statements', '客户对账单'],
  ['FIN-06', 'R', 'order-cost', '订单成本毛利'],
  // 质量与设备
  ['QC-01', 'L', 'defects', '不良品记录'],
  ['QC-02', 'L', 'reworks', '返工单'],
  ['QC-03', 'L', 'inspections', '检验记录'],
  ['QC-04', 'D', 'trace-records', '追溯查询'],
  ['QC-05', 'L', 'sop-docs', 'E-SOP 作业指导书'],
  ['QC-06', 'L', 'scrap-orders', '报废单'],
  ['QC-07', 'L', 'qc-sampling', '抽样方案'],
  ['QC-08', 'L', 'qc-concession', '让步接收'],
  // 工程变更
  ['RD-17', 'C', 'ecn', '变更单'],
  ['RD-18', 'C', 'ecn-impacts', '影响分析'],
  ['RD-19', 'C', 'ecn-ledger', '变更台账'],
  ['RD-20', 'C', 'drawings', '图纸台账'],
  ['RD-21', 'C', 'drawing-audit', '图纸访问与派工快照'],
  // 排产与异常
  ['MF-01', 'C', 'schedule-gantt', '排产甘特'],
  ['MF-02', 'C', 'capacity-calendars', '产能日历'],
  ['MF-03', 'C', 'andon-calls', '异常安灯'],
  // 售后与语音报工
  ['AS-01', 'C', 'after-sales-intake', '客诉受理'],
  ['AS-02', 'L', 'after-sales-complaints', '客诉台账与处置'],
  ['AS-03', 'L', 'after-sales-orders', '售后工单'],
  ['AS-04', 'B', 'after-sales-insights', '客诉分析与知识库'],
  ['AS-05', 'B', 'voice-reports', '语音报工'],
  ['EQ-01', 'L', 'devices', '设备台账'],
  ['EQ-02', 'L', 'device-maintenance', '保养与点检'],
  // 报表
  ['RS-01', 'L', 'production-progress', '生产进度'],
  ['RS-02', 'L', 'output-stat', '产量统计'],
  ['RS-03', 'L', 'production-report', '生产报表'],
  ['RS-04', 'L', 'wip', '在制品'],
  ['RS-05', 'L', 'defect-analysis', '不良品项分析'],
  ['RS-06', 'L', 'employee-performance', '员工绩效'],
  ['RS-07', 'L', 'wage-report', '工资报表'],
  ['RS-08', 'L', 'stock-inout', '进销存报表'],
  ['RS-09', 'C', 'report-defs', '自定义报表'],
  ['RS-10', 'B', 'dashboards', '车间看板'],
  ['RS-11', 'C', 'dashboards', '数据大屏'],
  // 自定义配置
  ['CFG-01', 'L', 'custom-fields', '自定义字段'],
  ['CFG-02', 'C', 'layouts', '自定义表单'],
  ['CFG-03', 'C', 'number-rules', '编号规则'],
  ['CFG-04', 'C', 'validate-rules', '校验规则'],
  ['CFG-05', 'C', 'print-templates', '打印模板'],
  ['CFG-06', 'C', 'custom-events', '自定义事件'],
  ['CFG-07', 'C', 'views', '列表配置'],
  ['CFG-08', 'C', 'mobile-cards', '移动端卡片'],
  ['CFG-09', 'C', 'config-quota', '配置额度'],
  ['CFG-10', 'C', 'packs', '配置包'],
  ['CFG-11', 'C', 'imports', '模板导入'],
  // 系统配置
  ['SYS-01', 'C', 'system-tenant', '工厂信息'],
  ['SYS-02', 'L', 'departments', '部门'],
  ['SYS-03', 'L', 'users', '用户'],
  ['SYS-04', 'C', 'roles', '角色与权限'],
  ['SYS-05', 'L', 'audit-logs', '操作日志'],
  ['SYS-06', 'C', 'notification-rules', '消息通知'],
  ['SYS-07', 'C', 'ip-rules', 'IP 访问限制'],
  ['SYS-08', 'C', 'init-wizard', '初始化向导'],
  ['SYS-11', 'L', 'features', '能力开关'],
  ['SYS-12', 'C', 'ai-config', '大模型配置'],
  ['SYS-13', 'C', 'open-platform', '开放平台'],
  ['SYS-14', 'C', 'renew', '续费中心'],
  // 全局框架
  ['SH-01', 'F', 'auth', '登录页'],
  ['SH-02', 'C', 'members', '全局框架'],
  ['SH-03', 'C', 'global-search', '全局搜索'],
  ['SH-04', 'C', 'jobs', '导入导出弹窗'],
  ['SH-05', 'C', 'notifications', '消息中心'],
  // 端侧
  ['KIO-01', 'B', 'kiosk', '报工工作台'],
  ['KIO-03', 'B', 'pda', 'PDA 扫码'],
  ['SCR-01', 'B', 'screens', '数据大屏·播放态'],
  ['SCR-02', 'B', 'andon-board', '安灯看板'],
  ['MOB-01', 'M', 'mobile-auth', '登录与绑定'],
  ['MOB-02', 'M', 'mobile-home', '首页'],
  ['MOB-03', 'M', 'mobile-reports', '扫码报工'],
  ['MOB-04', 'M', 'mobile-tasks', '我的任务'],
  ['MOB-05', 'M', 'mobile-task-detail', '任务详情'],
  ['MOB-06', 'M', 'mobile-wage', '我的工资'],
  ['MOB-07', 'D', 'drawings', '图纸查看'],
  ['MOB-08', 'M', 'mobile-voice', '语音报工'],
  // Agent 市场
  ['AGENT-01', 'C', 'agent-market', 'Agent 市场'],
  ['AGENT-02', 'C', 'agent-findings', '风险预警 Agent'],
  ['AGENT-03', 'C', 'agent-briefing', '晨会简报 Agent'],
  ['AGENT-04', 'C', 'agent-chat', '工单对话 Agent'],
  ['AGENT-05', 'C', 'agent-dispatch', '派工 Agent'],
  ['AGENT-06', 'C', 'agent-rca', '根因分析 Agent'],
  ['AGENT-07', 'C', 'agent-exception', '异常协同 Agent'],
]

const MODULE_OF_PREFIX: Record<string, { module: string; pathPrefix: string }> = {
  BAS: { module: 'bas', pathPrefix: '/bas' },
  WO: { module: 'wo', pathPrefix: '/wo' },
  RPT: { module: 'rpt', pathPrefix: '/rpt' },
  INV: { module: 'inv', pathPrefix: '/inv' },
  PUR: { module: 'pur', pathPrefix: '/pur' },
  FIN: { module: 'fin', pathPrefix: '/fin' },
  SAL: { module: 'sal', pathPrefix: '/sal' },
  QC: { module: 'qc', pathPrefix: '/qc' },
  EQ: { module: 'qc', pathPrefix: '/qc' },
  RD: { module: 'rd', pathPrefix: '/rd' },
  MF: { module: 'mf', pathPrefix: '/mf' },
  AS: { module: 'as', pathPrefix: '/as' },
  RS: { module: 'rs', pathPrefix: '/rs' },
  CFG: { module: 'cfg', pathPrefix: '/cfg' },
  SYS: { module: 'sys', pathPrefix: '/sys' },
  SH: { module: 'sh', pathPrefix: '/sh' },
  KIO: { module: 'terminal', pathPrefix: '/terminal' },
  SCR: { module: 'terminal', pathPrefix: '/screen' },
  MOB: { module: 'mobile', pathPrefix: '/mobile' },
  AGENT: { module: 'agent', pathPrefix: '/agent' },
}

/** 仅收录确有独立落点页的映射，其余走 ActionHost 抽屉，避免把用户带到错误页面 */
const ROUTE_TARGETS: Record<string, { create?: string; view?: string; edit?: string }> = {
  'WO-01': { create: '/wo/WO-02', view: '/wo/WO-04', edit: '/wo/WO-03' },
  'WO-05': { edit: '/wo/WO-06' },
  'RPT-01': { create: '/rpt/RPT-02', edit: '/rpt/RPT-04' },
  'RPT-03': { edit: '/rpt/RPT-04' },
  'INV-01': { create: '/inv/INV-02' },
  'INV-10': { create: '/inv/INV-06' },
  'RS-09': { create: '/rs/RS-11' },
  'RS-10': { edit: '/rs/RS-11' },
  'KIO-01': { edit: '/terminal/SCR-01' },
}

function buildMeta([id, kind, resource, label]: [string, PageKind, string, string]): PageMeta {
  const prefix = id.split('-')[0] ?? ''
  const mod = MODULE_OF_PREFIX[prefix] ?? { module: 'misc', pathPrefix: '/misc' }
  const target = ROUTE_TARGETS[id]
  return {
    id,
    kind,
    resource,
    label,
    module: mod.module,
    pathPrefix: mod.pathPrefix,
    path: `${mod.pathPrefix}/${id}`,
    listEndpoint: `POST /${resource}/search`,
    itemEndpoint: `/${resource}/{id}`,
    ...(target?.create ? { createTarget: target.create } : {}),
    ...(target?.view ? { viewTarget: target.view } : {}),
    ...(target?.edit ? { editTarget: target.edit } : {}),
  }
}

export const pageMetas: PageMeta[] = PAGES.map(buildMeta)

const byId = new Map(pageMetas.map((meta) => [meta.id, meta]))

export function pageMetaOf(pageId: string): PageMeta | undefined {
  return byId.get(pageId)
}

/** 未命中时返回一个安全的兜底元数据，保证动作永不因缺元数据而静默失败 */
export function requirePageMeta(pageId: string): PageMeta {
  return byId.get(pageId) ?? {
    id: pageId,
    kind: 'L',
    resource: pageId.toLowerCase(),
    label: pageId,
    module: 'misc',
    pathPrefix: '/misc',
    path: `/misc/${pageId}`,
    listEndpoint: `POST /${pageId.toLowerCase()}/search`,
    itemEndpoint: `/${pageId.toLowerCase()}/{id}`,
  }
}

export function pagesOfModule(moduleKey: string): PageMeta[] {
  return pageMetas.filter((meta) => meta.module === moduleKey)
}

export function pageKindOf(pageId: string): PageKind {
  return requirePageMeta(pageId).kind
}
