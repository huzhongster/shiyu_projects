const mobileApi = require('../../api/mobile')
const { describe } = require('../../core/errors')
const { qty, money, dateTime } = require('../../core/util')

const PAGE_SIZE = 10

Page({
  data: {
    list: [],
    page: 0,
    total: 0,
    loading: false,
    finished: false,
    error: '',
  },

  onLoad() {
    this.load(true)
  },

  onPullDownRefresh() {
    this.load(true).then(() => wx.stopPullDownRefresh())
  },

  onReachBottom() {
    if (!this.data.finished) this.load(false)
  },

  /**
   * @param {boolean} reset true=第一页
   */
  async load(reset) {
    if (this.data.loading) return
    if (!reset && this.data.finished) return
    const page = reset ? 1 : this.data.page + 1

    this.setData({ loading: true, error: '' })
    try {
      const data = await mobileApi.reports({ page: page, pageSize: PAGE_SIZE })
      const rows = (data.list || []).map((row) => {
        const defectQty = Number(row.defectQty || 0)
        return {
          id: row.id,
          reportNo: row.reportNo || '',
          woNo: row.woNo || '',
          processName: row.processName || '',
          goodQty: qty(row.goodQty),
          defectQty: qty(defectQty),
          hasDefect: defectQty > 0,
          wage: money(row.wageAmount),
          statusText: row.statusText || row.approveStatusLabel || row.approveStatus || '',
          statusClass: row.counted ? 'tag--done' : row.isReverse ? 'tag--delay' : 'tag--warn',
          timeText: dateTime(row.createdAt),
        }
      })
      const list = reset ? rows : this.data.list.concat(rows)
      const totalPages = Number(data.totalPages || 1)
      this.setData({
        loading: false,
        list: list,
        page: page,
        total: Number(data.total || list.length),
        finished: rows.length < PAGE_SIZE || page >= totalPages,
      })
    } catch (err) {
      this.setData({ loading: false, error: describe(err) })
    }
  },
})
