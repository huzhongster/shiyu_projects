/**
 * 场景分析：SQL 起步包 / 全链路追溯 / 一次通过率 / 代码骨架 / 变更影响。
 *
 * 这一组**只生成 SQL 或代码文本，不执行、不落盘**。想让结果真的跑出数据，
 * 需要把生成的语句交给 `data.js` 的 `runQuery` / `runBundle`。
 *
 * 唯一要小心的：`buildMigration` 生成的是 review-only 迁移脚本，禁止直接执行。
 */
import { httpGet, httpPost } from './http';

/** 生成 SQL / 代码可能要多算一会儿，但不涉及扫库 */
export const ANALYSIS_TIMEOUT = 60000;

/** 六张结构兼容的测试表（与后端 `TEST_TABLES` 白名单一致） */
export const FPY_TABLES = [
  'Pack_TestEOL',
  'Pack_TestBoxAir',
  'Pack_TestDCR',
  'Pack_TestCapacity',
  'Pack_TestProcessInsulate',
  'Pack_TestSoftFlashing',
];

/** 看板业务域 */
export const DASHBOARD_DOMAINS = ['quality', 'oee', 'integration', 'trace', 'print'];

/** 实体类目标语言 */
export const SCAFFOLD_LANGUAGES = ['python', 'typescript', 'csharp', 'java'];

/**
 * OEE / 节拍 / 瓶颈 SQL 起步包。
 * @param {{startTime?:string, endTime?:string}} [range] 不传则后端取近 7 天
 */
export const getOeeQueries = ({ startTime = '', endTime = '' } = {}) =>
  httpGet('/api/v1/queries/oee', {
    ...(startTime ? { start_time: startTime } : {}),
    ...(endTime ? { end_time: endTime } : {}),
  });

/** 看板 KPI SQL 起步包；domain = quality|oee|integration|trace|print */
export const getDashboardQueries = (domain = 'quality') =>
  httpGet('/api/v1/queries/dashboard', { domain });

/** 接口集成健康 SQL 起步包（默认近 1 天） */
export const getIntegrationQueries = ({ startTime = '', endTime = '' } = {}) =>
  httpGet('/api/v1/queries/integration', {
    ...(startTime ? { start_time: startTime } : {}),
    ...(endTime ? { end_time: endTime } : {}),
  });

/** 电池包全链路追溯 SQL 包 */
export const tracePack = (code) =>
  httpPost('/api/v1/trace/pack', { code }, { timeout: ANALYSIS_TIMEOUT });

/** 模组全链路追溯 SQL 包 */
export const traceModule = (code) =>
  httpPost('/api/v1/trace/module', { code }, { timeout: ANALYSIS_TIMEOUT });

/** 一次通过率（首测事件口径） */
export const qualityFpy = ({ testTable, startTime = '', endTime = '' }) =>
  httpPost(
    '/api/v1/quality/fpy',
    {
      test_table: testTable,
      start_time: startTime || null,
      end_time: endTime || null,
    },
    { timeout: ANALYSIS_TIMEOUT },
  );

/** 实体类骨架：`{table, language, namespace}` */
export const scaffoldEntity = ({ table, language = 'python', namespace = 'FengMei.Mes' }) =>
  httpPost('/api/v1/scaffold/entity', { table, language, namespace }, { timeout: ANALYSIS_TIMEOUT });

/** 列变更影响面：`{table, column}` */
export const ddlImpact = ({ table, column }) =>
  httpPost('/api/v1/ddl/impact', { table, column }, { timeout: ANALYSIS_TIMEOUT });

/** 迁移脚本骨架（**仅供评审，禁止直接执行**） */
export const ddlMigration = ({ table, change }) =>
  httpPost('/api/v1/ddl/migration', { table, change }, { timeout: ANALYSIS_TIMEOUT });
