// 浏览器可执行文件探测（E2E / 截图共用）
//
// 背景：原先 shot.mjs 里只硬编码了 3 条 Windows 路径，在 Linux 上 browser 为
// undefined，spawn 直接抛 "The first argument must be of type string"，
// 提示信息完全无法定位问题。这里集中处理并给出可执行的修复建议。
//
// 探测顺序（先到先得）：
//   1. 环境变量 CHROME_PATH（绝对路径优先，便于 CI 指定）
//   2. Windows 常见安装路径（原 shot.mjs 的 3 条）
//   3. Linux / macOS 常见安装路径
//   4. Playwright 缓存（/root/.cache/ms-playwright/chromium-*/...）
//   5. PATH 里的 chromium / google-chrome / microsoft-edge
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync, spawnSync } from 'node:child_process';

const WIN_CANDIDATES = [
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
];

const NIX_CANDIDATES = [
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
  '/usr/bin/microsoft-edge',
  '/snap/bin/chromium',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
];

const PATH_NAMES = ['chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable', 'microsoft-edge'];

/** Playwright 缓存里的 chromium（结构随版本变化，用 glob 目录名匹配） */
function playwrightCandidates() {
  const roots = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    path.join(os.homedir(), '.cache', 'ms-playwright'),
    path.join(os.homedir(), 'Library', 'Caches', 'ms-playwright'),
    path.join(os.homedir(), 'AppData', 'Local', 'ms-playwright'),
  ].filter(Boolean);

  const out = [];
  for (const root of roots) {
    let entries = [];
    try {
      entries = fs.readdirSync(root);
    } catch {
      continue;
    }
    // chromium-1223 优先于 chromium_headless_shell-*（后者不带完整 headless 能力时兼容性更好）
    const dirs = entries
      .filter((d) => /^chromium-\d+$/.test(d))
      .sort((a, b) => Number(b.split('-')[1]) - Number(a.split('-')[1]));
    for (const d of dirs) {
      out.push(
        path.join(root, d, 'chrome-linux64', 'chrome'),
        path.join(root, d, 'chrome-linux', 'chrome'),
        path.join(root, d, 'chrome-mac', 'Chromium.app', 'Contents', 'MacOS', 'Chromium'),
        path.join(root, d, 'chrome-win', 'chrome.exe'),
      );
    }
    const shells = entries
      .filter((d) => /^chromium_headless_shell-\d+$/.test(d))
      .sort((a, b) => Number(b.split('-').pop()) - Number(a.split('-').pop()));
    for (const d of shells) {
      out.push(
        path.join(root, d, 'chrome-headless-shell-linux64', 'chrome-headless-shell'),
        path.join(root, d, 'chrome-linux', 'headless_shell'),
        path.join(root, d, 'chrome-win', 'chrome-headless-shell.exe'),
      );
    }
  }
  return out;
}

function fromPath() {
  for (const name of PATH_NAMES) {
    try {
      const p = execFileSync(process.platform === 'win32' ? 'where' : 'which', [name], {
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'ignore'],
      })
        .split(/\r?\n/)[0]
        .trim();
      if (p && fs.existsSync(p)) return p;
    } catch {
      /* 未安装，继续 */
    }
  }
  return null;
}

/**
 * 解析浏览器路径。
 * @returns {{bin: string, source: string}}
 * @throws {Error} 找不到时抛错，消息里带全部探测过的路径与安装建议
 */
export function resolveBrowser({ required = true } = {}) {
  const tried = [];

  if (process.env.CHROME_PATH) {
    tried.push(`CHROME_PATH=${process.env.CHROME_PATH}`);
    if (fs.existsSync(process.env.CHROME_PATH)) {
      return { bin: process.env.CHROME_PATH, source: 'CHROME_PATH' };
    }
  }
  for (const p of [...WIN_CANDIDATES, ...NIX_CANDIDATES]) {
    tried.push(p);
    if (fs.existsSync(p)) return { bin: p, source: 'common-path' };
  }
  for (const p of playwrightCandidates()) {
    tried.push(p);
    if (fs.existsSync(p)) return { bin: p, source: 'playwright-cache' };
  }
  const fromEnv = fromPath();
  if (fromEnv) return { bin: fromEnv, source: 'PATH' };

  if (!required) return { bin: null, source: 'missing' };

  throw new Error(
    [
      '找不到 Chrome / Chromium 可执行文件，无法运行 E2E。',
      '',
      '已尝试：',
      ...tried.map((t) => '  - ' + t),
      '',
      '修复方式（任选其一）：',
      '  1. 设置环境变量：export CHROME_PATH=/path/to/chrome',
      '  2. 安装系统浏览器：apt-get install -y chromium',
      '  3. 装 Playwright 浏览器：npx playwright install chromium',
    ].join('\n'),
  );
}

/** 供 preflight 使用：不抛错，只返回结果 */
export function probeBrowser() {
  try {
    const r = resolveBrowser({ required: true });
    return { ok: true, ...r };
  } catch (e) {
    return { ok: false, bin: null, source: 'missing', error: e.message };
  }
}

/** 启动参数（headless=new 在 Chrome 112+ 才有；老版本回落 headless） */
export function launchArgs({ port, profileDir, extra = [] }) {
  return [
    '--headless=new',
    '--disable-gpu',
    '--disable-dev-shm-usage', // 容器内 /dev/shm 只有 64MB，不加会频繁崩
    '--no-sandbox', // 容器里以 root 运行必需
    '--no-first-run',
    '--no-default-browser-check',
    '--hide-scrollbars',
    '--disable-extensions',
    '--remote-debugging-port=' + port,
    '--user-data-dir=' + profileDir,
    'about:blank',
    ...extra,
  ];
}

/**
 * Node 22 之前没有**全局** WebSocket（20.x 需要 `--experimental-websocket`）。
 * 裸 CDP 依赖它，所以需要 CDP 的脚本在入口调一次本函数：
 * 若当前进程里 `WebSocket` 未定义，就用 `--experimental-websocket` 重新拉起自己，
 * 调用方其余代码完全不用关心 Node 版本。
 *
 * 返回 true 表示"已重启，当前进程应当立刻退出"（本函数内部已 process.exit）。
 */
export function ensureWebSocket(label = 'script') {
  if (typeof WebSocket !== 'undefined') return false;
  const scriptArgs = process.argv.slice(1); // [scriptPath, ...args]
  if (process.env.JAC_WS_RELAUNCH === '1') {
    console.error(
      `[${label}] Node ${process.version} 没有全局 WebSocket，且已经用 --experimental-websocket 重启过一次。\n` +
        `           请升级到 Node 22+ 再运行，或手动加 --experimental-websocket。`,
    );
    process.exit(3);
  }
  const r = spawnSync(process.execPath, ['--experimental-websocket', ...scriptArgs], {
    stdio: 'inherit',
    env: { ...process.env, JAC_WS_RELAUNCH: '1' },
  });
  process.exit(r.status === null ? 1 : r.status);
}

/** 需要 CDP 时先等一小会儿，让 Chromium 的调试端口就绪 */
export async function waitForCdp(port, { timeoutMs = 25_000, intervalMs = 250 } = {}) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const ver = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
      if (ver && ver.webSocketDebuggerUrl) return ver;
    } catch {
      /* 还没起来 */
    }
    await new Promise((r) => setTimeout(r, intervalMs));
  }
  throw new Error(`Chromium 调试端口 ${port} 在 ${timeoutMs}ms 内未就绪`);
}

