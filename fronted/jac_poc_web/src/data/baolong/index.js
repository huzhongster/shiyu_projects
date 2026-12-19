/**
 * 保隆（HW0005）月度 SPC / Cpk 明细数据（来源：docs/保隆_月度SPC_CPK明细.xlsx）。
 *
 * 8 个工作表全部由脚本原样导出为紧凑 JSON，每个表保留 headers + rows，
 * 前端按表头做通用渲染，避免手写 34/29/24 列字段映射时漏列。
 */
import notes from './notes.json';
import monthlyOverview from './monthly_overview.json';
import monthlyDetail from './monthly_detail.json';
import cpkMatrix from './cpk_matrix.json';
import spcMatrix from './spc_matrix.json';
import oocMatrix from './ooc_matrix.json';
import crossMonth from './cross_month.json';
import familyMonthly from './family_monthly.json';

export {
  notes,
  monthlyOverview,
  monthlyDetail,
  cpkMatrix,
  spcMatrix,
  oocMatrix,
  crossMonth,
  familyMonthly,
};

export const BAOLONG_SPC_TABLES = {
  notes,
  monthlyOverview,
  monthlyDetail,
  cpkMatrix,
  spcMatrix,
  oocMatrix,
  crossMonth,
  familyMonthly,
};

export default BAOLONG_SPC_TABLES;
