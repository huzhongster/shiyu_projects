<template>
  <div class="sr-page">
    <section class="panel sr-hero">
      <div class="sr-hero-main">
        <div class="sr-kicker">{{ report.kicker }}</div>
        <h2 class="sr-title">{{ report.title }}</h2>
        <p class="sr-subtitle">{{ report.subtitle }}</p>
        <div class="sr-hero-chips">
          <span v-for="c in report.chips" :key="c.label" class="sr-hero-chip" :class="toneClass(c.tone)">
            <span>{{ c.label }}</span><b>{{ c.value }}</b>
          </span>
        </div>
      </div>
      <div class="sr-hero-side">
        <div class="sr-hero-badge">
          <span class="sr-hero-badge-dot"></span>
          <span>智能归纳</span>
        </div>
        <div class="sr-hero-side-title">从两大数据穿透报告提炼</div>
        <div class="sr-hero-side-sub">指标 · 根因 · 证据链 · 决策动作</div>
      </div>
    </section>

    <div class="sr-highlights">
      <div v-for="h in report.highlights" :key="h.label" class="panel sr-highlight" :class="toneClass(h.tone)">
        <div class="sr-highlight-label">{{ h.label }}</div>
        <div class="sr-highlight-value">{{ h.value }}</div>
        <div class="sr-highlight-sub">{{ h.sub }}</div>
      </div>
    </div>

    <section class="panel sr-section">
      <div class="panel-title panel-title--bar">执行摘要</div>
      <div class="sr-summary-grid">
        <div class="sr-summary-card sr-summary-card--primary">
          <div class="sr-summary-label">总体判断</div>
          <p>{{ report.summary.judgement }}</p>
        </div>
        <div class="sr-summary-card">
          <div class="sr-summary-label">优先决策</div>
          <p>{{ report.summary.priority }}</p>
        </div>
        <div class="sr-summary-card">
          <div class="sr-summary-label">覆盖范围</div>
          <p>{{ report.summary.scope }}</p>
        </div>
      </div>
    </section>

    <div class="sr-switch" role="tablist" aria-label="智能报告专题">
      <button
        v-for="tab in report.tabs"
        :key="tab.key"
        type="button"
        role="tab"
        class="sr-switch-btn"
        :class="[`sr-switch-btn--${tab.tone}`, { active: active === tab.key }]"
        :aria-selected="active === tab.key"
        @click="active = tab.key"
      >
        <span class="sr-switch-no">{{ tab.no }}</span>
        <span class="sr-switch-content">
          <span class="sr-switch-label">{{ tab.label }}</span>
          <span class="sr-switch-sub">{{ tab.sub }}</span>
        </span>
        <span class="sr-switch-state">{{ active === tab.key ? '当前查看' : '点击切换' }}</span>
      </button>
    </div>

    <template v-if="current">
      <section class="panel sr-section">
        <div class="sr-report-head">
          <div>
            <div class="sr-kicker">{{ current.kicker }}</div>
            <h3 class="sr-report-title">{{ current.title }}</h3>
            <p class="sr-report-sub">{{ current.subtitle }}</p>
          </div>
          <div class="sr-status" :class="toneClass(current.status.tone)">
            <span class="sr-status-dot"></span>{{ current.status.label }}
          </div>
        </div>
        <div class="sr-kpi-grid">
          <div v-for="k in current.kpis" :key="k.label" class="sr-kpi" :class="toneClass(k.tone)">
            <div class="sr-kpi-label">{{ k.label }}</div>
            <div class="sr-kpi-value">{{ k.value }}</div>
            <div class="sr-kpi-sub">{{ k.sub }}</div>
          </div>
        </div>
      </section>

      <div class="sr-two-col">
        <section class="panel sr-section sr-focus sr-focus--cause">
          <div class="sr-focus-head">
            <span class="sr-focus-icon">◎</span>
            <div>
              <div class="sr-focus-title">根因结论</div>
              <div class="sr-focus-sub">核心根因 · 责任方 · 证据与置信度</div>
            </div>
            <span class="sr-focus-count">{{ current.causes.length }} 项</span>
          </div>
          <article v-for="c in current.causes" :key="c.id" class="sr-cause" :class="toneClass(c.severity === '高' ? 'danger' : 'warn')">
            <div class="sr-card-head">
              <span class="sr-code">{{ c.id }}</span>
              <h4>{{ c.title }}</h4>
              <span class="sr-badge">{{ c.severity }}风险</span>
            </div>
            <div class="sr-meta-row">
              <span>责任 / 关注：{{ c.owner }}</span>
              <span>置信度：{{ c.confidence }}</span>
            </div>
            <p class="sr-body-text">{{ c.summary }}</p>
            <ul class="sr-evidence">
              <li v-for="(e, idx) in c.evidence" :key="idx">{{ e }}</li>
            </ul>
            <div v-if="c.parallel" class="sr-parallel">{{ c.parallel }}</div>
          </article>
        </section>

        <section class="panel sr-section sr-focus sr-focus--action">
          <div class="sr-focus-head">
            <span class="sr-focus-icon">⚑</span>
            <div>
              <div class="sr-focus-title">决策建议</div>
              <div class="sr-focus-sub">按优先级排序 · 责任方 · 验收标准</div>
            </div>
            <span class="sr-focus-count">{{ current.actions.length }} 项</span>
          </div>
          <article v-for="a in current.actions" :key="a.id" class="sr-action" :class="toneClass(priorityTone(a.priority))">
            <div class="sr-card-head">
              <span class="sr-priority">{{ a.priority }}</span>
              <h4>{{ a.title }}</h4>
              <span class="sr-state">{{ a.status }}</span>
            </div>
            <div class="sr-meta-row">
              <span>责任方：{{ a.owner }}</span>
              <span class="sr-mono">{{ a.id }}</span>
            </div>
            <p class="sr-body-text">{{ a.action }}</p>
            <div class="sr-accept">验收标准：{{ a.acceptance }}</div>
          </article>
        </section>
      </div>

      <section class="panel sr-section">
        <div class="panel-title panel-title--bar">关键发现</div>
        <div class="sr-finding-grid">
          <div v-for="f in current.findings" :key="f.title" class="sr-finding" :class="toneClass(f.tone)">
            <div class="sr-finding-head">
              <span class="sr-finding-tag">{{ f.tag }}</span>
              <b>{{ f.title }}</b>
            </div>
            <p>{{ f.detail }}</p>
          </div>
        </div>
      </section>

      <section class="panel sr-section">
        <div class="panel-title panel-title--bar">证据链与穿透路径</div>
        <div class="sr-chain">
          <template v-for="(s, idx) in current.chain" :key="s.step">
            <div class="sr-chain-step" :class="toneClass(chainTone(s.state))">
              <div class="sr-chain-no">{{ s.step }}</div>
              <div class="sr-chain-main">
                <div class="sr-chain-title">{{ s.title }}<span class="sr-chain-state">{{ s.state }}</span></div>
                <div class="sr-chain-detail">{{ s.detail }}</div>
              </div>
            </div>
            <div v-if="idx < current.chain.length - 1" class="sr-chain-arrow">→</div>
          </template>
        </div>
      </section>

      <section class="panel sr-section">
        <div class="panel-title panel-title--bar">数据断点与补数清单</div>
        <div class="sr-table-wrap">
          <table class="tbl sr-table">
            <thead>
              <tr>
                <th style="width:72px">优先级</th>
                <th style="width:260px">断点</th>
                <th style="width:250px">影响</th>
                <th>建议动作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="g in current.gaps" :key="g.title">
                <td><span class="sr-priority" :class="toneClass(priorityTone(g.priority))">{{ g.priority }}</span></td>
                <td><b>{{ g.title }}</b></td>
                <td>{{ g.impact }}</td>
                <td>{{ g.action }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel sr-conclusion">
        <div class="sr-conclusion-mark">结</div>
        <div class="sr-conclusion-body">
          <div class="sr-conclusion-label">智能结论</div>
          <p>{{ current.conclusion }}</p>
        </div>
        <router-link
          class="btn btn-sm sr-source-link"
          :to="{ path: '/tightening/rootcause', query: { report: current.id === 'q' ? 'q' : 'm' } }"
        >查看原始穿透报告 →</router-link>
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue';
import { TIGHTENING_SMART_REPORT } from '@/config/tighteningRootCauseSummary.js';

const report = TIGHTENING_SMART_REPORT;
const active = ref('m');
const current = computed(() => report.reports[active.value] || report.reports.m);

function toneClass(tone) {
  return tone ? `sr-tone--${tone}` : '';
}

function priorityTone(priority) {
  if (priority === 'P0') return 'danger';
  if (priority === 'P1') return 'warn';
  return 'amber';
}

function chainTone(state) {
  if (state === '确证' || state === '事实') return 'green';
  if (state === '缺口') return 'danger';
  if (state === '高严重度') return 'warn';
  return 'blue';
}
</script>

<style scoped>
.sr-page { display: flex; flex-direction: column; gap: 12px; }
.sr-hero {
  display: grid; grid-template-columns: minmax(0, 1fr) 250px; gap: 20px;
  padding: 22px 24px; border: 1px solid var(--c-line); border-radius: var(--r-card);
  background: radial-gradient(520px 180px at 92% 10%, rgba(82, 119, 158, 0.14), transparent 70%), linear-gradient(135deg, #ffffff 0%, #f7f9fc 100%);
}
.sr-kicker { font-size: 11px; letter-spacing: 0.12em; font-weight: 700; color: var(--c-primary); text-transform: uppercase; }
.sr-title { margin: 8px 0 6px; font-size: 24px; line-height: 1.35; font-weight: 700; color: var(--c-text-1); }
.sr-subtitle { margin: 0; color: var(--c-text-2); font-size: 13px; line-height: 1.7; max-width: 780px; }
.sr-hero-chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }
.sr-hero-chip { display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border-radius: 999px; border: 1px solid var(--c-line-strong); background: var(--c-surface); font-size: 12px; color: var(--c-text-2); }
.sr-hero-chip b { color: var(--c-text-1); }
.sr-hero-chip.sr-tone--danger { border-color: rgba(204, 0, 12, 0.25); background: rgba(204, 0, 12, 0.05); }
.sr-hero-chip.sr-tone--danger b { color: var(--c-danger); }
.sr-hero-side { display: flex; flex-direction: column; justify-content: center; align-items: flex-start; padding-left: 20px; border-left: 1px dashed var(--c-line-strong); }
.sr-hero-badge { display: inline-flex; align-items: center; gap: 7px; padding: 4px 10px; border-radius: 999px; background: var(--c-primary-10); color: var(--c-primary); font-size: 12px; font-weight: 600; }
.sr-hero-badge-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--c-primary); box-shadow: 0 0 0 3px rgba(82, 119, 158, 0.18); }
.sr-hero-side-title { margin-top: 12px; font-size: 15px; font-weight: 600; color: var(--c-text-1); }
.sr-hero-side-sub { margin-top: 4px; font-size: 12px; color: var(--c-text-2); }
.sr-highlights { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.sr-highlight { padding: 14px 16px; border-radius: var(--r-card); border: 1px solid var(--c-line); position: relative; overflow: hidden; }
.sr-highlight::before { content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 3px; background: var(--c-primary); opacity: 0.65; }
.sr-highlight.sr-tone--danger::before { background: var(--c-danger); }
.sr-highlight.sr-tone--warn::before { background: var(--c-warning); }
.sr-highlight-label { font-size: 12px; color: var(--c-text-2); }
.sr-highlight-value { margin: 4px 0 2px; font-size: 24px; line-height: 1.2; font-weight: 700; color: var(--c-text-1); font-family: var(--font-num); }
.sr-highlight.sr-tone--danger .sr-highlight-value { color: var(--c-danger); }
.sr-highlight-sub { font-size: 12px; color: var(--c-text-2); line-height: 1.5; }
.sr-section { padding: 16px 18px; border-radius: var(--r-card); border: 1px solid var(--c-line); }
.sr-summary-grid { display: grid; grid-template-columns: 1.2fr 1.2fr 1fr; gap: 12px; }
.sr-summary-card { padding: 12px 14px; border-radius: var(--r-md); background: var(--c-bg-fill); border: 1px solid var(--c-line); }
.sr-summary-card--primary { background: var(--c-primary-05); border-color: rgba(82, 119, 158, 0.24); }
.sr-summary-label { font-size: 12px; font-weight: 600; color: var(--c-primary); margin-bottom: 6px; }
.sr-summary-card p { margin: 0; font-size: 13px; line-height: 1.7; color: var(--c-text-1); }
.sr-switch {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px;
  padding: 12px; border: 1px solid var(--c-line-strong); border-radius: var(--r-card);
  background: linear-gradient(180deg, var(--c-bg-fill), var(--c-surface));
}
.sr-switch-btn {
  position: relative; display: flex; align-items: center; gap: 12px;
  min-height: 78px; padding: 14px 16px; text-align: left; cursor: pointer;
  border: 2px solid var(--c-line-strong); border-radius: 12px;
  background: var(--c-surface); color: var(--c-text-1);
  transition: border-color 0.18s, background 0.18s, box-shadow 0.18s, transform 0.18s;
  overflow: hidden;
}
.sr-switch-btn::before {
  content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 4px;
  background: var(--c-line-strong); transition: background 0.18s;
}
.sr-switch-btn:hover { border-color: var(--c-primary); transform: translateY(-1px); }
.sr-switch-btn.active {
  transform: translateY(-1px);
  box-shadow: 0 8px 22px rgba(82, 119, 158, 0.18);
}
.sr-switch-btn--danger.active {
  border-color: var(--c-danger);
  background: linear-gradient(135deg, rgba(204, 0, 12, 0.11) 0%, #ffffff 70%);
  box-shadow: 0 8px 22px rgba(204, 0, 12, 0.16);
}
.sr-switch-btn--danger.active::before { background: var(--c-danger); }
.sr-switch-btn--warn.active {
  border-color: var(--c-warning);
  background: linear-gradient(135deg, rgba(235, 97, 0, 0.12) 0%, #ffffff 70%);
  box-shadow: 0 8px 22px rgba(235, 97, 0, 0.16);
}
.sr-switch-btn--warn.active::before { background: var(--c-warning); }
.sr-switch-no {
  width: 42px; height: 42px; border-radius: 10px; flex-shrink: 0;
  display: inline-flex; align-items: center; justify-content: center;
  font-family: var(--font-num); font-size: 16px; font-weight: 700;
  background: var(--c-bg-fill); color: var(--c-text-2);
  transition: background 0.18s, color 0.18s;
}
.sr-switch-btn--danger.active .sr-switch-no { background: var(--c-danger); color: #fff; }
.sr-switch-btn--warn.active .sr-switch-no { background: var(--c-warning); color: #fff; }
.sr-switch-content { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 4px; }
.sr-switch-label { font-size: 15px; font-weight: 700; line-height: 1.4; color: var(--c-text-1); }
.sr-switch-btn--danger.active .sr-switch-label { color: var(--c-danger); }
.sr-switch-btn--warn.active .sr-switch-label { color: #b85000; }
.sr-switch-sub { font-size: 12px; color: var(--c-text-2); line-height: 1.45; }
.sr-switch-state {
  flex-shrink: 0; padding: 4px 10px; border-radius: 999px;
  font-size: 11px; font-weight: 600; white-space: nowrap;
  background: var(--c-bg-fill); color: var(--c-text-2);
  border: 1px solid transparent;
}
.sr-switch-btn.active .sr-switch-state { background: #fff; }
.sr-switch-btn--danger.active .sr-switch-state { color: var(--c-danger); border-color: rgba(204, 0, 12, 0.3); }
.sr-switch-btn--warn.active .sr-switch-state { color: #b85000; border-color: rgba(235, 97, 0, 0.35); }
.sr-report-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; margin-bottom: 14px; }
.sr-report-title { margin: 6px 0 4px; font-size: 19px; line-height: 1.4; color: var(--c-text-1); }
.sr-report-sub { margin: 0; color: var(--c-text-2); font-size: 13px; line-height: 1.65; }
.sr-status { display: inline-flex; align-items: center; gap: 7px; flex-shrink: 0; padding: 6px 12px; border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid var(--c-line-strong); background: var(--c-surface); color: var(--c-text-2); }
.sr-status-dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
.sr-status.sr-tone--danger { color: var(--c-danger); border-color: rgba(204, 0, 12, 0.28); background: rgba(204, 0, 12, 0.05); }
.sr-status.sr-tone--warn { color: var(--c-warning); border-color: rgba(235, 97, 0, 0.3); background: rgba(235, 97, 0, 0.06); }
.sr-kpi-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }
.sr-kpi { padding: 12px 13px; border-radius: var(--r-md); border: 1px solid var(--c-line); background: var(--c-surface); }
.sr-kpi-label { font-size: 12px; color: var(--c-text-2); }
.sr-kpi-value { margin: 3px 0; font-size: 21px; font-weight: 700; color: var(--c-text-1); font-family: var(--font-num); }
.sr-kpi-sub { font-size: 11px; color: var(--c-text-2); line-height: 1.45; }
.sr-kpi.sr-tone--danger { border-top: 2px solid var(--c-danger); }
.sr-kpi.sr-tone--danger .sr-kpi-value { color: var(--c-danger); }
.sr-kpi.sr-tone--warn { border-top: 2px solid var(--c-warning); }
.sr-kpi.sr-tone--warn .sr-kpi-value { color: var(--c-warning); }
.sr-kpi.sr-tone--blue { border-top: 2px solid var(--c-primary); }
.sr-two-col { display: grid; grid-template-columns: minmax(0, 1.08fr) minmax(0, 0.92fr); gap: 12px; align-items: start; }
.sr-cause, .sr-action { padding: 13px 14px; border-radius: var(--r-md); border: 1px solid var(--c-line); border-left: 3px solid var(--c-primary); background: var(--c-surface); margin-bottom: 10px; }
.sr-cause:last-child, .sr-action:last-child { margin-bottom: 0; }
.sr-cause.sr-tone--danger, .sr-action.sr-tone--danger { border-left-color: var(--c-danger); }
.sr-cause.sr-tone--warn, .sr-action.sr-tone--warn { border-left-color: var(--c-warning); }
.sr-action.sr-tone--amber { border-left-color: #b7791f; }
.sr-card-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.sr-card-head h4 { margin: 0; font-size: 14px; line-height: 1.5; color: var(--c-text-1); flex: 1; min-width: 180px; }
.sr-code, .sr-priority, .sr-badge, .sr-state { display: inline-flex; align-items: center; justify-content: center; padding: 2px 7px; border-radius: 4px; font-size: 11px; font-weight: 700; white-space: nowrap; }
.sr-code { background: var(--c-bg-fill); color: var(--c-text-2); font-family: var(--font-num); }
.sr-badge { background: rgba(204, 0, 12, 0.08); color: var(--c-danger); }
.sr-priority { background: var(--c-primary-10); color: var(--c-primary); }
.sr-action.sr-tone--danger .sr-priority { background: rgba(204, 0, 12, 0.1); color: var(--c-danger); }
.sr-action.sr-tone--warn .sr-priority { background: rgba(235, 97, 0, 0.12); color: var(--c-warning); }
.sr-state { background: var(--c-bg-fill); color: var(--c-text-2); font-weight: 500; }
.sr-meta-row { display: flex; flex-wrap: wrap; gap: 12px; margin: 7px 0; font-size: 12px; color: var(--c-text-2); }
.sr-mono { font-family: var(--font-num); }
.sr-body-text { margin: 6px 0 0; font-size: 13px; line-height: 1.7; color: var(--c-text-1); }
.sr-evidence { margin: 8px 0 0; padding-left: 18px; color: var(--c-text-2); font-size: 12px; line-height: 1.7; }
.sr-parallel { margin-top: 8px; padding: 6px 9px; border-radius: var(--r-sm); background: var(--c-bg-fill); font-size: 12px; color: var(--c-text-2); }
.sr-accept { margin-top: 8px; padding-top: 7px; border-top: 1px dashed var(--c-line); font-size: 12px; color: var(--c-text-2); }
.sr-finding-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.sr-finding { padding: 11px 13px; border-radius: var(--r-md); border: 1px solid var(--c-line); background: var(--c-surface); border-top: 2px solid var(--c-primary); }
.sr-finding.sr-tone--red, .sr-finding.sr-tone--danger { border-top-color: var(--c-danger); }
.sr-finding.sr-tone--green { border-top-color: var(--c-success); }
.sr-finding.sr-tone--amber, .sr-finding.sr-tone--warn { border-top-color: var(--c-warning); }
.sr-finding-head { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.sr-finding-head b { font-size: 13px; color: var(--c-text-1); }
.sr-finding-tag { padding: 1px 6px; border-radius: 4px; font-size: 11px; background: var(--c-bg-fill); color: var(--c-text-2); }
.sr-finding.sr-tone--red .sr-finding-tag, .sr-finding.sr-tone--danger .sr-finding-tag { background: rgba(204, 0, 12, 0.08); color: var(--c-danger); }
.sr-finding.sr-tone--green .sr-finding-tag { background: rgba(27, 168, 110, 0.1); color: var(--c-success); }
.sr-finding.sr-tone--amber .sr-finding-tag { background: rgba(235, 97, 0, 0.12); color: var(--c-warning); }
.sr-finding p { margin: 6px 0 0; font-size: 12px; line-height: 1.65; color: var(--c-text-2); }
.sr-chain { display: flex; align-items: stretch; gap: 0; overflow-x: auto; padding-bottom: 2px; }
.sr-chain-step { flex: 1; min-width: 190px; display: flex; gap: 10px; padding: 11px 12px; border: 1px solid var(--c-line); border-radius: var(--r-md); background: var(--c-surface); border-top: 2px solid var(--c-primary); }
.sr-chain-step.sr-tone--green { border-top-color: var(--c-success); }
.sr-chain-step.sr-tone--danger { border-top-color: var(--c-danger); }
.sr-chain-step.sr-tone--warn { border-top-color: var(--c-warning); }
.sr-chain-no { font-family: var(--font-num); font-size: 18px; font-weight: 700; color: var(--c-primary); line-height: 1.2; opacity: 0.75; }
.sr-chain-main { min-width: 0; }
.sr-chain-title { font-size: 13px; font-weight: 600; color: var(--c-text-1); display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.sr-chain-state { font-size: 11px; font-weight: 500; padding: 1px 6px; border-radius: 4px; background: var(--c-bg-fill); color: var(--c-text-2); }
.sr-chain-detail { margin-top: 5px; font-size: 12px; line-height: 1.6; color: var(--c-text-2); }
.sr-chain-arrow { align-self: center; padding: 0 6px; color: var(--c-text-2); font-size: 16px; flex-shrink: 0; }
.sr-table-wrap { overflow-x: auto; }
.sr-table { width: 100%; }
.sr-table th { font-size: 12px; color: var(--c-text-2); font-weight: 600; }
.sr-table td { font-size: 12px; line-height: 1.6; vertical-align: top; }
.sr-table td b { font-weight: 600; color: var(--c-text-1); }
.sr-conclusion { display: flex; align-items: flex-start; gap: 14px; padding: 18px 20px; border: 1px solid rgba(82, 119, 158, 0.25); border-radius: var(--r-card); background: linear-gradient(135deg, var(--c-primary-05) 0%, #ffffff 80%); }
.sr-conclusion-mark { width: 34px; height: 34px; border-radius: 8px; flex-shrink: 0; display: flex; align-items: center; justify-content: center; background: var(--c-primary); color: #fff; font-size: 15px; font-weight: 700; }
.sr-conclusion-body { flex: 1; min-width: 0; }
.sr-conclusion-label { font-size: 12px; font-weight: 700; color: var(--c-primary); letter-spacing: 0.04em; }
.sr-conclusion-body p { margin: 6px 0 0; font-size: 14px; line-height: 1.8; color: var(--c-text-1); }
.sr-source-link { flex-shrink: 0; align-self: center; }
/* 根因结论 / 决策建议：重点高亮区 */
.sr-focus {
  position: relative;
  border-width: 1.5px;
  box-shadow: 0 8px 24px rgba(82, 119, 158, 0.10);
  overflow: hidden;
}
.sr-focus::before {
  content: '';
  position: absolute; left: 0; right: 0; top: 0; height: 3px;
  background: var(--c-primary);
}
.sr-focus--cause {
  border-color: rgba(204, 0, 12, 0.26);
  background: linear-gradient(180deg, rgba(204, 0, 12, 0.055) 0%, #ffffff 82px);
}
.sr-focus--cause::before { background: linear-gradient(90deg, var(--c-danger), rgba(204, 0, 12, 0.35)); }
.sr-focus--action {
  border-color: rgba(82, 119, 158, 0.34);
  background: linear-gradient(180deg, rgba(82, 119, 158, 0.075) 0%, #ffffff 82px);
}
.sr-focus--action::before { background: linear-gradient(90deg, var(--c-primary), rgba(82, 119, 158, 0.3)); }
.sr-focus-head {
  display: flex; align-items: center; gap: 10px;
  padding-bottom: 12px; margin-bottom: 12px;
  border-bottom: 1px solid var(--c-line);
}
.sr-focus-icon {
  width: 34px; height: 34px; border-radius: 9px; flex-shrink: 0;
  display: inline-flex; align-items: center; justify-content: center;
  font-size: 17px; font-weight: 700; color: #fff;
  background: var(--c-primary);
  box-shadow: 0 4px 10px rgba(82, 119, 158, 0.25);
}
.sr-focus--cause .sr-focus-icon {
  background: linear-gradient(135deg, var(--c-danger), #a8000a);
  box-shadow: 0 4px 10px rgba(204, 0, 12, 0.25);
}
.sr-focus-title { font-size: 16px; font-weight: 700; color: var(--c-text-1); line-height: 1.3; }
.sr-focus--cause .sr-focus-title { color: var(--c-danger); }
.sr-focus--action .sr-focus-title { color: var(--c-primary); }
.sr-focus-sub { margin-top: 2px; font-size: 12px; color: var(--c-text-2); }
.sr-focus-count {
  margin-left: auto; flex-shrink: 0; padding: 3px 9px; border-radius: 999px;
  font-size: 12px; font-weight: 700; background: var(--c-surface);
  border: 1px solid var(--c-line-strong); color: var(--c-text-2);
}
.sr-focus--cause .sr-focus-count { color: var(--c-danger); border-color: rgba(204, 0, 12, 0.28); }
.sr-focus--action .sr-focus-count { color: var(--c-primary); border-color: rgba(82, 119, 158, 0.3); }

.sr-focus--cause .sr-cause,
.sr-focus--action .sr-action {
  background: var(--c-surface);
  box-shadow: 0 2px 8px rgba(17, 17, 17, 0.035);
}
.sr-focus--cause .sr-cause {
  border-width: 1px 1px 1px 4px;
}
.sr-focus--cause .sr-cause.sr-tone--danger { border-left-color: var(--c-danger); }
.sr-focus--cause .sr-cause.sr-tone--warn { border-left-color: var(--c-warning); }
.sr-focus--action .sr-action {
  border-width: 1px 1px 1px 4px;
}
.sr-focus--action .sr-action.sr-tone--danger { border-left-color: var(--c-danger); }
.sr-focus--action .sr-action.sr-tone--warn { border-left-color: var(--c-warning); }
.sr-focus--action .sr-action.sr-tone--amber { border-left-color: #b7791f; }
.sr-focus .sr-card-head h4 { font-size: 15px; font-weight: 700; }
.sr-focus .sr-badge { padding: 3px 9px; font-size: 12px; }
.sr-focus .sr-priority { padding: 3px 9px; font-size: 12px; }
.sr-focus--cause .sr-parallel { background: rgba(235, 97, 0, 0.08); color: #9a4a00; }

@media (max-width: 1200px) {
  .sr-hero { grid-template-columns: 1fr; }
  .sr-hero-side { border-left: 0; border-top: 1px dashed var(--c-line-strong); padding-left: 0; padding-top: 14px; }
  .sr-highlights { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .sr-kpi-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .sr-two-col { grid-template-columns: 1fr; }
  .sr-summary-grid { grid-template-columns: 1fr; }
}
@media (max-width: 760px) {
  .sr-switch { grid-template-columns: 1fr; }
  .sr-highlights, .sr-finding-grid, .sr-kpi-grid { grid-template-columns: 1fr; }
  .sr-conclusion { flex-wrap: wrap; }
}
</style>
