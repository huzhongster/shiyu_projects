/**
 * 生产驾驶舱的静态守卫。
 *
 * 这些断言不替代浏览器 UAT，但能防止最容易“静默坏掉”的几件事：
 * 周期被改回 7/14/30、下游没复用计划窗口、折叠区被压扁、
 * 空数据源被写成 0，以及请求没有走守卫。
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const ROOT = new URL('../', import.meta.url)
const read = (rel) => readFileSync(new URL(rel, ROOT), 'utf8')

const OVERVIEW = 'src/views/production/overview/'

test('驾驶舱保留四个周期：当日 / 7 日 / 15 日 / 30 日', () => {
  const source = read(`${OVERVIEW}useCockpitData.ts`)

  for (const [label, window] of [
    ['当日', '-1d'],
    ['最近7日', '-7d'],
    ['最近15日', '-15d'],
    ['最近30日', '-30d'],
  ]) {
    assert.match(source, new RegExp(`label: '${label}'[^\\n]*window: '${window}'`), `缺周期 ${label}`)
  }
})

test('先取计划窗口，下游复用同一个 start/stop', () => {
  const source = read(`${OVERVIEW}useCockpitData.ts`)

  assert.match(source, /getPlanBoard\(\{/)
  assert.match(source, /currentWindow\.value\?\.start/)
  assert.match(source, /getDowntimeBoard\(\{[\s\S]{0,160}start,[\s\S]{0,80}stop,/)
  assert.match(source, /getQualityOpsOverview\(\{ start, stop \}\)/)
  assert.match(source, /getEolQuality\(\{ start, stop \}\)/)
  assert.match(source, /getOeeReadiness\(\{ start, stop, with_proxy: true \}\)/)
})

test('周期请求有守卫、缓存和逐区块降级', () => {
  const source = read(`${OVERVIEW}useCockpitData.ts`)

  assert.match(source, /useRequestGuard/)
  assert.match(source, /boardGuard\.isCurrent/)
  assert.match(source, /boardGuard\.invalidate\(\)/)
  assert.match(source, /const cache = new Map/)
  assert.match(source, /CACHE_TTL_MS/)
  assert.match(source, /Promise\.allSettled/)
  assert.match(source, /errors\[section\] = errorText\(error\)/)
})

test('空报警源不渲染成 0 停机', () => {
  const source = read(`${OVERVIEW}useCockpitData.ts`)

  assert.match(source, /dataSources\?\.available !== false/)
  assert.match(source, /报警源为空/)
  assert.match(source, /不当作 0 停机/)
})

test('折叠区按内容高度排列，不能被网格压成点击不到的一条线', () => {
  const source = read('src/views/production/index.vue')

  assert.match(source, /align-content:\s*start/)
  assert.match(source, /grid-auto-rows:\s*max-content/)
  assert.match(source, /class="[^"]*prod-page/)
  assert.match(source, /class="[^"]*prod-grid/)
})

test('折叠状态持久化且内容延迟挂载', () => {
  const source = read(`${OVERVIEW}CockpitSection.vue`)

  assert.match(source, /localStorage\.getItem\(storageKey\)/)
  assert.match(source, /localStorage\.setItem\(storageKey/)
  assert.match(source, /v-if="open"/)
  assert.match(source, /aria-expanded/)
})

test('详情区默认全部收起，展开文字可点击且不被操作链接拦截', () => {
  const page = read('src/views/production/index.vue')
  const section = read(`${OVERVIEW}CockpitSection.vue`)

  assert.doesNotMatch(page, /:default-open="true"/, '仍有详情区默认展开')
  assert.match(section, /cockpit-section__action-links[^>]*@click\.stop/)
  assert.match(section, /class="cockpit-section__toggle-text"/)
  assert.doesNotMatch(
    section,
    /class="cockpit-section__actions"\s+@click\.stop/,
    '操作区整体拦截点击会把「展开/收起」一起拦掉',
  )
  assert.match(section, /cockpit\.section\.v2\./, '旧版展开状态未隔离，升级后不会默认收起')
})

test('KPI 分组默认只展开「计划执行」，其他分组可折叠', () => {
  const source = read(`${OVERVIEW}CockpitKpiGrid.vue`)

  assert.match(source, /DEFAULT_OPEN_KEY = 'plan'/)
  assert.match(source, /cockpit\.kpi\.v1\./)
  assert.match(source, /v-if="openMap\[group\.key\]"/)
  assert.match(source, /aria-expanded/)
})

test('报告明确是规则摘要，不伪装成 AI 生成', () => {
  const source = read(`${OVERVIEW}CockpitReport.vue`)

  assert.match(source, /规则摘要/)
  assert.match(source, /不经过大模型/)
  assert.match(source, /report\.bullets/)
})

test('页面保留计划 / 停机 / 质量三个详情入口', () => {
  const source = read('src/views/production/index.vue')

  for (const path of ['/production/plan', '/production/downtime', '/production/quality']) {
    assert.match(source, new RegExp(path.replaceAll('/', '\\/')), `缺入口 ${path}`)
  }
  assert.match(source, /<CockpitHeader/)
  assert.match(source, /<CockpitKpiGrid/)
  assert.match(source, /<CockpitSection/)
})

test('计划/停机查询类型允许相对 window 参数', () => {
  const source = read('src/api/production.ts')
  assert.match(source, /window\?: string/)
})
