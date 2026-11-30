/**
 * 后端服务地址（唯一出口）。
 *
 * 后端路由前缀并不统一：
 *   - `/chat`、`/chat/stream`、`/conversations`、`/download`、`/health` 没有 `/api` 前缀
 *   - `/api/ts/*`、`/api/quality/*`、`/api/usage/*`、`/api/ai-efficiency/*`、`/api/chat/*` 有
 *
 * 因此这里只提供「源站」地址，前缀由各 api 模块自己带全。
 * 留空表示同源部署（需由 nginx 同时反代 `/api/`、`/chat`、`/conversations`、`/download`、`/health`）。
 */
export const API_BASE = (import.meta.env.VITE_SERVER_BASEURL || '').replace(/\/+$/, '')

/** 应用标题，取自 `.env` 的 VITE_TITLE。 */
export const APP_TITLE = import.meta.env.VITE_TITLE || '华翔 · 峰梅 MES 数据智能工厂'

/**
 * 拼接完整请求地址。
 *
 * @param path 以 `/` 开头的后端路径
 */
export const apiUrl = (path: string) => `${API_BASE}${path}`
