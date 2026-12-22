/**
 * 线值（API 契约值）→ 显示文案。
 *
 * 只用于渲染；`<option value>`、请求体、查询参数、统计口径 key 一律保留后端中文原值。
 */
export default {
  status: {
    green: '绿',
    yellow: '黄',
    red: '红',
  },
  nature: {
    must: '必须项',
    key: '关键项',
    normal: '普通项',
  },
  deliverable: {
    pendingReview: '待评审',
    notStarted: '未开始',
    inProgress: '进行中',
    complete: '完成',
  },
  decision: {
    go: 'Go',
    conditional: 'Conditional Go',
    noGo: 'No-Go',
    pending: '待决策',
  },
  gateAction: {
    open: '未闭环',
    inProgress: '进行中',
    closed: '闭环',
  },
  severity: {
    high: '高',
    medium: '中',
    low: '低',
  },
  alert: {
    open: '未处理',
    ignored: '已忽略',
    resolved: '已解决',
  },
  meetingState: {
    planned: '计划中',
    pending: '待召开',
    pendingConfirm: '待确认',
    upcoming: '即将召开',
    held: '已召开',
    cancelled: '已取消',
    approved: '已通过',
  },
  track: {
    project: '项目线',
    launch: '投产线',
  },
  group: {
    core: '核心团队',
    extended: '扩展团队',
    customer: '客户',
    pmc: 'PMC',
  },
  ruleCategory: {
    incomplete: '未完成',
    overdue: '已延期',
    notBuilt: '未建立',
    pendingApproval: '待批准',
    dueSoon: '即将到期',
  },
  gateStatus: {
    done: '已完成',
    closed: '已关闭',
    inProgress: '进行中',
    pending: '待启动',
  },
  intent: {
    redAlerts: '红灯风险',
    gateGap: '门评审差距',
    weeklyReport: '周报生成',
    dueTasks: '到期任务',
    ownerQuery: '责任人查询',
    phaseInfo: '阶段信息',
    launchInfo: '投产信息',
    progress: '进度统计',
    fallback: '通用问答',
  },
  historyField: {
    status: '状态',
    owner_role: '责任人',
    due_date: '到期日',
    task_nature: '任务性质',
    priority: '优先级',
    schedule: '计划窗口',
    task_name: '任务名称',
    key_points: '关键点',
    input_desc: '输入',
    output_desc: '输出',
    milestone: '里程碑',
    evidence: '证据',
    approved: '批复',
    deviation: '偏差豁免',
  },
}
