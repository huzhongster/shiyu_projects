const token = require('./core/token')

App({
  globalData: {
    /** GET /voice/meta 的缓存，首页与报工页共用 */
    voiceMeta: null,
    /** 登录返回的 user / permissions */
    session: null,
  },

  onLaunch() {
    this.globalData.session = token.getSession()
  },

  /**
   * 统一的会话失效处理：清本地凭据并回登录页。
   * 多个并发请求同时失效时只跳一次（避免 reLaunch 抖动）。
   */
  kickToLogin(reason) {
    if (this._kicking) return
    this._kicking = true
    token.clear()
    this.globalData.session = null
    wx.reLaunch({
      url: '/pages/login/login?reason=' + encodeURIComponent(reason || '登录已失效，请重新登录'),
      complete: () => {
        setTimeout(() => {
          this._kicking = false
        }, 800)
      },
    })
  },
})
