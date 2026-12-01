/**
 * 统一请求层（JSON）。
 *
 * 三条不可动摇的规则：
 * 1) **只看 `code`**：后端把业务码百位映射成 HTTP 状态（40002→400），
 *    4xx 依然走 `success` 回调，用 statusCode 判断会把业务异常当成功。
 * 2) **续期单飞**：token 过期（40102）时并发请求只会触发一次 `/auth/refresh`，
 *    其余请求排队等结果后各自重放，避免 5 个请求刷掉 5 次会话。
 * 3) **失败要能落到 UI**：所有错误统一抛 `ApiError`（带 code / data / traceId），
 *    页面只需 `catch` 后 `toastError(err)`。
 */
const { BASE_URL, DEVICE, REQUEST_TIMEOUT } = require('../config/index')
const token = require('./token')
const { apiError, isAuthError } = require('./errors')

function buildHeader(extra, withAuth) {
  const header = { 'Content-Type': 'application/json', 'X-Device': DEVICE }
  const access = withAuth === false ? '' : token.getAccessToken()
  if (access) header.Authorization = 'Bearer ' + access
  if (extra) {
    Object.keys(extra).forEach((key) => {
      header[key] = extra[key]
    })
  }
  return header
}

function withQuery(path, params) {
  if (!params) return path
  const pairs = []
  Object.keys(params).forEach((key) => {
    const value = params[key]
    if (value === undefined || value === null || value === '') return
    pairs.push(encodeURIComponent(key) + '=' + encodeURIComponent(value))
  })
  if (!pairs.length) return path
  return path + (path.indexOf('?') >= 0 ? '&' : '?') + pairs.join('&')
}

/** 发一次请求，返回未拆封的信封 */
function send(options) {
  return new Promise((resolve, reject) => {
    wx.request({
      url: BASE_URL + options.path,
      method: options.method || 'GET',
      data: options.data,
      timeout: options.timeout || REQUEST_TIMEOUT,
      header: buildHeader(options.header, options.noAuth !== true),
      success(res) {
        const body = res.data
        if (!body || typeof body !== 'object' || typeof body.code === 'undefined') {
          // 网关 502 / 维护页 HTML / 反代超时，都不是后端信封
          reject(
            apiError(-1, '服务异常（HTTP ' + res.statusCode + '），请稍后重试', null, res.statusCode)
          )
          return
        }
        resolve({ body: body, statusCode: res.statusCode })
      },
      fail(err) {
        const msg =
          err && err.errMsg && err.errMsg.indexOf('timeout') >= 0
            ? '网络超时，请重试'
            : '网络连接失败，请检查车间网络'
        reject(apiError(-1, msg, { errMsg: err && err.errMsg }))
      },
    })
  })
}

let refreshing = null

/** 用 refreshToken 换新的 accessToken（单飞） */
function refreshToken() {
  if (refreshing) return refreshing
  const value = token.getRefreshToken()
  if (!value) {
    refreshing = Promise.resolve(false)
    return refreshing
  }
  refreshing = new Promise((resolve) => {
    wx.request({
      url: BASE_URL + '/auth/refresh',
      method: 'POST',
      header: { 'Content-Type': 'application/json', 'X-Device': DEVICE },
      data: { refreshToken: value },
      timeout: REQUEST_TIMEOUT,
      success(res) {
        const body = res.data || {}
        if (body.code === 0 && body.data && body.data.accessToken) {
          token.save(body.data)
          resolve(true)
        } else {
          resolve(false)
        }
      },
      fail() {
        resolve(false)
      },
    })
  })
  // 结算后立刻释放锁，让下一轮失败能重新尝试（而不是永久卡在 false）
  refreshing.then(() => {
    refreshing = null
  })
  return refreshing
}

function kickToLogin(message) {
  try {
    const app = getApp()
    if (app && typeof app.kickToLogin === 'function') {
      app.kickToLogin(message)
      return
    }
  } catch (e) {
    // ignore
  }
  token.clear()
  wx.reLaunch({ url: '/pages/login/login' })
}

/**
 * 主入口。
 * @param {{path:string, method?:string, data?:object, params?:object,
 *          header?:object, timeout?:number, noAuth?:boolean, skipRefresh?:boolean}} options
 * @returns {Promise<any>} 信封里的 data
 */
async function request(options) {
  if (!options.noAuth && !options.skipRefresh && token.hasToken() && token.shouldRefresh()) {
    // 主动续期：失败不阻断，交给下面的 40102 分支再兜一次
    await refreshToken()
  }

  const first = await send({
    path: withQuery(options.path, options.params),
    method: options.method,
    data: options.data,
    header: options.header,
    timeout: options.timeout,
    noAuth: options.noAuth,
  })

  let body = first.body

  if (body.code === 40102) {
    const ok = await refreshToken()
    if (ok) {
      const second = await send({
        path: withQuery(options.path, options.params),
        method: options.method,
        data: options.data,
        header: options.header,
        timeout: options.timeout,
        noAuth: options.noAuth,
      })
      if (second.body.code === 0) return second.body.data
      body = second.body
    }
  }

  if (body.code === 0) return body.data

  if (isAuthError(body.code)) {
    kickToLogin(body.message)
  }

  throw apiError(body.code, body.message, body.data, first.statusCode, body.traceId)
}

module.exports = {
  request,
  refreshToken,
  get: (path, params, extra) => request(Object.assign({ path: path, method: 'GET', params: params }, extra)),
  post: (path, data, extra) => request(Object.assign({ path: path, method: 'POST', data: data }, extra)),
  put: (path, data, extra) => request(Object.assign({ path: path, method: 'PUT', data: data }, extra)),
  del: (path, data, extra) => request(Object.assign({ path: path, method: 'DELETE', data: data }, extra)),
}
