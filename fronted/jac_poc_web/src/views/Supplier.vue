<template>
  <div v-if="S">
    <div class="panel mb14" v-if="sub === 'profile'">
      <div class="panel-title">{{ t('供应商质量画像与风险分级（含 T2/T3 穿透）') }}</div>
      <div class="search-bar">
        <select v-model="dateSel" class="search-input" style="width:200px" :aria-label="t('选择画像周期')">
          <option v-for="d in S.dates" :key="d" :value="d">{{ t('画像周期 {d}', { d }) }}</option>
        </select>
        <span class="tag tag-red" style="min-height:34px">{{ t('高风险 {n} 家', { n: rows.filter(r => r.risk === '高').length }) }}</span>
        <span class="tag tag-yellow" style="min-height:34px">{{ t('中风险 {n} 家', { n: rows.filter(r => r.risk === '中').length }) }}</span>
        <span class="tag tag-blue" style="min-height:34px">{{ t('低风险 {n} 家', { n: rows.filter(r => r.risk === '低').length }) }}</span>
        <span class="tag" style="min-height:34px">{{ t('均分 {v}', { v: S.stats ? S.stats.avgScore : '—' }) }}</span>
      </div>
      <table class="tbl">
        <thead><tr><th>{{ t('供应商') }}</th><th>{{ t('层级') }}</th><th>{{ t('异常频次') }}</th><th>{{ t('关联判异') }}</th><th>{{ t('涉及VIN') }}</th><th>{{ t('非计划停机(min)') }}</th><th>{{ t('RPN均值') }}</th><th>{{ t('质量评分') }}</th><th>{{ t('风险等级') }}</th></tr></thead>
        <tbody>
          <tr v-for="r in rows" :key="r.code" :class="{ 'row-alarm': r.risk === '高', 'row-warn': r.risk === '中' }">
            <td>{{ r.name }}</td><td>{{ r.level }}</td>
            <td>{{ r.abnormal }}</td><td>{{ r.spc }}</td><td>{{ r.vin }}</td><td>{{ r.stop }}</td>
            <td style="font-family:var(--font-num)">{{ r.rpn }}</td>
            <td style="font-family:var(--font-num);font-weight:700">{{ r.score }}</td>
            <td><span class="tag" :class="riskTag(r.risk)">{{ tEnum('risk', r.risk) }}</span></td>
          </tr>
        </tbody>
      </table>
      <div class="muted" style="margin-top:8px">
        {{ t('六维权重：') }}{{ dimSummary }}{{ t(' · 评分 = 自身 75% + 子件 25%（穿透）；一票否决事项出现即判高风险并把等级封顶到 D') }}
      </div>
    </div>
    <!-- ── 06-3 T1 级六维质量画像（来料/过程/交付/整改/变更/索赔） ── -->
    <template v-if="sub === 'portrait'">
      <div class="panel mb14">
        <div class="panel-title">{{ t('T1 级供应商质量画像（六维建模 · 快照 {snap}）', { snap: t1Snap || '—' }) }}</div>
        <div class="search-bar">
          <select v-model="t1Code" class="search-input" style="width:260px" :aria-label="t('选择 T1 供应商')">
            <option v-for="c in t1Rows" :key="c.code" :value="c.code">{{ c.name }}（{{ c.code }}）</option>
          </select>
          <button class="btn btn-sm btn-primary" :disabled="busy" @click="recomputeT1">{{ t('重算 T1 画像') }}</button>
          <span class="tag tag-red">{{ t('红 {n}', { n: t1Bands['红'] }) }}</span>
          <span class="tag tag-yellow">{{ t('黄 {n}', { n: t1Bands['黄'] }) }}</span>
          <span class="tag tag-green">{{ t('绿 {n}', { n: t1Bands['绿'] }) }}</span>
          <span class="tag">{{ t('均分 {v}', { v: fmtScore(t1Stats.avgScore, 1) }) }}</span>
          <span v-if="t1Stats.veto" class="tag tag-red">{{ t('一票否决 {n} 家', { n: t1Stats.veto }) }}</span>
        </div>
        <div class="t1-dist" role="img" :aria-label="t('T1 供应商红黄绿风险分布')">
          <div
            v-for="b in ['红', '黄', '绿']" :key="b"
            class="t1-dist__seg" :class="'t1-dist__seg--' + bandCode(b)"
            :style="{ width: bandPct(b) }" :title="tEnum('band', b) + ' ' + t1Bands[b] + t(' 家')"
          >{{ t1Bands[b] ? t1Bands[b] + t(' 家') : '' }}</div>
        </div>
        <div class="t1-chips">
          <button
            v-for="c in t1Rows" :key="c.code" type="button"
            class="t1-chip" :class="['t1-chip--' + bandCode(c.band), { 'is-active': c.code === t1Code }]"
            @click="t1Code = c.code"
          >
            <span class="t1-band" :class="'t1-band--' + bandCode(c.band)">{{ tEnum('band', c.band) }}</span>
            <span class="t1-chip__name">{{ c.name }}</span>
            <b class="t1-chip__score">{{ fmtScore(c.score) }}</b>
          </button>
        </div>
        <div class="muted" style="margin-top:8px">
          {{ t('六维权重：') }}{{ t1WeightSummary }}{{ t(' · 评分 = 自身 75% + 子件 25%（穿透）· 窗口 = 快照日回溯 28 天') }}
        </div>
      </div>

      <div class="grid grid-2 mb14">
        <div class="panel">
          <div class="panel-title">{{ t('六维质量画像雷达（{name}）', { name: t1Card ? t1Card.name : t('加载中…') }) }}</div>
          <div ref="radarEl" class="chart"></div>
          <div class="muted" style="margin-top:8px">{{ t('雷达轴为各维度得分（0–100），已按维度权重折入综合评分') }}</div>
        </div>
        <div class="panel">
          <div class="panel-title">{{ t('画像卡与风险定级（{d}）', { d: t1Card ? t1Card.snapshotDate : '—' }) }}</div>
          <div v-if="t1Card" class="t1-card" :class="'t1-card--' + bandCode(t1Card.band)">
            <div class="t1-card__head">
              <div class="t1-card__score">{{ fmtScore(t1Card.score) }}</div>
              <div class="t1-card__meta">
                <div class="t1-card__name">{{ t1Card.name }}（{{ t1Card.code }}）</div>
                <div class="t1-card__tags">
                  <span class="t1-band" :class="'t1-band--' + bandCode(t1Card.band)">{{ bandLabel(t1Card.band) }}</span>
                  <span class="tag">{{ t('等级 {a} · {b}', { a: t1Card.grade, b: t1Card.gradeLabel }) }}</span>
                  <span class="tag" :class="riskTag(t1Card.risk)">{{ t('风险 {v}', { v: tEnum('risk', t1Card.risk) }) }}</span>
                  <span class="tag tag-gray">{{ t('风险分 {v}', { v: fmtScore(t1Card.riskScore) }) }}</span>
                </div>
              </div>
            </div>
            <div v-if="t1Card.veto" class="t1-card__veto">{{ t('一票否决：{r}', { r: t1Card.vetoReason || t('命中否决项') }) }}</div>
          </div>
          <div class="kv-grid" v-if="t1Card">
            <div><span class="k">{{ t('过程能力') }}</span> <span class="v">{{ t1Process.text }}</span></div>
            <div><span class="k">{{ t('Cpk 合格率') }}</span> <span class="v">{{ t1Process.cpkOkPct == null ? '—' : fmtScore(t1Process.cpkOkPct, 1) + '%' }}</span></div>
            <div><span class="k">{{ t('SPC 红灯') }}</span> <span class="v">{{ t('{n} 项', { n: t1Process.spcRed }) }}</span></div>
            <div><span class="k">{{ t('判异次数') }}</span> <span class="v">{{ t('{n} 次', { n: t1Process.spcJudge }) }}</span></div>
            <div><span class="k">{{ t('自身分 / 子件分') }}</span> <span class="v">{{ fmtScore(t1OwnScore) }} / {{ fmtScore(t1ChildScore) }}</span></div>
            <div><span class="k">{{ t('穿透分') }}</span> <span class="v">{{ fmtScore(t1PenetrationScore) }}</span></div>
            <div><span class="k">{{ t('近三期评分') }}</span> <span class="v">{{ t1TrendText }}</span></div>
            <div><span class="k">{{ t('引擎版本') }}</span> <span class="v">{{ t1Card.engineVersion || '—' }}</span></div>
          </div>
          <div v-if="t1Process.note" class="t1-note">{{ t1Process.note }}</div>
          <div v-if="t1Err" class="muted" style="margin-top:8px">{{ t1Err }}</div>
        </div>
      </div>

      <div class="panel mb14">
        <div class="panel-title">{{ t('六维明细（权重 / 得分 / 贡献 / 指标值 / 目标锚点）') }}</div>
        <table class="tbl">
          <thead><tr><th>{{ t('维度') }}</th><th>{{ t('权重') }}</th><th>{{ t('维度得分') }}</th><th>{{ t('贡献') }}</th><th>{{ t('指标') }}</th><th>{{ t('指标值') }}</th><th>{{ t('指标得分') }}</th><th>{{ t('指标权重') }}</th><th>{{ t('目标锚点') }}</th></tr></thead>
          <tbody>
            <template v-for="d in t1Dims" :key="d.code">
              <tr v-for="(ind, i) in d.indicators" :key="d.code + '-' + ind.key" class="t1-dim">
                <td v-if="i === 0" :rowspan="d.indicators.length" style="font-weight:700">{{ d.name }}</td>
                <td v-if="i === 0" :rowspan="d.indicators.length" style="font-family:var(--font-num)">{{ fmtScore(d.weight, 0) }}%</td>
                <td v-if="i === 0" :rowspan="d.indicators.length" style="font-family:var(--font-num);font-weight:700" :style="{ color: scoreColor(d.score) }">{{ fmtScore(d.score) }}</td>
                <td v-if="i === 0" :rowspan="d.indicators.length" style="font-family:var(--font-num)">{{ fmtScore(d.contribution) }}</td>
                <td>{{ ind.name }}</td>
                <td style="font-family:var(--font-num)">{{ fmtValue(ind.value) }}{{ ind.unit ? ' ' + ind.unit : '' }}</td>
                <td style="font-family:var(--font-num)" :style="{ color: scoreColor(ind.score) }">{{ fmtScore(ind.score) }}</td>
                <td style="font-family:var(--font-num)">{{ fmtScore(ind.weight, 0) }}%</td>
                <td class="muted">{{ anchorHint(ind) || '—' }}</td>
              </tr>
            </template>
          </tbody>
        </table>
        <div v-if="!t1Dims.length" class="muted" style="margin-top:8px">
          {{ t1Err || t('暂无 T1 画像数据，可点击右上「重算 T1 画像」') }}
        </div>
      </div>

      <div class="grid grid-2 mb14">
        <div class="panel">
          <div class="panel-title">{{ t('变更频次明细（{n} 起）', { n: t1Change.length }) }}</div>
          <table class="tbl t1-events">
            <thead><tr><th>{{ t('来源') }}</th><th>{{ t('关联单号') }}</th><th>{{ t('物料') }}</th><th>{{ t('发生日期') }}</th><th>{{ t('数量') }}</th><th>{{ t('说明') }}</th></tr></thead>
            <tbody>
              <tr v-for="e in t1Change" :key="e.eventNo">
                <td><span class="tag tag-yellow">{{ eventSourceLabel(e.source) }}</span></td>
                <td style="font-family:var(--font-num)">{{ e.refNo || '—' }}</td>
                <td>{{ e.materialName || e.materialNo || '—' }}</td>
                <td>{{ e.occurredOn || '—' }}</td>
                <td style="font-family:var(--font-num)">{{ fmtCount(e.qty) }}</td>
                <td class="muted">{{ e.reason || '—' }}</td>
              </tr>
            </tbody>
          </table>
          <div v-if="!t1Change.length" class="muted" style="margin-top:8px">
            {{ t('窗口内无让步接收批次与工程变更整改') }}
          </div>
        </div>
        <div class="panel">
          <div class="panel-title">{{ t('索赔明细（{n} 笔 · 合计 {v}）', { n: t1Claim.length, v: fmtAmount(t1ClaimAmount) }) }}</div>
          <table class="tbl t1-events">
            <thead><tr><th>{{ t('批次') }}</th><th>{{ t('物料') }}</th><th>{{ t('缺陷等级') }}</th><th>{{ t('数量') }}</th><th>{{ t('单价') }}</th><th>{{ t('金额') }}</th></tr></thead>
            <tbody>
              <tr v-for="e in t1Claim" :key="e.eventNo">
                <td style="font-family:var(--font-num)">{{ e.batchNo || '—' }}</td>
                <td>{{ e.materialName || e.materialNo || '—' }}</td>
                <td>{{ e.defectLevel || t('未分级') }}</td>
                <td style="font-family:var(--font-num)">{{ fmtCount(e.defectQty) }}</td>
                <td style="font-family:var(--font-num)">{{ fmtCount(e.unitAmount) }}</td>
                <td style="font-family:var(--font-num)">{{ fmtCount(e.amount) }}</td>
              </tr>
            </tbody>
          </table>
          <div v-if="!t1Claim.length" class="muted" style="margin-top:8px">
            {{ t('窗口内无退货批次索赔') }}
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-title">{{ t('子供应商分数穿透（自身 75% + 子件 25%，T2/T3 逐层传导）') }}</div>
        <table class="tbl">
          <thead><tr><th>{{ t('子供应商') }}</th><th>{{ t('编码') }}</th><th>{{ t('最新评分') }}</th></tr></thead>
          <tbody>
            <tr v-for="c in t1Children" :key="c.code">
              <td>{{ c.name }}</td><td style="font-family:var(--font-num)">{{ c.code }}</td>
              <td style="font-family:var(--font-num)">{{ fmtScore(c.score) }}</td>
            </tr>
          </tbody>
        </table>
        <div v-if="!t1Children.length" class="muted" style="margin-top:8px">{{ t('该供应商为末端供应商（T3），无子件传导') }}</div>
      </div>
    </template>

    <div class="panel" v-if="sub === 'risk'">
      <div class="panel-title">{{ t('风险预警推送记录（中高风险供应商，按评分升序）') }}</div>
      <div class="search-bar">
        <span class="tag tag-red">{{ t('本期预警 {n} 条', { n: riskRows.length }) }}</span>
        <span class="tag tag-green">{{ t('已推送 {n} 条', { n: pushedTotal }) }}</span>
        <span class="tag tag-yellow">{{ t('已派单 {n} 条', { n: ticketTotal }) }}</span>
        <button class="btn btn-sm" :disabled="busy" @click="loadAlerts">{{ t('刷新') }}</button>
      </div>
      <table class="tbl">
        <thead><tr><th>{{ t('预警日期') }}</th><th>{{ t('供应商') }}</th><th>{{ t('层级') }}</th><th>{{ t('风险') }}</th><th>{{ t('质量评分') }}</th><th>{{ t('环比') }}</th><th>{{ t('触发规则') }}</th><th>{{ t('预警级别') }}</th><th>{{ t('推送对象') }}</th><th>{{ t('关联工单') }}</th><th>{{ t('处置状态') }}</th><th>{{ t('操作') }}</th></tr></thead>
        <tbody>
          <tr v-for="a in riskRows" :key="a.alertId || a.code" :class="a.risk === '高' ? 'row-alarm' : 'row-warn'">
            <td>{{ a.date }}</td><td>{{ a.name }}</td><td>{{ a.level }}</td>
            <td><span class="tag" :class="riskTag(a.risk)">{{ tEnum('risk', a.risk) }}</span></td>
            <td style="font-family:var(--font-num);font-weight:700">{{ a.score }}</td>
            <td style="font-family:var(--font-num)" :style="{ color: a.delta > 0 ? 'var(--ok)' : (a.delta < 0 ? 'var(--alarm)' : 'inherit') }">
              {{ a.delta > 0 ? '+' : '' }}{{ a.delta }}</td>
            <td>
              <span v-if="a.ruleCode" class="tag tag-gray" :title="a.ruleName + '（' + a.ruleCode + '）'">{{ a.ruleCode }}</span>
              <span v-else class="muted">—</span>
            </td>
            <td><span v-if="a.alarmLevel" class="tag" :class="lvlTag(a.alarmLevel)">{{ tEnum('level', a.alarmLevel) }}</span><span v-else class="muted">—</span></td>
            <td>{{ a.targetDept || '—' }} / {{ a.targetPerson || t('待指定') }}</td>
            <td style="font-family:var(--font-num)">{{ a.rwNo || '—' }}</td>
            <td><span class="tag" :class="statusTag(a.status)">{{ statusLabel(a.status) }}</span></td>
            <td>
              <button class="btn btn-sm" :disabled="busy || a.status === 'dispatched'" @click="onDispatch(a, false)">{{ t('推送') }}</button>
              <button class="btn btn-sm btn-alarm" style="margin-left:8px" :disabled="busy || !!a.rwNo" @click="onDispatch(a, true)">{{ t('派单') }}</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="!riskRows.length" style="color:var(--text-dim);font-size:var(--fs-sm);margin-top:8px">{{ t('本期无中高风险供应商') }}</div>
      <div v-if="dispatchMsg" class="muted" style="margin-top:8px">{{ dispatchMsg }}</div>
    </div>

    <!-- 规则字典：预警阈值可配置（1.4.5） -->
    <div class="panel" style="margin-top:12px" v-if="sub === 'risk'">
      <div class="panel-title">{{ t('预警规则字典（{a} 条，其中 {b} 条自动推送）', { a: ruleSummary.total || 0, b: ruleSummary.pushable || 0 }) }}</div>
      <div class="search-bar">
        <select v-model="ruleLevel" class="search-input" style="width:160px" :aria-label="t('按预警级别过滤规则')">
          <option value="">{{ t('全部级别') }}</option>
          <option value="红灯">{{ tEnum('level', '红灯') }}</option>
          <option value="判异">{{ tEnum('level', '判异') }}</option>
          <option value="预警">{{ tEnum('level', '预警') }}</option>
        </select>
        <span class="tag tag-gray" style="min-height:34px">{{ t('红灯 {n}', { n: byLevel.红灯 || 0 }) }}</span>
        <span class="tag tag-gray" style="min-height:34px">{{ t('判异 {n}', { n: byLevel.判异 || 0 }) }}</span>
        <span class="tag tag-gray" style="min-height:34px">{{ t('预警 {n}', { n: byLevel.预警 || 0 }) }}</span>
      </div>
      <table class="tbl">
        <thead><tr><th>{{ t('规则') }}</th><th>{{ t('维度') }}</th><th>{{ t('指标') }}</th><th>{{ t('判定') }}</th><th>{{ t('级别') }}</th><th>{{ t('扣分') }}</th><th>{{ t('责任方') }}</th><th>{{ t('自动推送') }}</th></tr></thead>
        <tbody>
          <tr v-for="r in ruleRows" :key="r.code">
            <td><span style="font-weight:700">{{ r.name }}</span><div class="muted">{{ r.code }}</div></td>
            <td>{{ dimName(r.dim) }}</td>
            <td>{{ r.metric }}</td>
            <td style="font-family:var(--font-num)">{{ opLabel(r.op) }} {{ r.value }}</td>
            <td><span class="tag" :class="lvlTag(r.level)">{{ tEnum('level', r.level) }}</span></td>
            <td style="font-family:var(--font-num)">{{ r.scoreDelta || 0 }}</td>
            <td>{{ r.target || '—' }}</td>
            <td>{{ r.push ? t('是') : t('否') }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- ── 06-4 供应商 SPC 控制图 ── -->
    <template v-if="sub === 'spc'">
      <div class="panel mb14">
        <div class="panel-title">{{ t('供应商 SPC 控制图（控制限冻结于基线期，判异期只做比对）') }}</div>
        <div class="search-bar">
          <select v-model="spcCode" class="search-input" style="width:230px" :aria-label="t('选择供应商')">
            <option v-for="r in rows" :key="r.code" :value="r.code">{{ r.name }}（{{ r.code }}）</option>
          </select>
          <select v-model="bookKey" class="search-input" style="width:320px" :aria-label="t('选择控制图')">
            <option v-for="b in spcBooks" :key="bookKeyOf(b)" :value="bookKeyOf(b)">
              {{ b.materialNo }} · {{ b.metricCode }} · {{ b.chartName }}
            </option>
          </select>
          <button class="btn btn-sm btn-primary" :disabled="busy" @click="recomputeSpc">{{ t('重算控制限') }}</button>
          <span v-if="spc" class="tag tag-gray" style="min-height:34px">
            {{ t('控制图 {a} 册 · 判异 {b} 条（红灯 {c}）', { a: spc.stats.books, b: spc.stats.violations, c: spc.stats.red }) }}
          </span>
        </div>
        <div ref="spcEl" class="chart chart-lg"></div>
        <div class="muted" style="margin-top:8px">
          <template v-if="spcSeries && spcSeries.book">
            {{ t('{type} 图 · 基线 {a} ~ {b}（{n} 点，σ 方法 {m}）· 检出 {r} 段判异，覆盖判异期 {j} 个点', {
              type: (spcSeries.book.chartType || '').toUpperCase(),
              a: spcSeries.book.baselineStart, b: spcSeries.book.baselineEnd,
              n: spcSeries.book.sampleN, m: spcSeries.book.sigmaMethod,
              r: spcSeries.stats.runs, j: spcSeries.stats.judge,
            }) }}
          </template>
          <template v-else>{{ spcNote }}</template>
        </div>
      </div>

      <div class="grid grid-2">
        <div class="panel">
          <div class="panel-title">{{ t('判异区段（Nelson R1–R8，滚动窗口已并段）') }}</div>
          <table class="tbl">
            <thead><tr><th>{{ t('规则') }}</th><th>{{ t('说明') }}</th><th>{{ t('级别') }}</th><th>{{ t('点数') }}</th><th>{{ t('起') }}</th><th>{{ t('止') }}</th></tr></thead>
            <tbody>
              <tr v-for="(r, i) in spcRuns" :key="r.ruleCode + '-' + i">
                <td style="font-family:var(--font-num)">{{ r.ruleCode }}</td>
                <td style="font-size:var(--fs-sm)">{{ r.ruleName }}</td>
                <td><span class="tag" :class="lvlTag(r.alarmLevel)">{{ tEnum('level', r.alarmLevel) }}</span></td>
                <td style="font-family:var(--font-num)">{{ r.count }}</td>
                <td>{{ shortTime(r.from) }}</td><td>{{ shortTime(r.to) }}</td>
              </tr>
            </tbody>
          </table>
          <div v-if="!spcRuns.length" class="muted" style="margin-top:8px">{{ t('该册在判异期内未检出异常（过程受控）') }}</div>
        </div>
        <div class="panel">
          <div class="panel-title">{{ t('判异明细（已落库，同步生成整改任务）') }}</div>
          <table class="tbl">
            <thead><tr><th>{{ t('时间') }}</th><th>{{ t('批次') }}</th><th>{{ t('规则') }}</th><th>{{ t('实测/中心/上限') }}</th><th>{{ t('级别') }}</th><th>{{ t('状态') }}</th></tr></thead>
            <tbody>
              <tr v-for="v in spcViolations" :key="v.violationId">
                <td>{{ v.occurredAt }}</td>
                <td>{{ v.batchNo || '—' }}</td>
                <td style="font-family:var(--font-num)">{{ v.ruleCode }}</td>
                <td style="font-family:var(--font-num)">{{ v.actualValue }} / {{ v.cl }} / {{ v.ucl }}</td>
                <td><span class="tag" :class="lvlTag(v.alarmLevel)">{{ tEnum('level', v.alarmLevel) }}</span></td>
                <td>{{ v.status }}</td>
              </tr>
            </tbody>
          </table>
          <div v-if="!spcViolations.length" class="muted" style="margin-top:8px">{{ t('该册暂无判异记录') }}</div>
        </div>
      </div>
    </template>
  </div>
  <div v-else-if="err" class="panel">
    <div class="panel-title">{{ t('供应商画像加载失败') }}</div>
    <div style="color:var(--text-dim)">{{ err }}</div>
  </div>
  <div v-else class="panel" style="color:var(--text-dim)">{{ t('供应商画像加载中…') }}</div>
</template>

<script setup>
import { ref, computed, onMounted, watch, nextTick } from 'vue';
import {
  getSuppliers, getSupplierAlerts,
  getSupplierSpc, getSupplierSpcSeries,
  getSupplierAlertRules, dispatchSupplierAlert, recomputeSupplierSpc,
  getSupplierT1Profiles, getSupplierT1Summary, getSupplierT1Profile, getSupplierT1Trend,
  recomputeSupplierT1,
} from '@/api';
import { riskTag, lvlTag } from '@/utils/format';
import {
  bandCode, bandLabel, fmtScore, fmtAmount, fmtCount, anchorHint, eventSourceLabel, processSnapshot,
} from '@/utils/supplierProfile';
import { mountChart, baseAxis, CHART_TEXT, disposeChart, useChartCleanup } from '@/utils/chart';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';

const { t, lang } = useLocale();

const props = defineProps({ sub: { type: String, default: 'profile' } });

const S = ref(null);
const err = ref('');
const dateSel = ref('');
const busy = ref(false);
/** 程序化改 ref 时不再重复拉接口（watch 会自己再发一次请求） */
let holdWatch = false;

/* ── 06-1 供应商画像指标 ── */
const rows = computed(() => {
  if (!S.value) return [];
  const snap = S.value.snapshots[dateSel.value] || [];
  const rank = { 高: 0, 中: 1, 低: 2 };
  return [...snap].sort((a, b) => rank[a.risk] - rank[b.risk] || a.score - b.score);
});
/* ── 06-2 预警推送 ── */
const alerts = computed(() => (S.value && S.value.alerts) || []);
const pushRows = ref([]);
/** /supplier/profile 内嵌的 alerts 不含推送字段，风险页优先用 /supplier/alerts 的富字段行 */
const riskRows = computed(() => (pushRows.value.length ? pushRows.value : alerts.value));
const pushedTotal = computed(() => riskRows.value.filter((a) => a.pushed || a.status === 'dispatched').length);
const ticketTotal = computed(() => riskRows.value.filter((a) => !!a.rwNo).length);
const dimSummary = computed(() => t('来料 25% / 过程 25% / 交付 15% / 质量成本 15% / 整改 10% / 体系 10%'));

/* ── 06-3 T1 六维画像（来料/过程/交付/整改/变更/索赔） ── */
const t1Rows = ref([]);
const t1Stats = ref({});
const t1Snap = ref('');
const t1Code = ref('');
const t1Card = ref(null);
const t1Err = ref('');
const t1Trend = ref([]);
const radarEl = ref(null);
let radarChart = null;

const t1Dims = computed(() => (t1Card.value && t1Card.value.dims) || []);
const t1Children = computed(() => {
  const p = t1Card.value && t1Card.value.penetration;
  return (p && p.children) || [];
});
const t1OwnScore = computed(() => {
  const p = t1Card.value && t1Card.value.penetration;
  return p ? p.own : null;
});
const t1ChildScore = computed(() => {
  const p = t1Card.value && t1Card.value.penetration;
  return p ? p.child : null;
});
const t1PenetrationScore = computed(() => {
  const p = t1Card.value && t1Card.value.penetration;
  return p ? p.penetration : null;
});
const t1Bands = computed(() => t1Stats.value.bands || { 红: 0, 黄: 0, 绿: 0 });
const t1Change = computed(() => (t1Card.value && t1Card.value.changeEvents) || []);
const t1Claim = computed(() => (t1Card.value && t1Card.value.claimEvents) || []);
const t1ClaimAmount = computed(() => t1Claim.value.reduce((s, e) => s + (Number(e.amount) || 0), 0) / 10000);
const t1Process = computed(() => processSnapshot(t1Card.value && t1Card.value.process));
/** 权重口径直接取自后端维度定义，改配置不用改前端 */
const t1WeightSummary = computed(() => {
  if (t1Dims.value.length) return t1Dims.value.map((d) => `${d.name} ${fmtScore(d.weight, 0)}%`).join(' / ');
  return t('来料合格率 28% / 过程能力 28% / 交付履约 14% / 整改及时率 10% / 变更频次 10% / 索赔 10%');
});
const t1TrendText = computed(() => {
  if (!t1Trend.value.length) return '—';
  return t1Trend.value.map((p) => `${String(p.date).slice(5)} ${fmtScore(p.score)}`).join(' → ');
});

/** 色带占比（分布条宽度） */
function bandPct(band) {
  const total = Number(t1Stats.value.total) || t1Rows.value.length || 0;
  const n = Number(t1Bands.value[band]) || 0;
  if (!total || !n) return '0%';
  return `${((n / total) * 100).toFixed(1)}%`;
}

/* ── 06-2 预警规则字典 ── */
const rules = ref([]);
const ruleSummary = ref({});
const ruleLevel = ref('');
const dispatchMsg = ref('');

/* ── 06-4 供应商 SPC ── */
const spcCode = ref('');
const spc = ref(null);
const spcSeries = ref(null);
const bookKey = ref('');
const spcEl = ref(null);
let spcChart = null;

const spcBooks = computed(() => (spc.value && spc.value.books) || []);
const spcRuns = computed(() => (spcSeries.value && spcSeries.value.runs) || []);
const spcViolations = computed(() => (spcSeries.value && spcSeries.value.violations) || []);
const spcNote = computed(() => {
  if (!spcCode.value) return t('请选择供应商');
  if (!spcBooks.value.length) {
    return t('该供应商暂无可用的控制图（基线样本不足 8 点，或规格表未登记测量指标）');
  }
  return t('请选择控制图');
});

const byLevel = computed(() => ruleSummary.value.byLevel || {});
const ruleRows = computed(() => {
  const list = rules.value || [];
  return ruleLevel.value ? list.filter((r) => r.level === ruleLevel.value) : list;
});

/* ── 工具 ── */
const DIM_NAMES = {
  risk: '风险与准入', overall: '综合评价', quality: '来料质量', process: '过程能力',
  delivery: '交付履约', rectify: '整改闭环', system: '体系与证书',
};
const OP_LABELS = { eq: '=', ne: '≠', gt: '>', gte: '≥', lt: '<', lte: '≤', in: '属于', drop: '下降' };
const bookKeyOf = (b) => b.materialNo + '|' + b.metricCode;
const shortTime = (x) => (x ? String(x).slice(5, 16) : '—');
const dimName = (d) => t(DIM_NAMES[d] || d || '—');
const opLabel = (op) => (op in OP_LABELS ? t(OP_LABELS[op]) : op || '—');
const fmtValue = (v) => (v == null
  ? '—'
  : Math.abs(v) >= 1000 ? Number(v).toFixed(0) : Number(v).toFixed(2));
const scoreColor = (s) => (s == null ? 'inherit' : s >= 80 ? 'var(--ok)' : s >= 60 ? 'var(--warn)' : 'var(--alarm)');
const statusLabel = (s) => t({
  dispatched: '已派单', open: '待处置', acked: '已确认', closed: '已关闭',
}[s] || s || '待人工确认');
const statusTag = (s) => (s === 'dispatched' ? 'tag-blue' : s === 'closed' ? 'tag-gray' : 'tag-yellow');

/* ── 图表 ── */
function renderRadar() {
  const d = t1Dims.value;
  if (!radarEl.value || !d.length) return;
  radarChart = mountChart(radarEl.value, {
    backgroundColor: 'transparent',
    textStyle: CHART_TEXT,
    tooltip: { trigger: 'item' },
    radar: {
      indicator: d.map((x) => ({ name: x.name, max: 100 })),
      radius: '62%',
      center: ['50%', '56%'],
      axisName: { color: '#666666', fontSize: 12 },
      axisLine: { lineStyle: { color: '#E6E6E6' } },
      splitLine: { lineStyle: { color: '#E6E6E6' } },
      splitArea: {
        areaStyle: { color: ['#FFFFFF', '#F5F9FE'] },
      },
    },
    series: [{
      type: 'radar',
      symbolSize: 5,
      data: [{
        name: t1Card.value ? t1Card.value.name : '',
        value: d.map((x) => Math.round(Number(x.score) || 0)),
        lineStyle: { color: '#478FDC', width: 2 },
        itemStyle: { color: '#478FDC' },
        areaStyle: { color: 'rgba(71,143,220,0.18)' },
      }],
    }],
  }, { notMerge: true });
}

function renderSpc() {
  const s = spcSeries.value;
  if (!spcEl.value || !s || !s.points.length) return;
  const pts = s.points;
  const xs = pts.map((p) => p.x);
  const judgeStart = (pts.find((p) => p.phase === 'judge') || {}).x;
  spcChart = mountChart(spcEl.value, {
    backgroundColor: 'transparent',
    textStyle: CHART_TEXT,
    tooltip: { trigger: 'axis' },
    legend: { textStyle: CHART_TEXT, top: 0, data: [t('实测值'), t('判异点'), 'UCL', 'LCL', 'CL'] },
    grid: { left: 56, right: 24, top: 34, bottom: 56 },
    dataZoom: [
      { type: 'inside', start: 55, end: 100 },
      { type: 'slider', height: 14, bottom: 8, borderColor: '#E6E6E6' },
    ],
    xAxis: baseAxis({
      type: 'category',
      data: xs,
      axisLabel: { color: '#666666', fontSize: 12, formatter: (v) => String(v).slice(5, 16) },
    }),
    yAxis: baseAxis({ type: 'value', scale: true, name: s.book ? s.book.metricCode : '' }),
    series: [
      {
        name: t('实测值'), type: 'line', symbolSize: 4, data: pts.map((p) => p.value),
        lineStyle: { color: '#478FDC', width: 1.4 }, itemStyle: { color: '#478FDC' },
        markArea: judgeStart == null ? undefined : {
          silent: true,
          itemStyle: { color: 'rgba(235,97,0,0.06)' },
          data: [[{ xAxis: judgeStart }, { xAxis: xs[xs.length - 1] }]],
        },
      },
      {
        name: t('判异点'), type: 'scatter', symbolSize: 9,
        data: pts.map((p) => (p.ruleCodes && p.ruleCodes.length ? p.value : null)),
        itemStyle: { color: '#CC000C' },
      },
      {
        name: 'UCL', type: 'line', symbol: 'none', data: pts.map((p) => p.ucl),
        lineStyle: { color: '#CC000C', width: 1, type: 'dashed' }, itemStyle: { color: '#CC000C' },
      },
      {
        name: 'LCL', type: 'line', symbol: 'none', data: pts.map((p) => p.lcl),
        lineStyle: { color: '#CC000C', width: 1, type: 'dashed' }, itemStyle: { color: '#CC000C' },
      },
      {
        name: 'CL', type: 'line', symbol: 'none', data: pts.map((p) => p.cl),
        lineStyle: { color: '#1BA86E', width: 1 }, itemStyle: { color: '#1BA86E' },
      },
    ],
  }, { notMerge: true });
}

useChartCleanup(
  { get value() { return radarChart; } },
  { get value() { return spcChart; } }
);

/* ── 加载 ── */
async function loadProfile() {
  S.value = await getSuppliers();
  dateSel.value = S.value.latest || S.value.dates[S.value.dates.length - 1];
}

async function loadT1Card() {
  if (!t1Code.value) { t1Card.value = null; return; }
  const [c, tr] = await Promise.all([
    getSupplierT1Profile(t1Code.value),
    getSupplierT1Trend(t1Code.value, { days: 90 }).catch(() => null),
  ]);
  t1Card.value = c;
  t1Trend.value = (tr && tr.points) || [];
}

async function ensureT1() {
  if (t1Rows.value.length) return;
  try {
    const [page, stats] = await Promise.all([
      getSupplierT1Profiles({ page_size: 50 }),
      getSupplierT1Summary(),
    ]);
    t1Rows.value = Array.isArray(page) ? page : (page.rows || []);
    t1Stats.value = stats || {};
    t1Snap.value = (stats && stats.snapshotDate) || '';
    holdWatch = true;
    try {
      t1Code.value = (t1Rows.value[0] || {}).code || '';
      await loadT1Card();
    } finally {
      holdWatch = false;
    }
  } catch (e) {
    t1Err.value = t('T1 画像加载失败：') + (e.message || e);
  }
}

async function loadAlerts() {
  try {
    const d = await getSupplierAlerts({ page_size: 50 });
    pushRows.value = Array.isArray(d) ? d : (d.items || []);
  } catch (e) {
    pushRows.value = [];
  }
}

async function ensureRules() {
  if (rules.value.length) return;
  try {
    const d = await getSupplierAlertRules();
    rules.value = d.items || [];
    ruleSummary.value = d.summary || {};
  } catch (e) {
    dispatchMsg.value = t('规则字典加载失败：') + (e.message || e);
  }
}

async function loadSeries() {
  const [material, metric] = String(bookKey.value || '').split('|');
  if (!spcCode.value || !material || !metric) { spcSeries.value = null; return; }
  spcSeries.value = await getSupplierSpcSeries(spcCode.value, {
    material_no: material,
    metric_code: metric,
  });
}

async function loadSpc() {
  if (!spcCode.value) { spc.value = null; spcSeries.value = null; return; }
  spc.value = await getSupplierSpc(spcCode.value);
  const books = spc.value.books || [];
  const hits = spc.value.violations || [];
  const prefer = books.find((b) => hits.some(
    (v) => v.materialNo === b.materialNo && v.metricCode === b.metricCode
  ));
  bookKey.value = books.length ? bookKeyOf(prefer || books[0]) : '';
  await loadSeries();
}

/* ── 交互 ── */
async function onDispatch(a, createTicket) {
  busy.value = true;
  dispatchMsg.value = '';
  try {
    const d = await dispatchSupplierAlert(a.alertId, {
      target_dept: a.targetDept || t('质量部'),
      target_person: a.targetPerson || null,
      create_ticket: createTicket ? 1 : 0,
    });
    dispatchMsg.value = createTicket
      ? t('已派单至 {dept} / {person}，整改工单 {rw}', { dept: d.targetDept, person: d.targetPerson, rw: d.rwNo || t('（已存在）') })
      : t('已推送至 {dept} / {person}', { dept: d.targetDept, person: d.targetPerson });
    await loadAlerts();
    await loadProfile();
  } catch (e) {
    dispatchMsg.value = t('操作失败：') + (e.message || e);
  } finally {
    busy.value = false;
  }
}

async function recomputeT1() {
  busy.value = true;
  t1Err.value = '';
  try {
    await recomputeSupplierT1();
    t1Rows.value = [];
    t1Card.value = null;
    t1Trend.value = [];
    await ensureT1();
    await nextTick();
    renderRadar();
    dispatchMsg.value = t('T1 画像已重算');
  } catch (e) {
    t1Err.value = t('重算失败：') + (e.message || e);
  } finally {
    busy.value = false;
  }
}

async function recomputeSpc() {
  busy.value = true;
  try {
    await recomputeSupplierSpc(spcCode.value ? { supplier_code: spcCode.value } : {});
    holdWatch = true;
    try {
      await loadSpc();
    } finally {
      holdWatch = false;
    }
    await nextTick();
    renderSpc();
  } catch (e) {
    dispatchMsg.value = t('控制限重算失败：') + (e.message || e);
  } finally {
    busy.value = false;
  }
}

watch(t1Code, async () => {
  if (holdWatch) return;
  t1Err.value = '';
  await loadT1Card();
  await nextTick();
  renderRadar();
});

watch(bookKey, async () => {
  if (holdWatch) return;
  await loadSeries();
  await nextTick();
  renderSpc();
});

watch(spcCode, async () => {
  if (holdWatch) return;
  await loadSpc();
  await nextTick();
  renderSpc();
});

/** 子页切换：图表容器随 v-if 重建，旧实例必须先销毁再重挂 */
function dropCharts() {
  if (radarChart) { disposeChart(radarChart); radarChart = null; }
  if (spcChart) { disposeChart(spcChart); spcChart = null; }
}

async function enter(sub) {
  if (sub === 'portrait') {
    await ensureT1();
    await nextTick();
    renderRadar();
  } else if (sub === 'risk') {
    await loadAlerts();
    await ensureRules();
  } else if (sub === 'spc') {
    holdWatch = true;
    try {
      if (!spcCode.value) spcCode.value = (rows.value[0] || {}).code || '';
      await loadSpc();
    } finally {
      holdWatch = false;
    }
    await nextTick();
    renderSpc();
  }
}

watch(() => props.sub, async (s) => {
  dropCharts();
  await nextTick();
  await enter(s);
});

/** 语言切换：图表文案已固化在 option 中，需销毁重建 */
watch(lang, async () => {
  dropCharts();
  await nextTick();
  if (radarEl.value) renderRadar();
  if (spcEl.value) renderSpc();
});

onMounted(async () => {
  try {
    await loadProfile();
    await nextTick();
    await enter(props.sub);
  } catch (e) {
    S.value = null;
    err.value = t('接口调用失败：') + (e.message || e);
  }
});
</script>
