/** 导出：小数据量前端生成 CSV，大数据量提示异步导出。 */

import { ref } from 'vue'
import { downloadCsv, reportApi } from '../../../services/reportApi'
import type { ReportQueryRequest } from '../../../services/reportTypes'

/** 超过该行数走异步导出中心（PRD：>5 万行）。 */
export const ASYNC_EXPORT_THRESHOLD = 50_000

export function useReportExport(code: string, fallbackName: string) {
  const exporting = ref(false)
  const message = ref('')
  const messageTone = ref<'ok' | 'warn' | 'error'>('ok')

  async function exportCsv(filters: ReportQueryRequest, name?: string): Promise<void> {
    exporting.value = true
    message.value = ''
    try {
      const result = await reportApi.exportRows(code, filters)
      if (result.total > ASYNC_EXPORT_THRESHOLD) {
        messageTone.value = 'warn'
        message.value = `数据量 ${result.total.toLocaleString()} 行，已转入异步导出中心，稍后在导出记录中下载`
        return
      }
      const fileName = result.fileName || `${name ?? fallbackName}.csv`
      downloadCsv(fileName, result.header, result.fields, result.rows)
      messageTone.value = 'ok'
      message.value = `已导出 ${result.rows.length} 行`
    } catch (err) {
      messageTone.value = 'error'
      message.value = err instanceof Error ? err.message : '导出失败，请稍后重试'
    } finally {
      exporting.value = false
    }
  }

  return { exporting, message, messageTone, exportCsv }
}
