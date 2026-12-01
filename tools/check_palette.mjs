#!/usr/bin/env node
/**
 * 品牌色板哨兵。
 *
 * 目的：换肤（黑湖绿 #00C07E → 熔岩橙 #F2681F）之后，防止绿相颜色悄悄回流。
 *
 * 做三件事：
 *  1. 扫描 web/src + web/index.html 里所有 hex / rgb() / rgba() 颜色，
 *     找出「绿相主导」的（G ≥ R+6 且 G ≥ B+6），除非命中允许白名单；
 *  2. 校验 web/src/styles/tokens.css 里的关键品牌令牌等于预期值；
 *  3. 输出令牌层的 WCAG 对比度结论（不阻断，仅提示）。
 *
 * 用法：
 *   node tools/check_palette.mjs          # 人类可读
 *   node tools/check_palette.mjs --json   # 机器可读
 * 退出码：发现未豁免的绿相颜色或令牌偏差时为 1。
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const WEB = path.join(ROOT, 'web')
const TARGETS = [path.join(WEB, 'src'), path.join(WEB, 'index.html')]

/**
 * 允许保留的「绿相」颜色：
 *  - 工序/分类色板（--tag-*、图表序列、追溯节点色）必须色相分散，
 *    强行暖化会让相邻工序无法区分；
 *  - tokens.css 注释里对旧主色的说明属于文档内容，不是生效样式。
 */
const ALLOW = [
  { hex: '#00C3E9', why: '--tag-1 工序青' },
  { hex: '#00BDC2', why: '--tag-6 工序翠' },
  { hex: '#0D9488', why: '--tag-7 工序蓝绿' },
  { hex: '#13C2C2', why: 'Mermaid/图表序列' },
  { hex: '#14B8A6', why: '图表第 6 序列' },
  { hex: '#0C8599', why: '追溯节点色' },
  { hex: '#2F9E44', why: '质量追溯节点色（采购到货）' },
  { hex: '#00C07E', why: 'tokens.css 注释中对旧主色的说明' },
]

const EXPECTED_TOKENS = {
  '--brand-500': '#F2681F',
  '--brand-600': '#D9540F',
  '--brand-active': '#B8430F',
  '--brand-700': '#8C3305',
  '--brand-400': '#F79A6B',
  '--brand-50': '#FFF4EC',
  '--brand-100': '#FFE4D2',
  '--brand-ink': '#A33C08',
  '--sidebar-bg': '#1A1008',
  '--canvas': '#FAF9F8',
  '--text-1': '#211C19',
  '--danger': '#D92D20',
  '--warn': '#E0A100',
  '--scr-bg': '#0F0A06',
  '--scr-panel': '#1A1209',
}

const HEX_RE = /#([0-9a-fA-F]{6})\b/g
const RGB_RE = /rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/g

function walk(target, out = []) {
  if (!fs.existsSync(target)) return out
  const st = fs.statSync(target)
  if (st.isDirectory()) {
    for (const name of fs.readdirSync(target)) walk(path.join(target, name), out)
  } else if (/\.(vue|css|ts|js|html)$/.test(target)) {
    out.push(target)
  }
  return out
}

function isGreenish(r, g, b) {
  if (r + g + b <= 18) return false // 近黑，色相无意义
  return g >= r + 6 && g >= b + 6
}

const allowMap = new Map(ALLOW.map((a) => [a.hex.toUpperCase(), a.why]))
const findings = []
const allowHits = new Map()

const files = TARGETS.flatMap((t) => walk(t))
for (const file of files) {
  const rel = path.relative(ROOT, file)
  const lines = fs.readFileSync(file, 'utf8').split('\n')
  lines.forEach((line, i) => {
    let m
    HEX_RE.lastIndex = 0
    while ((m = HEX_RE.exec(line))) {
      const hex = `#${m[1]}`.toUpperCase()
      const v = parseInt(m[1], 16)
      const [r, g, b] = [v >> 16, (v >> 8) & 255, v & 255]
      if (!isGreenish(r, g, b)) continue
      if (allowMap.has(hex)) {
        allowHits.set(hex, allowMap.get(hex))
        continue
      }
      findings.push({ file: rel, line: i + 1, color: hex, text: line.trim() })
    }
    RGB_RE.lastIndex = 0
    while ((m = RGB_RE.exec(line))) {
      const [r, g, b] = [+m[1], +m[2], +m[3]]
      if (!isGreenish(r, g, b)) continue
      findings.push({ file: rel, line: i + 1, color: `rgb(${r},${g},${b})`, text: line.trim() })
    }
  })
}

// ---- 令牌校验 ----
const tokensCss = fs.readFileSync(path.join(WEB, 'src/styles/tokens.css'), 'utf8')
const tokenProblems = []
for (const [name, want] of Object.entries(EXPECTED_TOKENS)) {
  const re = new RegExp(`${name}\\s*:\\s*([^;]+);`)
  const got = tokensCss.match(re)?.[1]?.trim()
  if (!got) tokenProblems.push({ name, want, got: '(缺失)' })
  else if (got.toUpperCase() !== want.toUpperCase()) tokenProblems.push({ name, want, got })
}

// ---- 对比度 ----
const lum = (hex) => {
  const v = parseInt(hex.slice(1), 16)
  const ch = [v >> 16, (v >> 8) & 255, v & 255].map((x) => {
    const s = x / 255
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]
}
const contrast = (a, b) => {
  const [l1, l2] = [lum(a), lum(b)]
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)
}
const CONTRAST_PAIRS = [
  ['#211C19', '#FFFFFF', '正文主文字', 4.5],
  ['#5B5551', '#FFFFFF', '正文次文字', 4.5],
  ['#A33C08', '#FFFFFF', '操作链接 --link-action', 4.5],
  ['#D92D20', '#FFFFFF', '危险文字', 4.5],
  ['#F2681F', '#FFFFFF', '品牌橙（13px 文字不达 AA）', 3],
  ['#A89E96', '#1A1008', '侧栏未选中文字', 4.5],
]

const report = {
  scanned: files.length,
  findings,
  allowHits: [...allowHits].map(([hex, why]) => ({ hex, why })),
  tokenProblems,
  contrast: CONTRAST_PAIRS.map(([fg, bg, label, min]) => {
    const ratio = +contrast(fg, bg).toFixed(2)
    return { fg, bg, label, ratio, min, pass: ratio >= min }
  }),
}

if (process.argv.includes('--json')) {
  console.log(JSON.stringify(report, null, 2))
} else {
  console.log(`扫描文件：${report.scanned}`)
  console.log('')
  if (findings.length) {
    console.log(`✗ 发现 ${findings.length} 处未豁免的绿相颜色：`)
    for (const f of findings) console.log(`  ${f.file}:${f.line}  ${f.color}   ${f.text}`)
  } else {
    console.log('✓ 未发现未豁免的绿相颜色')
  }
  console.log('')
  console.log('允许保留的绿相（分类/工序色）：')
  for (const a of report.allowHits) console.log(`  ${a.hex}  ${a.why}`)
  console.log('')
  if (tokenProblems.length) {
    console.log('✗ 令牌与预期不一致：')
    for (const p of tokenProblems) console.log(`  ${p.name}  期望 ${p.want}  实际 ${p.got}`)
  } else {
    console.log(`✓ ${Object.keys(EXPECTED_TOKENS).length} 个关键令牌符合预期`)
  }
  console.log('')
  console.log('对比度（WCAG 2.1）：')
  for (const c of report.contrast) {
    console.log(`  ${c.pass ? '✓' : '·'} ${c.fg} on ${c.bg}  ${c.ratio}:1  (≥${c.min})  ${c.label}`)
  }
}

process.exit(findings.length || tokenProblems.length ? 1 : 0)
