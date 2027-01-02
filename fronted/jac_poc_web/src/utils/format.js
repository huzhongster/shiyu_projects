/** 通用格式化与标签样式映射（原 app.js 工具函数，模板中通过 utils 引用） */
import { getCurrentLang } from '../i18n/translate.js';

export const fmtNum = (n) =>
  (n == null ? '—' : Number(n).toLocaleString(getCurrentLang() === 'en-US' ? 'en-US' : 'zh-CN'));
export const lvlTag = (l) => (l === '红灯' ? 'tag-red' : l === '判异' ? 'tag-yellow' : 'tag-blue');
export const riskTag = (r) => (r === '高' ? 'tag-red' : r === '中' ? 'tag-yellow' : 'tag-green');
/**
 * 四维根因：维度 → 标签色调 + 中文语义提示（蓝=参数 / 红=硬件 / 黄=工况 / 绿=运维）。
 * 颜色仅代表根因分类，不代表严重度；风险高低看 RPN。
 */
export const DIM_META = {
  参数层: { tone: 'tag-blue', short: '蓝=参数', desc: '工艺参数/程序设定/标定漂移' },
  硬件层: { tone: 'tag-red', short: '红=硬件', desc: '硬件本体/传感器/易损件' },
  工况层: { tone: 'tag-yellow', short: '黄=工况', desc: '来料/工况条件/装配防错' },
  运维层: { tone: 'tag-green', short: '绿=运维', desc: '点检保养/维修履历/流程执行' },
};
export const dimTag = (d) => ((DIM_META[d] && DIM_META[d].tone) || 'tag-gray');
export const dimShort = (d) => ((DIM_META[d] && DIM_META[d].short) || d || '—');
