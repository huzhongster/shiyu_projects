/**
 * 本地凭据存取。
 *
 * 全部走同步 Storage：报工是「点一下就要出发」的强实时场景，
 * 异步读 token 会让每个请求多一次 microtask 往返，也容易在并发时读到旧值。
 */
const ACCESS_KEY = 'bl_access'
const REFRESH_KEY = 'bl_refresh'
const EXPIRES_KEY = 'bl_expires_at'
const SESSION_KEY = 'bl_session'

function getAccessToken() {
  return wx.getStorageSync(ACCESS_KEY) || ''
}

function getRefreshToken() {
  return wx.getStorageSync(REFRESH_KEY) || ''
}

function getSession() {
  return wx.getStorageSync(SESSION_KEY) || null
}

/** 保存登录/续期结果（`POST /auth/login` 与 `/auth/refresh` 的 data 同构） */
function save(tokens) {
  if (!tokens || !tokens.accessToken) return
  wx.setStorageSync(ACCESS_KEY, tokens.accessToken)
  wx.setStorageSync(REFRESH_KEY, tokens.refreshToken || getRefreshToken())
  wx.setStorageSync(
    EXPIRES_KEY,
    Date.now() + (Number(tokens.expiresIn) || 7200) * 1000
  )
  if (tokens.user) {
    wx.setStorageSync(SESSION_KEY, {
      user: tokens.user,
      permissions: tokens.permissions || [],
      fieldPermissions: tokens.fieldPermissions || {},
    })
  }
}

function clear() {
  wx.removeStorageSync(ACCESS_KEY)
  wx.removeStorageSync(REFRESH_KEY)
  wx.removeStorageSync(EXPIRES_KEY)
  wx.removeStorageSync(SESSION_KEY)
}

function hasToken() {
  return !!getAccessToken()
}

/** 距过期不足 60s 就该主动续期，省一次 401 往返（T0 客户端可直接使用） */
function shouldRefresh() {
  const expiresAt = Number(wx.getStorageSync(EXPIRES_KEY) || 0)
  if (!expiresAt) return false
  return Date.now() > expiresAt - 60 * 1000
}

function can(perm) {
  const session = getSession()
  if (!session) return false
  return (session.permissions || []).indexOf(perm) >= 0
}

module.exports = {
  getAccessToken,
  getRefreshToken,
  getSession,
  save,
  clear,
  hasToken,
  shouldRefresh,
  can,
}
