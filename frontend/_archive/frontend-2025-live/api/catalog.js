/**
 * 表清单（JSON）—— 只服务**质量中心的选表下拉**。
 *
 * 数据字典 / 关系推断页面已下线，`/catalog/{overview,domains,search,tables/{table}}`
 * 四个端点同步删除；后端 `catalog_service` 仍在（质量中心校验规格限要用），
 * 页面侧只剩「列一下有哪些真实表」这一个需求。
 */
import { httpGet } from './http';

const BASE = '/api/v1/catalog';

/**
 * 表清单。
 * @param {{prefix?:string, domain?:string, keyword?:string}} [filter]
 * @returns {Promise<Array<{table:string, comment?:string, columns?:number}>>}
 */
export const listTables = ({ prefix = '', domain = '', keyword = '' } = {}) =>
  httpGet(`${BASE}/tables`, { prefix, domain, keyword });
