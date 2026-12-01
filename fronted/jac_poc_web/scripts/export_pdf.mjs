// 将看板每个菜单页/子页导出为 PDF（一页一图，不裁切、不留白）
// 用法：node scripts/export_pdf.mjs [baseUrl]   默认 http://127.0.0.1:4173（npm run preview）
// 原理：Edge/Chrome 无头 + DevTools 协议。纸张宽度对齐 1680px 视口，
//      高度按页面实际内容高度动态计算，printBackground 保留浅色主题的底色与语义色。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const BASE = path.dirname(__dirname);
const OUT = path.join(BASE, 'pdf_export');
const URL_BASE = (process.argv[2] || 'http://127.0.0.1:4173') + '/index.html';
const PORT = 9333;
const WIDTH = 1680;
const HEIGHT = 1000;
const PX_PER_IN = 96;

const BROWSERS = [
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
];

const VIEWS = [
  ['overview', '', '01_总览驾驶舱'],
  ['datahub', 'ingest', '02-1_数据中台_多源数据接入'],
  ['datahub', 'govern', '02-2_数据中台_数据治理与质量校验'],
  ['datahub', 'service', '02-3_数据中台_能力服务输出'],
  ['spc', 'chart', '03-1_SPC-CPK自动计算'],
  ['spc', 'alarm3', '03-2_三级告警与判异联动'],
  ['spc', 'report', '03-3_自然语言分析报告'],
  ['rootcause', 'engine', '04-1_四维根因分析'],
  ['rootcause', 'suggest', '04-2_智能报告与决策建议'],
  ['trace', 'forward', '05-1_正向追溯'],
  ['trace', 'backward', '05-2_反向追溯'],
  ['trace', 'chain', '05-3_追溯链路与上链存证'],
  ['supplier', 'profile', '06-1_供应商画像指标'],
  ['supplier', 'risk', '06-2_风险分级与预警推送'],
  ['supplier', 'portrait', '06-3_六维质量画像与子件穿透'],
  ['supplier', 'spc', '06-4_供应商SPC控制图'],
  ['maintenance', 'health', '07-1_健康度评分与故障窗口'],
  ['maintenance', 'tsanomaly', '07-2_时序异常识别'],
  ['rectify', '', '08_协同整改闭环管理'],
  ['knowledge', 'graph', '09-1_结构化本体知识图谱'],
  ['knowledge', 'fmea', '09-2_失效模式库与原因库'],
  ['qa', '', '10_知识问答与智能检索'],
  ['alarm', '', '11_报警中心'],
  // 第四项为 true 表示：导出前点击「⚠ 查看根因」按钮，把弹窗一并打印
  ['spc', 'alarm3', '12_弹窗_报警根因与追溯细节_SPC判异', true],
  ['alarm', '', '13_弹窗_报警根因与追溯细节_报警中心', true],
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

class CDP {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.id = 0;
    this.pending = new Map();
  }
  open() {
    return new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', (e) => reject(new Error('WebSocket error')));
      this.ws.addEventListener('message', (ev) => {
        let msg;
        try { msg = JSON.parse(ev.data); } catch { return; }
        if (msg.id && this.pending.has(msg.id)) {
          const { resolve, reject } = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result);
        }
      });
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
      setTimeout(() => {
        if (this.pending.has(id)) { this.pending.delete(id); reject(new Error(method + ' 超时')); }
      }, 60000);
    });
  }
}

function findBrowser() {
  const p = BROWSERS.find((x) => fs.existsSync(x));
  if (!p) { console.error('未找到 Edge / Chrome'); process.exit(1); }
  return p;
}

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = findBrowser();
  console.log('浏览器:', browser);
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'edge-pdf-'));
  const proc = spawn(browser, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--hide-scrollbars', '--remote-debugging-port=' + PORT, '--user-data-dir=' + profile,
    'about:blank',
  ], { stdio: 'ignore' });

  let version = null;
  for (let i = 0; i < 100; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/version`);
      version = await r.json();
      if (version.webSocketDebuggerUrl) break;
    } catch { /* 等待启动 */ }
    await sleep(250);
  }
  if (!version) { proc.kill(); console.error('DevTools 端口未就绪'); process.exit(1); }

  const cdp = new CDP(version.webSocketDebuggerUrl);
  await cdp.open();
  const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
  const S = (m, p) => cdp.send(m, p, sessionId);

  await S('Page.enable');
  await S('Runtime.enable');
  await S('Emulation.setDeviceMetricsOverride', {
    width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: false,
  });

  const okList = [], failList = [];
  for (let i = 0; i < VIEWS.length; i++) {
    const [view, sub, name, withModal] = VIEWS[i];
    const hash = '#/' + view + (sub ? '/' + sub : '');
    const url = `${URL_BASE}?p=${i + 1}${hash}`;
    try {
      await S('Page.navigate', { url });
      // 等待加载 + Vue 挂载 + ECharts 动画完成
      let ready = false;
      for (let k = 0; k < 60; k++) {
        await sleep(200);
        const r = await S('Runtime.evaluate', { expression: 'document.readyState', returnByValue: true });
        if (r.result && r.result.value === 'complete') { ready = true; break; }
      }
      if (!ready) throw new Error('页面加载超时');
      await sleep(1300);

      // 需要弹窗的页面：先点开「⚠ 查看根因」，并强制显示（打印样式默认隐藏弹窗）
      if (withModal) {
        const r = await S('Runtime.evaluate', {
          returnByValue: true,
          expression: `(() => {
            const b = document.querySelector('.btn-alarm');
            if (b) b.click();
            return !!b;
          })()`,
        });
        await sleep(800);
        await S('Runtime.evaluate', {
          expression: `(() => {
            document.querySelectorAll('.modal-mask').forEach(m => {
              m.style.setProperty('display', 'block', 'important');
              const box = m.querySelector('.modal');
              if (box) { box.style.maxHeight = 'none'; box.style.overflow = 'visible'; }
            });
            return true;
          })()`,
          returnByValue: true,
        });
        console.log('       弹窗状态:', r.result.value ? '已打开' : '未找到按钮');
      }

      // 解除内部滚动，量取真实内容高度
      const m = await S('Runtime.evaluate', {
        returnByValue: true,
        expression: `(() => {
          const de = document.documentElement;
          de.style.overflow = 'visible'; document.body.style.overflow = 'visible';
          const L = document.querySelector('.layout'); if (L) L.style.height = 'auto';
          const C = document.querySelector('.content');
          if (C) { C.style.overflow = 'visible'; C.style.height = 'auto'; C.style.maxHeight = 'none'; }
          const canvasN = document.querySelectorAll('canvas').length;
          let h = Math.max(de.scrollHeight, ${HEIGHT});
          const box = document.querySelector('.modal-mask .modal');
          if (box && getComputedStyle(box).display !== 'none') {
            const r = box.getBoundingClientRect();
            h = Math.max(h, Math.ceil(r.bottom + 80), Math.ceil(r.height + 140));
          }
          return JSON.stringify({ w: Math.max(de.scrollWidth, ${WIDTH}), h, canvasN });
        })()`,
      });
      const { w, h, canvasN } = JSON.parse(m.result.value);
      const paperW = Math.max(w, WIDTH) / PX_PER_IN;
      const paperH = Math.min(h + 6, 190 * PX_PER_IN) / PX_PER_IN;

      const pdf = await S('Page.printToPDF', {
        printBackground: true,
        paperWidth: Number(paperW.toFixed(4)),
        paperHeight: Number(paperH.toFixed(4)),
        marginTop: 0, marginBottom: 0, marginLeft: 0, marginRight: 0,
        scale: 1, preferCSSPageSize: false, displayHeaderFooter: false, landscape: false,
      });
      const file = path.join(OUT, name + '.pdf');
      fs.writeFileSync(file, Buffer.from(pdf.data, 'base64'));
      const kb = fs.statSync(file).size / 1024;
      okList.push(name);
      console.log('  [OK] ' + name.padEnd(32) + ' 内容 ' + w + 'x' + h + '  canvas ' + canvasN + '  ' + kb.toFixed(1) + ' KB');
    } catch (e) {
      failList.push(name);
      console.log('  [FAIL] %s  %s', name, e.message);
    }
  }

  console.log('\n完成: %d/%d 页 → %s', okList.length, VIEWS.length, OUT);
  if (failList.length) console.log('失败:', failList.join(', '));
  try { await cdp.send('Browser.close'); } catch { /* ignore */ }
  cdp.ws.close();
  setTimeout(() => proc.kill(), 500);
  if (failList.length) process.exitCode = 1;
}

main().catch((e) => { console.error(e); process.exit(1); });
