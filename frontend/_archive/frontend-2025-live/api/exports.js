/**
 * CSV 导出批次：一次导多份，带 manifest（行数 / 字节 / sha256 / 下载链接）。
 *
 * 与 `data.js` 的 `exportCsv` 区别：那个是「一条 SQL 一份 CSV」的便捷入口，
 * 这里是可以给一批取数任务、带批次目录、可列可删可下载的正式通道。
 *
 * 下载走 `httpDownload`（解析 RFC 5987 文件名，后端回 JSON 错误也能正确报错），
 * 不要直接 `window.open(下载链接)` —— 那样失败时用户只看到一片 JSON。
 */
import { httpDelete, httpDownload, httpGet, httpPost } from './http';

const BASE = '/api/v1/exports';
const enc = encodeURIComponent;

/** 单批最多多少项（后端上限，超了会 422） */
export const MAX_EXPORT_ITEMS = 20;

/**
 * 创建导出批次。
 *
 * @param {object} payload
 * @param {Array<{name?:string, sql?:string, tool?:string, args?:object, maxRows?:number, table?:string}>} payload.items
 * @param {string} [payload.tag] 批次标签，会进目录名
 * @returns {Promise<{batch:string, file_count:number, files:object[]}>}
 */
export const createExportBatch = ({ items = [], tag = '' } = {}) =>
  httpPost(
    BASE,
    {
      tag,
      items: Array.from(items).map((item) => ({
        name: item.name || '',
        sql: item.sql || '',
        tool: item.tool || '',
        args: item.args || {},
        max_rows: item.maxRows || 20000,
        table: item.table || '',
      })),
    },
    { timeout: 300000 },
  );

/** 批次列表（最新在前） */
export const listExportBatches = (limit = 50) => httpGet(BASE, { limit });

/** 单批次清单（文件 / 行数 / sha256 / 下载链接） */
export const getExportBatch = (batch) => httpGet(`${BASE}/${enc(batch)}`);

/** 批次的下载直链（给 `<a href>` 或 `httpDownload` 用） */
export const exportFileUrl = (batch, filename) =>
  `${BASE}/${enc(batch)}/files/${enc(filename)}`;

/**
 * 下载批次内某个文件并触发浏览器保存。
 * @returns {Promise<{filename:string}>}
 */
export const downloadExportFile = (batch, filename) =>
  httpDownload(exportFileUrl(batch, filename), undefined, { fallbackName: filename });

/** 删除整个批次 */
export const deleteExportBatch = (batch) => httpDelete(`${BASE}/${enc(batch)}`);
