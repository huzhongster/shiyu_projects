// 桌面视口逐页截图（调试/验收用）：node scripts/shot.mjs <baseUrl> [outDir]
// 例：node scripts/shot.mjs http://127.0.0.1:18082
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { ensureWebSocket, launchArgs, resolveBrowser } from './browser.mjs';

// Node 20 没有全局 WebSocket（CDP 需要）；必要时用 --experimental-websocket 重启自己
ensureWebSocket('shot.mjs');

const BASE = process.argv[2] || 'http://127.0.0.1:18082';
const OUT = process.argv[3] || path.join(process.cwd(), '.shots');
// 规范基准：1512×982；整页截图会按内容高度扩展。
const W = 1512, H = 982, PORT = 9334;
const PAGES = [
  ['overview', '/#/overview', false],
  ['datahub-ingest', '/#/datahub/ingest', false],
  ['datahub-govern', '/#/datahub/govern', false],
  ['datahub-service', '/#/datahub/service', false],
  ['maintenance-foundation', '/#/maintenance/foundation', false],
  ['maintenance-foundation-trend', '/#/maintenance/foundation?source=equip&key=d_ed01_pe201pp101%7Ctemp_c', false],
  ['spc-chart', '/#/spc/chart', false],
  ['spc-alarm3', '/#/spc/alarm3', false],
  ['spc-modal', '/#/spc/alarm3', true],
  ['spc-report', '/#/spc/report', false],
  ['rootcause-engine', '/#/rootcause/engine', false],
  ['rootcause-suggest', '/#/rootcause/suggest', false],
  ['trace-forward', '/#/trace/forward', false],
  ['trace-backward', '/#/trace/backward', false],
  ['trace-chain', '/#/trace/chain', false],
  ['supplier-profile', '/#/supplier/profile', false],
  ['supplier-portrait', '/#/supplier/portrait', false],
  ['supplier-risk', '/#/supplier/risk', false],
  ['supplier-spc', '/#/supplier/spc', false],
  ['maintenance-workshop', '/#/maintenance/workshop', false],
  ['maintenance-health', '/#/maintenance/health', false],
  ['maintenance-tsanomaly', '/#/maintenance/tsanomaly', false],
  ['rectify', '/#/rectify', false],
  ['inspect-plan', '/#/inspect/plan', false],
  ['inspect-run', '/#/inspect/run', false],
  ['inspect-result', '/#/inspect/result', false],
  ['knowledge-graph', '/#/knowledge/graph', false],
  ['knowledge-fmea', '/#/knowledge/fmea', false],
  ['qa', '/#/maintenance/qa', false],
  ['qa-global', '/#/qa', false],
  ['alarm', '/#/alarm', false],
];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

class CDP {
  constructor(url) { this.ws = new WebSocket(url); this.id = 0; this.p = new Map(); }
  open() {
    return new Promise((res, rej) => {
      this.ws.addEventListener('open', () => res());
      this.ws.addEventListener('error', () => rej(new Error('ws error')));
      this.ws.addEventListener('message', (ev) => {
        const m = JSON.parse(ev.data);
        if (m.id && this.p.has(m.id)) {
          const { res, rej } = this.p.get(m.id); this.p.delete(m.id);
          m.error ? rej(new Error(m.error.message)) : res(m.result);
        }
      });
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    return new Promise((res, rej) => {
      this.p.set(id, { res, rej });
      this.ws.send(JSON.stringify(sessionId ? { id, method, params, sessionId } : { id, method, params }));
      setTimeout(() => { if (this.p.has(id)) { this.p.delete(id); rej(new Error(method + ' timeout')); } }, 60000);
    });
  }
}

const { bin: browser } = resolveBrowser(); // 跨平台探测，失败时报清楚的原因
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'shot-'));
const proc = spawn(browser, launchArgs({ port: PORT, profileDir: profile }), { stdio: 'ignore' });

let ver = null;
for (let i = 0; i < 100; i++) {
  try { ver = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json(); if (ver.webSocketDebuggerUrl) break; } catch {}
  await sleep(250);
}
fs.mkdirSync(OUT, { recursive: true });
const cdp = new CDP(ver.webSocketDebuggerUrl);
await cdp.open();
const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
const S = (m, p) => cdp.send(m, p, sessionId);
await S('Page.enable');
await S('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false });

for (const [name, route, click] of PAGES) {
  await S('Page.navigate', { url: BASE + route });
  await sleep(2600);
  if (click) {
    await S('Runtime.evaluate', { expression: "document.querySelector('.btn-alarm')?.click()" });
    await sleep(700);
  }
  // 整页截图（含滚动区）
  const m = await S('Runtime.evaluate', {
    returnByValue: true,
    expression: `(() => { const c=document.querySelector('.content'); if(c){c.style.overflow='visible';c.style.height='auto';}
      const l=document.querySelector('.layout'); if(l) l.style.height='auto';
      return JSON.stringify({h: document.documentElement.scrollHeight}); })()`,
  });
  const h = Math.min(JSON.parse(m.result.value).h, 4000);
  const shot = await S('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: true,
    clip: { x: 0, y: 0, width: W, height: h, scale: 0.55 },
  });
  fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(shot.data, 'base64'));
  console.log('  [shot] %s  %dx%d', name.padEnd(16), W, h);
}

try { await cdp.send('Browser.close'); } catch {}
cdp.ws.close();
setTimeout(() => proc.kill(), 400);
console.log('\n截图输出：' + OUT);
