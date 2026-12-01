const authApi = require('../../api/auth')
const token = require('../../core/token')
const { describe } = require('../../core/errors')
const { toast } = require('../../core/util')
const { TENANT_CODE } = require('../../config/index')

Page({
  data: {
    displayName: '',
    avatarText: '我',
    account: '',
    tenantName: '',
    tenantCode: TENANT_CODE,
    bound: false,
    employee: {},
    roleText: '—',
    permissions: [],
    version: '1.0.0',
    error: '',
  },

  onShow() {
    this.load()
  },

  async load() {
    this.setData({ error: '' })
    try {
      const profile = await authApi.profile()
      const employee = profile.employee || {}
      const roles = (profile.roles || []).map((role) => role.name || role.code).filter(Boolean)
      const name = employee.name || profile.name || profile.account || ''
      this.setData({
        displayName: name,
        avatarText: name ? name.slice(0, 1) : '我',
        account: profile.account || '',
        tenantName: profile.tenantName || '',
        tenantCode: profile.tenantCode || TENANT_CODE,
        bound: !!employee.id,
        employee: employee,
        roleText: roles.length ? roles.join(' / ') : '—',
        permissions: profile.permissions || [],
      })
    } catch (err) {
      this.setData({ error: describe(err) })
    }
  },

  goBind() {
    wx.navigateTo({ url: '/pages/bind/bind' })
  },

  goReports() {
    wx.navigateTo({ url: '/pages/reports/reports' })
  },

  onLogout() {
    wx.showModal({
      title: '退出登录',
      content: '退出后需要重新输入账号密码',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await authApi.logout()
        } catch (e) {
          // 令牌可能已失效，本地照样清理
        }
        token.clear()
        toast('已退出')
        wx.reLaunch({ url: '/pages/login/login' })
      },
    })
  },
})
