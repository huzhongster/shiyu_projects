const { get, post } = require('../core/request')
const { upload } = require('../core/upload')
const { SAMPLE_RATE } = require('../config/index')

module.exports = {
  /** 语音字典：enabled / asrConfigured / confirmRequired / maxRounds / slots */
  meta: () => get('/voice/meta'),

  /**
   * 录音 → 文字。
   * **不会抛业务异常**：通道不可用时返回 `{degraded:true, reason, fallback:'TEXT'}`，
   * 调用方据此切手动输入即可。
   */
  transcribe: (filePath, options) => {
    const opts = options || {}
    return upload({
      path: '/voice/transcribe',
      filePath: filePath,
      name: 'file', // ← 必须与后端形参同名
      formData: {
        mode: opts.mode || 'REPORT',
        format: opts.format || 'pcm',
        sampleRate: String(opts.sampleRate || SAMPLE_RATE),
        durationMs: String(opts.durationMs || 0),
        source: 'MOBILE',
      },
    })
  },

  /** 文本 → 报工草稿。taskId 优先（绕开后端按工单猜工序） */
  parse: (body) => post('/voice/parse', Object.assign({ mode: 'REPORT' }, body)),

  /** 确认落库（后端用 clientUuid=VOICE-{logId} 天然幂等） */
  confirm: (logId, body) => post('/voice/logs/' + logId + '/confirm', body),

  /** 取消草稿：离开页面未确认时必须调用，否则留下 PARSED 脏日志 */
  cancel: (logId, note) => post('/voice/logs/' + logId + '/cancel', { note: note || '小程序取消' }),

  /** 语音日志列表（排障用） */
  logs: (params) => get('/voice/logs', params),
}
