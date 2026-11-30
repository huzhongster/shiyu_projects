/**
 * 技能 / 子代理 / 工具目录，以及技能脚本执行。
 *
 * 三个概念别混：
 * - **工具**（`/tools`）：agent 可直接调用的确定性函数，参数有 JSON schema；
 * - **技能**（`/skills`）：SOP 文档 + 可选脚本；有脚本的能直接跑，纯 SOP 的只能
 *   让 agent 阅读后按流程走（执行会回 422 `UNPROCESSABLE`）；
 * - **子代理**（`/subagents`）：带自己的工具子集和中间件，用来分域降噪。
 */
import { httpGet, httpPost } from './http';

const enc = encodeURIComponent;

/** 脚本可能跑满整个 timeout，超时给足 */
export const SKILL_TIMEOUT = 320000;

/* ── 工具 ───────────────────────────────────────────────────── */

/** 工具目录：`[{name, summary, args[]}]` */
export async function getTools() {
  const data = await httpGet('/api/v1/tools');
  return Array.isArray(data) ? data : [];
}

/** 单个工具的参数 schema */
export const getTool = (name) => httpGet('/api/v1/tools/' + enc(name));

/** 直接调用工具（参数原样透传） */
export const callTool = (name, payload) =>
  httpPost('/api/v1/tools/' + enc(name), payload || {}, { timeout: 120000 });

/* ── 技能 ───────────────────────────────────────────────────── */

/** 技能清单：`[{name, executable, entry, description}]` */
export async function getSkills() {
  const data = await httpGet('/api/v1/skills');
  return Array.isArray(data) ? data : [];
}

/**
 * 执行技能脚本。
 * 纯 SOP 技能（`executable === false`）调用会 422 —— 页面上应先禁用它。
 */
export const runSkill = (name, { argv = [], stdinText = '', timeoutS = 60 } = {}) =>
  httpPost(
    '/api/v1/skills/' + enc(name) + '/run',
    { argv, stdin_text: stdinText, timeout_s: timeoutS },
    { timeout: SKILL_TIMEOUT },
  );

/* ── 子代理 ─────────────────────────────────────────────────── */

/** 子代理清单：`[{name, description, tools[], middleware[], skills[]}]` */
export async function getSubagents() {
  const data = await httpGet('/api/v1/subagents');
  return Array.isArray(data) ? data : [];
}
