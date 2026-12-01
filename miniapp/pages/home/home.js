const mobileApi = require('../../api/mobile')
const voiceApi = require('../../api/voice')
const qr = require('../../device/qr')
const token = require('../../core/token')
const { describe } = require('../../core/errors')
const { money, qty, dateTime, toast } = require('../../core/util')

function taskView(item) {
  return {
    id: item.id,
    seq: item.seq,
    processName: item.processName || item.processNameSnapshot || '工序',
    woNo: item.woNo || '',
    productName: item.productName || '',
    statusLabel: item.statusLabel || item.status || '',
    remainingQty: qty(item.remainingQty !== undefined ? item.remainingQty : item.planQty),
  }
}

Page({
  data: {
    loading: true,
    error: '',
    bound: false,
    employeeName: '',
    employeeNo: '',
    wage: { today: '0.00', month: '0.00', reportCount: 0 },
    tasks: [],
    recent: [],
    voiceEnabled: false,
    voiceHint: '',
  },

  onLoad(query) {
    // 报工成功页会 reLaunch 到 ?scan=1，回首页后直接拉起扫码
    this._autoScan = !!(query && query.scan === '1')
  },

  onShow() {
    if (!token.hasToken()) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    this.load()
  },

  onPullDownRefresh() {
    this.load().then(() => wx.stopPullDownRefresh())
  },

  async load() {
    this.setData({ loading: true, error: '' })
    try {
      const home = await mobileApi.home()

      // 绑定状态与语音字典都是「锦上添花」，失败不能阻塞首页
      let bind = null
      let meta = null
      try {
        bind = await mobileApi.bindStatus()
      } catch (e) {
        bind = null
      }
      try {
        meta = await voiceApi.meta()
      } catch (e) {
        meta = null
      }

      const myWage = home.myWage || {}
      const tasks = ((home.tasks && home.tasks.list) || []).map(taskView)
      const recent = (home.recentReports || []).map((row) => ({
        id: row.id,
        processName: row.processName || '',
        goodQty: qty(row.goodQty),
        defectQty: Number(row.defectQty || 0),
        timeText: dateTime(row.createdAt),
      }))

      let voiceEnabled = false
      let voiceHint = ''
      if (!meta) {
        voiceHint = '语音未开通，可手动填写数量'
      } else if (!meta.enabled) {
        voiceHint = '语音功能已关闭，可手动填写数量'
      } else if (meta.asrConfigured === false) {
        voiceHint = '语音通道未配置，可手动填写数量'
      } else {
        voiceEnabled = true
      }

      const employee = (bind && bind.employee) || {}
      this.setData({
        bound: !!(bind && bind.bound),
        employeeName: employee.name || '',
        employeeNo: employee.employeeNo || '',
        wage: {
          today: money(myWage.today),
          month: money(myWage.month),
          reportCount: myWage.reportCount || 0,
        },
        tasks: tasks,
        recent: recent,
        voiceEnabled: voiceEnabled,
        voiceHint: voiceHint,
      })
      if (getApp()) getApp().globalData.voiceMeta = meta

      if (this._autoScan) {
        this._autoScan = false
        this.onScan()
      }
    } catch (err) {
      this.setData({ error: describe(err) })
    } finally {
      this.setData({ loading: false })
    }
  },

  /** 扫一扫 → 工序选择页 */
  async onScan() {
    if (this._scanning) return
    this._scanning = true
    try {
      const code = await qr.scan()
      if (!code) return // 用户取消
      wx.navigateTo({ url: '/pages/task/task?code=' + encodeURIComponent(code) })
    } catch (err) {
      if (err.needSetting) {
        wx.showModal({
          title: '需要相机权限',
          content: err.message,
          confirmText: '去设置',
          success: (res) => {
            if (res.confirm) wx.openSetting()
          },
        })
      } else {
        toast(describe(err))
      }
    } finally {
      this._scanning = false
    }
  },

  /** 纯语音：进报工页时不带 taskId，由后端猜工序，猜不到走澄清 */
  goVoice() {
    wx.navigateTo({ url: '/pages/report/report?taskId=0' })
  },

  onTapTask(e) {
    const id = e.currentTarget.dataset.id
    wx.navigateTo({ url: '/pages/report/report?taskId=' + id })
  },

  goBind() {
    wx.navigateTo({ url: '/pages/bind/bind' })
  },

  goReports() {
    wx.navigateTo({ url: '/pages/reports/reports' })
  },

  goMine() {
    wx.navigateTo({ url: '/pages/mine/mine' })
  },
})
