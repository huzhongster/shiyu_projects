Page({
  data: {
    reportNo: '',
    goodQty: '0',
    defectQty: '0',
    hasDefect: false,
    wage: '0.00',
    proxy: false,
    duplicated: false,
    countdown: 6,
  },

  onLoad(query) {
    const params = query || {}
    const defectQty = decodeURIComponent(params.defectQty || '0')
    this.setData({
      reportNo: decodeURIComponent(params.reportNo || ''),
      goodQty: decodeURIComponent(params.goodQty || '0'),
      defectQty: defectQty,
      hasDefect: Number(defectQty) > 0,
      wage: decodeURIComponent(params.wage || '0.00'),
      proxy: params.proxy === '1',
      duplicated: params.duplicated === '1',
    })
    this.startCountdown()
  },

  onUnload() {
    if (this._timer) clearInterval(this._timer)
    this._timer = null
  },

  startCountdown() {
    if (this._timer) clearInterval(this._timer)
    this._timer = setInterval(() => {
      const next = this.data.countdown - 1
      if (next <= 0) {
        clearInterval(this._timer)
        this._timer = null
        this.goHome()
        return
      }
      this.setData({ countdown: next })
    }, 1000)
  },

  goHome() {
    wx.reLaunch({ url: '/pages/home/home' })
  },

  /** 回到首页并立刻拉起扫码，省掉一次点击 */
  onScanAgain() {
    if (this._timer) clearInterval(this._timer)
    wx.reLaunch({ url: '/pages/home/home?scan=1' })
  },

  goReports() {
    if (this._timer) clearInterval(this._timer)
    wx.reLaunch({ url: '/pages/reports/reports' })
  },
})
