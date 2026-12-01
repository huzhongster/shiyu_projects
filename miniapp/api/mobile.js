const { get, post, del } = require('../core/request')

module.exports = {
  /** 首页聚合：tasks / recentReports / dashboard / myWage */
  home: () => get('/mobile/home'),

  /** 当前账号的工牌绑定情况 */
  bindStatus: () => get('/mobile/bind'),

  /** 绑定工牌：{ employeeNo } 或 { employeeId } */
  bindEmployee: (body) => post('/mobile/bind', body),

  unbind: () => del('/mobile/bind'),

  /**
   * 扫码解析。code 是扫码原始串（`WO:租户:工单号:校验` / `EMP:...`），
   * 必须 encode：冒号不编码会让部分反代把它当协议分隔符。
   */
  scan: (code) => get('/mobile/scan/' + encodeURIComponent(code)),

  /** 报工表单预填（带 goodQty/defectQty 时同时用于工资试算） */
  reportForm: (taskId, params) => get('/mobile/report-form/' + taskId, params),

  /** 手动报工（无语音链路）。body 必须带 clientUuid 做幂等 */
  createReport: (body) => post('/mobile/reports', body),

  /** 我的报工分页 */
  reports: (params) => get('/mobile/reports', Object.assign({ mine: 1 }, params)),

  /** 不良项下拉（R3 有 master:view）。返回 [{id, code, label}] */
  defectOptions: (keyword, limit) => get('/master/options/defectItem', { keyword: keyword, limit: limit || 50 }),
}
