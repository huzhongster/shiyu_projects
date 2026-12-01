/**
 * BAS（基础数据）页面的**纯前端**展示类型。
 *
 * 与 `services/masterDataTypes` 的分工：那边描述「接口返回什么」，这里描述
 * 「页面怎么画」。接口字段改名时只需要动 services，视觉组件不用跟着改。
 */
import type { CfgIconName } from '@/modules/cfg/components/icons'

/** 顶部指标条里的一项。 */
export interface BasStatItem {
  key: string
  label: string
  value: number | string
  /** 单位后缀，例如「个」「条」 */
  unit?: string
  icon?: CfgIconName
  tone?: 'default' | 'brand' | 'warn' | 'danger'
}

/**
 * 指标条形态：
 * - `card`：卡片栅格，用于「KPI + 抽屉」式标准页，信息量优先；
 * - `strip`：单行紧凑条，用于双栏工作台页，避免挤压右侧详情区。
 */
export type BasStatVariant = 'card' | 'strip'

/** 子表（明细行）表格的一列。 */
export interface BasLineColumn {
  key: string
  label: string
  /** 列宽（px）；不给则按内容自适应 */
  width?: number
  align?: 'left' | 'right' | 'center'
}
