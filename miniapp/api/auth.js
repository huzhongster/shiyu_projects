const { get, post } = require('../core/request')
const { TENANT_CODE } = require('../config/index')

/** 登录：后端返回 accessToken/refreshToken/user/permissions，由 token.save 统一落地 */
function login(input) {
  return post(
    '/auth/login',
    {
      tenantCode: String(input.tenantCode || TENANT_CODE).trim() || TENANT_CODE,
      account: String(input.account || '').trim(),
      password: String(input.password || ''),
      // 落库到会话与登录日志（后端会 toUpperCase）
      device: 'MOBILE',
    },
    { noAuth: true, skipRefresh: true }
  )
}

function logout() {
  return post('/auth/logout', {})
}

/** 当前用户档案（含 employee 工牌绑定信息与 permissions） */
function profile() {
  return get('/mobile/profile')
}

module.exports = { login, logout, profile }
