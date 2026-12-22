/**
 * 告警规则清单（后端 `RULE_CATALOG` 的英文映射）。
 *
 * 后端只给中文 label/description，但 `rule_code` 是稳定 ASCII，可安全映射；
 * 命中不了时 `backendText.ruleLabel/ruleDescription` 会回退到后端原值。
 */
export default {
  TASK_OVERDUE: {
    label: '任务未完成已延期',
    description: '任务截止日期已过且未完成（未上传证据并通过批准）',
  },
  TASK_DUE_SOON: {
    label: '任务即将到期',
    description: '任务截止日期临近且未完成（窗口由 alert_due_soon_days 配置）',
  },
  TASK_NO_SCHEDULE: {
    label: '任务未建立排期',
    description: '任务缺少计划起止日期',
  },
  DELIVERABLE_OVERDUE: {
    label: '交付物未完成',
    description: '交付物关联任务的节点日期已过但交付物仍未完成',
  },
  GATE_OVERDUE: {
    label: '门评审已延期未关闭',
    description: '评审日期已过但门评审仍未关闭',
  },
  GATE_DUE_SOON: {
    label: '门评审即将召开',
    description: '评审日期临近且门评审未启动',
  },
  GATE_PENDING_DECISION: {
    label: '门评审待批准',
    description: '评审日已到，仍有委员未投票',
  },
  GATE_ACTION_OVERDUE: {
    label: '整改措施超期',
    description: '门评审整改措施到期未闭环（阻断项为高级别）',
  },
  MILESTONE_OVERDUE: {
    label: '商务里程碑已延期',
    description: 'S1-S5 节点日期已过仍未达成',
  },
  MILESTONE_DUE_SOON: {
    label: '商务里程碑即将到期',
    description: 'S1-S5 节点日期临近且尚未达成',
  },
  MILESTONE_NOT_STARTED: {
    label: '里程碑未启动',
    description: '里程碑处于未开始状态，或缺少节点日期',
  },
  LAUNCH_NODE_OVERDUE: {
    label: '投产节点已延期',
    description: '投产里程碑节点日期已过且未完成',
  },
  LAUNCH_NODE_DUE_SOON: {
    label: '投产节点即将到期',
    description: '投产里程碑节点日期临近且未完成',
  },
  PROJECT_KEYNODE: {
    label: '项目关键节点风险',
    description: 'SOP / 满产爬坡节点已超期或临近',
  },
}
