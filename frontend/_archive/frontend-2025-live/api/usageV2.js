/**
 * Agent 用量统计 —— 长城 `/api/usage/*` 同名接口（7 个）。
 *
 * ## 为什么这些函数**不做拆包**
 *
 * `http.js` 只在响应体形如 `{code, data}` 时自动返回 `data`。这组接口照长城原样回
 * `{success, data, total, page, pages, ...}`，所以 `httpGet` 会把**整个响应体**
 * 原样交回来。页面里 `res.data` / `res.total` 的写法和长城源码逐字一致 ——
 * 这是刻意保留的：少一层适配就少一类字段名错位。
 *
 * 出错时仍然抛 `ApiError`（全局错误处理器回的是华翔信封），组件用 `err.message`。
 */
import { httpGet } from './http';

const BASE = '/api/usage';

/** 用量总览：请求数 / Token / 费用 / 成功率。默认近 30 天。 */
export const getUsageSummary = (params) => httpGet(`${BASE}/summary`, params);

/** 按天用量，默认 30 天。 */
export const getUsageDaily = (params) => httpGet(`${BASE}/daily`, params);

/** 按 ISO 周用量，默认 56 天。 */
export const getUsageWeekly = (params) => httpGet(`${BASE}/weekly`, params);

/** 按月用量，默认 365 天。 */
export const getUsageMonthly = (params) => httpGet(`${BASE}/monthly`, params);

/** 自定义粒度（`granularity=day|week|month`），明细页用它。 */
export const getUsageCustom = (params) => httpGet(`${BASE}/custom`, params);

/** 请求审计分页（`page` / `page_size` / `kind` / `status` / `keyword`）。 */
export const getUsageRequests = (params) => httpGet(`${BASE}/requests`, params);

/** 计费规则与模型单价（含 `is_default` 兼容行）。 */
export const getUsagePricing = () => httpGet(`${BASE}/pricing`);
