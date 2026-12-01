const authApi = require('../../api/auth')
const token = require('../../core/token')
const { describe } = require('../../core/errors')
const { TENANT_CODE } = require('../../config/index')

Page({
  data: {
    tenantCode: TENANT_CODE,
    account: '',
    password: '',
    loading: false,
    error: '',
  },

  onLoad(query) {
    if (token.hasToken()) {
      wx.reLaunch({ url: '/pages/home/home' })
      return
    }
    if (query && query.reason) {
      this.setData({ error: decodeURIComponent(query.reason) })
    }
  },

  onTenantInput(e) {
    this.setData({ tenantCode: e.detail.value })
  },

  onAccountInput(e) {
    this.setData({ account: e.detail.value })
  },

  onPasswordInput(e) {
    this.setData({ password: e.detail.value })
  },

  async onSubmit() {
    if (this.data.loading) return
    const account = String(this.data.account || '').trim()
    if (!account) {
      this.setData({ error: '请输入账号' })
      return
    }
    if (!this.data.password) {
      this.setData({ error: '请输入密码' })
      return
    }

    this.setData({ loading: true, error: '' })
    try {
      const data = await authApi.login({
        tenantCode: this.data.tenantCode,
        account: account,
        password: this.data.password,
      })
      token.save(data)
      const app = getApp()
      if (app) {
        app.globalData.session = {
          user: data.user || null,
          permissions: data.permissions || [],
        }
      }
      wx.reLaunch({ url: '/pages/home/home' })
    } catch (err) {
      this.setData({ error: describe(err) })
    } finally {
      this.setData({ loading: false })
    }
  },
})
