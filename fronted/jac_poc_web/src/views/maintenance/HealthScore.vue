<template>
  <div class="hs-page">
    <section class="panel hs-toolbar">
      <div class="hs-toolbar__top">
        <div>
          <div class="hs-eyebrow">{{ t('PdM · 健康度评分模型 health-v1') }}</div>
          <div class="hs-sub">{{ t('用健康分识别设备退化，再用退化指标、趋势和故障窗口解释分数。') }}</div>
        </div>
        <div class="hs-snapshot" v-if="D">
          <span class="hs-dot" :class="{ stale: ageDays > 2 }"></span>
          <span>{{ t('快照') }} <b>{{ D.snapshotDate }}</b> · {{ t('距当前 {n} 天', { n: ageDays }) }}</span>
          <span class="tag tag-blue">{{ t('模型 {v}', { v: modelVersion }) }}</span>
          <span class="tag tag-gray">{{ D.source === 'health_snapshot' ? t('健康日快照') : t('MES 快照') }}</span>
          <span v-if="D.snapshotProduction" class="tag" :class="D.snapshotProduction.manualOverride ? 'tag-yellow' : (D.snapshotProduction.productionDay ? 'tag-green' : 'tag-gray')">
            {{ dayStateLabel(D.snapshotProduction) }}<template v-if="D.snapshotProduction.manualOverride"> · {{ t('手动') }}</template>
          </span>
        </div>
      </div>
      <div class="hs-filters">
        <label class="hs-field"><span>{{ t('快照日') }}</span>
          <select v-model="filters.asof" class="hs-select">
            <option value="">{{ t('最新快照') }}</option>
            <option v-for="d in (D && D.dates) || []" :key="d" :value="d">{{ d }}</option>
          </select>
        </label>
        <label class="hs-field" v-if="lineOptions.length"><span>{{ t('产线') }}</span>
          <select v-model="filters.line" class="hs-select">
            <option value="">{{ t('全部产线') }}</option>
            <option v-for="l in lineOptions" :key="l" :value="l">{{ l }}</option>
          </select>
        </label>
        <label class="hs-field hs-search"><span>{{ t('搜索设备') }}</span>
          <input v-model="filters.q" class="hs-input" :placeholder="t('设备名 / 编码 / 区域')" />
        </label>
        <div class="hs-actions">
          <label class="hs-auto"><input v-model="auto" type="checkbox" />{{ t('自动刷新 60s') }}</label>
          <button class="btn btn-sm" :disabled="loading" @click="load(true)">{{ loading ? t('刷新中…') : t('刷新') }}</button>
        </div>
      </div>
      <div class="hs-filter-state">
        <span class="tag tag-gray">{{ t('共 {n} 台设备', { n: D ? D.stats.equipment : 0 }) }}</span>
        <span v-if="filters.band" class="tag tag-blue">{{ bandLabel(filters.band) }}</span>
        <span v-if="filters.q" class="tag tag-blue">{{ filters.q }}</span>
        <button v-if="filters.band || filters.q || filters.line || filters.asof" class="btn btn-sm" type="button" @click="clearFilters">{{ t('清除筛选') }}</button>
        <span v-if="lastRefresh" class="hs-refresh">{{ t('最近刷新 {time}', { time: lastRefresh }) }}</span>
      </div>
      <div v-if="productionCalendar.length" class="hs-prod-calendar">
        <span class="hs-prod-title">{{ t('最近 14 天生产日历') }}</span>
        <button v-if="canEditCalendar" class="btn btn-sm" type="button" @click="openCalendarModal()">
          {{ t('设置生产日/非生产日') }}
        </button>
        <div class="hs-prod-days">
          <button v-for="p in productionCalendar" :key="p.date" type="button" class="hs-prod-day"
                  :class="{ off: p.productionDay === false, unknown: p.productionDay == null, active: D && p.date === D.snapshotDate, manual: !!p.manualOverride || (p.overrideCount || 0) > 0 }"
                  :disabled="!(p.productionDay && p.hasSnapshot)"
                  :title="dayTitle(p)" @click="selectProdDate(p.date)">
            <b>{{ p.date.slice(5) }}</b>
            <span>{{ dayStateLabel(p) }}</span>
            <small v-if="p.overrideCount">{{ t('手动 {n}', { n: p.overrideCount }) }}</small>
            <small v-else-if="p.productionDay && p.hasSnapshot">{{ t('有快照') }}</small>
          </button>
        </div>
        <span class="hs-prod-hint">{{ t('仅生产日生成健康评分；非生产日不评分、不告警') }}</span>
      </div>
      <div v-if="snapshotManualStale" class="hs-cal-stale">
        {{ t('该日已手动调整为非生产日，但历史快照尚未重算；点击「设置生产日/非生产日」后可立即重算目标日。') }}
      </div>
      <div v-if="err" class="hs-error">{{ t('加载失败：') }}{{ err }} <button class="btn btn-sm" type="button" @click="load(true)">{{ t('重试') }}</button></div>
    </section>

    <div v-if="loading && !D" class="hs-kpis">
      <div v-for="n in 6" :key="'sk' + n" class="panel hs-skeleton"></div>
    </div>

    <template v-if="D">
      <section class="hs-kpis">
        <button v-for="k in kpis" :key="k.key" class="panel kpi-card hs-kpi" :class="k.tone" @click="k.action && k.action()">
          <span class="kpi-label">{{ k.label }}</span>
          <span class="kpi-value">{{ k.value }}<small v-if="k.unit" class="unit">{{ k.unit }}</small></span>
          <span class="kpi-foot">{{ k.foot }}</span>
        </button>
      </section>

      <div class="hs-view-tools">
        <span>{{ t('视图') }}</span>
        <button class="hs-view-btn" @click="expandAll">{{ t('全部展开') }}</button>
        <button class="hs-view-btn" @click="collapseAll">{{ t('全部收起') }}</button>
        <span class="hs-view-hint">{{ t('折叠只隐藏内容，数据仍保留') }}</span>
      </div>

      <section class="hs-top-grid">
        <article class="panel hs-trend-panel">
          <header class="hs-panel-head">
            <div>
              <h3>{{ t('健康度趋势（最近 30 个快照日）') }}</h3>
              <p>{{ t('全厂日均、14 日滚动均值和重点设备；点击日期切换快照。') }}</p>
            </div>
            <div class="hs-head-actions">
              <span v-if="!sections.trend" class="tag tag-gray">{{ t('{n} 个快照 · 最低 {v}', { n: D.healthTrend.length, v: D.stats.min }) }}</span>
              <button class="hs-collapse" :aria-expanded="sections.trend" @click="toggleSection('trend')">
                {{ sections.trend ? t('收起') : t('展开') }}<span class="hs-chevron" :class="{ open: sections.trend }">⌄</span>
              </button>
            </div>
          </header>
          <div ref="trendEl" class="hs-trend" v-show="sections.trend"></div>
        </article>

        <aside class="panel hs-guide">
          <header class="hs-panel-head">
            <div>
              <h3>{{ t('评分口径') }}</h3>
              <p>{{ t('health-v1 · 0–100，越高越健康') }}</p>
            </div>
            <div class="hs-head-actions">
              <span v-if="!sections.guide" class="tag tag-gray">{{ t('权重 60/25/15') }}</span>
              <button class="btn btn-sm" type="button" @click="helpOpen = true">{{ t('查看说明') }}</button>
              <button class="hs-collapse" :aria-expanded="sections.guide" @click="toggleSection('guide')">
                {{ sections.guide ? t('收起') : t('展开') }}<span class="hs-chevron" :class="{ open: sections.guide }">⌄</span>
              </button>
            </div>
          </header>
          <div v-show="sections.guide">
          <div class="hs-formula">
            <b>health =</b>
            <span><i class="hs-weight w-margin">60%</i>{{ t('阈值余量') }}</span>
            <span>+ <i class="hs-weight w-trend">25%</i>{{ t('趋势') }}</span>
            <span>+ <i class="hs-weight w-window">15%</i>{{ t('故障窗口') }}</span>
          </div>
          <div class="hs-band-list">
            <button v-for="b in bandDefs" :key="b.key" class="hs-band-row" :class="{ active: filters.band === b.key }" @click="toggleBand(b.key)">
              <i :class="'hs-band-dot band-' + b.key"></i>
              <span>{{ bandLabel(b.key) }}</span>
              <b>{{ b.count }}</b>
              <small>{{ t('台') }}</small>
            </button>
          </div>
          <p class="hs-guide-note">{{ t('故障窗口、根因和置信度是解释依据，不参与评分。') }}</p>
          </div>
        </aside>
      </section>

      <section class="panel hs-focus" v-if="D.focus">
        <header class="hs-panel-head">
          <div>
            <h3>{{ t('重点设备') }} · {{ D.focus.name || D.focus.equipment }}</h3>
            <p>{{ D.focus.equipment }} · {{ D.focus.station || '—' }} · {{ D.focus.metric }}</p>
          </div>
          <div class="hs-head-actions">
            <span v-if="!sections.focus" class="tag" :class="bandTag(D.focus.scoreBand)">{{ D.focus.score }} · {{ bandLabel(D.focus.scoreBand) }}</span>
            <button class="hs-collapse" :aria-expanded="sections.focus" @click="toggleSection('focus')">
              {{ sections.focus ? t('收起') : t('展开') }}<span class="hs-chevron" :class="{ open: sections.focus }">⌄</span>
            </button>
          </div>
        </header>
        <div class="hs-focus-grid" v-show="sections.focus">
          <div class="hs-focus-scorebox">
            <div class="hs-focus-score" :class="'score-' + D.focus.scoreBand">{{ D.focus.score }}<small>{{ t('分') }}</small></div>
            <div class="hs-focus-delta" :class="deltaTone(D.focus.scoreDelta1d)">{{ deltaText(D.focus.scoreDelta1d) }} {{ t('较上一快照') }}</div>
            <div class="hs-focus-caption">{{ t('模型 {v} · 阈值余量、趋势、窗口加权', { v: modelVersion }) }}</div>
          </div>
          <div class="hs-focus-breakdown">
            <div v-for="c in breakdownRows(D.focus)" :key="c.key" class="hs-bd-row">
              <span class="hs-bd-label">{{ c.label }} <small>{{ c.weight }}</small></span>
              <div class="hs-bd-track"><i :class="'bg-' + c.key" :style="{ width: c.score + '%' }"></i></div>
              <b>{{ c.score }}</b>
            </div>
            <div class="hs-focus-bullet">
              <div class="hs-bullet-labels"><span>{{ t('退化指标当前位置') }}</span><b>{{ D.focus.current }} / {{ D.focus.threshold }} {{ D.focus.unit }}</b></div>
              <div class="hs-bullet-track"><i :style="{ width: ratioPct(D.focus) + '%' }"></i><em :style="{ left: '100%' }"></em></div>
              <small>{{ t('达到阈值的 {n}%', { n: Math.round((D.focus.ratio || 0) * 100) }) }}</small>
            </div>
          </div>
          <div class="hs-focus-facts">
            <div><span>{{ t('故障窗口') }}</span><b><span class="tag" :class="windowTag(D.focus.windowState)">{{ windowLabel(D.focus.windowState) }}</span> {{ D.focus.window }}</b></div>
            <div><span>{{ t('维护窗口') }}</span><b>{{ D.focus.maintain || '—' }}</b></div>
            <div><span>{{ t('根因分类') }}</span><b>{{ D.focus.cause || '—' }}</b></div>
            <div><span>{{ t('置信度') }}</span><b>{{ confidence(D.focus.confidence) }}</b></div>
          </div>
          <div class="hs-focus-actions">
            <button class="btn btn-sm btn-primary" @click="openDrawer(D.focus)">{{ t('查看详情') }}</button>
            <button class="btn btn-sm" @click="goFoundation(D.focus)">{{ t('时序诊断') }}</button>
            <button class="btn btn-sm" @click="router.push('/maintenance/workshop')">{{ t('车间总览') }}</button>
          </div>
        </div>
      </section>

      <section class="panel hs-candidates" v-if="candidates.length || candidateMsg">
        <header class="hs-panel-head">
          <div>
            <h3>{{ t('疑似非生产候选（影子模式）') }}</h3>
            <p>{{ t('来自历史误报样本的结构化候选；确认前不影响评分与告警。') }}</p>
          </div>
          <div class="hs-head-actions">
            <span class="tag tag-gray">{{ t('待确认 {n} 条', { n: candidates.length }) }}</span>
            <button class="btn btn-sm" type="button" @click="loadCandidates">{{ t('刷新候选') }}</button>
          </div>
        </header>
        <div v-if="candidateMsg" class="hs-note">{{ candidateMsg }}</div>
        <div class="hs-table-wrap" v-if="candidates.length">
          <table class="tbl hs-table">
            <thead><tr><th>{{ t('窗口') }}</th><th>{{ t('设备 / 区域') }}</th><th>{{ t('置信度') }}</th><th>{{ t('结构化证据') }}</th><th>{{ t('操作') }}</th></tr></thead>
            <tbody>
              <tr v-for="c in candidates" :key="c.id">
                <td class="mono">{{ shortTime(c.windowStartAt) }} ~ {{ shortTime(c.windowEndAt) }}</td>
                <td><div class="hs-device"><b>{{ c.equipmentId || c.areaName || '—' }}</b><span>{{ c.areaName || c.lineName || '—' }} · {{ c.scope === 'area' ? t('区域级') : t('设备级') }}</span></div></td>
                <td>{{ candidateConfidence(c.confidence) }}</td>
                <td>
                  <div class="hs-candidate-evidence">
                    <span v-for="f in candidateFeatures(c)" :key="f.name" class="tag tag-gray">{{ f.label }} {{ f.value }}</span>
                  </div>
                  <small class="hs-muted">{{ c.reasonCode }}</small>
                </td>
                <td style="white-space:nowrap">
                  <button class="btn btn-sm btn-primary" type="button" :disabled="candidateBusy === c.id" @click="confirmCandidate(c)">{{ t('确认') }}</button>
                  <button class="btn btn-sm" type="button" :disabled="candidateBusy === c.id" @click="rejectCandidate(c)">{{ t('驳回') }}</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel hs-table-panel">
        <header class="hs-panel-head">
          <div>
            <h3>{{ t('设备健康度清单') }}</h3>
            <p>{{ t('按分数升序；点击任一行查看评分构成与故障窗口。') }}</p>
          </div>
          <div class="hs-head-actions">
            <span v-if="!sections.table" class="tag tag-gray">{{ t('{n} 台 · {b} 正常 / {w} 关注', { n: D.stats.equipment, b: D.stats.bands.normal, w: D.stats.bands.watch }) }}</span>
            <div class="hs-table-tools">
              <select v-model="sort.key" class="hs-select hs-select--sm">
                <option value="score">{{ t('按健康度') }}</option>
                <option value="ratio">{{ t('按阈值比') }}</option>
                <option value="confidence">{{ t('按置信度') }}</option>
              </select>
              <button class="hs-sort" @click="sort.dir = sort.dir === 'asc' ? 'desc' : 'asc'">{{ sort.dir === 'asc' ? '↑' : '↓' }}</button>
            </div>
            <button class="hs-collapse" :aria-expanded="sections.table" @click="toggleSection('table')">
              {{ sections.table ? t('收起') : t('展开') }}<span class="hs-chevron" :class="{ open: sections.table }">⌄</span>
            </button>
          </div>
        </header>
        <div v-show="sections.table">
        <AppTabs :model-value="filters.band || 'all'" :items="bandTabs" :aria-label="t('健康度')" @update:model-value="setBand" />
        <div class="hs-table-wrap">
          <table class="tbl hs-table">
            <thead>
              <tr>
                <th>{{ t('设备') }}</th>
                <th class="hs-sortable" @click="setSort('score')">{{ t('健康度') }} <i v-if="sort.key === 'score'">{{ sort.dir === 'asc' ? '↑' : '↓' }}</i></th>
                <th>{{ t('评分构成') }}</th>
                <th>{{ t('退化指标 / 阈值') }}</th>
                <th>{{ t('故障窗口') }}</th>
                <th>{{ t('维护窗口') }}</th>
                <th>{{ t('根因') }}</th>
                <th>{{ t('置信度') }}</th>
                <th>{{ t('操作') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in pagedRows" :key="r.equipment" :class="{ 'row-alarm': r.scoreBand === 'fault', 'row-warn': r.scoreBand === 'warning' }" tabindex="0" @click="openDrawer(r)" @keydown.enter="openDrawer(r)">
                <td>
                  <div class="hs-device"><b>{{ r.name }}</b><span>{{ r.equipment }}</span><small>{{ r.station || '—' }}</small>
                    <span v-if="r.maskReason" class="tag" :class="r.maskReason === 'manual_nonprod' ? 'tag-yellow' : 'tag-gray'">{{ maskReasonLabel(r.maskReason) }}</span>
                    <span v-else-if="r.calendarSource === 'manual_override'" class="tag tag-yellow">{{ t('手动生产日') }}</span>
                  </div>
                </td>
                <td>
                  <div class="hs-score-cell">
                    <b :class="'score-' + r.scoreBand">{{ r.score }}</b>
                    <span class="tag" :class="bandTag(r.scoreBand)">{{ bandLabel(r.scoreBand) }}</span>
                    <small :class="deltaTone(r.scoreDelta1d)">{{ deltaText(r.scoreDelta1d) }}</small>
                    <svg viewBox="0 0 80 20" class="hs-spark"><polyline :points="sparkline(r.scoreHistory)" fill="none" :stroke="sparkColor(r.score)" stroke-width="1.5" /></svg>
                  </div>
                </td>
                <td><div class="hs-mini-bars" v-if="r.scoreBreakdown"><i class="bg-margin" :style="{ width: r.scoreBreakdown.margin.score + '%' }" /><i class="bg-trend" :style="{ width: r.scoreBreakdown.trend.score + '%' }" /><i class="bg-window" :style="{ width: r.scoreBreakdown.window.score + '%' }" /></div><small class="hs-muted">{{ r.scoreBreakdown ? `${r.scoreBreakdown.margin.score} / ${r.scoreBreakdown.trend.score} / ${r.scoreBreakdown.window.score}` : '—' }}</small></td>
                <td><div class="hs-metric"><b>{{ r.current }} / {{ r.threshold }} {{ r.unit }}</b><span :class="{ bad: r.exceeded }">{{ r.exceeded ? t('已越限') : t('阈值内') }} · {{ Math.round((r.ratio || 0) * 100) }}%</span></div></td>
                <td><span class="tag" :class="windowTag(r.windowState)">{{ windowLabel(r.windowState) }}</span><small class="hs-block-text">{{ r.window || '—' }}</small></td>
                <td>{{ r.maintain || '—' }}</td>
                <td>{{ r.cause || '—' }}</td>
                <td>{{ confidence(r.confidence) }}</td>
                <td><button class="btn btn-sm" type="button" @click.stop="openDrawer(r)">{{ t('查看') }}</button></td>
              </tr>
              <tr v-if="!pagedRows.length"><td colspan="9" class="hs-empty">{{ t('没有匹配设备') }}</td></tr>
            </tbody>
          </table>
        </div>
        <AppPager
          :page="page"
          :pages="pageCount"
          :total="filteredRows.length"
          :total-label="t('pager.devices', { n: filteredRows.length })"
          :aria-label="t('设备健康度清单')"
          @change="page = $event"
        />
        </div>
      </section>

      <section class="panel hs-foot">
        <div class="hs-foot-head">
          <div class="hs-foot-title">{{ t('评分口径与数据边界') }}</div>
          <div class="hs-head-actions">
            <span v-if="!sections.notes" class="tag tag-gray">{{ t('评分 / 数据边界') }}</span>
            <button class="hs-collapse" :aria-expanded="sections.notes" @click="toggleSection('notes')">
              {{ sections.notes ? t('收起') : t('展开') }}<span class="hs-chevron" :class="{ open: sections.notes }">⌄</span>
            </button>
          </div>
        </div>
        <div class="hs-foot-body" v-show="sections.notes">
          <div><b>{{ t('评分口径') }}</b>{{ t('health-v1 = 60% 阈值余量 + 25% 趋势 + 15% 故障窗口；分档 ≥85 正常、70–84.9 关注、55–69.9 预警、<55 故障。') }}</div>
          <div><b>{{ t('数据边界') }}</b>{{ t('来自 mes_equipment_health 日快照，当日可评分 {d} 台 / 台账设备 {e} 台（覆盖率 {p}%），共 {s} 个快照日；快照截止 {date}，不代表设备此刻在线。', { d: (D.stats.coverage || {}).scored || D.stats.equipment, e: (D.stats.coverage || {}).expected || D.stats.equipment, p: Math.round(((D.stats.coverage || {}).ratio || 0) * 100), s: D.stats.snapshots, date: D.snapshotDate }) }}</div>
          <button class="btn btn-sm" type="button" @click="helpOpen = true">{{ t('查看完整评分说明') }}</button>
        </div>
      </section>
    </template>

    <div v-else-if="err" class="panel hs-fatal"><b>{{ t('健康度数据加载失败') }}</b><p>{{ err }}</p><button class="btn btn-sm" @click="load(true)">{{ t('重试') }}</button></div>

    <Teleport to="body">
      <div v-if="drawer" class="modal-mask" @click.self="drawer = null">
        <div class="modal hs-drawer" role="dialog" aria-modal="true" :aria-label="t('设备健康度详情')">
          <div class="modal-head">
            <div><h3>{{ drawer.name || drawer.equipment }}</h3><div class="hs-drawer-code">{{ drawer.equipment }} · {{ drawer.station || '—' }}</div></div>
            <button class="modal-close" :aria-label="t('关闭')" @click="drawer = null">×</button>
          </div>
          <div class="modal-body">
            <div class="hs-drawer-hero">
              <div><b :class="'score-' + drawer.scoreBand">{{ drawer.score }}</b><span>{{ t('分') }}</span><span class="tag" :class="bandTag(drawer.scoreBand)">{{ bandLabel(drawer.scoreBand) }}</span></div>
              <small>{{ t('模型 {v} · 旧分 {old} → 新分 {new}', { v: drawer.scoreVersion || modelVersion, old: drawer.scoreLegacy == null ? '—' : drawer.scoreLegacy, new: drawer.score }) }}</small>
            </div>
            <section class="hs-drawer-section">
              <h4>{{ t('评分构成') }}</h4>
              <div class="hs-stack" v-if="drawer.scoreBreakdown">
                <i v-for="s in stackSegments(drawer)" :key="s.key" :class="'bg-' + s.key" :style="{ width: s.width + '%' }" :title="s.label" />
              </div>
              <div class="hs-bd-table" v-if="drawer.scoreBreakdown">
                <div v-for="c in breakdownRows(drawer)" :key="c.key" class="hs-bd-table-row">
                  <span><i :class="'bg-' + c.key" />{{ c.label }}<small>{{ c.weight }}</small></span>
                  <b>{{ c.score }}</b>
                  <span>{{ c.detail }}</span>
                  <em>{{ c.weighted }}</em>
                </div>
                <div class="hs-bd-table-row total"><span>{{ t('加权总分') }}</span><b>{{ drawer.scoreBreakdown.total }}</b><span /><em>{{ drawer.score }}</em></div>
              </div>
            </section>
            <section class="hs-drawer-section">
              <h4>{{ t('近 7 次健康分') }} <button class="hs-link" @click="helpOpen = true">{{ t('口径') }}</button></h4>
              <div class="hs-drawer-history">
                <svg viewBox="0 0 340 50" class="hs-history-chart"><polyline :points="sparkline(drawer.scoreHistory, 340, 44)" fill="none" :stroke="sparkColor(drawer.score)" stroke-width="2" /></svg>
                <div class="hs-history-labels"><span v-for="h in drawer.scoreHistory" :key="h.date">{{ h.date.slice(5) }}<b>{{ h.score }}</b></span></div>
              </div>
            </section>
            <section class="hs-drawer-section">
              <h4>{{ t('判断依据（不参与评分）') }}</h4>
              <div class="hs-drawer-facts">
                <div><span>{{ t('退化指标') }}</span><b>{{ drawer.metric }} · {{ drawer.current }} / {{ drawer.threshold }} {{ drawer.unit }}</b></div>
                <div><span>{{ t('故障窗口') }}</span><b><span class="tag" :class="windowTag(drawer.windowState)">{{ windowLabel(drawer.windowState) }}</span> {{ drawer.window || '—' }}</b></div>
                <div><span>{{ t('维护窗口') }}</span><b>{{ drawer.maintain || '—' }}</b></div>
                <div><span>{{ t('根因分类') }}</span><b>{{ drawer.cause || '—' }}</b></div>
                <div><span>{{ t('置信度') }}</span><b>{{ confidence(drawer.confidence) }}</b></div>
                <div><span>{{ t('快照日') }}</span><b>{{ drawer.date }}</b></div>
                <div v-if="drawer.maskReason"><span>{{ t('掩码原因') }}</span><b>{{ maskReasonLabel(drawer.maskReason) }}</b></div>
                <div v-if="drawer.calendarSource"><span>{{ t('日历来源') }}</span><b>{{ calendarSourceLabel(drawer.calendarSource) }}</b></div>
                <div v-if="drawer.manualOverride"><span>{{ t('手动覆盖') }}</span><b>{{ dayStateLabel(drawer.manualOverride) }} · {{ drawer.manualOverride.reasonLabel || drawer.manualOverride.reasonCode }}<template v-if="drawer.manualOverride.updatedBy"> · {{ drawer.manualOverride.updatedBy }}</template></b></div>
                <div v-if="drawer.activeSamples != null"><span>{{ t('有效 / 排除样本') }}</span><b>{{ drawer.activeSamples }} / {{ drawer.excludedSamples ?? 0 }}</b></div>
                <div v-if="drawer.usedFallbackMetric"><span>{{ t('指标回退') }}</span><b>{{ t('已回退') }}</b></div>
                <div v-if="drawer.maskVersion"><span>{{ t('掩码版本') }}</span><b>{{ drawer.maskVersion }}</b></div>
              </div>
            </section>
            <div class="hs-drawer-actions">
              <button class="btn btn-sm btn-primary" @click="goFoundation(drawer)">{{ t('时序诊断') }}</button>
              <button class="btn btn-sm" @click="router.push('/alarm'); drawer = null">{{ t('报警中心') }}</button>
              <button class="btn btn-sm" @click="drawer = null">{{ t('关闭') }}</button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <Teleport to="body">
      <div v-if="helpOpen" class="modal-mask" @click.self="helpOpen = false">
        <div class="modal hs-help" role="dialog" aria-modal="true" :aria-label="t('健康度评分说明')">
          <div class="modal-head"><div><h3>{{ t('健康度评分说明') }}</h3><div class="hs-drawer-code">{{ t('模型 health-v1 · 0–100') }}</div></div><button class="modal-close" :aria-label="t('关闭')" @click="helpOpen = false">×</button></div>
          <div class="modal-body">
            <section class="hs-drawer-section"><h4>{{ t('公式') }}</h4><p class="hs-help-formula">健康分 = 0.60 × 阈值余量分 + 0.25 × 趋势分 + 0.15 × 故障窗口分</p><p>{{ t('阈值余量分 = clamp(100 × (1.8 − current/threshold) / (1.8 − 0.4), 0, 100)；趋势分看最近 14 个快照日的 ratio 斜率；窗口分只在存在未处置故障窗口时扣分。') }}</p></section>
            <section class="hs-drawer-section"><h4>{{ t('分档与含义') }}</h4><div class="hs-help-bands"><span><i class="band-normal" />正常 ≥85</span><span><i class="band-watch" />关注 70–84.9</span><span><i class="band-warning" />预警 55–69.9</span><span><i class="band-fault" />故障 <55</span></div></section>
            <section class="hs-drawer-section"><h4>{{ t('数据边界') }}</h4><p>{{ t('评分来自 mes_equipment_health 的设备日快照，不是 TDengine 实时在线模型。当日可评分 {d} 台 / 台账设备 {e} 台（覆盖率 {p}%）；快照截止 {date}。', { d: D ? ((D.stats.coverage || {}).scored || D.stats.equipment) : '—', e: D ? ((D.stats.coverage || {}).expected || D.stats.equipment) : '—', p: D ? Math.round(((D.stats.coverage || {}).ratio || 0) * 100) : 0, date: D ? D.snapshotDate : '—' }) }}</p><p class="hs-note">{{ t('故障窗口、维护窗口、根因分类和置信度是解释依据，不参与加权；置信度也不是分数。') }}</p></section>
          </div>
        </div>
      </div>
    </Teleport>

    <ProductionCalendarOverrideModal
      :open="calendarModalOpen"
      :base-date="calendarBaseDate"
      @close="calendarModalOpen = false"
      @changed="load(true)"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import {
  confirmNonprodCandidate, getEquipment, getNonprodCandidates,
  getTsPoints, rejectNonprodCandidate,
} from '@/api';
import { hasPermission } from '@/store/auth';
import { baseAxis, CHART_TEXT, mountChart, useChartCleanup } from '@/utils/chart';
import { useLocale } from '@/i18n';
import {
  flattenEquipDevices, guessHealthTsDevice, guessHealthTsTarget,
  resolveHealthTsDevice, resolveHealthTsTarget,
} from '@/utils/healthTsLink';
import AppTabs from '@/components/ui/AppTabs.vue';
import AppPager from '@/components/ui/AppPager.vue';
import ProductionCalendarOverrideModal from '@/components/maintenance/ProductionCalendarOverrideModal.vue';

const { t, lang } = useLocale();
const route = useRoute();
const router = useRouter();
const D = ref(null);
const err = ref('');
const loading = ref(false);
const lastRefresh = ref('');
const ageDays = computed(() => (D.value && D.value.freshness ? D.value.freshness.ageDays : 0));
const trendEl = ref(null);
const trendChart = ref(null);
const drawer = ref(null);
const helpOpen = ref(false);
const candidates = ref([]);
const candidateMsg = ref('');
const candidateBusy = ref(null);
const calendarModalOpen = ref(false);
const calendarBaseDate = ref('');
const canEditCalendar = computed(() => hasPermission('warning:silence'));
const auto = ref(false);
const page = ref(1);
const PAGE_SIZE = 10;
const sort = reactive({ key: 'score', dir: 'asc' });
const modelVersion = computed(() => (D.value && D.value.focus && D.value.focus.scoreVersion) || 'health-v1');
const filters = reactive({
  asof: String(route.query.asof || ''),
  line: String(route.query.line || ''),
  band: String(route.query.band || ''),
  q: String(route.query.q || ''),
});

/** 页面分区折叠：默认先看到 KPI、重点设备和清单；趋势/口径/底注收起 */
const HEALTH_SECTION_KEY = 'jac.health.sections';
const DEFAULT_HEALTH_SECTIONS = { trend: false, guide: false, focus: true, table: true, notes: false };
function readHealthSections() {
  try {
    const saved = JSON.parse(localStorage.getItem(HEALTH_SECTION_KEY) || '{}');
    return { ...DEFAULT_HEALTH_SECTIONS, ...(saved && typeof saved === 'object' ? saved : {}) };
  } catch {
    return { ...DEFAULT_HEALTH_SECTIONS };
  }
}
const sections = reactive(readHealthSections());
function saveSections() {
  try { localStorage.setItem(HEALTH_SECTION_KEY, JSON.stringify(sections)); } catch { /* 隐私模式 */ }
}
function toggleSection(key) {
  sections[key] = !sections[key];
  saveSections();
  if (key === 'trend' && sections.trend) {
    nextTick(() => { renderTrend(); trendChart.value?.resize(); });
  }
}
function expandAll() {
  for (const key of Object.keys(sections)) sections[key] = true;
  saveSections();
  nextTick(() => { renderTrend(); trendChart.value?.resize(); });
}
function collapseAll() {
  for (const key of Object.keys(sections)) sections[key] = false;
  saveSections();
}
watch(sections, saveSections, { deep: true });
let timer = null;
let seq = 0;
let ready = false;

const lineOptions = computed(() => (D.value && D.value.stats.lines) || []);
const productionCalendar = computed(() => (D.value && D.value.productionCalendar) || []);
const snapshotManualStale = computed(() => {
  const sp = D.value && D.value.snapshotProduction;
  return Boolean(sp && sp.manualOverride && sp.productionDay === false
    && D.value && (D.value.latest || []).length > 0);
});
function dayStateLabel(p) {
  if (!p || p.productionDay == null) return t('日历未知');
  return p.productionDay ? t('生产日') : t('非生产日');
}
function calendarSourceLabel(src) {
  return {
    manual_override: t('手动覆盖'),
    weekday_rule: t('工作日规则'),
    mes_calendar: t('MES 排产日历'),
    fail_open: t('日历不可用（按生产处理）'),
  }[src] || src;
}
function dayTitle(p) {
  if (!p) return '';
  const parts = [];
  if (p.manualOverride) {
    parts.push(dayStateLabel(p));
    const ov = p.manualOverride;
    if (ov.reasonLabel || ov.reasonCode) parts.push(ov.reasonLabel || ov.reasonCode);
    if (ov.updatedBy) parts.push(t('更新人：{u}', { u: ov.updatedBy }));
    if (ov.note) parts.push(ov.note);
    if (p.overrideCount > 1) parts.push(t('共 {n} 项手动覆盖', { n: p.overrideCount }));
    return parts.filter(Boolean).join(' · ');
  }
  if (p.productionDay === false) return t('非生产日：不生成健康评分与告警');
  if (p.productionDay == null) return t('生产日历不可用（按生产处理）');
  const shifts = (p.shifts || []).length ? t('班次 {s}', { s: (p.shifts || []).join('/') }) : '';
  return [t('生产日'), shifts, p.hasSnapshot ? t('有健康快照') : t('该日无健康快照'),
    p.overrideCount ? t('共 {n} 项手动覆盖', { n: p.overrideCount }) : ''].filter(Boolean).join(' · ');
}
function selectProdDate(date) {
  if (!date) return;
  filters.asof = date;
  page.value = 1;
}
function openCalendarModal(date) {
  const d = date || filters.asof
    || (D.value && D.value.snapshotProduction && D.value.snapshotProduction.date)
    || (D.value && D.value.snapshotDate) || '';
  calendarBaseDate.value = String(d).slice(0, 10);
  calendarModalOpen.value = true;
}
const bandDefs = computed(() => ['normal', 'watch', 'warning', 'fault'].map((key) => ({
  key, count: (D.value && D.value.stats.bands && D.value.stats.bands[key]) || 0,
})));
const bandTabs = computed(() => [
  { key: 'all', label: t('全部'), count: (D.value && D.value.stats.equipment) || 0 },
  ...bandDefs.value.map((b) => ({ key: b.key, label: bandLabel(b.key), count: b.count })),
]);
const filteredRows = computed(() => {
  const q = filters.q.trim().toLowerCase();
  const rows = ((D.value && D.value.latest) || []).filter((r) => {
    if (filters.band && r.scoreBand !== filters.band) return false;
    if (!q) return true;
    return [r.name, r.equipment, r.station, r.metric, r.cause].some((v) => String(v || '').toLowerCase().includes(q));
  });
  const dir = sort.dir === 'asc' ? 1 : -1;
  return rows.sort((a, b) => {
    const av = sort.key === 'ratio' ? (a.ratio == null ? -1 : a.ratio)
      : sort.key === 'confidence' ? (a.confidence == null ? -1 : a.confidence) : a.score;
    const bv = sort.key === 'ratio' ? (b.ratio == null ? -1 : b.ratio)
      : sort.key === 'confidence' ? (b.confidence == null ? -1 : b.confidence) : b.score;
    return (av - bv) * dir || String(a.equipment).localeCompare(String(b.equipment));
  });
});
const pageCount = computed(() => Math.max(1, Math.ceil(filteredRows.value.length / PAGE_SIZE)));
const pagedRows = computed(() => filteredRows.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE));

const kpis = computed(() => {
  void lang.value;
  const d = D.value;
  if (!d) return [];
  const s = d.stats;
  const focus = d.focus || {};
  const cov = s.coverage || {};
  return [
    { key: 'online', label: t('当日可评分设备'), value: s.equipment, unit: t('台'), foot: cov.expected ? t('{a}/{b} 台 · 覆盖率 {p}%', { a: cov.scored, b: cov.expected, p: Math.round((cov.ratio || 0) * 100) }) : t('台账设备数不可用'), tone: 'kpi-ok' },
    { key: 'avg', label: t('平均健康度'), value: s.avg, unit: t('分'), foot: t('全厂算术平均 · health-v1'), tone: s.avg < 85 ? 'kpi-warn' : 'kpi-ok' },
    { key: 'min', label: t('最低健康度'), value: s.min, unit: t('分'), foot: focus.equipment || '—', tone: s.min < 70 ? 'kpi-danger' : 'kpi-warn', action: () => openDrawer(focus) },
    { key: 'warning', label: t('预警及以下'), value: (s.bands.warning || 0) + (s.bands.fault || 0), unit: t('台'), foot: t('健康分 < 70'), tone: 'kpi-danger', action: () => { filters.band = 'warning'; } },
    { key: 'exceeded', label: t('退化指标越限'), value: s.exceeded, unit: t('台'), foot: t('current > threshold'), tone: s.exceeded ? 'kpi-warn' : 'kpi-ok' },
    { key: 'windows', label: t('未处置故障窗口'), value: s.windows, unit: t('个'), foot: t('活跃 / 预测窗口'), tone: 'kpi-warn' },
  ];
});

function bandLabelKey() {
  return { normal: '正常', watch: '关注', warning: '预警', fault: '故障', unknown: '未知' };
}
function bandLabel(key) { return t(bandLabelKey()[key] || key); }
function bandTag(key) { return { normal: 'tag-green', watch: 'tag-blue', warning: 'tag-yellow', fault: 'tag-red', unknown: 'tag-gray' }[key] || 'tag-gray'; }
function windowLabel(state) { return { active: t('活跃窗口'), predictive: t('预测窗口'), resolved: t('已处置'), none: t('暂不预警'), unknown: t('未解析') }[state] || t('未解析'); }
function windowTag(state) { return { active: 'tag-red', predictive: 'tag-yellow', resolved: 'tag-green', none: 'tag-gray', unknown: 'tag-gray' }[state] || 'tag-gray'; }
function deltaText(v) { if (v == null) return '—'; return (v > 0 ? '+' : '') + Number(v).toFixed(1); }
function deltaTone(v) { if (v == null || v === 0) return ''; return v > 0 ? 'hs-delta-up' : 'hs-delta-down'; }
function confidence(v) { return v == null ? '—' : Math.round(Number(v) * 100) + '%'; }
function candidateConfidence(v) { return v == null ? '—' : Math.round(Number(v) * 100) + '%'; }
function shortTime(v) { return v ? String(v).slice(5, 16) : '—'; }
function maskReasonLabel(reason) {
  return {
    run_state_stop: t('设备停机'),
    legacy_null_stop_like: t('历史无状态停机'),
    scheduled_nonprod: t('非排产时段'),
    area_silence: t('区域静默'),
    device_window: t('设备非生产窗口'),
    manual_nonprod: t('手动指定非生产日'),
    transition_buffer: t('工艺缓冲'),
  }[reason] || reason;
}
function candidateFeatures(c) {
  const items = (c && c.features && c.features.items) || [];
  const labels = {
    reason_non_production: t('原因码'),
    repeat_false_positive: t('重复误报'),
    manual_silence_overlap: t('人工静默重叠'),
    out_of_shift_pattern: t('非排产时段'),
  };
  return items.map((f) => ({
    name: f.name, label: labels[f.name] || f.name,
    value: typeof f.value === 'number' ? Number(f.value).toFixed(2) : String(f.value),
  }));
}
async function loadCandidates() {
  try {
    const data = await getNonprodCandidates({ status: 'open', days: 30, limit: 20 });
    candidates.value = (data && data.items) || [];
  } catch {
    candidates.value = [];
  }
}
async function confirmCandidate(c) {
  if (!c || candidateBusy.value) return;
  candidateBusy.value = c.id;
  candidateMsg.value = '';
  try {
    await confirmNonprodCandidate(c.id, {});
    candidateMsg.value = t('候选窗口已确认，后续健康评分/告警将按新窗口处理');
    await loadCandidates();
  } catch (e) {
    candidateMsg.value = e.message || String(e);
  } finally {
    candidateBusy.value = null;
  }
}
async function rejectCandidate(c) {
  if (!c || candidateBusy.value) return;
  candidateBusy.value = c.id;
  candidateMsg.value = '';
  try {
    await rejectNonprodCandidate(c.id, { reason: t('人工驳回') });
    candidateMsg.value = t('候选窗口已驳回，已保留负样本');
    await loadCandidates();
  } catch (e) {
    candidateMsg.value = e.message || String(e);
  } finally {
    candidateBusy.value = null;
  }
}
function ratioPct(row) { return Math.max(0, Math.min(100, Number(row.ratio || 0) * 100)); }
function sparkColor(score) { return score < 70 ? '#CC000C' : score < 85 ? '#EB6100' : '#1BA86E'; }
function sparkline(history, width = 80, height = 20) {
  const vals = (history || []).map((x) => Number(x.score)).filter((x) => Number.isFinite(x));
  if (vals.length < 2) return '';
  const min = Math.min(...vals); const max = Math.max(...vals); const span = max - min || 1;
  return vals.map((v, i) => `${(i / (vals.length - 1)) * width},${height - 2 - ((v - min) / span) * (height - 4)}`).join(' ');
}
function breakdownRows(row) {
  const b = row && row.scoreBreakdown;
  if (!b) return [];
  const ratio = b.margin.ratio == null ? '—' : b.margin.ratio;
  return [
    { key: 'margin', label: t('阈值余量'), weight: '60%', score: b.margin.score, weighted: b.margin.weighted, detail: `${t('当前值/阈值比')} ${ratio} · ${t('权重 60%')}` },
    { key: 'trend', label: t('趋势'), weight: '25%', score: b.trend.score, weighted: b.trend.weighted, detail: b.trend.points ? `${t('斜率')} ${b.trend.slopePerDay}/快照 · ${t('样本 {n}', { n: b.trend.points })}` : t('样本不足') },
    { key: 'window', label: t('故障窗口'), weight: '15%', score: b.window.score, weighted: b.window.weighted, detail: windowLabel(b.window.state) },
  ];
}
function stackSegments(row) {
  const rows = breakdownRows(row).filter((x) => x.weighted > 0);
  const total = rows.reduce((s, x) => s + x.weighted, 0) || 1;
  return rows.map((x) => ({ ...x, width: (x.weighted / total) * 100 }));
}
function toggleBand(key) { filters.band = filters.band === key ? '' : key; }
function setBand(key) { filters.band = key === 'all' ? '' : key; page.value = 1; }
function setSort(key) { if (sort.key === key) sort.dir = sort.dir === 'asc' ? 'desc' : 'asc'; else { sort.key = key; sort.dir = 'asc'; } }
function clearFilters() { filters.asof = ''; filters.line = ''; filters.band = ''; filters.q = ''; }
function syncQuery() {
  const q = {};
  if (filters.asof) q.asof = filters.asof;
  if (filters.line) q.line = filters.line;
  if (filters.band) q.band = filters.band;
  if (filters.q) q.q = filters.q;
  router.replace({ path: route.path, query: q }).catch(() => {});
}
async function load(force = false) {
  const mine = ++seq;
  loading.value = true; err.value = '';
  try {
    const params = {};
    if (filters.asof) params.snapshot_date = filters.asof;
    if (filters.line) params.line = filters.line;
    if (force) params.refresh = 1;
    const data = await getEquipment(params);
    if (mine !== seq) return;
    D.value = data;
    lastRefresh.value = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    if (drawer.value) drawer.value = data.latest.find((r) => r.equipment === drawer.value.equipment) || null;
    if (page.value > pageCount.value) page.value = pageCount.value;
    await nextTick(); renderTrend();
    loadCandidates();
  } catch (e) {
    if (mine === seq) err.value = e.message || String(e);
  } finally {
    if (mine === seq) loading.value = false;
  }
}
function renderTrend() {
  if (!sections.trend || !trendEl.value || !D.value) return;
  const d = D.value;
  const focusByDate = new Map((d.focus && d.focus.history || []).map((x) => [x.date, x.score]));
  const option = {
    backgroundColor: 'transparent', textStyle: CHART_TEXT, animation: false,
    tooltip: { trigger: 'axis' },
    legend: { top: 0, textStyle: CHART_TEXT, data: [t('全厂日均'), t('14 日滚动均值'), t('重点设备')] },
    grid: { left: 46, right: 18, top: 34, bottom: 30 },
    xAxis: baseAxis({ type: 'category', data: d.healthTrend.map((x) => x.date.slice(5)) }),
    yAxis: baseAxis({ type: 'value', min: 0, max: 100, interval: 20, name: t('健康度') }),
    series: [
      { name: t('全厂日均'), type: 'line', smooth: true, symbol: 'circle', symbolSize: 4, data: d.healthTrend.map((x) => x.score), lineStyle: { color: '#52779E', width: 2 }, itemStyle: { color: '#52779E' },
        markArea: { silent: true, data: [
          [{ yAxis: 0, itemStyle: { color: 'rgba(204,0,12,0.07)' } }, { yAxis: 55 }],
          [{ yAxis: 55, itemStyle: { color: 'rgba(235,97,0,0.07)' } }, { yAxis: 70 }],
          [{ yAxis: 70, itemStyle: { color: 'rgba(235,97,0,0.06)' } }, { yAxis: 85 }],
          [{ yAxis: 85, itemStyle: { color: 'rgba(27,168,110,0.06)' } }, { yAxis: 100 }],
        ] },
        markLine: { symbol: 'none', silent: true, data: [
          { yAxis: 85, lineStyle: { color: 'rgba(27,168,110,0.55)', type: 'dashed' }, label: { formatter: '85', color: '#1BA86E', position: 'insideEndTop' } },
          { yAxis: 70, lineStyle: { color: 'rgba(235,97,0,0.65)', type: 'dashed' }, label: { formatter: '70', color: '#EB6100', position: 'insideEndTop' } },
          { yAxis: 55, lineStyle: { color: 'rgba(204,0,12,0.55)', type: 'dashed' }, label: { formatter: '55', color: '#CC000C', position: 'insideEndTop' } },
        ] },
      },
      { name: t('14 日滚动均值'), type: 'line', smooth: true, symbol: 'none', data: d.healthTrend.map((x) => x.score14), lineStyle: { color: '#1BA86E', width: 1.5, type: 'dashed' }, itemStyle: { color: '#1BA86E' } },
      { name: t('重点设备'), type: 'line', smooth: true, symbol: 'none', data: d.healthTrend.map((x) => (focusByDate.has(x.date) ? focusByDate.get(x.date) : null)), connectNulls: true, lineStyle: { color: '#EB6100', width: 1.5 }, itemStyle: { color: '#EB6100' } },
    ],
  };
  const inst = mountChart(trendEl.value, option, { notMerge: true });
  trendChart.value = inst;
  if (inst) {
    inst.off('click');
    inst.on('click', (p) => {
      if (p.componentType !== 'series' || p.dataIndex == null) return;
      const row = D.value && D.value.healthTrend[p.dataIndex];
      if (row) { filters.asof = row.date; page.value = 1; }
    });
  }
}
function openDrawer(row) { if (row) drawer.value = row; }
let tsDeviceCache = null;
let tsDevicePromise = null;
function loadTsDeviceIndex() {
  if (tsDeviceCache) return Promise.resolve(tsDeviceCache);
  if (!tsDevicePromise) {
    tsDevicePromise = getTsPoints({ source: 'equip', live: 0 })
      .then((data) => {
        tsDeviceCache = flattenEquipDevices(data);
        return tsDeviceCache;
      })
      .catch((e) => {
        tsDevicePromise = null;
        throw e;
      });
  }
  return tsDevicePromise;
}
async function goFoundation(row) {
  const targetRow = row || drawer.value || (D.value && D.value.focus);
  drawer.value = null;
  let devices = [];
  try {
    devices = await loadTsDeviceIndex();
  } catch {
    devices = [];
  }
  const device = resolveHealthTsDevice(targetRow, devices) || guessHealthTsDevice(targetRow);
  if (device && device.entity) {
    router.push({ path: '/maintenance/foundation', query: { source: 'equip', entity: device.entity } });
    return;
  }
  let target = null;
  try {
    target = resolveHealthTsTarget(targetRow, devices);
  } catch {
    target = null;
  }
  if (!target) target = guessHealthTsTarget(targetRow);
  const query = target && target.key
    ? { source: 'equip', key: target.key }
    : { source: 'equip' };
  router.push({ path: '/maintenance/foundation', query });
}
function armTimer() { if (timer) clearInterval(timer); timer = null; if (auto.value) timer = setInterval(() => load(), 60000); }

watch(() => [filters.asof, filters.line], () => { if (ready) { page.value = 1; load(); syncQuery(); } });
watch(() => [filters.band, filters.q], () => { page.value = 1; if (ready) syncQuery(); });
watch(auto, armTimer);
watch(lang, async () => { await nextTick(); renderTrend(); });
useChartCleanup(trendChart);

onMounted(async () => {
  ready = false;
  // 预取点位索引，点击“时序诊断”时可直接定位到当前设备的测点，不在总览停留
  loadTsDeviceIndex().catch(() => {});
  await load();
  ready = true;
  armTimer();
});
onBeforeUnmount(() => { if (timer) clearInterval(timer); });
</script>

<style scoped>
.hs-page { display: flex; flex-direction: column; gap: 12px; }
.hs-toolbar { padding: 16px 18px; }
.hs-toolbar__top { display: flex; justify-content: space-between; gap: 18px; flex-wrap: wrap; }
.hs-eyebrow { color: var(--c-primary); font-size: var(--fs-xs); font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; }
.hs-sub { margin-top: 5px; color: var(--c-text-2); font-size: var(--fs-body); line-height: 22px; }
.hs-snapshot { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; color: var(--c-text-2); font-size: var(--fs-sm); }
.hs-snapshot b { font-family: var(--font-num); color: var(--c-text-1); }
.hs-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--c-success); box-shadow: 0 0 0 3px var(--c-success-bg); }
.hs-dot.stale { background: var(--c-warning); box-shadow: 0 0 0 3px var(--c-warning-bg); }
.hs-filters { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--c-line); }
.hs-field { display: flex; flex-direction: column; gap: 4px; color: var(--c-text-3); font-size: var(--fs-xs); }
.hs-select, .hs-input { height: 36px; border: 1px solid var(--c-line-strong); border-radius: var(--r-md); background: var(--c-bg); color: var(--c-text-1); font: inherit; font-size: var(--fs-body); padding: 0 10px; }
.hs-select { min-width: 145px; }
.hs-input { width: 210px; }
.hs-select:focus-visible, .hs-input:focus-visible { outline: 2px solid var(--c-primary); outline-offset: 1px; }
.hs-actions { display: flex; align-items: center; gap: 12px; margin-left: auto; }
.hs-auto { display: inline-flex; align-items: center; gap: 6px; color: var(--c-text-2); font-size: var(--fs-sm); white-space: nowrap; }
.hs-auto input { accent-color: var(--c-primary); }
.hs-filter-state { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-top: 10px; }
.hs-refresh { margin-left: auto; color: var(--c-text-3); font-size: var(--fs-xs); }
.hs-prod-calendar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 10px; padding-top: 10px; border-top: 1px dashed var(--c-line); }
.hs-prod-title { color: var(--c-text-2); font-size: var(--fs-xs); font-weight: 700; }
.hs-prod-days { display: flex; gap: 4px; flex-wrap: wrap; }
.hs-prod-day {
  display: flex; flex-direction: column; align-items: center; gap: 1px;
  min-width: 54px; padding: 4px 5px; border: 1px solid var(--c-line-strong);
  border-radius: var(--r-sm); background: var(--c-bg); color: var(--c-text-2);
  font: inherit; font-size: 10px; cursor: pointer;
}
.hs-prod-day b { font-family: var(--font-num); font-size: var(--fs-xs); color: var(--c-text-1); }
.hs-prod-day small { color: var(--c-primary); }
.hs-prod-day.off { background: var(--c-bg-fill); color: var(--c-text-3); border-style: dashed; }
.hs-prod-day.off b { color: var(--c-text-3); }
.hs-prod-day.unknown { border-style: dotted; color: var(--c-text-3); }
.hs-prod-day.active { border-color: var(--c-primary); box-shadow: 0 0 0 2px var(--c-primary-20); }
.hs-prod-day.manual { border-color: var(--c-warning); }
.hs-prod-day.manual small { color: var(--c-warning); font-weight: 700; }
.hs-prod-day:disabled { cursor: default; opacity: 0.85; }
.hs-prod-hint { margin-left: auto; color: var(--c-text-3); font-size: var(--fs-xs); }
.hs-cal-stale {
  margin-top: 8px; padding: 7px 10px; border-radius: var(--r-sm);
  background: var(--c-warning-bg); color: var(--c-warning); font-size: var(--fs-xs);
}
.hs-link { border: 0; background: var(--c-primary-10); color: var(--c-primary); font-family: var(--ff-body); font-size: var(--fs-aux); font-weight: var(--fw-medium); cursor: pointer; padding: 4px 8px; border-radius: var(--r-small); }
.hs-link:hover { background: var(--c-primary-20); color: var(--c-text-1); }
.hs-error { margin-top: 10px; padding: 8px 10px; border-radius: var(--r-sm); color: var(--c-danger); background: var(--c-danger-bg); font-size: var(--fs-sm); }
.hs-error .hs-link { color: var(--c-danger); margin-left: 6px; }
.hs-kpis { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 12px; }
.hs-kpi { text-align: left; border: 1px solid var(--c-line); cursor: default; font: inherit; }
.hs-kpi[class*="kpi-"] { cursor: pointer; }
.hs-kpi .kpi-value { font-size: 24px; margin-top: 8px; }
.hs-kpi .kpi-foot { min-height: 38px; }
.hs-skeleton { height: 122px; background: linear-gradient(90deg, var(--c-bg-fill) 25%, #F3F3F3 37%, var(--c-bg-fill) 63%); background-size: 400% 100%; animation: hs-shimmer 1.4s ease infinite; }
@keyframes hs-shimmer { 0% { background-position: 100% 0; } 100% { background-position: 0 0; } }
.hs-top-grid { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(320px, .55fr); gap: 12px; align-items: start; }
.hs-trend-panel { min-width: 0; }
.hs-trend { height: 290px; width: 100%; }
.hs-panel-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 10px; }
.hs-panel-head h3 { font-size: var(--fs-md); line-height: 24px; color: var(--c-text-1); }
.hs-panel-head p { margin-top: 2px; color: var(--c-text-3); font-size: var(--fs-sm); line-height: 20px; }
.hs-muted { color: var(--c-text-3); font-size: var(--fs-xs); white-space: nowrap; }
.hs-candidates { padding: 16px 18px; }
.hs-candidate-evidence { display: flex; gap: 4px; flex-wrap: wrap; max-width: 360px; }
.hs-head-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
.hs-collapse {
  display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  min-height: 36px; padding: 0 12px; border-radius: var(--r-card);
  border: 1px solid var(--c-primary); background: var(--c-primary); color: var(--c-on-primary);
  font-family: var(--ff-body); font-size: var(--fs-body); font-weight: var(--fw-medium); cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.hs-collapse:hover {
  background: linear-gradient(rgba(17, 17, 17, 0.10), rgba(17, 17, 17, 0.10)), var(--c-primary);
  border-color: var(--c-primary); color: var(--c-on-primary);
}
.hs-collapse:focus-visible { outline: 2px solid var(--c-primary); outline-offset: 2px; }
.hs-chevron { display: inline-block; font-size: var(--fs-aux); line-height: var(--lh-note); transition: transform 0.18s ease; }
.hs-chevron.open { transform: rotate(180deg); }
.hs-view-tools { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 0 2px; color: var(--c-text-3); font-size: var(--fs-xs); }
.hs-view-tools > span:first-child { color: var(--c-text-2); font-weight: 500; }
.hs-view-btn {
  min-height: 36px; padding: 0 12px; border-radius: var(--r-card);
  border: 1px solid var(--c-primary); background: var(--c-primary); color: var(--c-on-primary);
  font-family: var(--ff-body); font-size: var(--fs-body); font-weight: var(--fw-medium); cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.hs-view-btn:hover {
  background: linear-gradient(rgba(17, 17, 17, 0.10), rgba(17, 17, 17, 0.10)), var(--c-primary);
  border-color: var(--c-primary); color: var(--c-on-primary);
}
.hs-view-btn:focus-visible { outline: 2px solid var(--c-primary); outline-offset: 2px; }
.hs-view-hint { margin-left: auto; color: var(--c-text-3); }
.hs-guide { padding-bottom: 14px; }
.hs-formula { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 10px; background: var(--c-bg-fill); border-radius: var(--r-sm); font-size: var(--fs-sm); color: var(--c-text-2); }
.hs-formula b { color: var(--c-text-1); font-family: var(--font-num); }
.hs-weight { display: inline-block; margin-right: 3px; padding: 0 4px; border-radius: 3px; font-size: 10px; font-weight: 700; }
.w-margin { color: #52779E; background: #F7F5F5; }
.w-trend { color: #EB6100; background: #F7F5F5; }
.w-window { color: #EB6100; background: #F7F5F5; }
.hs-band-list { display: flex; flex-direction: column; gap: 3px; margin-top: 12px; }
.hs-band-row { display: flex; align-items: center; gap: 7px; border: 0; border-radius: var(--r-sm); padding: 6px 7px; background: none; color: var(--c-text-2); font: inherit; font-size: var(--fs-sm); text-align: left; cursor: pointer; }
.hs-band-row:hover, .hs-band-row.active { background: var(--c-primary-050); }
.hs-band-row span { flex: 1; }
.hs-band-row b { font-family: var(--font-num); color: var(--c-text-1); }
.hs-band-row small { color: var(--c-text-3); font-size: 10px; }
.hs-band-dot, .hs-help-bands i { width: 8px; height: 8px; border-radius: 2px; display: inline-block; flex: none; }
.band-normal { background: #1BA86E; }
.band-watch { background: #EB6100; }
.band-warning { background: #EB6100; }
.band-fault { background: #CC000C; }
.hs-guide-note { margin-top: 10px; color: var(--c-text-3); font-size: var(--fs-xs); line-height: 18px; }
.hs-focus { padding: 16px 18px; }
.hs-focus-grid { display: grid; grid-template-columns: 150px minmax(230px, 1fr) minmax(220px, .9fr) auto; gap: 18px; align-items: center; }
.hs-focus-scorebox { border-right: 1px solid var(--c-line); padding-right: 18px; }
.hs-focus-score { font-family: var(--font-num); font-size: var(--fs-hero); font-weight: 700; line-height: 1; }
.hs-focus-score small { font-size: var(--fs-sm); font-weight: 400; color: var(--c-text-3); margin-left: 4px; }
.score-normal { color: var(--c-success) !important; }
.score-watch { color: #EB6100 !important; }
.score-warning { color: var(--c-warning) !important; }
.score-fault { color: var(--c-danger) !important; }
.hs-focus-delta { margin-top: 7px; font-family: var(--font-num); font-size: var(--fs-sm); }
.hs-focus-caption { margin-top: 4px; color: var(--c-text-3); font-size: 10px; line-height: 16px; }
.hs-focus-breakdown { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.hs-bd-row { display: grid; grid-template-columns: 94px minmax(60px, 1fr) 32px; align-items: center; gap: 7px; font-size: var(--fs-xs); color: var(--c-text-2); }
.hs-bd-label small { color: var(--c-text-3); font-size: 10px; }
.hs-bd-row b { font-family: var(--font-num); font-size: var(--fs-sm); text-align: right; }
.hs-bd-track, .hs-bullet-track, .hs-stack { height: 7px; border-radius: 999px; background: var(--c-bg-fill); overflow: hidden; }
.hs-bd-track i { display: block; height: 100%; border-radius: 999px; }
.bg-margin { background: #52779E; }
.bg-trend { background: #EB6100; }
.bg-window { background: #EB6100; }
.hs-focus-bullet { margin-top: 8px; }
.hs-bullet-labels { display: flex; justify-content: space-between; gap: 8px; color: var(--c-text-3); font-size: 10px; }
.hs-bullet-labels b { color: var(--c-text-2); font-family: var(--font-num); font-weight: 500; }
.hs-bullet-track { position: relative; height: 8px; margin-top: 4px; overflow: visible; }
.hs-bullet-track i { display: block; height: 100%; border-radius: 999px; background: #EB6100; }
.hs-bullet-track em { position: absolute; top: -2px; width: 2px; height: 12px; background: #111111; }
.hs-focus-bullet small { display: block; margin-top: 3px; color: var(--c-text-3); font-size: 10px; }
.hs-focus-facts { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.hs-focus-facts > div { display: grid; grid-template-columns: 62px 1fr; gap: 7px; align-items: baseline; font-size: var(--fs-xs); }
.hs-focus-facts span { color: var(--c-text-3); }
.hs-focus-facts b { color: var(--c-text-1); font-weight: 500; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hs-focus-actions { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
.hs-table-panel { min-width: 0; }
.hs-table-tools { display: flex; align-items: center; gap: 5px; }
.hs-select--sm { height: 32px; min-width: 110px; font-size: var(--fs-sm); }
.hs-sort { width: 36px; height: 36px; border: 1px solid var(--c-primary); border-radius: var(--r-card); background: var(--c-surface); color: var(--c-primary); font-family: var(--ff-body); font-size: var(--fs-body); font-weight: var(--fw-medium); cursor: pointer; }
.hs-sort:hover { background: var(--c-primary-10); }
.hs-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
.hs-chip { display: inline-flex; align-items: center; gap: 5px; height: 28px; padding: 0 9px; border: 1px solid var(--c-line); border-radius: 999px; background: var(--c-bg); color: var(--c-text-2); font: inherit; font-size: var(--fs-sm); cursor: pointer; }
.hs-chip.on { border-color: var(--c-primary); color: var(--c-primary); background: var(--c-primary-050); }
.hs-chip b { font-family: var(--font-num); font-size: 10px; }
.hs-table-wrap { overflow-x: auto; }
.hs-table { min-width: 980px; }
.hs-table th, .hs-table td { padding: 0 9px; }
.hs-table td { height: 66px; }
.hs-sortable { cursor: pointer; user-select: none; }
.hs-sortable i { font-style: normal; color: var(--c-primary); }
.hs-device { display: flex; flex-direction: column; gap: 1px; max-width: 235px; }
.hs-device b { font-size: var(--fs-sm); color: var(--c-text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hs-device span { font-family: var(--font-num); font-size: 10px; color: var(--c-text-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hs-device small { color: var(--c-text-3); font-size: 10px; }
.hs-score-cell { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; max-width: 130px; }
.hs-score-cell > b { font-family: var(--font-num); font-size: 16px; }
.hs-score-cell .tag { min-height: 19px; padding: 0 5px; font-size: 10px; }
.hs-score-cell small { font-family: var(--font-num); font-size: 10px; }
.hs-delta-up { color: var(--c-success); }
.hs-delta-down { color: var(--c-danger); }
.hs-spark { width: 80px; height: 20px; }
.hs-mini-bars { display: flex; flex-direction: column; gap: 2px; width: 86px; }
.hs-mini-bars i { display: block; height: 4px; border-radius: 2px; }
.hs-metric { display: flex; flex-direction: column; gap: 2px; font-family: var(--font-num); font-size: var(--fs-xs); }
.hs-metric b { color: var(--c-text-1); font-weight: 500; }
.hs-metric span { color: var(--c-text-3); font-size: 10px; }
.hs-metric span.bad { color: var(--c-danger); }
.hs-block-text { display: block; margin-top: 2px; max-width: 145px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--c-text-3); font-size: 10px; font-family: var(--font-num); }
.hs-pager { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-top: 10px; color: var(--c-text-3); font-size: var(--fs-sm); }
.hs-pager > div { display: flex; gap: 6px; }
.hs-empty { text-align: center; color: var(--c-text-3); padding: 24px !important; }
.hs-foot { color: var(--c-text-3); font-size: var(--fs-xs); line-height: 18px; }
.hs-foot-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.hs-foot-title { color: var(--c-text-2); font-size: var(--fs-sm); font-weight: 700; }
.hs-foot-body { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px 18px; margin-top: 8px; }
.hs-foot-body b { color: var(--c-text-2); margin-right: 6px; }
.hs-fatal { padding: 24px; }
.hs-fatal p { color: var(--c-text-3); margin: 8px 0 14px; }
.hs-drawer { width: 720px; }
.hs-drawer-code { margin-top: 2px; color: var(--c-text-3); font-family: var(--font-num); font-size: var(--fs-xs); }
.hs-drawer-hero { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-bottom: 12px; border-bottom: 1px solid var(--c-line); }
.hs-drawer-hero > div { display: flex; align-items: baseline; gap: 6px; }
.hs-drawer-hero b { font-family: var(--font-num); font-size: 40px; line-height: 1; }
.hs-drawer-hero small { color: var(--c-text-3); font-size: var(--fs-xs); }
.hs-drawer-section { margin-top: 16px; }
.hs-drawer-section h4 { display: flex; justify-content: space-between; align-items: baseline; color: var(--c-text-1); font-size: var(--fs-body); margin-bottom: 7px; }
.hs-stack { display: flex; height: 9px; gap: 2px; margin-bottom: 8px; background: transparent; }
.hs-stack i { height: 100%; border-radius: 2px; }
.hs-bd-table { display: flex; flex-direction: column; gap: 2px; }
.hs-bd-table-row { display: grid; grid-template-columns: 120px 38px 1fr 54px; gap: 8px; align-items: center; min-height: 28px; padding: 3px 6px; border-radius: 3px; font-size: var(--fs-xs); color: var(--c-text-2); }
.hs-bd-table-row:nth-child(odd) { background: var(--c-bg-fill); }
.hs-bd-table-row > span:first-child { display: flex; align-items: center; gap: 5px; color: var(--c-text-1); }
.hs-bd-table-row i { width: 7px; height: 7px; border-radius: 2px; display: inline-block; }
.hs-bd-table-row small { color: var(--c-text-3); font-size: 10px; }
.hs-bd-table-row b { font-family: var(--font-num); color: var(--c-text-1); text-align: right; }
.hs-bd-table-row > span:nth-child(3) { color: var(--c-text-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hs-bd-table-row em { font-style: normal; font-family: var(--font-num); text-align: right; color: var(--c-text-2); }
.hs-bd-table-row.total { border-top: 1px solid var(--c-line); margin-top: 3px; font-weight: 500; }
.hs-drawer-history { background: var(--c-bg-fill); border-radius: var(--r-sm); padding: 6px 8px; }
.hs-history-chart { width: 100%; height: 50px; display: block; }
.hs-history-labels { display: flex; justify-content: space-between; gap: 2px; color: var(--c-text-3); font-family: var(--font-num); font-size: 10px; }
.hs-history-labels span { display: flex; flex-direction: column; }
.hs-history-labels b { color: var(--c-text-2); font-weight: 500; }
.hs-drawer-facts { display: grid; grid-template-columns: repeat(3, 1fr); gap: 7px; }
.hs-drawer-facts > div { display: flex; flex-direction: column; gap: 2px; background: var(--c-bg-fill); border-radius: var(--r-sm); padding: 8px 9px; min-width: 0; }
.hs-drawer-facts span { color: var(--c-text-3); font-size: 10px; }
.hs-drawer-facts b { color: var(--c-text-1); font-size: var(--fs-xs); font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hs-drawer-actions { display: flex; gap: 7px; flex-wrap: wrap; margin-top: 16px; padding-top: 14px; border-top: 1px solid var(--c-line); }
.hs-help { width: 700px; }
.hs-help-formula { padding: 10px 12px; background: var(--c-bg-fill); border-left: 3px solid var(--c-primary); color: var(--c-text-1); font-family: var(--font-num); font-size: var(--fs-sm); line-height: 20px; margin-bottom: 8px; }
.hs-help p { color: var(--c-text-2); font-size: var(--fs-sm); line-height: 22px; }
.hs-help-bands { display: flex; flex-wrap: wrap; gap: 8px 16px; color: var(--c-text-2); font-size: var(--fs-sm); }
.hs-help-bands span { display: inline-flex; align-items: center; gap: 5px; }
.hs-note { color: var(--c-text-3) !important; font-size: var(--fs-xs) !important; }
@media (max-width: 1500px) {
  .hs-kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .hs-top-grid { grid-template-columns: 1fr; }
  .hs-focus-grid { grid-template-columns: 150px 1fr; }
  .hs-focus-facts { grid-column: 1 / -1; flex-direction: row; flex-wrap: wrap; }
  .hs-focus-facts > div { grid-template-columns: 58px auto; }
  .hs-focus-actions { grid-column: 1 / -1; justify-content: flex-start; }
}
@media (max-width: 760px) {
  .hs-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .hs-actions { margin-left: 0; }
  .hs-refresh { margin-left: 0; }
  .hs-focus-grid { grid-template-columns: 1fr; }
  .hs-focus-scorebox { border-right: 0; border-bottom: 1px solid var(--c-line); padding: 0 0 12px; }
  .hs-focus-facts { flex-direction: column; }
  .hs-drawer-facts { grid-template-columns: repeat(2, 1fr); }
  .hs-table-tools { width: 100%; }
  .hs-panel-head { flex-wrap: wrap; }
}
@media (max-width: 480px) {
  .hs-kpis { grid-template-columns: 1fr; }
  .hs-input { width: 100%; }
  .hs-field.hs-search { width: 100%; }
  .hs-drawer-facts { grid-template-columns: 1fr; }
}
</style>
