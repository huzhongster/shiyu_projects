/**
 * AI 人效 —— 长城 `/api/ai-efficiency/*` 同名接口（10 个）。
 *
 * 口径：`等效节省工时 = AI 实际耗时（小时）× 折算系数`，
 * `节省价值 = 等效节省工时 × 工时单价`。页面上必须同时展示 `disclaimer`。
 *
 * 和 `usageV2.js` 一样，这些函数返回**整个响应体**（`{success, data, ...meta}`），
 * 页面直接读 `res.data`，与长城前端源码保持一致。
 */
import { httpGet } from './http';

const BASE = '/api/ai-efficiency';

/** 人效总览（KPI 五件套）：`{event_count, total_elapsed_ms, total_saved_hours, total_saved_value, avg_multiplier}`。 */
export const getEfficiencySummary = (params) => httpGet(`${BASE}/summary`, params);

/** 概览：在 summary 之上多 `enabled`、`event_total`、`sources`。 */
export const getEfficiencyOverview = (params) => httpGet(`${BASE}/overview`, params);

/** 人效趋势：`granularity=day|week|month`。 */
export const getEfficiencyTimeline = (params) => httpGet(`${BASE}/timeline`, params);

/** 分析类型分布（`intent`）。 */
export const getByIntent = (params) => httpGet(`${BASE}/by-intent`, params);

/** 技能分布（`skill`）。 */
export const getBySkill = (params) => httpGet(`${BASE}/by-skill`, params);

/** 来源构成（`source`）。 */
export const getBySource = (params) => httpGet(`${BASE}/by-source`, params);

/** 用户排行 —— 华翔无用户体系，至多一行「匿名用户」。 */
export const getByUser = (params) => httpGet(`${BASE}/by-user`, params);

/** 人效明细分页。返回 `items` 与 `data` 同内容、`total` / `page` / `page_size` / `pages`。 */
export const getEfficiencyRecords = (params) => httpGet(`${BASE}/records`, params);

/** 单会话溯源（`thread_id` 来自明细行）。 */
export const getEfficiencyConversation = (threadId) =>
  httpGet(`${BASE}/conversation/${encodeURIComponent(threadId)}`);

/** 当前生效的核算参数（系数表 / 单价 / 上下限 / 去重开关）。 */
export const getEfficiencyConfig = () => httpGet(`${BASE}/config`);
