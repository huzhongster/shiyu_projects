#!/usr/bin/env node
/**
 * tools/e2e_web.mjs —— 前端端到端回归（裸 CDP，零新增 npm 依赖）
 *
 * 为什么自己写而不是 Playwright
 * ----------------------------
 * 仓库已有的 `scripts/shot.mjs` 已经用「Chrome DevTools Protocol + 全局 WebSocket」
 * 完成过整页截图，说明这条路在 Node 20 上零依赖可行。E2E 只需要再多三件事：
 * 收集控制台错误、做 DOM 断言、清缓存后强制重新加载。
 *
 * 单轨制（关键）
 * --------------
 * 前端已不再持有任何本地 mock 包（`src/mock/` 已删除，`src/api/index.js` 只打 `/api/v1`），
 * 所以只有一条轨道：**页面必须从真实后端的业务接口渲染出完整内容**。
 *
 * 因此每页都是全量断言（选择器 / 数量 / 文案 / 报告长度 / canvas 非空），不做“只断外壳”
 * 的降级；后端未实现（501）的接口会让页面停在空态，这属于 FAIL，不能静默通过。
 *
 * 用法
 * ----
 *   node tools/e2e_web.mjs                       # 构建 + 跑全部 27 页
 *   node tools/e2e_web.mjs --pages overview,qa   # 只跑指定页
 *   node tools/e2e_web.mjs --no-build            # 复用现有 dist_e2e（仅调试用，会校验 mtime）
 *   node tools/e2e_web.mjs --strict              # PENDING 也算失败（门禁用这个口径）
 *   node tools/e2e_web.mjs --report-json /tmp/x.json
 *
 * 两种口径（宽容 / 严格）
 * ----------------------
 *   PENDING = 页面本身没毛病，但它调的接口是 501（能力未交付）。
 *   日常调试用宽容口径（PENDING 不红），**门禁用 `--strict`** ——
 *   否则"11 页 PASS + 13 页 PENDING"一样 exit 0，等于一半页面没验过还说通过。
 *
 * 产物：`data/log/regression/e2e/http/*.png` + `e2e_http.json`；构建输出在 `dist_e2e/`
 * （不用 `dist/`，那个是交付产物，必须保持 `VITE_API_BASE` 为空）
 * 退出码：0 全部 PASS（严格口径下且无 PENDING）；1 有 FAIL（或严格口径下有 PENDING）。
 */
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { ensureWebSocket, launchArgs, resolveBrowser, waitForCdp } from '../fronted/jac_poc_web/scripts/browser.mjs';

// Node 20 没有全局 WebSocket；需要的话本函数会用 --experimental-websocket 重启自己
ensureWebSocket('e2e_web.mjs');

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const WEB = path.join(ROOT, 'fronted', 'jac_poc_web');
const OUT_ROOT = path.join(ROOT, 'data', 'log', 'regression');
const API_BASE = process.env.JAC_TEST_BASE || 'http://127.0.0.1:8012';
const VIEWPORT = { width: 1680, height: 1000 };
const CDP_PORT = 9341;
const SERVE_PORTS = [18082, 18083, 18084, 18085];
const READY_TIMEOUT_MS = 25_000;
const PAGE_SETTLE_MS = 2600;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------------------------------------------------- 归档库自清理工具 ---
/**
 * 问答页的 E2E **会真的写库**（点推荐问题 → 后端落 jac_conversation / jac_message）。
 * 跑一次不清理，演示库左栏就多一条一模一样的会话，跑十次多十条。
 * 做法取“水位线”：页面开跑前快照已有 threadId，跑完只删新增的那些。
 */
async function apiFetch(path, init) {
  try {
    const r = await fetch(API_BASE + path, init);
    const text = await r.text();
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch { json = null; }
    return { status: r.status, json };
  } catch (e) {
    return { status: 0, json: null, error: String(e && e.message ? e.message : e) };
  }
}

async function snapshotConversations() {
  const r = await apiFetch('/api/v1/conversations?page_size=200');
  const rows = (r.json && r.json.data) || [];
  if (!Array.isArray(rows) || r.status !== 200) return null;   // 归档库不可用就别勉强删
  return new Set(rows.map((x) => x.threadId));
}

async function cleanupConversations(before) {
  if (!before) return { removed: [], reason: 'snapshot-unavailable' };
  const r = await apiFetch('/api/v1/conversations?page_size=200');
  const rows = (r.json && r.json.data) || [];
  const fresh = rows.filter((x) => !before.has(x.threadId));
  const removed = [];
  const auxRemoved = [];
  for (const c of fresh) {
    // 附件是先落库再提问的，会话删掉不会带走文件，所以要显式清一遍
    try {
      const a = await apiFetch(`/api/v1/attachments?thread_id=${encodeURIComponent(c.threadId)}`);
      for (const item of (a.json && a.json.data && a.json.data.items) || []) {
        const d = await apiFetch('/api/v1/attachments/' + encodeURIComponent(item.attachmentId), { method: 'DELETE' });
        if (d.status === 200) auxRemoved.push(item.attachmentId);
      }
    } catch {
      /* 清理失败不影响判定 */
    }
    const d = await apiFetch(
      '/api/v1/conversations/' + encodeURIComponent(c.threadId) + '?hard=1',
      { method: 'DELETE' },
    );
    if (d.status === 200) removed.push(c.threadId);
  }
  return { removed, attempted: fresh.length, auxRemoved };
}

// ---------------------------------------------------------------- 页面矩阵 ---
/**
 * 覆盖范围 = `src/config/menu.js` 里的**全部菜单与子页**（24 个）+ 2 个数据底座形态（网格 / 深链曲线）。
 * `need` 必须存在；`counts` 最小数量；`text` 必须出现的文案。
 * 这些选择器全部来自 `src/views/*.vue` 的真实模板，所以**选择器失效就说明页面结构变了**，
 * 这正是它们作为回归用例的价值（第一版把 `rootcause/engine` 当成报告页，
 * 对了一个“智能分析报告”—— 报告其实在 `rootcause/suggest`，属于断言写错，已改正）。
 */
const PAGES = [
  {
    name: 'overview',
    route: '/#/overview',
    need: ['.kpi-card', '.panel-title', 'table.tbl'],
    counts: [{ sel: '.kpi-card', min: 4 }, { sel: 'canvas', min: 3 }, { sel: 'table.tbl tbody tr', min: 1 }],
    text: ['每日生产与 NOK 趋势', 'Cpk 低于 1.33'],
  },
  // -- 数据中台（三个子页都是静态展示，不依赖接口）
  {
    name: 'datahub-ingest',
    route: '/#/datahub/ingest',
    need: ['table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 5 }],
    text: ['多源数据接入监控'],
  },
  {
    name: 'datahub-govern',
    route: '/#/datahub/govern',
    need: ['table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 4 }],
    text: ['数据治理与质量校验'],
  },
  {
    name: 'datahub-service',
    route: '/#/datahub/service',
    need: ['table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 4 }],
    text: ['能力服务输出'],
  },
  // -- 数据底座（时序点位）：三层下钻，数据全部来自 InfluxDB 现查。
  //    网格页与曲线页分开两条，因为曲线视图会顶掉网格 DOM（不是弹窗），
  //    写在同一条里会让 `need` 自相矛盾。深链 `?source=&key=` 顺便验了
  //    “刷新/分享链接回到同一条曲线”这条能力。
  {
    name: 'datahub-foundation',
    route: '/#/datahub/foundation',
    need: ['.df-source-card', '.df-tile', '.search-input', '.df-group-head'],
    counts: [
      { sel: '.df-source-card', min: 3 },
      { sel: '.df-tile', min: 20 },
      { sel: '.df-group', min: 2 },
    ],
    text: ['点位清单', '可算能力'],
  },
  {
    name: 'datahub-foundation-trend',
    route: '/#/datahub/foundation?source=tightening&key=LH-01',
    need: ['.df-source-card', '.df-kpis .kpi-card', '.chart canvas'],
    counts: [{ sel: '.df-kpis .kpi-card', min: 7 }, { sel: '.df-trend-title', min: 1 }],
    text: ['实测曲线', '返回网格', '窗口内读数'],
  },
  // -- SPC 三页
  {
    name: 'spc-chart',
    route: '/#/spc/chart',
    need: ['.search-input', '.chart canvas', 'table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 1 }, { sel: 'option', min: 10 }],
    text: ['SPC 控制图与 Cpk 自动计算'],
  },
  {
    name: 'spc-alarm3',
    route: '/#/spc/alarm3',
    need: ['table.tbl', '.btn-alarm'],
    counts: [{ sel: 'table.tbl tbody tr', min: 1 }, { sel: '.btn-alarm', min: 1 }],
    text: ['判异事件'],
    // 交互：点「⚠ 查看根因」→ AlarmModal 必须弹出并带四维根因段落
    click: { selector: '.btn-alarm', maxTries: 6, expect: '.modal', expectMin: 1, expectText: ['事件信息'] },
  },
  {
    name: 'spc-report',
    route: '/#/spc/report',
    need: ['.desc-box'],
    counts: [],
    text: ['自然语言分析报告'],
    // 报告是长文本，desc-box 不能是空壳
    minDescLen: 200,
  },
  // -- 根因分析两页（engine=KPI+FMEA 表，suggest=自然语言报告）
  {
    name: 'rootcause-engine',
    route: '/#/rootcause/engine',
    need: ['.kpi-card', 'table.tbl'],
    counts: [{ sel: '.kpi-card', min: 4 }, { sel: 'table.tbl tbody tr', min: 10 }],
    text: ['失效模式库'],
  },
  {
    name: 'rootcause-suggest',
    route: '/#/rootcause/suggest',
    need: ['.desc-box'],
    counts: [],
    text: ['智能分析报告与决策建议输出'],
    minDescLen: 200,
  },
  // -- 追溯三页
  {
    name: 'trace-backward',
    route: '/#/trace/backward',
    need: ['.chain', '.chain-step', '.search-input'],
    counts: [{ sel: '.chain-step', min: 3 }],
    text: ['反向追溯'],
  },
  {
    name: 'trace-forward',
    route: '/#/trace/forward',
    need: ['table.tbl', '.search-input'],
    counts: [{ sel: 'table.tbl tbody tr', min: 1 }, { sel: 'option', min: 3 }],
    text: ['正向追溯'],
  },
  {
    name: 'trace-chain',
    route: '/#/trace/chain',
    need: ['table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 5 }],
    text: ['追溯链路记录与上链存证'],
  },
  // -- 供应商两页
  {
    name: 'supplier-profile',
    route: '/#/supplier/profile',
    need: ['.search-input', 'table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 10 }, { sel: 'option', min: 3 }],
    text: ['供应商质量画像'],
  },
  {
    // T1 六维画像：红/黄/绿分布 + 画像卡 + 雷达 + 六维明细 + 变更/索赔明细
    name: 'supplier-portrait',
    route: '/#/supplier/portrait',
    need: ['.t1-card', '.t1-band', '.t1-dist', '.chart canvas', 'table.tbl'],
    counts: [
      { sel: '.t1-chip', min: 1 },
      { sel: '.t1-band', min: 1 },
      { sel: '.t1-dim', min: 6 },
      { sel: 'canvas', min: 1 },
    ],
    text: ['T1 级供应商质量画像', '来料合格率', '变更频次', '索赔'],
  },
  {
    name: 'supplier-risk',
    route: '/#/supplier/risk',
    need: ['table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 2 }],
    text: ['风险预警推送记录'],
  },
  // -- 设备维护两页
  {
    name: 'maintenance-health',
    route: '/#/maintenance/health',
    need: ['.chart canvas', 'table.tbl'],
    counts: [{ sel: 'canvas', min: 1 }, { sel: 'table.tbl tbody tr', min: 5 }],
    text: ['设备健康度快照'],
  },
  {
    name: 'maintenance-tsanomaly',
    route: '/#/maintenance/tsanomaly',
    need: ['.chart canvas'],
    counts: [{ sel: 'canvas', min: 1 }],
    text: ['时序异常识别'],
  },
  {
    name: 'rectify',
    route: '/#/rectify',
    need: ['.kpi-card', 'table.tbl'],
    counts: [{ sel: '.kpi-card', min: 3 }, { sel: 'table.tbl tbody tr', min: 8 }],
    text: ['协同整改闭环工单', '已闭环'],
  },
  // -- 知识库两页
  {
    name: 'knowledge-graph',
    route: '/#/knowledge/graph',
    need: ['.chart canvas', '.tag-blue'],
    counts: [{ sel: 'canvas', min: 1 }, { sel: '.tag-blue', min: 6 }],
    text: ['结构化本体知识图谱'],
  },
  {
    name: 'knowledge-fmea',
    route: '/#/knowledge/fmea',
    need: ['table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 10 }],
    text: ['失效模式库'],
  },
  // -- 问答（交互：点推荐问题 → 必须出现用户+机器人两条气泡，且回答真有内容）
  {
    name: 'qa',
    route: '/#/qa',
    need: ['.chat-input', '.chat-wrap', '.qa-sessions', '.chat-attach', '.chat-file-input'],
    // 执行过程时间线：答完自动收起成一行「执行过程 N 步 …」，head 必须还在
    counts: [
      { sel: '.suggest-chip', min: 1 },
      { sel: '.chat-proc__head', min: 1 },
      { sel: '.chat-msg.bot.is-done', min: 1 },
      // 左栏历史会话：本轮问答落库 + 列表刷新后，至少要有当前这一条
      { sel: '.qa-session', min: 1 },
      // 富文本渲染：回答必须走 MarkdownView，且至少渲染出一个小节标题
      // （prompts/system_main.py 强制 4 段结构，正常回答不可能没有标题）
      { sel: '.chat-answer .md', min: 1 },
      { sel: '.chat-answer .md-h', min: 1 },
      // 拖拽上传后待发送的附件 chip：真上传到后端并解析完成后才会渲染出来
      { sel: '.chat-files .chat-file', min: 1 },
    ],
    // 合成的 drop 事件走的是真实业务处理器：File → /api/v1/attachments → 解析 → chip
    drop: {
      files: [{ name: 'e2e-drop.txt', mime: 'text/plain', text: 'E2E 拖拽上传探针\n工单号,数量\nWO-E2E-1,12\n' }],
      settle: 25000,
    },
    text: ['AI智能问答', '执行过程', 'e2e-drop.txt'],
    click: {
      selector: '.suggest-chip',
      maxTries: 1,
      // 真实大模型链路较慢且抖动大（冷启动 3s ~ 25s），这里是「最长等待」而非固定 sleep
      settle: 40000,
      expect: '.chat-msg',
      expectMin: 2,
      // 答完才会打上 is-done（meta 行只在 finally 里写），流式过程中永远不满足
      done: '.chat-msg.bot.is-done',
      expectText: ['整体拧紧合格率'],
      // 反向文案：Agent 挂掉时后端会静默回退规则引擎（答案自带「由规则引擎…兜底」），
      // 页面同样几秒出答案 —— 正向文案和 is-done 都拦不住。
      // 另外再拦一道「Markdown 没渲染成富文本」：把原文直接吐到气泡里时，
      // 表格分隔行 |--- 会以纯文本形式出现在屏幕上。
      forbidText: ['规则引擎', 'Agent 不可用', '兜底路径', '|---'],
      aiMinLen: 40,
    },
    // 用时下限（针对空跑）。历史事故：旧判据（答案长度≥ 40 且不含「正在」）被
    // 新的步骤列表「LLM 第 1 次推理」提前满足，qa 页 3.4s 就绿了，而同一用例
    // 真的等完大模型需 13~17s。所以除了结构化的 is-done 标记，再卡一道时间下限。
    // 2026-11-16 实测 Agent 链路 3.3s（整页约 6s），下限随之降到 4s；主判据仍是
    // is-done + 正/反向文案。
    minMs: 4000,
    // 提问会真的落库 → 跑完把本轮新增的会话删掉（水位线在导航前快照）
    cleanupConversations: true,
  },
  // -- 报警中心（交互：点行内「查看根因」→ 弹窗）
  {
    name: 'alarm',
    route: '/#/alarm',
    need: ['.search-bar', '.alarm-item'],
    counts: [{ sel: '.alarm-item', min: 10 }],
    text: ['共'],
    click: { selector: '.alarm-item .btn-alarm', maxTries: 3, expect: '.modal', expectMin: 1, expectText: ['事件信息'] },
  },
  // -- 例行化巡检中心（计划 / 台账 / 告警闭环三层，全部读真实后端）
  {
    name: 'inspect-plan',
    route: '/#/inspect/plan',
    need: ['table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 5 }],
    text: ['例行化巡检调度', '巡检计划（cron 定时驱动'],
  },
  {
    name: 'inspect-run',
    route: '/#/inspect/run',
    need: ['.filter-select', '.pager', 'table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 1 }, { sel: '.filter-select', min: 3 }],
    text: ['巡检执行台账', '第 1 /'],
  },
  {
    name: 'inspect-result',
    route: '/#/inspect/result',
    need: ['.filter-select', '.pager', 'table.tbl'],
    counts: [{ sel: 'table.tbl tbody tr', min: 1 }, { sel: '.kpi-card', min: 4 }],
    text: ['巡检告警实例', '待处理'],
  },
];

// ------------------------------------------------------------------- 工具 ---
function arg(name, fallback = null) {
  const i = process.argv.indexOf('--' + name);
  if (i === -1) return fallback;
  const next = process.argv[i + 1];
  return next && !next.startsWith('--') ? next : true;
}
const hasFlag = (name) => process.argv.includes('--' + name);

function sh(cmd, args, { cwd = ROOT, env = {}, timeout = 600_000 } = {}) {
  const started = Date.now();
  const r = spawnSync(cmd, args, {
    cwd,
    env: { ...process.env, ...env },
    encoding: 'utf8',
    timeout,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  return {
    cmd: [cmd, ...args].join(' '),
    exit: r.status === null ? -1 : r.status,
    stdout: r.stdout || '',
    stderr: r.stderr || '',
    ms: Date.now() - started,
  };
}

/** 找个能用的本地端口起静态服务器 */
async function serveDist(distDir) {
  const py = process.env.PYTHON || 'python3';
  for (const port of SERVE_PORTS) {
    const proc = spawn(py, ['-m', 'http.server', String(port), '--bind', '127.0.0.1', '-d', distDir], {
      cwd: ROOT,
      stdio: 'ignore',
    });
    const base = `http://127.0.0.1:${port}`;
    for (let i = 0; i < 60; i++) {
      await sleep(120);
      try {
        const r = await fetch(base + '/index.html', { cache: 'no-store' });
        if (r.ok) return { proc, base, port };
      } catch {
        /* 还没起来 */
      }
    }
    try {
      proc.kill();
    } catch {
      /* ignore */
    }
  }
  throw new Error('静态服务器起不来（端口 ' + SERVE_PORTS.join('/') + '）');
}

// --------------------------------------------------------------- CDP 客户端 ---
class CDP {
  constructor(url) {
    this.ws = new WebSocket(url);
    this.id = 0;
    this.pending = new Map();
    this.handlers = new Map();
  }
  open() {
    return new Promise((res, rej) => {
      this.ws.addEventListener('open', () => res());
      this.ws.addEventListener('error', () => rej(new Error('CDP websocket error')));
      this.ws.addEventListener('message', (ev) => {
        let m;
        try {
          m = JSON.parse(ev.data);
        } catch {
          return;
        }
        if (m.id && this.pending.has(m.id)) {
          const { res: ok, rej: bad } = this.pending.get(m.id);
          this.pending.delete(m.id);
          if (m.error) bad(new Error(m.error.message));
          else ok(m.result);
          return;
        }
        if (m.method) {
          const cbs = this.handlers.get(m.method) || [];
          for (const cb of cbs) {
            try {
              cb(m.params, m.sessionId);
            } catch {
              /* handler 自己负责 */
            }
          }
        }
      });
    });
  }
  on(method, cb) {
    if (!this.handlers.has(method)) this.handlers.set(method, []);
    this.handlers.get(method).push(cb);
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    const msg = sessionId ? { id, method, params, sessionId } : { id, method, params };
    return new Promise((res, rej) => {
      this.pending.set(id, { res, rej });
      this.ws.send(JSON.stringify(msg));
      setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          rej(new Error(method + ' 超时'));
        }
      }, 60_000);
    });
  }
}

async function launchChrome(browser) {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'jac-e2e-'));
  const proc = spawn(browser, launchArgs({ port: CDP_PORT, profileDir: profile }), { stdio: 'ignore' });
  const ver = await waitForCdp(CDP_PORT);
  return { proc, profile, ver };
}

// ------------------------------------------------------------ 单页探测脚本 ---
function probeExpression(spec) {
  const need = spec.need || [];
  const counts = spec.counts || [];
  const text = spec.text || [];
  return `(() => {
    const need = ${JSON.stringify(need)};
    const counts = ${JSON.stringify(counts)};
    const wantText = ${JSON.stringify(text)};
    const minDescLen = ${Number(spec.minDescLen || 0)};
    const body = document.body.innerText || '';
    const out = { missing: [], counts: {}, textHit: {}, textLen: body.length,
                  title: document.title, canvases: 0, blankCanvases: 0,
                  descLens: [], route: location.hash,
                  pageHeight: document.documentElement.scrollHeight,
                  topbar: (document.querySelector('.page-title') || {}).innerText || '' };
    for (const s of need) if (!document.querySelector(s)) out.missing.push('缺少 ' + s);
    for (const c of counts) {
      const n = document.querySelectorAll(c.sel).length;
      out.counts[c.sel] = n;
      if (n < c.min) out.missing.push(c.sel + ' 期望≥' + c.min + ' 实际 ' + n);
    }
    for (const t of wantText) {
      out.textHit[t] = body.includes(t);
      if (!body.includes(t)) out.missing.push('文案缺失「' + t + '」');
    }
    out.descLens = [...document.querySelectorAll('.desc-box')].map((d) => (d.innerText || '').length);
    if (minDescLen > 0) {
      const best = out.descLens.length ? Math.max.apply(null, out.descLens) : 0;
      if (best < minDescLen) out.missing.push('.desc-box 内容过短（' + best + ' < ' + minDescLen + '）');
    }
    const cs = [...document.querySelectorAll('canvas')];
    out.canvases = cs.length;
    out.blankCanvases = cs.filter((c) => c.width < 2 || c.height < 2).length;
    return JSON.stringify(out);
  })()`;
}

/** 501/502/503 表示该能力尚未交付：与真正的脚本错误分开计（单列，不抵掉 FAIL） */
function isExpectedPhaseError(text) {
  const t = String(text || '');
  if (
    t.includes('接口错误 501') ||
    t.includes('接口错误 502') ||
    t.includes('接口错误 503') ||
    t.includes('NOT_IMPLEMENTED') ||
    t.includes('50101')
  ) {
    return true;
  }
  // 浏览器的网络层文案："Failed to load resource: the server responded with a status of 501 (Not Implemented)"
  return /status of 50[123]\b/.test(t);
}

/** 良性噪声：favicon 未提供属于静态站常见问题，不算页面缺陷（但会记入 ignored） */
function isBenign(message) {
  const t = String(message || '');
  return t.includes('favicon.ico');
}

// ------------------------------------------------------------------- 主流程 ---
async function runTrack(opts) {
  const startedAt = new Date();
  const outDir = path.join(OUT_ROOT, 'e2e', 'http');
  fs.rmSync(outDir, { recursive: true, force: true });
  fs.mkdirSync(outDir, { recursive: true });

  const report = {
    started_at: startedAt.toISOString(),
    api_base: API_BASE,
    out_dir: outDir,
    build: null,
    browser: null,
    base: null,
    pages: [],
  };

  const log = (...a) => console.log('  [e2e]', ...a);

  // 1) 构建 —— 接口基址与运行时配置都是构建期固化的，先构建再验
  //
  // 注意：这里刻意建到 `dist_e2e/` 而不是 `dist/`。E2E 必须把 `VITE_API_BASE`
  // 钉成绝对地址（页面由 127.0.0.1:18082 的静态服务器提供，后端在 8012），
  // 而交付用的 `dist/` 必须留空（同源相对路径，由网关转发）。
  // 两者共用一个目录的结果是：跑一次 E2E 就把 `127.0.0.1:8012` 烤进了交付产物。
  if (opts.build) {
    const env = { VITE_API_BASE: API_BASE };
    log('build 中…');
    // 直接跑 vite.js 而不是 `npm run build`：node_modules 若从 Windows 拷过来，
    // `.bin/vite` 会丢掉可执行位（sh: 1: vite: Permission denied, exit 126）。
    const viteBin = path.join(WEB, 'node_modules', 'vite', 'bin', 'vite.js');
    const buildArgs = ['build', '--outDir', 'dist_e2e', '--emptyOutDir'];
    const b = fs.existsSync(viteBin)
      ? sh(process.execPath, [viteBin, ...buildArgs], { cwd: WEB, env })
      : sh('npm', ['run', 'build', '--', ...buildArgs], { cwd: WEB, env });
    report.build = { ...b, env, stdout: b.stdout.slice(-2000), stderr: b.stderr.slice(-4000) };
    if (b.exit !== 0) {
      report.build.fresh = false;
      throw new Error(`构建失败（exit ${b.exit}）：\n${(b.stderr || b.stdout).slice(-1500)}`);
    }
  } else {
    report.build = { cmd: '(skipped --no-build)', exit: 0, ms: 0, fresh: null };
    log('跳过构建，复用 dist_e2e/');
  }

  const distDir = path.join(WEB, 'dist_e2e');
  const distIndex = path.join(distDir, 'index.html');
  if (!fs.existsSync(distIndex)) throw new Error('dist_e2e/index.html 不存在，无法验证');
  const mtime = fs.statSync(distIndex).mtime;
  report.build.dist_index_mtime = mtime.toISOString();
  // 防「旧产物冒充新构建」：dist 必须晚于本次运行起点（build 跳过时只记录不强制）
  report.build.fresh = mtime.getTime() >= startedAt.getTime() - 1000;
  if (opts.build && !report.build.fresh) {
    throw new Error(`dist_e2e/index.html 比本次构建还旧（mtime=${mtime.toISOString()}），构建产物可疑`);
  }

  // 2) 起静态服务器
  const { proc: server, base } = await serveDist(distDir);
  report.base = base;
  log('serve', base);

  // 3) 起浏览器
  const browserInfo = resolveBrowser();
  report.browser = browserInfo;
  const { proc: chrome, ver } = await launchChrome(browserInfo.bin);

  const cdp = new CDP(ver.webSocketDebuggerUrl);
  await cdp.open();

  // 事件分发：handler 只注册**一次**，分派给“当前正在探测的页”
  // （早期版本每页都 cdp.on(...)，handler 会线性累积，后面的页会收到前面页残留的事件）
  let collector = null;
  const dispatch = (method) => (params, sid) => {
    if (collector) collector(method, params, sid);
  };
  cdp.on('Runtime.exceptionThrown', dispatch('Runtime.exceptionThrown'));
  // `console.error(...)` 走的是 Runtime.consoleAPICalled，**不会**出现在 Log.entryAdded 里。
  // 早前只订阅 Log.entryAdded，于是 ECharts 抛的「Invalid markLine data」
  // （被 zrender 内部 catch 后改成 console.error）一条都没进记录，页面看起来「0 控制台错误」。
  cdp.on('Runtime.consoleAPICalled', dispatch('Runtime.consoleAPICalled'));
  cdp.on('Log.entryAdded', dispatch('Log.entryAdded'));
  cdp.on('Network.loadingFailed', dispatch('Network.loadingFailed'));

  try {
    for (const spec of opts.pages) {
      const pageStarted = Date.now();
      const rec = {
        name: spec.name,
        route: spec.route,
        status: 'PASS',
        console_errors: [],
        expected_phase_errors: [],
        ignored_errors: [],
        page_errors: [],
        net_errors: [],
        dom: null,
        missing: [],
        click: null,
        screenshot: null,
        ms: 0,
      };
      let sessionId = null;
      try {
        const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
        ({ sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true }));
        const S = (m, p) => cdp.send(m, p, sessionId);

        const collect = (m, p, sid) => {
          if (sid && sessionId && sid !== sessionId) return;
          if (m === 'Runtime.exceptionThrown') {
            const msg = String(p.exceptionDetails?.exception?.description || p.exceptionDetails?.text || '').slice(0, 500);
            // 501 类 rejection 仍单列为 expected_phase_errors，但不再因此把整页降级成 PENDING
            (isExpectedPhaseError(msg) ? rec.expected_phase_errors : rec.page_errors).push(msg);
          } else if (m === 'Runtime.consoleAPICalled') {
            if (p.type !== 'error') return; // warning 只记账不判失败（Vue/ECharts 的告警很多是页面本来就有）
            const msg = 'console.error: ' + (p.args || []).map((a) => String(
              a.value !== undefined ? a.value : (a.description || a.unserializableValue || '')
            )).join(' ').slice(0, 500);
            if (isBenign(msg)) rec.ignored_errors.push(msg);
            else (isExpectedPhaseError(msg) ? rec.expected_phase_errors : rec.console_errors).push(msg);
          } else if (m === 'Log.entryAdded') {
            const e = p.entry || {};
            if (e.level === 'error') {
              const msg = `${e.source || ''}: ${e.text || ''} ${e.url || ''}`.slice(0, 500);
              if (isBenign(msg)) rec.ignored_errors.push(msg);
              else (isExpectedPhaseError(msg) ? rec.expected_phase_errors : rec.console_errors).push(msg);
            }
          } else if (m === 'Network.loadingFailed') {
            if (!p.canceled) rec.net_errors.push(String(p.errorText || '').slice(0, 200));
          }
        };
        collector = collect;

        await S('Page.enable');
        await S('Runtime.enable');
        await S('Log.enable');
        await S('Network.enable');
        await S('Emulation.setDeviceMetricsOverride', { ...VIEWPORT, deviceScaleFactor: 1, mobile: false });
        // 关键：清缓存 + 禁缓存，否则首个文档的静态 import 会被磁盘缓存满足，
        // 拿到的是上一轮构建的 chunk（详见 docs 里的“陈旧模块”排查笔记）
        await S('Network.clearBrowserCache');
        await S('Network.setCacheDisabled', { cacheDisabled: true });

        // 带 cache-buster 的整文档加载：hash-only 跳转不会重新加载文档
        const url = `${base}/?t=${Date.now()}#${spec.route.replace(/^\/?#/, '')}`;
        // 水位线要在导航之前取：页面一挂载就可能已经写了库
        const convBefore = spec.cleanupConversations ? await snapshotConversations() : null;
        await S('Page.navigate', { url });
        await sleep(PAGE_SETTLE_MS);

        if (spec.click) {
          const clk = spec.click;
          const wantMin = clk.expectMin || 1;
          const settle = clk.settle || 600;
          rec.click = { clicked: false, tries: 0, wantMin };
          for (let i = 1; i <= clk.maxTries; i++) {
            rec.click.tries = i;
            await S('Runtime.evaluate', {
              expression: `(() => { const b = document.querySelectorAll('${clk.selector}')[${i - 1}]; if (b) b.click(); return !!b; })()`,
              returnByValue: true,
            });
            // 轮询等待而不是死等：AI 回答耗时抖动很大（冷启动 3s ~ 25s），
            // 固定 sleep(settle) 会在慢回答时读到「正在思考…」的占位气泡而误判失败。
            //
            // 流式页面必须用 `done` 选择器判「答完」：光看「不含正在」会误判 ——
            // 模型推理那一轮，执行过程头的实时行是「LLM 第 1 次推理」，本来就不含“正在”，
            // 而气泡里已流入的几个字就够 aiMinLen 了。
            const doneSel = clk.done || '';
            const probe = `(() => { const ms = [...document.querySelectorAll('${clk.expect}')];
                return JSON.stringify({ n: ms.length,
                  // -1 = 该页没配 done 选择器（非流式页），不做完成校验
                  done: ${doneSel ? `document.querySelectorAll('${doneSel}').length` : -1},
                  // 整个消息列表拼起来：首条常是欢迎语，只看 ms[0] 会漏掉用户自己那句
                  text: ms.map((m) => m.innerText || '').join('\\n').slice(0, 6000),
                  last: ms.length ? (ms[ms.length - 1].innerText || '').slice(0, 4000) : '' }); })()`;
            const needAiLen = clk.aiMinLen || 0;
            const deadline = Date.now() + settle;
            let got = { n: 0, text: '', last: '', done: -1 };
            for (;;) {
              const has = await S('Runtime.evaluate', { returnByValue: true, expression: probe });
              got = JSON.parse(has.result.value);
              const doneOk = !doneSel || got.done > 0;
              const aiReady = doneOk && (!needAiLen || (got.last.length >= needAiLen && !got.last.includes('正在')));
              if (got.n >= wantMin && aiReady) break;
              if (Date.now() >= deadline) break;
              await sleep(700);
            }
            rec.click.done = got.done;
            if (got.n >= wantMin) {
              if (doneSel && !(got.done > 0)) rec.missing.push(`等待 ${settle}ms 仍未出现 ${doneSel}（回答未完成）`);
              rec.click.clicked = true;
              rec.click.found = got.n;
              const wanted = clk.expectText || [];
              rec.click.textHit = {};
              for (const t of wanted) {
                const hit = got.text.includes(t);
                rec.click.textHit[t] = hit;
                if (!hit) rec.missing.push(`交互后文案缺失「${t}」`);
              }
              // 反向文案：出现即失败。专治「静默降级」类假绿 —— 后端 Agent 抛异常后
              // 走规则引擎兜底，页面照样几秒就出答案，正向文案和 is-done 全满足。
              rec.click.forbidHit = {};
              for (const t of clk.forbidText || []) {
                const hit = got.last.includes(t);
                rec.click.forbidHit[t] = hit;
                if (hit) rec.missing.push(`答案出现禁用文案「${t}」（疑似静默降级）`);
              }
              // 最后一条气泡必须是真有内容的回答，而不是空气泡 / 仍停在“正在思考”
              if (clk.aiMinLen && (got.last.length < clk.aiMinLen || got.last.includes('正在'))) {
                rec.click.lastLen = got.last.length;
                rec.missing.push(`回答气泡内容不足（${got.last.length} 字符 < ${clk.aiMinLen}）`);
              }
              break;
            }
          }
          if (!rec.click.clicked) rec.missing.push(`点击 ${clk.selector} 后未出现 ${clk.expect}×${wantMin}`);
        }

        // 拖拽上传（可选）。原生 file chooser 在无头 CDP 里没有可靠入口，
        // 但业务代码真正监听的是 drag/drop 事件，所以用 DataTransfer 造一个
        // 合成 drop 事件就能把「选文件 → 上传 → 解析 → chip 状态」整条链路跑真。
        if (spec.drop) {
          const d = spec.drop;
          const files = (d.files || []).map((f) => ({ name: f.name, mime: f.mime || 'text/plain', text: f.text || '' }));
          const target = d.target || '.chat-input-bar';
          const chip = d.chip || `${d.chipScope || '.chat-files'} .chat-file`;
          await S('Runtime.evaluate', {
            returnByValue: true,
            expression: `(() => {
              const bar = document.querySelector('${target}');
              if (!bar) return JSON.stringify({ ok: false, reason: 'no-target' });
              const dt = new DataTransfer();
              for (const f of ${JSON.stringify(files)}) dt.items.add(new File([f.text], f.name, { type: f.mime }));
              bar.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }));
              bar.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));
              return JSON.stringify({ ok: true });
            })()`,
          });
          const deadline = Date.now() + (d.settle || 25000);
          let got = { n: 0, busy: 0, bad: 0, text: '' };
          for (;;) {
            const r = await S('Runtime.evaluate', {
              returnByValue: true,
              expression: `(() => {
                const cs = [...document.querySelectorAll('${chip}')];
                return JSON.stringify({ n: cs.length,
                  busy: cs.filter((c) => /解析中/.test(c.innerText || '')).length,
                  bad: cs.filter((c) => c.classList.contains('is-bad')).length,
                  text: cs.map((c) => (c.innerText || '').trim()).join(' | ') });
              })()`,
            });
            got = JSON.parse(r.result.value);
            if (got.n >= files.length && got.busy === 0) break;
            if (Date.now() >= deadline) break;
            await sleep(400);
          }
          rec.drop = got;
          if (got.n < files.length) rec.missing.push(`拖拽上传后附件 chip 只有 ${got.n} 个（期望 ${files.length}）`);
          else if (got.busy) rec.missing.push('附件长期停在「解析中」（上传/解析未结束）');
          if (got.bad) rec.missing.push(`${got.bad} 个附件解析失败（chip.is-bad）`);
        }

        const domRaw = await S('Runtime.evaluate', { expression: probeExpression(spec), returnByValue: true });
        const dom = JSON.parse(domRaw.result.value);
        rec.dom = dom;
        rec.missing.push(...dom.missing);
        if (dom.blankCanvases > 0) rec.missing.push(`${dom.blankCanvases} 个 canvas 尺寸为 0（图表未挂载）`);

        // 截图（含滚动区，缩小到 0.5 控制体积）
        const shot = await S('Page.captureScreenshot', {
          format: 'png',
          captureBeyondViewport: true,
          clip: { x: 0, y: 0, width: VIEWPORT.width, height: Math.min(dom.pageHeight || VIEWPORT.height, 3200), scale: 0.5 },
        });
        const shotPath = path.join(outDir, spec.name + '.png');
        fs.writeFileSync(shotPath, Buffer.from(shot.data, 'base64'));
        rec.screenshot = path.relative(ROOT, shotPath);

        // 跑完清掉本轮新增的会话（属于工具自清理，不计入 missing —— 清理失败
        // 只记日志，不把「后端归档库挂了」伪装成 E2E 失败）
        if (spec.cleanupConversations) {
          rec.cleanup = await cleanupConversations(convBefore);
          if (rec.cleanup.removed && rec.cleanup.removed.length) {
            log(`    ↺ 已清理本轮会话 ${rec.cleanup.removed.length} 条`);
          }
        }

        await cdp.send('Target.closeTarget', { targetId });
      } catch (e) {
        rec.page_errors.push(String(e && e.message ? e.message : e).slice(0, 500));
      } finally {
        collector = null;
      }

      // 判定
      // 用时下限：低于 ``spec.minMs`` 说明「完成」判据被提前满足了，属于假绿。
      rec.ms = Date.now() - pageStarted;
      if (spec.minMs && rec.ms < spec.minMs) {
        rec.missing.push(`用时 ${rec.ms}ms < 下限 ${spec.minMs}ms（疑似空跑：完成判据被提前满足）`);
      }
      const hardFail = rec.page_errors.length > 0 || rec.missing.length > 0 || rec.console_errors.length > 0;
      if (hardFail) rec.status = 'FAIL';
      else if (rec.expected_phase_errors.length > 0) rec.status = 'PENDING';
      report.pages.push(rec);
      const icon = rec.status === 'PASS' ? '✓' : rec.status === 'PENDING' ? '~' : '✗';
      log(`${icon} ${rec.name.padEnd(15)} ${String(rec.ms).padStart(5)}ms  ${
        rec.status === 'FAIL'
          ? 'missing=' + rec.missing.length + ' console=' + rec.console_errors.length + ' page=' + rec.page_errors.length
          : rec.status === 'PENDING'
            ? 'phase-gated=' + rec.expected_phase_errors.length
            : 'ok'
      }`);
      if (rec.status === 'FAIL') {
        for (const m of rec.missing.slice(0, 4)) log('    · ' + m);
        for (const m of rec.console_errors.slice(0, 3)) log('    ! ' + m);
        for (const m of rec.page_errors.slice(0, 3)) log('    ✗ ' + m);
      }
    }
  } finally {
    try {
      await cdp.send('Browser.close');
    } catch {
      /* ignore */
    }
    try {
      cdp.ws.close();
    } catch {
      /* ignore */
    }
    try {
      chrome.kill('SIGKILL');
    } catch {
      /* ignore */
    }
    try {
      server.kill('SIGKILL');
    } catch {
      /* ignore */
    }
  }

  report.finished_at = new Date().toISOString();
  // 让浏览器调试端口彻底释放，否则下次 launchChrome 可能连到正在关闭的实例
  await sleep(800);
  report.totals = {
    pages_total: report.pages.length,
    pages_ok: report.pages.filter((p) => p.status === 'PASS').length,
    pages_pending: report.pages.filter((p) => p.status === 'PENDING').length,
    pages_fail: report.pages.filter((p) => p.status === 'FAIL').length,
    console_errors: report.pages.reduce((a, p) => a + p.console_errors.length, 0),
    expected_phase_errors: report.pages.reduce((a, p) => a + p.expected_phase_errors.length, 0),
    duration_ms: Date.parse(report.finished_at) - Date.parse(report.started_at),
  };
  report.ok = report.totals.pages_fail === 0 && (!opts.strict || report.totals.pages_pending === 0);
  report.strict = !!opts.strict;

  const jsonPath = opts.reportJson || path.join(OUT_ROOT, 'e2e_http.json');
  fs.mkdirSync(path.dirname(jsonPath), { recursive: true });
  fs.writeFileSync(jsonPath, JSON.stringify(report, null, 2), 'utf8');
  report._json_path = path.relative(ROOT, jsonPath);
  return report;
}

// -------------------------------------------------------------------- entry ---
const only = arg('pages', null);
const pages = only ? PAGES.filter((p) => String(only).split(',').includes(p.name)) : PAGES;
if (!pages.length) {
  console.error(`--pages ${only} 没有匹配到任何页面`);
  process.exit(2);
}
const opts = { build: !hasFlag('no-build'), pages, reportJson: arg('report-json', null), strict: hasFlag('strict') };

console.log('前端 E2E 回归（真实后端）：%d 页%s', pages.length, opts.strict ? '（严格口径：PENDING 也算失败）' : '');
let failed = false;
let result = null;
try {
  result = await runTrack(opts);
  console.log(
    `\n${result.totals.pages_ok} PASS / ${result.totals.pages_pending} PENDING / ${result.totals.pages_fail} FAIL` +
      `  控制台错误 ${result.totals.console_errors}（501 类 ${result.totals.expected_phase_errors}）` +
      `  用时 ${(result.totals.duration_ms / 1000).toFixed(1)}s\n      → ${result._json_path}`,
  );
  if (!result.ok) failed = true;
} catch (e) {
  failed = true;
  console.error(`\n运行失败：${e && e.message ? e.message : e}`);
}

const summaryPath = path.join(OUT_ROOT, 'e2e_summary.json');
fs.mkdirSync(path.dirname(summaryPath), { recursive: true });
fs.writeFileSync(
  summaryPath,
  JSON.stringify(
    {
      finished_at: new Date().toISOString(),
      ok: !failed,
      run: result
        ? {
            ok: result.ok,
            totals: result.totals,
            json: result._json_path,
            build: { exit: result.build.exit, fresh: result.build.fresh, ms: result.build.ms },
          }
        : null,
    },
    null,
    2,
  ),
  'utf8',
);
console.log('汇总：' + path.relative(ROOT, summaryPath));
process.exit(failed ? 1 : 0);
