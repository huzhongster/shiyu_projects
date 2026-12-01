/**
 * 录音封装（RecorderManager 是**单例**，必须自己管会话）。
 *
 * 关键参数：
 * - `format: 'PCM'` + `sampleRate: 16000` + `numberOfChannels: 1`
 *   → 讯飞 RTASR 只吃 16k/16bit/单声道裸 PCM，别的格式会被后端降级。
 * - `duration: 60000`：默认 10 分钟，说超 60s 后端直接失败，必须显式设上限。
 *
 * 自检：16k×16bit×单声道 = 32000 B/s。若实测字节数明显偏小（如 8000 B/s），
 * 说明机型忽略了 sampleRate，应在调用方切 `format:'wav'` 重录。
 */
const { MAX_RECORD_MS, SAMPLE_RATE, BYTES_PER_SECOND } = require('../config/index')

const manager = wx.getRecorderManager()
let session = null

function settle(kind, payload) {
  const current = session
  session = null
  if (!current) return
  if (current.timer) clearInterval(current.timer)
  if (kind === 'resolve') current.resolve(payload)
  else current.reject(payload)
}

manager.onStop((res) => {
  const startedAt = (session && session.startedAt) || Date.now()
  const durationMs = res.duration || Date.now() - startedAt
  const fileSize = res.fileSize || 0
  const bytesPerSecond = durationMs > 0 ? Math.round((fileSize / durationMs) * 1000) : 0
  const ratio = BYTES_PER_SECOND ? bytesPerSecond / BYTES_PER_SECOND : 1
  settle('resolve', {
    tempFilePath: res.tempFilePath,
    durationMs: durationMs,
    fileSize: fileSize,
    bytesPerSecond: bytesPerSecond,
    /** 采样率是否与预期相符（0.6~1.4 倍视为正常） */
    sampleRateOk: bytesPerSecond === 0 ? true : ratio > 0.6 && ratio < 1.4,
  })
})

manager.onError((err) => {
  const msg = (err && err.errMsg) || '录音失败'
  const error = new Error(msg)
  if (msg.indexOf('auth') >= 0 || msg.indexOf('deny') >= 0 || msg.indexOf('permission') >= 0) {
    error.needSetting = true
    error.message = '麦克风权限未开启，请在设置里允许录音'
  }
  settle('reject', error)
})

manager.onInterruptionBegin(() => {
  settle('reject', new Error('录音被电话/其他应用打断，请重录'))
})

/** 首次录音需要用户授权；曾拒绝过则只能引导去设置页 */
function ensurePermission() {
  return new Promise((resolve) => {
    wx.getSetting({
      success(res) {
        const state = res.authSetting && res.authSetting['scope.record']
        if (state === true) {
          resolve(true)
          return
        }
        if (state === false) {
          resolve(false) // 曾经拒绝，wx.authorize 不会再弹窗
          return
        }
        wx.authorize({
          scope: 'scope.record',
          success: () => resolve(true),
          fail: () => resolve(false),
        })
      },
      fail: () => resolve(true),
    })
  })
}

function openSetting() {
  return new Promise((resolve) => {
    wx.openSetting({
      success: (res) => resolve(!!(res.authSetting && res.authSetting['scope.record'])),
      fail: () => resolve(false),
    })
  })
}

function isRecording() {
  return !!session
}

/**
 * 开始录音，返回 Promise<{tempFilePath,durationMs,fileSize,bytesPerSecond,sampleRateOk}>。
 * `onTick(elapsedMs)` 用于页面刷新计时；到达上限前 2s 自动停止。
 * `skipPermission:true` 表示调用方已经调过 ensurePermission（避免重复弹窗）。
 */
function start(options) {
  const opts = options || {}
  const maxDurationMs = opts.maxDurationMs || MAX_RECORD_MS
  const ready = opts.skipPermission ? Promise.resolve(true) : ensurePermission()
  return ready.then((granted) => {
    if (!granted) {
      const error = new Error('麦克风权限未开启，请在设置里允许录音')
      error.needSetting = true
      return Promise.reject(error)
    }
    if (session) stop()
    return new Promise((resolve, reject) => {
      session = {
        resolve: resolve,
        reject: reject,
        startedAt: Date.now(),
        timer: null,
      }
      session.timer = setInterval(() => {
        if (!session) return
        const elapsed = Date.now() - session.startedAt
        if (typeof opts.onTick === 'function') opts.onTick(elapsed)
        if (elapsed >= maxDurationMs - 2000) stop()
      }, 200)
      manager.start({
        format: 'PCM',
        sampleRate: SAMPLE_RATE,
        numberOfChannels: 1,
        encodeBitRate: 48000,
        duration: Math.min(maxDurationMs + 2000, 60000),
      })
    })
  })
}

/** 停止录音（Promise 由 start 的 resolve 结算） */
function stop() {
  if (!session) return
  try {
    manager.stop()
  } catch (e) {
    settle('reject', new Error('停止录音失败'))
  }
}

/** 丢弃本次录音（页面卸载时调用） */
function abort() {
  if (!session) return
  settle('reject', new Error('录音已取消'))
  try {
    manager.stop()
  } catch (e) {
    // ignore
  }
}

module.exports = { start, stop, abort, isRecording, openSetting, ensurePermission }
