/**
 * 文件上传层（multipart）。
 *
 * 两个坑：
 * 1) `wx.uploadFile` 的 `name` 必须和后端 FastAPI 形参同名 → **`file`**；
 *    写成 `audio` 直接 422 `file: field required`。
 * 2) `res.data` 是**字符串**，要自己 `JSON.parse`；且同样只看 `code`。
 */
const { BASE_URL, DEVICE, UPLOAD_TIMEOUT } = require('../config/index')
const token = require('./token')
const { apiError } = require('./errors')
const { refreshToken } = require('./request')

function buildHeader() {
  const header = { 'X-Device': DEVICE }
  const access = token.getAccessToken()
  if (access) header.Authorization = 'Bearer ' + access
  return header
}

function post(options) {
  return new Promise((resolve, reject) => {
    wx.uploadFile({
      url: BASE_URL + options.path,
      filePath: options.filePath,
      name: options.name || 'file',
      // formData 全部转字符串：部分安卓机对数字值序列化异常
      formData: options.formData || {},
      header: buildHeader(),
      timeout: options.timeout || UPLOAD_TIMEOUT,
      success(res) {
        let body = null
        try {
          body = JSON.parse(res.data || '{}')
        } catch (e) {
          body = null
        }
        if (!body || typeof body.code === 'undefined') {
          reject(apiError(-1, '上传失败（HTTP ' + res.statusCode + '）', null, res.statusCode))
          return
        }
        resolve({ body: body, statusCode: res.statusCode })
      },
      fail(err) {
        const msg =
          err && err.errMsg && err.errMsg.indexOf('timeout') >= 0
            ? '上传超时，请重试'
            : '上传失败，请检查网络'
        reject(apiError(-1, msg, { errMsg: err && err.errMsg }))
      },
    })
  })
}

/**
 * @param {{path:string, filePath:string, name?:string, formData?:object, timeout?:number}} options
 * @returns {Promise<any>} 信封里的 data
 */
async function upload(options) {
  let result = await post(options)
  if (result.body.code === 40102) {
    const ok = await refreshToken()
    if (ok) {
      result = await post(options)
      if (result.body.code === 0) return result.body.data
    }
  }
  if (result.body.code === 0) return result.body.data
  throw apiError(result.body.code, result.body.message, result.body.data, result.statusCode)
}

module.exports = { upload }
