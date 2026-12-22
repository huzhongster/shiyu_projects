/**
 * 后端固定句式 / 封闭取值的中文适配。
 *
 * 后端目前只返回中文文案；前端请求已带 `Accept-Language` / `X-Locale`，
 * 待后端按语言返回后，本文件可整体删除。
 * 原则：能按稳定 code 映射的优先按 code；否则按「完整中文原值」精确匹配；
 * 命中不了就原样显示后端中文（业务自由文本本就不翻译）。
 */
export default {
  channel: {
    feishu: '飞书日历',
    email: '邮件',
    teams: 'Teams 会议',
  },
  scope: {
    team: '项目组',
    all: '全员',
    launch_team: '投产团队',
    launch_all: '投产全体',
    pmc: 'PMC',
    custom: '自定义',
  },
  historyAction: {
    create: '创建',
    update: '更新',
    delete: '删除',
    restore: '恢复',
  },
  yesNo: {
    yes: '是',
    no: '否',
  },
}
