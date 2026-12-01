/** 通用小工具 */

/** UUIDv4（用于手动报工的 clientUuid 幂等键；重试时复用同一个值） */
function uuid() {
  const hex = '0123456789abcdef'
  let out = ''
  for (let i = 0; i < 36; i++) {
    if (i === 8 || i === 13 || i === 18 || i === 23) {
      out += '-'
    } else if (i === 14) {
      out += '4'
    } else if (i === 19) {
      out += hex[(Math.random() * 4) | 8]
    } else {
      out += hex[(Math.random() * 16) | 0]
    }
  }
  return out
}

function toast(title, icon) {
  wx.showToast({ title: String(title || '').slice(0, 40), icon: icon || 'none', duration: 2000 })
}

function toastError(err) {
  const { describe } = require('./errors')
  toast(describe(err))
}

/** 金额展示：后端是 Decimal 字符串，前端只做展示，不参与计算 */
function money(value) {
  const num = Number(value)
  if (!isFinite(num)) return '-'
  return num.toFixed(2)
}

function qty(value) {
  const num = Number(value)
  if (!isFinite(num)) return '0'
  return Number.isInteger(num) ? String(num) : String(Math.round(num * 1000) / 1000)
}

function pad2(n) {
  return n < 10 ? '0' + n : String(n)
}

function clock(ms) {
  const total = Math.max(0, Math.floor(ms / 1000))
  return pad2(Math.floor(total / 60)) + ':' + pad2(total % 60)
}

function dateTime(value) {
  if (!value) return ''
  // 后端返回 "2026-11-10 08:30:00" 或 ISO，小程序 iOS 不接受 '-' 分隔，做一次替换
  const text = String(value).replace('T', ' ').replace(/-/g, '/')
  const d = new Date(text)
  if (isNaN(d.getTime())) return String(value).slice(0, 16)
  return (
    d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) +
    ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes())
  )
}

module.exports = { uuid, toast, toastError, money, qty, clock, dateTime }
