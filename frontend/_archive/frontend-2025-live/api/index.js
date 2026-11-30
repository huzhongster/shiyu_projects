/**
 * API 层统一出口（纯 barrel，**不含任何实现**）。
 *
 * 实现按业务域拆在相邻文件里；页面也可以直接 `import { x } from '@/api/<域>'`
 * 以获得更明确的依赖关系：
 *
 *   system.js        健康检查 / 服务元信息
 *   catalog.js       表清单（仅服务质量中心选表）
 *   data.js          取数执行 / 剖析 / 导出（走 mes_ro，有行数上限）
 *   analysis.js      追溯 / OEE / FPY / 代码骨架 / 变更影响（只生成，不执行）
 *   quality.js       规格限账本 / 过程能力 / I-MR 控制图
 *   usage.js         用量计数 / 价格表 / 人效估算
 *   skills.js        技能 / 子代理 / 工具目录与技能脚本执行
 *   chat.js          SSE 流式问答（`POST /chat/stream`）
 *   conversations.js 会话列表 / 明细 / 追踪 / 导出
 *   exports.js       导出批次（CSV 产物）
 *   portal.js        附件上传与会话级文件
 *
 * 传输层（信封拆包 / 超时 / SSE 分帧）在 `http.js`，其余文件只描述接口形状。
 */
export * from './system';
export * from './catalog';
export * from './data';
export * from './analysis';
export * from './quality';
export * from './usage';
export * from './skills';
export * from './chat';
export * from './conversations';
export * from './exports';
export * from './portal';
