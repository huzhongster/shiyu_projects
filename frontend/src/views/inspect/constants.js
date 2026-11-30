/**
 * 巡检中心的共享常量。
 *
 * ## 为什么操作人是写死的
 *
 * 本系统目前没有登录态（`/api/v1/meta` 里也没有用户信息）。巡检的每一次写操作
 * 都要在 `inspect_action` 里留痕，`operator` 空着就等于没留痕。所以统一用一个
 * 明确的、能被搜到的标签，而不是留空或填 `unknown`：
 *
 * - 台账里看到 `巡检中心` 就知道「是从这个页面点的，不是定时任务自动改的」；
 * - 将来接入 SSO 时，只要把 `OPERATOR` 换成用户显示名，历史数据仍然可读。
 *
 * 后端对 `operator` 不做校验（允许空），所以这个默认值只影响可读性，不影响契约。
 */
export const OPERATOR = '巡检中心'

/**
 * 告警状态的展示色。
 *
 * 只是配色表，**不是状态机**：状态能否流转由后端 `nextStatuses` 给，前端照着
 * 渲染按钮即可。这里多出来的键不会让界面出现不该出现的按钮。
 */
export const STATUS_TAG_TYPE = {
  待处理: 'danger',
  已确认: 'warning',
  已静默: 'info',
  已派单: 'primary',
  已闭环: 'success',
}

/** 执行状态 → 展示色。`skipped` 是幂等命中，用灰色，不用红。 */
export const RUN_TAG_TYPE = {
  ok: 'success',
  skipped: 'info',
  failed: 'danger',
  running: 'warning',
}

/** 执行状态 → 中文。`dry-run` 只出现在试跑结果里，台账不会落这行。 */
export const RUN_STATUS_TEXT = {
  ok: '成功',
  skipped: '跳过',
  failed: '失败',
  running: '运行中',
  'dry-run': '预览',
}

/** 手工触发时的 `trigger` 值，与后端 `run_task(trigger=...)` 对齐。 */
export const TRIGGER_MANUAL = 'manual'
export const TRIGGER_PREVIEW = 'preview'
