/**
 * 扫一扫封装。
 *
 * 返回扫码原始串，**不做任何解析**：校验由后端做（`parse_qr_payload`），
 * 前端提前判断格式只会让「码升级」时客户端一起改。
 */
function scan(options) {
  const opts = options || {}
  return new Promise((resolve, reject) => {
    wx.scanCode({
      onlyFromCamera: opts.onlyFromCamera !== false,
      // 兼容老 PDA 打的条码；二维码为主
      scanType: opts.scanType || ['qrCode', 'barCode'],
      success(res) {
        resolve(res.result || '')
      },
      fail(err) {
        const msg = (err && err.errMsg) || ''
        if (msg.indexOf('cancel') >= 0) {
          resolve(null) // 用户主动取消不是错误
          return
        }
        if (msg.indexOf('auth') >= 0 || msg.indexOf('permission') >= 0 || msg.indexOf('deny') >= 0) {
          const error = new Error('相机权限未开启，请在设置里允许使用摄像头')
          error.needSetting = true
          reject(error)
          return
        }
        reject(new Error(msg || '扫码失败'))
      },
    })
  })
}

/** 从 `EMP:租户:工号:校验` 里取工号（绑定页用；不校验合法性） */
function employeeNoOf(code) {
  const parts = String(code || '').split(':')
  if (parts.length === 4 && parts[0] === 'EMP') return parts[2]
  return ''
}

module.exports = { scan, employeeNoOf }
