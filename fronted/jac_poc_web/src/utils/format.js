/** 通用格式化与标签样式映射（原 app.js 工具函数，模板中通过 utils 引用） */
import { getCurrentLang } from '../i18n/translate.js';

export const fmtNum = (n) =>
  (n == null ? '—' : Number(n).toLocaleString(getCurrentLang() === 'en-US' ? 'en-US' : 'zh-CN'));
export const lvlTag = (l) => (l === '红灯' ? 'tag-red' : l === '判异' ? 'tag-yellow' : 'tag-blue');
export const riskTag = (r) => (r === '高' ? 'tag-red' : r === '中' ? 'tag-yellow' : 'tag-green');
export const dimTag = (d) =>
  ({ 参数层: 'tag-blue', 硬件层: 'tag-red', 工况层: 'tag-yellow', 运维层: 'tag-green' }[d] || 'tag-gray');
