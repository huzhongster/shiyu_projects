/**
 * 扁平中→英字典 · 由 en-US.part*.js 合并而来。
 *
 * 这些键是源码里以中文原句直接调用 `t('…')` 的文案；把它们集中放在
 * 分片文件里，是为了让 `locales/en-US.js` 的语义分组保持可读。
 */
import part1 from './en-US.part1.js';
import part2 from './en-US.part2.js';
import part3 from './en-US.part3.js';
import part4 from './en-US.part4.js';
import part5 from './en-US.part5.js';
import part6 from './en-US.part6.js';

export default {
  ...part1,
  ...part2,
  ...part3,
  ...part4,
  ...part5,
  ...part6,
};
