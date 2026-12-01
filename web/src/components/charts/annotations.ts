/**
 * 拐点标注 → ECharts `markPoint` / `markArea`。
 *
 * 数据来自 `POST /ai/annotations`（后端 z-score + 环比双阈值，确定性），
 * 前端**不做任何检测**，只负责把点打在图上并配一个能读懂的颜色/箭头。
 * 颜色走 `chartPalette` 读出来的真实色值 —— canvas 里写 `var(--danger)` 不生效。
 */

import type { ChartPalette } from './chartTheme'

export type AnnotationKind = 'drop' | 'peak' | 'bounce'

export interface AnnotationEvidenceOrder {
  woNo: string
  productName?: string | null
  processName?: string | null
  qty: number
  reports: number
}

export interface ChartAnnotationPoint {
  index: number
  label: string
  value: number
  kind: AnnotationKind
  z: number
  pct: number
  /** 0~1，决定打点大小与透明度，**不是概率**。 */
  severity: number
  reason: string
  attribution?: { date: string; topWorkOrders: AnnotationEvidenceOrder[] } | null
}

export const KIND_TEXT: Record<AnnotationKind, string> = {
  drop: '断崖下跌',
  peak: '异常冲高',
  bounce: '低位回升',
}

const KIND_ARROW: Record<AnnotationKind, string> = {
  drop: '↓',
  peak: '↑',
  bounce: '↗',
}

export function annotationColor(kind: AnnotationKind, palette: ChartPalette): string {
  if (kind === 'drop') return palette.danger
  if (kind === 'peak') return palette.warn
  return palette.info
}

/** 打点上的短标签：`↓42%`。 */
export function annotationShort(point: ChartAnnotationPoint): string {
  const arrow = KIND_ARROW[point.kind] ?? '•'
  return `${arrow}${Math.abs(Math.round(point.pct))}%`
}

/** 单点一句话：`8-12 断崖下跌 42%（较前一段均值）`。 */
export function annotationTitle(point: ChartAnnotationPoint): string {
  return `${point.label} ${KIND_TEXT[point.kind] ?? ''} ${Math.abs(Math.round(point.pct))}%`
}

function sizeOf(point: ChartAnnotationPoint): number {
  const severity = Math.min(1, Math.max(0, Number(point.severity) || 0))
  return Math.round(10 + severity * 10)
}

/** 只保留能定位到横轴上的点。 */
export function alignPoints(
  points: ChartAnnotationPoint[] | null | undefined,
  categories: string[],
): ChartAnnotationPoint[] {
  if (!points?.length || !categories.length) return []
  return points.filter((point) => categories.includes(String(point.label)))
}

export function buildMarkPoint(
  points: ChartAnnotationPoint[],
  palette: ChartPalette,
): Record<string, unknown> | null {
  if (!points.length) return null
  return {
    symbol: 'circle',
    data: points.map((point) => ({
      name: KIND_TEXT[point.kind] ?? '拐点',
      coord: [String(point.label), point.value],
      value: point.value,
      symbolSize: sizeOf(point),
      itemStyle: {
        color: annotationColor(point.kind, palette),
        borderColor: '#fff',
        borderWidth: 2,
      },
      label: {
        show: true,
        position: 'top',
        distance: 6,
        color: annotationColor(point.kind, palette),
        fontSize: 11,
        formatter: annotationShort(point),
      },
    })),
  }
}

/** 把拐点前后一小段淡色框起来，暗示「这段时间值得看一眼」。 */
export function buildMarkArea(
  points: ChartAnnotationPoint[],
  categories: string[],
  palette: ChartPalette,
): Record<string, unknown> | null {
  if (!points.length || categories.length < 2) return null
  const data = points.map((point) => {
    const index = categories.indexOf(String(point.label))
    const from = categories[Math.max(0, index - 1)]
    const to = categories[Math.min(categories.length - 1, index + 1)]
    return [
      {
        xAxis: from,
        itemStyle: { color: `${annotationColor(point.kind, palette)}14` },
      },
      { xAxis: to },
    ]
  })
  return { silent: true, data }
}
