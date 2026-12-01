const mobileApi = require('../../api/mobile')
const voiceApi = require('../../api/voice')
const recorder = require('../../device/recorder')
const { describe } = require('../../core/errors')
const { toast, money, qty, clock, uuid } = require('../../core/util')

// 与后端 core/constants.LABELS["task"] 一致
const TASK_STATUS = {
  PENDING: '待开始',
  READY: '可开工',
  DISPATCHED: '已派工',
  RUNNING: '进行中',
  DONE: '已完成',
  SKIPPED: '已跳过',
}

const FILLED_LABELS = {
  goodQty: '合格数',
  defectQty: '不良数',
  taskId: '工序',
  woNo: '工单',
  defectItems: '不良原因',
  defectItemId: '不良原因',
  reworkQty: '返工数',
}

function num(value) {
  const n = Number(value)
  return Number.isFinite(n) ? n : 0
}

Page({
  data: {
    taskId: 0,
    loadingForm: false,
    loadedForm: false,
    woNo: '',
    processName: '',
    remainingQty: '0',

    goodQty: '',
    defectQty: '',
    defectQtyNum: 0,
    defectList: [],
    defectNames: [],
    defectIndex: -1,

    recording: false,
    recordClock: '00:00',
    micLabel: '按住说话',
    transcribing: false,
    parsing: false,
    submitting: false,

    voiceEnabled: false,
    voiceHint: '',
    voiceText: '',
    voiceLogId: 0,
    voiceStatus: '',
    voiceStatusLabel: '',
    filledTags: [],
    warnings: [],
    questions: [],
    taskCandidates: [],
    degradedText: '',
    confirmRequired: true,

    showManual: false,
    manualText: '',

    preview: { wage: '0.00', priceMissing: false, overReport: false },
    error: '',
    forceHint: '',
    forceSubmit: false,
    canSubmit: false,
  },

  onLoad(query) {
    const taskId = Number((query && query.taskId) || 0)
    this.clientUuid = uuid() // 幂等键：重试复用同一个，避免重复报工
    this.submitted = false
    this.setData({ taskId: taskId > 0 ? taskId : 0 })

    this.loadVoiceMeta()
    this.loadDefects()
    if (taskId > 0) this.loadForm()
  },

  onUnload() {
    recorder.abort()
    this.cancelVoice('页面离开自动取消')
  },

  // ------------------------------------------------------------------ 初始化
  async loadVoiceMeta() {
    let meta = (getApp() && getApp().globalData.voiceMeta) || null
    if (!meta) {
      try {
        meta = await voiceApi.meta()
      } catch (e) {
        meta = null
      }
    }
    if (!meta) {
      this.setData({ voiceEnabled: false, voiceHint: '语音未开通，可手打一句话解析或直接填数量' })
      return
    }
    const enabled = !!meta.enabled && meta.asrConfigured !== false
    let hint = '按住说话，松手自动识别'
    if (!meta.enabled) hint = '语音功能已关闭，可手打一句话解析'
    else if (meta.asrConfigured === false) hint = '语音通道未配置，可手打一句话解析'
    this.setData({
      voiceEnabled: enabled,
      voiceHint: hint,
      confirmRequired: meta.confirmRequired !== false,
      showManual: !enabled,
    })
    if (getApp()) getApp().globalData.voiceMeta = meta
  },

  async loadDefects() {
    try {
      const rows = await mobileApi.defectOptions('', 100)
      const list = (rows || []).map((row) => ({
        defectItemId: row.id,
        code: row.code,
        label: row.label,
      }))
      this.setData({ defectList: list, defectNames: list.map((item) => item.label) })
    } catch (e) {
      this.setData({ defectList: [], defectNames: [] })
    }
  },

  async loadForm() {
    if (!this.data.taskId) return
    this.setData({ loadingForm: true })
    try {
      const data = await mobileApi.reportForm(this.data.taskId)
      const task = data.task || {}
      const preview = data.preview || {}
      const patch = {
        loadingForm: false,
        loadedForm: true,
        woNo: (task.workOrder && task.workOrder.woNo) || this.data.woNo,
        processName: task.processName || this.data.processName,
        remainingQty: qty(task.remainingQty !== undefined ? task.remainingQty : preview.remainingQty),
        preview: this.previewView(preview),
      }
      // 首次进页默认把「剩余可报」填上，工人多数是整批报工
      if (!this.data.goodQty && num(preview.remainingQty) > 0) {
        patch.goodQty = qty(preview.remainingQty)
      }
      this.setData(patch, () => this.syncCanSubmit())

      if (data.needsReporter) {
        wx.showModal({
          title: '还没绑定工牌',
          content: '报工要先知道「你是谁」，去绑定一下工牌吧',
          confirmText: '去绑定',
          success: (res) => {
            if (res.confirm) wx.navigateTo({ url: '/pages/bind/bind' })
          },
        })
      }
    } catch (err) {
      this.setData({ loadingForm: false, error: describe(err) })
    }
  },

  previewView(preview) {
    return {
      wage: money(preview && preview.wageAmount),
      priceMissing: !!(preview && preview.priceMissing),
      overReport: !!(preview && preview.overReport),
    }
  },

  /** 数量变化 → 刷新工资试算（防抖，避免每敲一个数字打一次接口） */
  refreshPreview() {
    if (!this.data.taskId) return
    if (this._previewTimer) clearTimeout(this._previewTimer)
    this._previewTimer = setTimeout(() => {
      this._previewTimer = null
      this.doPreview()
    }, 450)
  },

  async doPreview() {
    const taskId = this.data.taskId
    if (!taskId) return
    try {
      const data = await mobileApi.reportForm(taskId, {
        goodQty: num(this.data.goodQty),
        defectQty: num(this.data.defectQty),
      })
      if (this.data.taskId !== taskId) return
      this.setData({ preview: this.previewView(data && data.preview) })
    } catch (e) {
      // 试算失败不影响提交
    }
  },

  // ------------------------------------------------------------------ 录音
  onPressStart() {
    if (this.data.transcribing || this.data.parsing || this.data.submitting) {
      toast('正在处理上一句，请稍等')
      return
    }
    if (!this.data.voiceEnabled) {
      this.setData({ showManual: true })
      toast(this.data.voiceHint || '语音不可用，请手打')
      return
    }
    if (this._starting) return
    this._starting = true
    this._released = false

    recorder.ensurePermission().then((granted) => {
      this._starting = false
      if (!granted) {
        this.askRecordSetting()
        return
      }
      if (this._released) return // 授权弹窗期间已经松手
      this.setData({
        recording: true,
        recordClock: '00:00',
        micLabel: '松手结束',
        error: '',
        degradedText: '',
      })
      recorder
        .start({
          skipPermission: true,
          onTick: (ms) => this.setData({ recordClock: clock(ms) }),
        })
        .then((res) => {
          this.setData({ recording: false, micLabel: '按住说话' })
          this.afterRecord(res)
        })
        .catch((err) => {
          this.setData({ recording: false, micLabel: '按住说话' })
          if (err && err.needSetting) {
            this.askRecordSetting()
            return
          }
          const message = (err && err.message) || ''
          if (message.indexOf('取消') >= 0) {
            toast(message)
            return
          }
          this.setData({ error: describe(err) })
        })
    })
  },

  onPressEnd() {
    this._released = true
    if (this.data.recording) recorder.stop()
  },

  askRecordSetting() {
    wx.showModal({
      title: '需要麦克风权限',
      content: '开启后才能用语音报工；也可以手打一句话解析。',
      confirmText: '去设置',
      success: (res) => {
        if (!res.confirm) {
          this.setData({ showManual: true })
          return
        }
        recorder.openSetting().then((granted) => {
          this.setData({ showManual: !granted })
        })
      },
    })
  },

  async afterRecord(res) {
    if (!res) return
    if (res.durationMs < 800 || res.fileSize < 6000) {
      toast('说话时间太短，请按住多说几秒')
      return
    }
    if (!res.sampleRateOk) {
      // 机型把 16k 降成了 8k：后端多半会返回 degraded，交给降级逻辑兜底
      console.warn('录音采样率异常 bytes/s =', res.bytesPerSecond)
    }

    this.setData({ transcribing: true, micLabel: '识别中…' })
    try {
      const data = await voiceApi.transcribe(res.tempFilePath, { durationMs: res.durationMs })
      this.setData({ transcribing: false, micLabel: '按住说话' })
      const text = (data && data.text) || ''
      if (data && data.degraded) {
        this.setData({
          voiceText: text,
          degradedText: (data && data.reason) || '没听清，请再说一次或手打一句',
          showManual: true,
        })
        return
      }
      if (!text) {
        this.setData({ degradedText: '没听清，请再说一次或手打一句', showManual: true })
        return
      }
      this.setData({ voiceText: text, degradedText: '' })
      await this.parseText(text)
    } catch (err) {
      this.setData({ transcribing: false, micLabel: '按住说话', error: describe(err) })
    }
  },

  // ------------------------------------------------------------------ 解析
  onManualInput(e) {
    this.setData({ manualText: e.detail.value })
  },

  onToggleManual() {
    this.setData({ showManual: !this.data.showManual })
  },

  onManualParse() {
    const text = String(this.data.manualText || '').trim()
    if (!text) {
      toast('先输入一句话')
      return
    }
    this.parseText(text)
  },

  async parseText(text) {
    const content = String(text || '').trim()
    if (!content) {
      toast('没有可解析的文字')
      return
    }
    // 上一轮草稿没确认就重说：先作废，避免脏日志堆积
    await this.cancelVoice('重新识别，旧草稿作废')

    this.setData({ parsing: true, micLabel: '理解中…', error: '', forceHint: '', forceSubmit: false })
    try {
      const body = { text: content, mode: 'REPORT', source: 'MOBILE' }
      if (this.data.taskId) body.taskId = this.data.taskId
      const data = await voiceApi.parse(body)
      this.applyParse(data)
    } catch (err) {
      this.setData({ error: describe(err) })
    } finally {
      this.setData({ parsing: false, micLabel: '按住说话' })
    }
  },

  applyParse(data) {
    const result = data || {}
    const slots = result.slots || {}
    const patch = {
      voiceLogId: result.logId || 0,
      voiceStatus: result.status || '',
      voiceStatusLabel: result.statusLabel || '',
      voiceText: result.rawText || result.normalizedText || this.data.voiceText,
      warnings: result.warnings || [],
      questions: result.questions || [],
      taskCandidates: (result.taskCandidates || []).map((item) => ({
        taskId: item.taskId,
        processName: item.processName || '工序',
        status: item.status,
        statusLabel: TASK_STATUS[item.status] || item.status,
        planQty: qty(item.planQty),
        goodQty: qty(item.goodQty),
      })),
      filledTags: (result.filled || []).map((key) => 'AI 已填 ' + (FILLED_LABELS[key] || key)),
      confirmRequired: result.confirmRequired !== false,
    }

    if (slots.goodQty !== undefined && slots.goodQty !== null && slots.goodQty !== '') {
      patch.goodQty = qty(slots.goodQty)
    }
    if (slots.defectQty !== undefined && slots.defectQty !== null && slots.defectQty !== '') {
      patch.defectQty = qty(slots.defectQty)
      patch.defectQtyNum = num(slots.defectQty)
    }

    // 纯语音进来的：靠后端匹配到的工序补齐表单
    if (!this.data.taskId && result.task && result.task.taskId) {
      patch.taskId = result.task.taskId
      patch.woNo = (result.wo && result.wo.woNo) || ''
      patch.processName = result.task.processName || ''
      patch.remainingQty = qty(result.task.remainingQty)
    }

    // 语音里已经点出不良项 → 预选
    if (slots.defectItemId) {
      const index = this.data.defectList.findIndex(
        (item) => Number(item.defectItemId) === Number(slots.defectItemId)
      )
      if (index >= 0) patch.defectIndex = index
    }

    if (result.status === 'FAILED') {
      patch.degradedText = (result.warnings && result.warnings[0]) || '没匹配到工单/工序，请扫码或手动选工序'
    }

    const needForm = !!patch.taskId && !this.data.loadedForm
    this.setData(patch, () => {
      this.syncCanSubmit()
      if (needForm) this.loadForm()
      else this.refreshPreview()
    })
  },

  /** 澄清：从候选工序里挑一个（不需要重新识别，确认时把 taskId 带上去即可） */
  onPickCandidate(e) {
    const taskId = Number(e.currentTarget.dataset.id)
    const candidate = this.data.taskCandidates.find((item) => Number(item.taskId) === taskId)
    this.setData(
      {
        taskId: taskId,
        taskCandidates: [],
        questions: (this.data.questions || []).filter(
          (q) => q.field !== 'taskId' && q.field !== 'scanCode'
        ),
        woNo: this.data.woNo,
        processName: (candidate && candidate.processName) || '',
        degradedText: '',
      },
      () => {
        this.loadForm()
        this.syncCanSubmit()
      }
    )
  },

  // ------------------------------------------------------------------ 表单
  onGoodInput(e) {
    this.setData({ goodQty: e.detail.value, forceHint: '', forceSubmit: false })
    this.syncCanSubmit()
    this.refreshPreview()
  },

  onDefectInput(e) {
    const value = e.detail.value
    this.setData({ defectQty: value, defectQtyNum: num(value), forceHint: '', forceSubmit: false })
    this.syncCanSubmit()
    this.refreshPreview()
  },

  onDefectItemChange(e) {
    this.setData({ defectIndex: Number(e.detail.value) })
  },

  syncCanSubmit() {
    const total = num(this.data.goodQty) + num(this.data.defectQty)
    this.setData({ canSubmit: total > 0 && !!this.data.taskId })
  },

  // ------------------------------------------------------------------ 提交
  async onSubmit() {
    if (this.data.submitting) return

    const taskId = Number(this.data.taskId)
    const goodQty = num(this.data.goodQty)
    const defectQty = num(this.data.defectQty)

    if (!taskId) {
      this.setData({ error: '还没有确定工单工序，请先扫码或从候选中选择' })
      return
    }
    if (goodQty <= 0 && defectQty <= 0) {
      this.setData({ error: '合格数与不良数不能同时为 0' })
      return
    }
    if (goodQty < 0 || defectQty < 0) {
      this.setData({ error: '数量不能为负数' })
      return
    }

    const defectItem = this.data.defectIndex >= 0 ? this.data.defectList[this.data.defectIndex] : null
    if (defectQty > 0 && !defectItem) {
      this.setData({ error: '填了不良数就必须选不良原因' })
      return
    }

    this.setData({ submitting: true, error: '', forceHint: '' })
    try {
      let report = null
      let proxy = false

      if (this.data.voiceLogId) {
        // 语音链路：confirm 会按 VOICE-{logId} 幂等，重复点不会重复报工
        const body = {
          taskId: taskId,
          goodQty: goodQty,
          defectQty: defectQty,
          sopAcknowledged: true,
        }
        if (defectItem) body.defectItemId = defectItem.defectItemId
        if (this.data.forceSubmit) body.force = true
        const data = await voiceApi.confirm(this.data.voiceLogId, body)
        this.submitted = true
        report = data.report || {}
        proxy = !!data.proxy
      } else {
        // 纯手填链路：clientUuid 在页面生命周期内固定
        const body = {
          taskId: taskId,
          goodQty: goodQty,
          defectQty: defectQty,
          clientUuid: this.clientUuid,
          sopAcknowledged: true,
        }
        if (defectItem) {
          body.defectItems = [{ defectItemId: defectItem.defectItemId, qty: defectQty }]
        }
        report = await mobileApi.createReport(body)
        this.submitted = true
        proxy = false // 手填链路不代报，reporter 就是当前工牌
      }

      this.setData({ submitting: false })
      this.goSuccess({
        reportNo: (report && report.reportNo) || '',
        goodQty: qty(goodQty),
        defectQty: qty(defectQty),
        wage: money(report && report.wageAmount),
        proxy: proxy ? 1 : 0,
        duplicated: !!(report && report.duplicated),
      })
    } catch (err) {
      this.setData({ submitting: false })
      // 40014：合格数明显超过剩余，让工人自己点头才提交
      if (err && err.isApiError && err.code === 40014) {
        this.setData({ forceHint: err.message, forceSubmit: true })
        return
      }
      this.setData({ error: describe(err) })
    }
  },

  goSuccess(payload) {
    const params = [
      'reportNo=' + encodeURIComponent(payload.reportNo || ''),
      'goodQty=' + encodeURIComponent(payload.goodQty || '0'),
      'defectQty=' + encodeURIComponent(payload.defectQty || '0'),
      'wage=' + encodeURIComponent(payload.wage || '0.00'),
      'proxy=' + (payload.proxy ? 1 : 0),
      'duplicated=' + (payload.duplicated ? 1 : 0),
    ].join('&')
    wx.redirectTo({ url: '/pages/success/success?' + params })
  },

  // ------------------------------------------------------------------ 草稿回收
  async cancelVoice(note) {
    const logId = this.data.voiceLogId
    if (!logId || this.submitted) return
    this.setData({ voiceLogId: 0 })
    try {
      await voiceApi.cancel(logId, note)
    } catch (e) {
      // 已确认/已取消的记录会报 40013，忽略
    }
  },
})
