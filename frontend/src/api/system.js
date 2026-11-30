/**
 * 系统级接口：健康检查 / 服务元信息。
 *
 * `/health` 在 **没有 `/api/v1` 前缀**的根路径上（它是最早的探活入口），
 * `/api/v1/meta` 才在信封里。两者都**不走信封**，`http.js` 拆包无命中时原样返回。
 */
import { httpGet } from './http';

/** 健康检查。`deep: true` 时后端会顺带探活 LLM 与数据库（较慢，别高频轮询） */
export const getHealth = (deep) => httpGet('/health', deep ? { deep: 1 } : undefined);

/**
 * 服务元信息：模型、子代理数、工具数、真实表数、端点清单、能力开关。
 *
 * 用它替代前端硬编码的「92 张表 / 37 个子代理」这类数字 —— 后端加了表，
 * 页面自动跟上，不会长期显示过期的事实。
 */
export const getMeta = () => httpGet('/api/v1/meta');
