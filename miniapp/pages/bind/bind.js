const mobileApi = require('../../api/mobile')
const qr = require('../../device/qr')
const { describe } = require('../../core/errors')
const { toast, toastError } = require('../../core/util')

Page({
  data: {
    loading: true,
    submitting: false,
    error: '',
    bound: false,
    employee: {},
    employeeNo: '',
  },

  onLoad(query) {
    if (query && query.employeeNo) {
      this.setData({ employeeNo: decodeURIComponent(query.employeeNo) })
    }
    this.load()
  },

  async load() {
    this.setData({ loading: true, error: '' })
    try {
      const data = await mobileApi.bindStatus()
      this.setData({
        loading: false,
        bound: !!(data && data.bound),
        employee: (data && data.employee) || {},
      })
    } catch (err) {
      this.setData({ loading: false, error: describe(err) })
    }
  },

  onInput(e) {
    this.setData({ employeeNo: e.detail.value, error: '' })
  },

  async onScan() {
    try {
      const code = await qr.scan()
      if (!code) return
      const employeeNo = qr.employeeNoOf(code)
      if (!employeeNo) {
        toast('这不是工牌二维码')
        return
      }
      this.setData({ employeeNo: employeeNo })
      this.onSubmit()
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
        toastError(err)
      }
    }
  },

  async onSubmit() {
    if (this.data.submitting) return
    const employeeNo = String(this.data.employeeNo || '').trim()
    if (!employeeNo) {
      this.setData({ error: '请输入或扫描工号' })
      return
    }
    this.setData({ submitting: true, error: '' })
    try {
      const data = await mobileApi.bindEmployee({ employeeNo: employeeNo })
      const employee = (data && data.employee) || {}
      this.setData({ submitting: false, bound: true, employee: employee })
      const app = getApp()
      if (app) app.globalData.session = Object.assign({}, app.globalData.session, { employee: employee })
      toast('已绑定 ' + (employee.name || employeeNo), 'success')
      setTimeout(() => {
        const pages = getCurrentPages()
        if (pages.length > 1) wx.navigateBack()
        else wx.reLaunch({ url: '/pages/home/home' })
      }, 700)
    } catch (err) {
      this.setData({ submitting: false, error: describe(err) })
    }
  },

  onUnbind() {
    wx.showModal({
      title: '解绑工牌',
      content: '解绑后「我的任务」和「我的工资」会清空，确认换人？',
      confirmColor: '#dc2626',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await mobileApi.unbind()
          this.setData({ bound: false, employee: {}, employeeNo: '' })
          toast('已解绑')
        } catch (err) {
          this.setData({ error: describe(err) })
        }
      },
    })
  },
})
