const mobileApi = require('../../api/mobile')
const { describe } = require('../../core/errors')
const { qty, toast } = require('../../core/util')

// 与后端 core/constants.LABELS["task"] 保持一致
const TASK_STATUS = {
  PENDING: '待开始',
  READY: '可开工',
  DISPATCHED: '已派工',
  RUNNING: '进行中',
  DONE: '已完成',
  SKIPPED: '已跳过',
}

// 只有这三个状态还能报工
const REPORTABLE = { READY: 1, DISPATCHED: 1, RUNNING: 1 }

function num(value) {
  const n = Number(value)
  return Number.isFinite(n) ? n : 0
}

Page({
  data: {
    loading: true,
    error: '',
    code: '',
    type: '',
    wo: {},
    tasks: [],
    employeeNo: '',
    employeeName: '',
    bound: false,
  },

  onLoad(query) {
    const code = decodeURIComponent((query && query.code) || '')
    if (!code) {
      this.setData({ loading: false, error: '没有拿到二维码内容，请重新扫码' })
      return
    }
    this.setData({ code: code })
    this.load()
  },

  onRetry() {
    this.load()
  },

  async load() {
    this.setData({ loading: true, error: '' })
    try {
      const data = await mobileApi.scan(this.data.code)
      if (data.type === 'EMPLOYEE') {
        const employee = data.employee || {}
        this.setData({
          loading: false,
          type: 'EMPLOYEE',
          employeeNo: employee.employeeNo || '',
          employeeName: employee.name || '',
        })
        return
      }

      const wo = data.workOrder || {}
      const tasks = (data.tasks || [])
        .map((row) => {
          const plan = num(row.planQty)
          const good = num(row.goodQty)
          return {
            id: row.id,
            seq: row.seq,
            processName: row.processNameSnapshot || row.processName || '工序',
            status: row.status,
            statusLabel: TASK_STATUS[row.status] || row.status || '',
            planQty: qty(plan),
            goodQty: qty(good),
            remainingQty: qty(plan - good),
            disabled: !REPORTABLE[row.status],
          }
        })
        .sort((a, b) => (a.seq || 0) - (b.seq || 0))

      this.setData({
        loading: false,
        type: 'WORK_ORDER',
        wo: {
          woNo: wo.woNo || '',
          productName: wo.productName || '',
          planQty: qty(wo.planQty),
          status: wo.status || '',
          statusLabel: wo.statusLabel || '',
        },
        tasks: tasks,
      })

      // 绑定状态只影响提示条，失败不阻塞
      try {
        const bind = await mobileApi.bindStatus()
        this.setData({ bound: !!(bind && bind.bound) })
      } catch (e) {
        this.setData({ bound: true })
      }
    } catch (err) {
      this.setData({ loading: false, error: describe(err) })
    }
  },

  onTapTask(e) {
    const dataset = e.currentTarget.dataset
    if (dataset.status === 'DONE' || dataset.status === 'SKIPPED') {
      toast('该工序已完工，不能再报工')
      return
    }
    wx.navigateTo({ url: '/pages/report/report?taskId=' + dataset.id })
  },

  goBind() {
    const no = this.data.type === 'EMPLOYEE' ? '?employeeNo=' + this.data.employeeNo : ''
    wx.navigateTo({ url: '/pages/bind/bind' + no })
  },
})
