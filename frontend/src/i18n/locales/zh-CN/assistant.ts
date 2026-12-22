export default {
  title: 'AI 项目助手',
  greet:
    '我是 PMS-APQP 项目助手，基于当前项目真实数据回答。可以问我：\n' +
    '· 现在有哪些红灯任务？\n' +
    '· GR3 门评审还差什么？\n' +
    '· 本周有哪些任务到期？\n' +
    '· 生成一份项目周报\n' +
    '· 张昊负责哪些任务？',
  thinking: '正在检索项目数据…',
  placeholder: '输入问题，例如：现在有哪些红灯任务？',
  send: '发送',
  resultTitle: '结构化结果',
  resultEmpty: '提问后，这里会显示检索到的结构化明细。',
  intent: '识别意图',
  hits: '命中条目',
  suggestion: '建议：{{text}}',
  noItems: '该问题未返回结构化明细。',
  error: '查询失败，请稍后重试',
  errorDetail: '查询失败：{{msg}}',
  /** 后端推荐问题（/assistant/suggestions）的中文原文 → 词条，用于英文界面只翻译显示。 */
  suggestions: {
    redTasks: '哪些任务红色预警？',
    gateGap: 'GR3 门评审还缺什么？',
    dueTasks: '本周有哪些任务到期？',
    weeklyReport: '生成本周项目周报',
    ownerTasks: '范舒玲负责哪些任务？',
    launchProgress: '投产当前进度如何？',
    phaseApqp: 'PMS 各阶段对应 APQP 哪些内容？',
  },
}
