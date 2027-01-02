<template>
  <div class="bl-report">
    <div class="page">


  <!-- HERO -->
  <header class="hero">
    <div class="hero-inner">
      <div>
        <div class="eyebrow">Supplier Quality Profile · 供应商维度画像</div>
        <h1>上海保隆汽车科技（安徽）有限公司</h1>
        <div class="hero-sub">供应商代码 <b>HW0005</b> · 汽车零部件（空气弹簧 / 空气立柱 / 传感器 / 供气单元等） · 来料检验 + 过程参数双源画像</div>
        <div class="hero-chips">
          <span class="chip">报告日期 <b>2026-12-16</b></span>
          <span class="chip">来料 <b>4,198 批</b> / 311,308 件</span>
          <span class="chip">过程参数 <b>3,794,829 行</b></span>
          <span class="chip">过程评价窗口 <b>2025-12-02 ~ 2026-12-02</b></span>
          <span class="chip">已评维度 <b>3 / 4</b></span>
          <span class="chip">SRM 整改单 <b>11 条</b> · 维度得分 <b>11.5</b></span>
        </div>
        <div class="hero-meta">
          <span>来料检验周期：<b>2026-12-03 ~ 2026-12-03</b></span>
          <span>可评过程特性：<b>154 个</b></span>
          <span>数据源：<b>1203inspection.csv · 1203defect.csv · HW0005 过程参数 · SRM改进QR单</b></span>
        </div>
      </div>
      <div class="hero-score">
        <svg viewBox="0 0 160 160" class="ring" role="img" aria-label="综合得分 60.1">
  <circle cx="80" cy="80" r="56" fill="none" stroke="rgba(255,255,255,.16)" stroke-width="11"/>
  <circle cx="80" cy="80" r="56" fill="none" stroke="#FBBF24" stroke-width="11" stroke-linecap="round"
    stroke-dasharray="211.5 140.4" transform="rotate(-90 80 80)"/>
  <text x="80" y="80" text-anchor="middle" font-size="40" font-weight="700" fill="#fff" font-family="Microsoft YaHei, sans-serif">60.1</text>
  <text x="80" y="101" text-anchor="middle" font-size="12" fill="rgba(255,255,255,.72)" font-family="Microsoft YaHei, sans-serif">/ 100</text>
  <rect x="56" y="118" width="48" height="20" rx="10" fill="rgba(251,191,36,.18)" stroke="rgba(251,191,36,.55)"/>
  <text x="80" y="132" text-anchor="middle" font-size="12" font-weight="700" fill="#FDE68A" font-family="Microsoft YaHei, sans-serif">D 待改进</text>
</svg>
        <div class="cap"><b>已评维度综合得分</b><br>来料合格率 49.1% + 过程能力 49.1% + 整改及时率 1.8%<br>权重覆盖 57 / 73（78.1%）<br>整改及时率 11.5 分（样本 n=2，置信度低）</div>
      </div>
    </div>
  </header>

  <!-- KPI STRIP -->
  <div class="kpis">
    <div class="kpi good">
      <div class="k-label">来料批次合格率</div>
      <div class="k-val">99.57<small>%</small></div>
      <div class="k-sub">4,180 / 4,198 批合格 · 18 批 NG</div>
      <button type="button" class="drill-btn no-print" @click="openDrill('iqc_pass_rate')">{{ t('实时查明细') }}</button>
    </div>
    <div class="kpi bad">
      <div class="k-label">不合格 PPM</div>
      <div class="k-val">3,144.8</div>
      <div class="k-sub">近 3 月 5,642.2 · 11 月 20,539.2 PPM</div>
      <button type="button" class="drill-btn no-print" @click="openDrill('iqc_ppm')">{{ t('实时查明细') }}</button>
    </div>
    <div class="kpi bad">
      <div class="k-label">最小 Cpk</div>
      <div class="k-val">0.34</div>
      <div class="k-sub">L07线装配气嘴 · 扭矩（n=19,669）</div>
    </div>
    <div class="kpi bad">
      <div class="k-label">Cpk 达标特性占比</div>
      <div class="k-val">20.1<small>%</small></div>
      <div class="k-sub">31 / 154 个特性 Cpk ≥ 1.33</div>
    </div>
    <div class="kpi mid">
      <div class="k-label">SPC 判异次数</div>
      <div class="k-val">476<small>次</small></div>
      <div class="k-sub">3.09 次/特性·年 · 判异日点 62.2%</div>
    </div>
    <div class="kpi slate">
      <div class="k-label">权重覆盖度</div>
      <div class="k-val">78.1<small>%</small></div>
      <div class="k-sub">已评 57 / 73 · 交付待补数 · 整改已评分（样本有限）</div>
    </div>
  </div>

  <!-- 实时明细入口 -->
  <div class="live-banner no-print">
    <div class="live-banner-main">
      <span class="live-dot">LIVE</span>
      <div>
        <b>{{ t('实时数据库钻取 · ODS 原始明细') }}</b>
        <p>{{ t('本页指标为离线计算快照（报告日期 2026-12-16）；点击下方按钮将通过数据库接口实时重算，并展示 ODS 原始表全部字段。默认统计窗口 2026-12-03 ~ 2026-12-03，可在抽屉内调整。') }}</p>
      </div>
    </div>
    <div class="live-banner-actions">
      <button type="button" class="drill-btn solid" @click="openDrill('iqc_pass_rate')">{{ t('实时查询来料明细') }}</button>
      <button type="button" class="drill-btn" @click="openDrill('iqc_ppm')">{{ t('不合格 PPM 明细') }}</button>
      <button type="button" class="drill-btn" @click="openDrill('iqc_critical_cnt')">{{ t('致命缺陷明细') }}</button>
      <button type="button" class="drill-btn" @click="openDrill('iqc_repeat_rate')">{{ t('重复不合格明细') }}</button>
    </div>
  </div>

  <!-- OVERVIEW TABLE -->
  <section>
    <div class="sec-head">
      <div class="sec-title">
        <div class="sec-no">00</div>
        <div><h2>维度评分总览</h2><p>按评分卡维度权重展开；仅对已评分维度做归一化，交付履约待补数、整改及时率按 4 指标评分（样本 n=2，置信度低），变更频次/索赔按要求不做</p></div>
      </div>
    </div>
    <div class="card">
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th style="width:11%">维度</th><th style="width:8%" class="num">原始权重</th><th style="width:9%" class="num">归一权重</th>
            <th style="width:9%" class="center">维度得分</th><th style="width:8%" class="num">贡献分</th>
            <th>指标（对应截图）</th><th style="width:13%">状态</th>
          </tr></thead>
          <tbody>
            <tr class="">
  <td class="strong">来料合格率</td>
  <td class="num">28%</td>
  <td class="num">49.1%</td>
  <td class="center"><span class="dim-score" style="color:#D97706">75.4</span></td>
  <td class="num"><span class="strong">37.0</span></td>
  <td class="inds">批次合格率 · 不合格 PPM · 致命缺陷数 · 重复不合格率</td>
  <td><span class="status scored">已评分</span></td>
</tr><tr class="">
  <td class="strong">过程能力</td>
  <td class="num">28%</td>
  <td class="num">49.1%</td>
  <td class="center"><span class="dim-score" style="color:#DC2626">46.6</span></td>
  <td class="num"><span class="strong">22.9</span></td>
  <td class="inds">最小 Cpk · SPC 红灯数 · 判异次数 · Cpk 达标特性占比</td>
  <td><span class="status scored">已评分</span></td>
</tr><tr class="dim-missing">
  <td class="strong">交付履约</td>
  <td class="num">14%</td>
  <td class="num">—</td>
  <td class="center"><span class="dim-score muted">—</span></td>
  <td class="num"><span class="muted">—</span></td>
  <td class="inds">准时交付率 · 平均延迟天数 · 缺件率</td>
  <td><span class="status missing">数据缺失</span></td>
</tr><tr class="">
  <td class="strong">整改及时率</td>
  <td class="num">1%</td>
  <td class="num">1.8%</td>
  <td class="center"><span class="dim-score" style="color:#DC2626">11.5</span></td>
  <td class="num"><span class="strong">0.2</span></td>
  <td class="inds">闭环率 · 超期工单数 · 8D 及时率 · 复发次数</td>
  <td><span class="status scored">已评分（样本有限）</span></td>
</tr><tr class="dim-skip">
  <td class="strong">变更频次</td>
  <td class="num">1%</td>
  <td class="num">—</td>
  <td class="center"><span class="dim-score muted">—</span></td>
  <td class="num"><span class="muted">—</span></td>
  <td class="inds">变更/让步接收批次 · 涉及物料种类</td>
  <td><span class="status skipped">本次不做</span></td>
</tr><tr class="dim-skip">
  <td class="strong">索赔</td>
  <td class="num">1%</td>
  <td class="num">—</td>
  <td class="center"><span class="dim-score muted">—</span></td>
  <td class="num"><span class="muted">—</span></td>
  <td class="inds">退货批次 · 质量损失金额</td>
  <td><span class="status skipped">本次不做</span></td>
</tr>
          </tbody>
        </table>
      </div>
      <div class="judgement">
        <div class="jcard amber">
          <div class="jt">核心矛盾</div>
          <div class="jh">来料“表面合格” ≠ 过程能力达标</div>
          <div class="jd">来料批次合格率 99.57% 接近满分，但过程能力仅 20.1% 特性 Cpk≥1.33，最小 Cpk 0.34；质量风险更多藏在前道工序而非最终检验。</div>
        </div>
        <div class="jcard red">
          <div class="jt">近期风险</div>
          <div class="jh">2026-11 来料异常集中爆发</div>
          <div class="jd">11 月 129 批中 7 批不合格（合格率 94.57%，PPM 20,539），全部为“外观标识-其他问题（无供应商报告）”B 级，集中在空气弹簧/空气立柱总成。</div>
        </div>
        <div class="jcard blue">
          <div class="jt">数据与闭环风险</div>
          <div class="jh">交付缺数据；SRM 整改单暴露闭环失效</div>
          <div class="jd">交付履约（14%）仍缺承诺交期/应收数量；整改及时率（1%）接入 SRM改进QR单 11 条并完成评分：闭环率 18.2%、超期/滞留 4 单、8D 按期 0%、复发 6 批，加权得分 11.5（有效完成 n=2、置信度低）。三项已评维度覆盖 57/73 权重（78.1%），综合分 60.1（D 待改进）。</div>
        </div>
      </div>
    </div>
  </section>

  
<details class="fold-section">
    <summary class="sec-head fold-summary">
      <div class="sec-title">
        <div class="sec-no">01</div>
        <div><h2>来料合格率</h2><p>数据：1203inspection.csv（4,198 批）+ 1203defect.csv（18 条缺陷记录，覆盖 18/18 个不合格批次）</p></div>
      </div>
      <div class="sec-score"><div class="dot" style="background:#D97706">01</div><div class="txt">维度得分 <b>75.4</b> / 100 · 权重 28%</div></div>
    
      <span class="fold-toggle" aria-hidden="true"></span>
    </summary>
    <div class="fold-body">


    <div class="grid-2 uneven">
      <div class="card">
        <div class="card-h"><h3>四项指标与得分</h3><span class="h-note">维度得分 = Σ 指标得分 × 子权重</span></div>
        <div class="table-wrap">
          <table class="ind-table">
            <thead><tr><th>指标</th><th>计算展示</th><th style="width:170px">得分</th></tr></thead>
            <tbody><tr>
  <td class="strong">批次合格率 <button type="button" class="drill-btn no-print" @click="openDrill('iqc_pass_rate')">{{ t('实时查明细') }}</button></td>
  <td>99.57%（4,180/4,198 批）</td>
  <td style="min-width:140px"><div class="score-line"><div class="score-track"><div class="score-fill" style="width:96.2%;background:#16A34A"></div></div><span style="color:#16A34A">96.2</span></div></td>
</tr><tr>
  <td class="strong">不合格 PPM <button type="button" class="drill-btn no-print" @click="openDrill('iqc_ppm')">{{ t('实时查明细') }}</button></td>
  <td>3,144.8 PPM（979/311,308 件）</td>
  <td style="min-width:140px"><div class="score-line"><div class="score-track"><div class="score-fill" style="width:58.2%;background:#DC2626"></div></div><span style="color:#DC2626">58.2</span></div></td>
</tr><tr>
  <td class="strong">致命缺陷数 <button type="button" class="drill-btn no-print" @click="openDrill('iqc_critical_cnt')">{{ t('实时查明细') }}</button></td>
  <td>0 项（A 级；B 级 11 批/C 级 7 批）</td>
  <td style="min-width:140px"><div class="score-line"><div class="score-track"><div class="score-fill" style="width:100.0%;background:#16A34A"></div></div><span style="color:#16A34A">100.0</span></div></td>
</tr><tr>
  <td class="strong">重复不合格率 <button type="button" class="drill-btn no-print" @click="openDrill('iqc_repeat_rate')">{{ t('实时查明细') }}</button></td>
  <td>33.3%（重复 6 批 / 不合格 18 批；占总批次 0.14%）</td>
  <td style="min-width:140px"><div class="score-line"><div class="score-track"><div class="score-fill" style="width:30.0%;background:#DC2626"></div></div><span style="color:#DC2626">30.0</span></div></td>
</tr></tbody>
          </table>
        </div>
        <div class="callout" style="margin-top:12px">
          <b>整体概况：</b>来料检验覆盖 161 种物料、311,308 件；18 个不合格批次涉及 12 种物料，其中 3 种复发。批次不合格率仅 0.43%（18/4,198），但一旦发生便集中在少数物料与外观标识项；各指标阈值与插值规则见附录及 Excel。
        </div>
      </div>
      <div class="card">
        <div class="card-h"><h3>关键对比与近期风险</h3><span class="h-note">近 3 月（2026-09~11）vs 前 3 月（2026-06~08）</span></div>
        <div class="mini-stats">
          <div class="mini red"><div class="m-v">99.46%</div><div class="m-l">近 3 月合格率（9 批 NG / 1,674 批）</div></div>
          <div class="mini"><div class="m-v">99.93%</div><div class="m-l">前 3 月合格率（1 批 NG / 1,377 批）</div></div>
          <div class="mini red"><div class="m-v">94.57%</div><div class="m-l">2026-11 单月（7 批 NG / 129 批）</div></div>
          <div class="mini amber"><div class="m-v">5,642</div><div class="m-l">近 3 月 PPM（前 3 月 16.2）</div></div>
        </div>
        <div class="callout warn">
          <div class="ct">重复不合格是最大扣分项（30.0 分）</div>
          同一物料第 2 次起不合格共 <b>6 批</b>（<b>3 种物料</b>），占全部不合格批次的 <b>33.3%</b>（按总批次口径 0.14%）；其中雨量传感器 <code>5205110X8V0100</code> 一家占 5 批（含 4 次复发，563 件）。
        </div>
        <div class="mini-stats" style="margin-top:12px;margin-bottom:0">
          <div class="mini"><div class="m-v">4,198</div><div class="m-l">检验批次（161 种物料）</div></div>
          <div class="mini"><div class="m-v">18</div><div class="m-l">不合格批次（占比 0.43%）</div></div>
          <div class="mini green"><div class="m-v">0</div><div class="m-l">A 级致命缺陷</div></div>
          <div class="mini amber"><div class="m-v">100%</div><div class="m-l">缺陷明细覆盖 18/18 批</div></div>
        </div>
      </div>
    </div>

    <div class="card mt14">
      <div class="card-h"><h3>月度检验批次与批次合格率</h3><span class="h-note">柱：检验批次（红=当月有 NG）｜线：批次合格率（右轴 92–100%）｜悬停查看月度明细</span></div>
      <svg viewBox="0 0 920 310" class="chart" role="img" aria-label="月度检验批次与批次合格率趋势"><line x1="54" y1="268.0" x2="868" y2="268.0" stroke="#E2E8F0" stroke-width="1"/><text x="46" y="272.0" text-anchor="end" font-size="12" fill="#64748B">0</text><text x="876" y="272.0" text-anchor="start" font-size="12" fill="#64748B">92%</text><line x1="54" y1="211.0" x2="868" y2="211.0" stroke="#E2E8F0" stroke-width="1"/><text x="46" y="215.0" text-anchor="end" font-size="12" fill="#64748B">375</text><text x="876" y="215.0" text-anchor="start" font-size="12" fill="#64748B">94%</text><line x1="54" y1="154.0" x2="868" y2="154.0" stroke="#E2E8F0" stroke-width="1"/><text x="46" y="158.0" text-anchor="end" font-size="12" fill="#64748B">750</text><text x="876" y="158.0" text-anchor="start" font-size="12" fill="#64748B">96%</text><line x1="54" y1="97.0" x2="868" y2="97.0" stroke="#E2E8F0" stroke-width="1"/><text x="46" y="101.0" text-anchor="end" font-size="12" fill="#64748B">1,125</text><text x="876" y="101.0" text-anchor="start" font-size="12" fill="#64748B">98%</text><line x1="54" y1="40.0" x2="868" y2="40.0" stroke="#E2E8F0" stroke-width="1"/><text x="46" y="44.0" text-anchor="end" font-size="12" fill="#64748B">1,500</text><text x="876" y="44.0" text-anchor="start" font-size="12" fill="#64748B">100%</text><text x="14" y="26" font-size="12" fill="#64748B">批次</text><text x="908" y="26" text-anchor="end" font-size="12" fill="#64748B">合格率</text><g><title>2025-01：检验 25 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="63.2" y="264.2" width="15.6" height="3.8" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2025-02：检验 45 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="97.1" y="261.2" width="15.6" height="6.8" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2025-03：检验 70 批，不合格 1 批，批次合格率 98.57%，PPM 22,615.5</title><rect x="131.0" y="257.4" width="15.6" height="10.6" rx="2.5" fill="#FCA5A5" stroke="#F87171" stroke-width="0.6"/></g><g><title>2025-04：检验 50 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="164.9" y="260.4" width="15.6" height="7.6" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2025-05：检验 25 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="198.8" y="264.2" width="15.6" height="3.8" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2025-06：检验 23 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="232.7" y="264.5" width="15.6" height="3.5" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2025-07：检验 71 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="266.7" y="257.2" width="15.6" height="10.8" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2025-08：检验 168 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="300.6" y="242.5" width="15.6" height="25.5" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2025-09：检验 107 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="334.5" y="251.7" width="15.6" height="16.3" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2025-10：检验 34 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="368.4" y="262.8" width="15.6" height="5.2" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2025-11：检验 59 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="402.3" y="259.0" width="15.6" height="9.0" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2025-12：检验 98 批，不合格 1 批，批次合格率 98.98%，PPM 2,589.4</title><rect x="436.2" y="253.1" width="15.6" height="14.9" rx="2.5" fill="#FCA5A5" stroke="#F87171" stroke-width="0.6"/></g><g><title>2026-01：检验 51 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="470.2" y="260.2" width="15.6" height="7.8" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2026-02：检验 36 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="504.1" y="262.5" width="15.6" height="5.5" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2026-03：检验 76 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="538.0" y="256.4" width="15.6" height="11.6" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2026-04：检验 107 批，不合格 4 批，批次合格率 96.26%，PPM 26,302.5</title><rect x="571.9" y="251.7" width="15.6" height="16.3" rx="2.5" fill="#FCA5A5" stroke="#F87171" stroke-width="0.6"/></g><g><title>2026-05：检验 96 批，不合格 2 批，批次合格率 97.92%，PPM 29,397.7</title><rect x="605.8" y="253.4" width="15.6" height="14.6" rx="2.5" fill="#FCA5A5" stroke="#F87171" stroke-width="0.6"/></g><g><title>2026-06：检验 214 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="639.7" y="235.5" width="15.6" height="32.5" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2026-07：检验 276 批，不合格 1 批，批次合格率 99.64%，PPM 103.2</title><rect x="673.7" y="226.0" width="15.6" height="42.0" rx="2.5" fill="#FCA5A5" stroke="#F87171" stroke-width="0.6"/></g><g><title>2026-08：检验 887 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="707.6" y="133.2" width="15.6" height="134.8" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2026-09：检验 1224 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="741.5" y="82.0" width="15.6" height="186.0" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><g><title>2026-10：检验 321 批，不合格 2 批，批次合格率 99.38%，PPM 9,865.9</title><rect x="775.4" y="219.2" width="15.6" height="48.8" rx="2.5" fill="#FCA5A5" stroke="#F87171" stroke-width="0.6"/></g><g><title>2026-11：检验 129 批，不合格 7 批，批次合格率 94.57%，PPM 20,539.2</title><rect x="809.3" y="248.4" width="15.6" height="19.6" rx="2.5" fill="#FCA5A5" stroke="#F87171" stroke-width="0.6"/></g><g><title>2026-12：检验 6 批，不合格 0 批，批次合格率 100.00%，PPM 0.0</title><rect x="843.2" y="267.1" width="15.6" height="0.9" rx="2.5" fill="#BFDBFE" stroke="#93C5FD" stroke-width="0.6"/></g><polyline points="71.0,40.0 104.9,40.0 138.8,80.8 172.7,40.0 206.6,40.0 240.5,40.0 274.5,40.0 308.4,40.0 342.3,40.0 376.2,40.0 410.1,40.0 444.0,69.1 478.0,40.0 511.9,40.0 545.8,40.0 579.7,146.6 613.6,99.3 647.5,40.0 681.5,50.3 715.4,40.0 749.3,40.0 783.2,57.7 817.1,194.8 851.0,40.0" fill="none" stroke="#0F766E" stroke-width="2.2" stroke-linejoin="round"/><circle cx="71.0" cy="40.0" r="2" fill="#0F766E"/><circle cx="104.9" cy="40.0" r="2" fill="#0F766E"/><circle cx="138.8" cy="80.8" r="3.2" fill="#DC2626" stroke="#fff" stroke-width="1.4"><title>2025-03 合格率 98.57%</title></circle><circle cx="172.7" cy="40.0" r="2" fill="#0F766E"/><circle cx="206.6" cy="40.0" r="2" fill="#0F766E"/><circle cx="240.5" cy="40.0" r="2" fill="#0F766E"/><circle cx="274.5" cy="40.0" r="2" fill="#0F766E"/><circle cx="308.4" cy="40.0" r="2" fill="#0F766E"/><circle cx="342.3" cy="40.0" r="2" fill="#0F766E"/><circle cx="376.2" cy="40.0" r="2" fill="#0F766E"/><circle cx="410.1" cy="40.0" r="2" fill="#0F766E"/><circle cx="444.0" cy="69.1" r="3.2" fill="#DC2626" stroke="#fff" stroke-width="1.4"><title>2025-12 合格率 98.98%</title></circle><circle cx="478.0" cy="40.0" r="2" fill="#0F766E"/><circle cx="511.9" cy="40.0" r="2" fill="#0F766E"/><circle cx="545.8" cy="40.0" r="2" fill="#0F766E"/><circle cx="579.7" cy="146.6" r="3.2" fill="#DC2626" stroke="#fff" stroke-width="1.4"><title>2026-04 合格率 96.26%</title></circle><circle cx="613.6" cy="99.3" r="3.2" fill="#DC2626" stroke="#fff" stroke-width="1.4"><title>2026-05 合格率 97.92%</title></circle><circle cx="647.5" cy="40.0" r="2" fill="#0F766E"/><circle cx="681.5" cy="50.3" r="3.2" fill="#DC2626" stroke="#fff" stroke-width="1.4"><title>2026-07 合格率 99.64%</title></circle><circle cx="715.4" cy="40.0" r="2" fill="#0F766E"/><circle cx="749.3" cy="40.0" r="2" fill="#0F766E"/><circle cx="783.2" cy="57.7" r="3.2" fill="#DC2626" stroke="#fff" stroke-width="1.4"><title>2026-10 合格率 99.38%</title></circle><circle cx="817.1" cy="194.8" r="4.2" fill="#DC2626" stroke="#fff" stroke-width="1.4"><title>2026-11 合格率 94.57%</title></circle><circle cx="851.0" cy="40.0" r="2" fill="#0F766E"/><g><rect x="753.1" y="159.8" width="128" height="20" rx="5" fill="#FEF2F2" stroke="#FCA5A5"/><text x="817.1" y="173.8" text-anchor="middle" font-size="12" font-weight="700" fill="#B91C1C">11月 94.57% · 7 批 NG</text></g><text x="71.0" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="400">25/01</text><text x="138.8" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="700">25/03</text><text x="206.6" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="400">25/05</text><text x="274.5" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="400">25/07</text><text x="342.3" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="400">25/09</text><text x="410.1" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="400">25/11</text><text x="478.0" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="400">26/01</text><text x="545.8" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="400">26/03</text><text x="613.6" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="700">26/05</text><text x="681.5" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="700">26/07</text><text x="749.3" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="400">26/09</text><text x="817.1" y="294" text-anchor="middle" font-size="10" fill="#B91C1C" font-weight="700">26/11</text><text x="851.0" y="294" text-anchor="middle" font-size="10" fill="#64748B" font-weight="400">26/12</text><line x1="54" y1="268" x2="868" y2="268" stroke="#CBD5E1" stroke-width="1"/></svg>
    </div>

    <div class="grid-2 uneven mt14">
      <div class="card">
        <div class="card-h"><h3>缺陷结构（按不合格批次）</h3><span class="h-note">18 批 / 缺陷数量合计 934 件（不合格数 979 件）</span></div>
        <div class="grade-chips">
  <span class="gchip" style="background:#F1F5F9;color:#475569">A 级致命 <b>0</b></span>
  <span class="gchip" style="background:#FEF3C7;color:#B45309">B 级 <b>11</b> 批 · 546 件</span>
  <span class="gchip" style="background:#E0F2FE;color:#0369A1">C 级 <b>7</b> 批 · 388 件</span>
</div>
        <div class="mini-stats">
          <div class="mini"><div class="m-v">0.43%</div><div class="m-l">不合格批次占比（18/4,198）</div></div>
          <div class="mini red"><div class="m-v">7 批</div><div class="m-l">“无供应商报告”（全部 B 级）</div></div>
          <div class="mini"><div class="m-v">88.9%</div><div class="m-l">外观标识缺陷占比（16/18 批）</div></div>
          <div class="mini amber"><div class="m-v">45 件</div><div class="m-l">缺陷登记数量差（979−934）</div></div>
        </div>
        <div class="bar-list"><div class="bar-row">
  <div class="bar-label" title="其他问题（无供应商报告）">其他问题（无供应商报告）</div>
  <div class="bar-track"><div class="bar-fill" style="width:100.0%;background:#DC2626"></div></div>
  <div class="bar-val">7 批 · 288 件</div>
</div><div class="bar-row">
  <div class="bar-label" title="尺寸量测不符">尺寸量测不符</div>
  <div class="bar-track"><div class="bar-fill" style="width:28.6%;background:#F97316"></div></div>
  <div class="bar-val">2 批 · 256 件</div>
</div><div class="bar-row">
  <div class="bar-label" title="标签标识缺失">标签标识缺失</div>
  <div class="bar-track"><div class="bar-fill" style="width:28.6%;background:#F97316"></div></div>
  <div class="bar-val">2 批 · 2 件</div>
</div><div class="bar-row">
  <div class="bar-label" title="生产阶段错误">生产阶段错误</div>
  <div class="bar-track"><div class="bar-fill" style="width:28.6%;background:#F97316"></div></div>
  <div class="bar-val">2 批 · 184 件</div>
</div><div class="bar-row">
  <div class="bar-label" title="其他问题">其他问题</div>
  <div class="bar-track"><div class="bar-fill" style="width:14.3%;background:#94A3B8"></div></div>
  <div class="bar-val">1 批 · 16 件</div>
</div><div class="bar-row">
  <div class="bar-label" title="实物ots2阶段，箱标签ots1阶段">实物ots2阶段，箱标签ots1阶段</div>
  <div class="bar-track"><div class="bar-fill" style="width:14.3%;background:#94A3B8"></div></div>
  <div class="bar-val">1 批 · 16 件</div>
</div><div class="bar-row">
  <div class="bar-label" title="软硬件版本不一致">软硬件版本不一致</div>
  <div class="bar-track"><div class="bar-fill" style="width:14.3%;background:#94A3B8"></div></div>
  <div class="bar-val">1 批 · 123 件</div>
</div><div class="bar-row">
  <div class="bar-label" title="堵头5联阀状态不一致">堵头5联阀状态不一致</div>
  <div class="bar-track"><div class="bar-fill" style="width:14.3%;background:#94A3B8"></div></div>
  <div class="bar-val">1 批 · 48 件</div>
</div><div class="bar-row">
  <div class="bar-label" title="版本号混装老状态">版本号混装老状态</div>
  <div class="bar-track"><div class="bar-fill" style="width:14.3%;background:#94A3B8"></div></div>
  <div class="bar-val">1 批 · 1 件</div>
</div></div>
        <div class="callout danger" style="margin-top:12px">
          <div class="ct">2026-11 集中事件：7 批全部“无供应商报告”</div>
          7 批均为 <b>外观标识 · 其他问题（无供应商报告）</b>、<b>B 级</b>，涉及 <code>2930100X8V010A</code> / <code>2930200X8V010A</code> / <code>2930100X8W1700</code> / <code>2930200X8W1700</code> / <code>2935100X8V010A</code> / <code>2935200X8V010A</code> / <code>2930200X8V0100</code>；不合格 288 件，缺陷数量 288 件。
        </div>
      </div>
      <div class="card">
        <div class="card-h"><h3>不合格物料与复发情况</h3><span class="h-note">按不合格批次数排序（前 7 / 共 12 种）</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>物料</th><th class="num">NG 批</th><th class="num">NG 件</th><th class="num">总批</th><th class="num">合格率</th><th class="num">PPM</th><th class="center">复发</th></tr></thead>
            <tbody><tr class="hot">
  <td><code>5205110X8V0100</code><br><span class="muted">雨量传感器</span></td>
  <td class="num strong">5</td>
  <td class="num">563</td>
  <td class="num">56</td>
  <td class="num">91.07%</td>
  <td class="num">49,196</td>
  <td class="center">是</td>
</tr><tr>
  <td><code>2930100X8W1700</code><br><span class="muted">左前空气立柱总成</span></td>
  <td class="num strong">2</td>
  <td class="num">76</td>
  <td class="num">27</td>
  <td class="num">92.59%</td>
  <td class="num">148,438</td>
  <td class="center">是</td>
</tr><tr>
  <td><code>2930200X8W1700</code><br><span class="muted">右前空气立柱总成</span></td>
  <td class="num strong">2</td>
  <td class="num">76</td>
  <td class="num">27</td>
  <td class="num">92.59%</td>
  <td class="num">154,786</td>
  <td class="center">是</td>
</tr><tr>
  <td><code>3629100X8W0100</code><br><span class="muted">空气供气单元</span></td>
  <td class="num strong">1</td>
  <td class="num">48</td>
  <td class="num">219</td>
  <td class="num">99.54%</td>
  <td class="num">2,786</td>
  <td class="center">—</td>
</tr><tr>
  <td><code>3666100X8W0100</code><br><span class="muted">胎压监测控制器总成</span></td>
  <td class="num strong">1</td>
  <td class="num">46</td>
  <td class="num">129</td>
  <td class="num">99.22%</td>
  <td class="num">2,346</td>
  <td class="center">—</td>
</tr><tr>
  <td><code>2930100X8V010A</code><br><span class="muted">左前空气立柱总成</span></td>
  <td class="num strong">1</td>
  <td class="num">40</td>
  <td class="num">241</td>
  <td class="num">99.59%</td>
  <td class="num">7,456</td>
  <td class="center">—</td>
</tr><tr>
  <td><code>2930200X8V0100</code><br><span class="muted">右前空气立柱总成</span></td>
  <td class="num strong">1</td>
  <td class="num">40</td>
  <td class="num">57</td>
  <td class="num">98.25%</td>
  <td class="num">27,914</td>
  <td class="center">—</td>
</tr></tbody>
          </table>
        </div>
        <div class="muted" style="font-size:12px;line-height:20px;margin-top:6px">其余 5 种物料各 1 批：2930200X8V010A、2935100X8V010A、2935200X8V010A、2935300X8W1700、3629840X8X0100。</div>
        <div class="callout" style="margin-top:12px">
          <b>时间分布：</b>2025 年 2 批（全年 775 批）→ 2026 年 16 批（3,423 批）；4–5 月 6 批、7 月 1 批、10 月 2 批、11 月 7 批。缺陷以 <b>外观标识 16 批（88.9%）</b> 为主，尺寸仅 2 批（雨量传感器尺寸量测不符，各 128 件）。
        </div>
      </div>
    </div>
  
    </div>
  </details>
<details class="fold-section">
    <summary class="sec-head fold-summary">
      <div class="sec-title">
        <div class="sec-no">02</div>
        <div><h2>过程能力</h2><p>数据：HW0005 过程参数近 12 个月窗口（2025-12-02 ~ 2026-12-02）｜分组 = 物料图号 + 工序类别 + 检验项 + 单位 + 规格上下限｜n≥30</p></div>
      </div>
      <div class="sec-score"><div class="dot" style="background:#DC2626">02</div><div class="txt">维度得分 <b>46.6</b> / 100 · 权重 28%</div></div>
    
      <span class="fold-toggle" aria-hidden="true"></span>
    </summary>
    <div class="fold-body">


    <div class="card">
      <div class="card-h"><h3>四项指标与得分</h3><span class="h-note">Cpk 统一以规格上下限为准；过程能力评价共 154 个特性 / 1,850,085 个测点</span></div>
      <div class="table-wrap">
        <table class="ind-table">
          <thead><tr><th style="width:20%">指标</th><th>计算展示</th><th style="width:200px">得分</th></tr></thead>
          <tbody><tr>
  <td class="strong">最小 Cpk</td>
  <td>0.34（最差特性）</td>
  <td style="min-width:140px"><div class="score-line"><div class="score-track"><div class="score-fill" style="width:10.2%;background:#DC2626"></div></div><span style="color:#DC2626">10.2</span></div></td>
</tr><tr>
  <td class="strong">SPC 红灯数</td>
  <td>304 点（超差率 0.0164%，分母 1,850,085 点）</td>
  <td style="min-width:140px"><div class="score-line"><div class="score-track"><div class="score-fill" style="width:98.4%;background:#16A34A"></div></div><span style="color:#16A34A">98.4</span></div></td>
</tr><tr>
  <td class="strong">判异次数</td>
  <td>476 次事件（3.09 次/特性·年；判异日点 4,259/6,850）</td>
  <td style="min-width:140px"><div class="score-line"><div class="score-track"><div class="score-fill" style="width:59.1%;background:#DC2626"></div></div><span style="color:#DC2626">59.1</span></div></td>
</tr><tr>
  <td class="strong">Cpk 达标特性占比</td>
  <td>20.1%（31/154 个特性 ≥ 1.33）</td>
  <td style="min-width:140px"><div class="score-line"><div class="score-track"><div class="score-fill" style="width:40.1%;background:#DC2626"></div></div><span style="color:#DC2626">40.1</span></div></td>
</tr></tbody>
        </table>
      </div>
    </div>

    <div class="grid-2 uneven mt14">
      <div class="card">
        <div class="card-h"><h3>Cpk 分布：154 个可评特性</h3><span class="h-note">中位 Cpk 0.83 · 均值 1.44 · 最小 0.34</span></div>
        <svg viewBox="0 0 640 292" class="chart" role="img" aria-label="Cpk 分布直方图"><line x1="40" y1="244.0" x2="622" y2="244.0" stroke="#E2E8F0"/><text x="33" y="248.0" text-anchor="end" font-size="10" fill="#64748B">0</text><line x1="40" y1="197.0" x2="622" y2="197.0" stroke="#E2E8F0"/><text x="33" y="201.0" text-anchor="end" font-size="10" fill="#64748B">15</text><line x1="40" y1="150.0" x2="622" y2="150.0" stroke="#E2E8F0"/><text x="33" y="154.0" text-anchor="end" font-size="10" fill="#64748B">30</text><line x1="40" y1="103.0" x2="622" y2="103.0" stroke="#E2E8F0"/><text x="33" y="107.0" text-anchor="end" font-size="10" fill="#64748B">44</text><line x1="40" y1="56.0" x2="622" y2="56.0" stroke="#E2E8F0"/><text x="33" y="60.0" text-anchor="end" font-size="10" fill="#64748B">59</text><g><title>Cpk <0.67：39 个特性（25.3%）</title><rect x="60.4" y="119.7" width="56.3" height="124.3" rx="4" fill="#DC2626"/></g><text x="88.5" y="112.7" text-anchor="middle" font-size="12" font-weight="700" fill="#B91C1C">39</text><text x="88.5" y="261.0" text-anchor="middle" font-size="12" fill="#334155">&lt;0.67</text><text x="88.5" y="276.0" text-anchor="middle" font-size="10" fill="#94A3B8">严重不足</text><g><title>Cpk 0.67–1.00：59 个特性（38.3%）</title><rect x="157.4" y="56.0" width="56.3" height="188.0" rx="4" fill="#F97316"/></g><text x="185.5" y="49.0" text-anchor="middle" font-size="12" font-weight="700" fill="#C2410C">59</text><text x="185.5" y="261.0" text-anchor="middle" font-size="12" fill="#334155">0.67–1.00</text><text x="185.5" y="276.0" text-anchor="middle" font-size="10" fill="#94A3B8">不足</text><g><title>Cpk 1.00–1.33：25 个特性（16.2%）</title><rect x="254.4" y="164.3" width="56.3" height="79.7" rx="4" fill="#F59E0B"/></g><text x="282.5" y="157.3" text-anchor="middle" font-size="12" font-weight="700" fill="#B45309">25</text><text x="282.5" y="261.0" text-anchor="middle" font-size="12" fill="#334155">1.00–1.33</text><text x="282.5" y="276.0" text-anchor="middle" font-size="10" fill="#94A3B8">临界</text><g><title>Cpk 1.33–1.67：12 个特性（7.8%）</title><rect x="351.4" y="205.8" width="56.3" height="38.2" rx="4" fill="#34D399"/></g><text x="379.5" y="198.8" text-anchor="middle" font-size="12" font-weight="700" fill="#047857">12</text><text x="379.5" y="261.0" text-anchor="middle" font-size="12" fill="#334155">1.33–1.67</text><text x="379.5" y="276.0" text-anchor="middle" font-size="10" fill="#94A3B8">达标</text><g><title>Cpk 1.67–2.00：7 个特性（4.5%）</title><rect x="448.4" y="221.7" width="56.3" height="22.3" rx="4" fill="#10B981"/></g><text x="476.5" y="214.7" text-anchor="middle" font-size="12" font-weight="700" fill="#047857">7</text><text x="476.5" y="261.0" text-anchor="middle" font-size="12" fill="#334155">1.67–2.00</text><text x="476.5" y="276.0" text-anchor="middle" font-size="10" fill="#94A3B8">良好</text><g><title>Cpk ≥2.00：12 个特性（7.8%）</title><rect x="545.4" y="205.8" width="56.3" height="38.2" rx="4" fill="#047857"/></g><text x="573.5" y="198.8" text-anchor="middle" font-size="12" font-weight="700" fill="#065F46">12</text><text x="573.5" y="261.0" text-anchor="middle" font-size="12" fill="#334155">≥2.00</text><text x="573.5" y="276.0" text-anchor="middle" font-size="10" fill="#94A3B8">优秀</text><line x1="331.0" y1="48" x2="331.0" y2="244" stroke="#0B2545" stroke-width="1.3" stroke-dasharray="4 4"/><text x="185.5" y="34" text-anchor="middle" font-size="12" font-weight="700" fill="#B91C1C">未达标 123 个 · 79.9%</text><text x="476.5" y="34" text-anchor="middle" font-size="12" font-weight="700" fill="#047857">达标 31 个 · 20.1%</text><line x1="40" y1="244" x2="622" y2="244" stroke="#CBD5E1"/></svg>
        <div class="mini-stats" style="margin-bottom:0">
          <div class="mini red"><div class="m-v">39</div><div class="m-l">Cpk &lt; 0.67（严重不足）</div></div>
          <div class="mini amber"><div class="m-v">98</div><div class="m-l">Cpk &lt; 1.00（不足）</div></div>
          <div class="mini green"><div class="m-v">31</div><div class="m-l">Cpk ≥ 1.33（达标）</div></div>
          <div class="mini"><div class="m-v">29.0</div><div class="m-l">最大 Cpk（压装位移）</div></div>
        </div>
      </div>
      <div class="card">
        <div class="card-h"><h3>过程数据口径漏斗</h3><span class="h-note">从全量行到参评测点</span></div>
        <div class="funnel"><div class="funnel-step">
  <div class="funnel-no">01</div>
  <div class="funnel-main"><div class="funnel-name">过程参数全量明细</div><div class="funnel-sub">2025-03-05 ~ 2026-12-01，21 个字段</div></div>
  <div class="funnel-val">3,794,829</div>
</div><div class="funnel-step">
  <div class="funnel-no">02</div>
  <div class="funnel-main"><div class="funnel-name">近 12 个月窗口</div><div class="funnel-sub">2025-12-02 ~ 2026-12-02</div></div>
  <div class="funnel-val">1,887,550</div>
</div><div class="funnel-step">
  <div class="funnel-no">03</div>
  <div class="funnel-main"><div class="funnel-name">有效规格 + 异常值清洗</div><div class="funnel-sub">剔除 37,357 行：空规格 382 / 零宽规格 36,862 / 零值 95 / 极端值 18</div></div>
  <div class="funnel-val">1,850,193</div>
</div><div class="funnel-step">
  <div class="funnel-no">04</div>
  <div class="funnel-main"><div class="funnel-name">按特性分组（n≥30）</div><div class="funnel-sub">234 组 → 剔除 80 个小样本组（108 行）</div></div>
  <div class="funnel-val">154</div>
</div><div class="funnel-step">
  <div class="funnel-no">05</div>
  <div class="funnel-main"><div class="funnel-name">参与能力评价的测点</div><div class="funnel-sub">154 个可评特性</div></div>
  <div class="funnel-val">1,850,085</div>
</div></div>
        <div class="callout info" style="margin-top:12px">
          <b>口径选择：</b>取近 12 个月窗口反映当前状态；剔除零宽规格（气密性检测为主）与极端采集异常后计算。每特性仅覆盖 38–53 个生产日、8,224–19,692 个测点，非连续时间序列。
        </div>
      </div>
    </div>

    <div class="card mt14">
      <div class="card-h"><h3>Cpk 最低的 12 个特性</h3><span class="h-note">红色 &lt; 1.00｜达标线 1.33｜按 Cpk 升序</span></div>
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th class="num" style="width:4%">#</th><th style="width:18%">物料图号 / 名称</th><th style="width:17%">工序类别</th><th style="width:12%">检验项</th>
            <th class="num">规格限</th><th class="num">n</th><th class="num">均值</th><th class="center">Cpk</th><th class="num">超差测点</th>
          </tr></thead>
          <tbody><tr>
  <td class="num muted">1</td>
  <td><code>2935100X8W0100</code><br><span class="muted">后空气弹簧总成</span></td>
  <td>L07线装配气嘴</td>
  <td class="strong">扭矩<span class="muted"> / 牛米</span></td>
  <td class="num">3 ~ 4</td>
  <td class="num">19,669</td>
  <td class="num">3.828</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.34</span></td>
  <td class="num">87</td>
</tr><tr>
  <td class="num muted">2</td>
  <td><code>2930120X8W0100</code><br><span class="muted">左前空气弹簧总成</span></td>
  <td>L11线扣压起伏活塞</td>
  <td class="strong">位移7<span class="muted"> / 毫米</span></td>
  <td class="num">0.4 ~ 0.8</td>
  <td class="num">8,224</td>
  <td class="num">0.547</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.42</span></td>
  <td class="num">0</td>
</tr><tr>
  <td class="num muted">3</td>
  <td><code>2930120X8W0100</code><br><span class="muted">左前空气弹簧总成</span></td>
  <td>L11线扣压起伏活塞</td>
  <td class="strong">位移1<span class="muted"> / 毫米</span></td>
  <td class="num">0.4 ~ 0.8</td>
  <td class="num">8,224</td>
  <td class="num">0.540</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.43</span></td>
  <td class="num">0</td>
</tr><tr>
  <td class="num muted">4</td>
  <td><code>2930120X8W0100</code><br><span class="muted">左前空气弹簧总成</span></td>
  <td>L11线扣压起伏活塞</td>
  <td class="strong">位移4<span class="muted"> / 毫米</span></td>
  <td class="num">0.4 ~ 0.8</td>
  <td class="num">8,224</td>
  <td class="num">0.541</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.43</span></td>
  <td class="num">0</td>
</tr><tr>
  <td class="num muted">5</td>
  <td><code>2930220X8W0100</code><br><span class="muted">右前空气弹簧总成</span></td>
  <td>L11线扣压起伏活塞</td>
  <td class="strong">压力7<span class="muted"> / 千牛</span></td>
  <td class="num">25 ~ 35</td>
  <td class="num">9,166</td>
  <td class="num">27.292</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.43</span></td>
  <td class="num">0</td>
</tr><tr>
  <td class="num muted">6</td>
  <td><code>2930120X8W0100</code><br><span class="muted">左前空气弹簧总成</span></td>
  <td>L11线扣压起伏活塞</td>
  <td class="strong">压力7<span class="muted"> / 千牛</span></td>
  <td class="num">25 ~ 35</td>
  <td class="num">8,224</td>
  <td class="num">27.401</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.44</span></td>
  <td class="num">0</td>
</tr><tr>
  <td class="num muted">7</td>
  <td><code>2930220X8W0100</code><br><span class="muted">右前空气弹簧总成</span></td>
  <td>L11线扣压起伏活塞</td>
  <td class="strong">位移7<span class="muted"> / 毫米</span></td>
  <td class="num">0.4 ~ 0.8</td>
  <td class="num">9,166</td>
  <td class="num">0.554</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.44</span></td>
  <td class="num">0</td>
</tr><tr>
  <td class="num muted">8</td>
  <td><code>2930120X8W0100</code><br><span class="muted">左前空气弹簧总成</span></td>
  <td>L11线扣压起伏活塞</td>
  <td class="strong">位移8<span class="muted"> / 毫米</span></td>
  <td class="num">0.4 ~ 0.8</td>
  <td class="num">8,224</td>
  <td class="num">0.543</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.46</span></td>
  <td class="num">0</td>
</tr><tr>
  <td class="num muted">9</td>
  <td><code>2930220X8W0100</code><br><span class="muted">右前空气弹簧总成</span></td>
  <td>L11线扣压起伏活塞</td>
  <td class="strong">位移4<span class="muted"> / 毫米</span></td>
  <td class="num">0.4 ~ 0.8</td>
  <td class="num">9,166</td>
  <td class="num">0.548</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.47</span></td>
  <td class="num">0</td>
</tr><tr>
  <td class="num muted">10</td>
  <td><code>2930220X8W0100</code><br><span class="muted">右前空气弹簧总成</span></td>
  <td>L11线扣压起伏活塞</td>
  <td class="strong">位移1<span class="muted"> / 毫米</span></td>
  <td class="num">0.4 ~ 0.8</td>
  <td class="num">9,166</td>
  <td class="num">0.548</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.47</span></td>
  <td class="num">0</td>
</tr><tr>
  <td class="num muted">11</td>
  <td><code>2935100X8W0100</code><br><span class="muted">后空气弹簧总成</span></td>
  <td>L07线扣压起伏活塞</td>
  <td class="strong">压力3<span class="muted"> / 千牛</span></td>
  <td class="num">15 ~ 27</td>
  <td class="num">19,160</td>
  <td class="num">18.107</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.47</span></td>
  <td class="num">1</td>
</tr><tr>
  <td class="num muted">12</td>
  <td><code>2935100X8W0100</code><br><span class="muted">后空气弹簧总成</span></td>
  <td>L07线扣压下摆座</td>
  <td class="strong">位移7<span class="muted"> / 毫米</span></td>
  <td class="num">2.5 ~ 2.9</td>
  <td class="num">19,259</td>
  <td class="num">2.823</td>
  <td class="center"><span class="pill" style="color:#DC2626;background:#FEE2E2">0.47</span></td>
  <td class="num">6</td>
</tr></tbody>
        </table>
      </div>
      <div class="callout danger" style="margin-top:12px">
        <b>最差特性：</b><code>2935100X8W0100</code> 后空气弹簧总成 · <b>L07线装配气嘴 · 扭矩</b>，Cpk 0.34（均值 3.828，σ 0.169，规格 3–4 N·m），超差测点 87 个，占全部超差测点 304 的 29%；均值贴近上限且存在低扭矩毛刺。其次为 L11 线扣压起伏活塞的位移/压力特性（Cpk 0.42–0.47）。
      </div>
    </div>

    <div class="grid-2 mt14">
      <div class="card">
        <div class="card-h"><h3>工序族对比</h3><span class="h-note">扣压工序占 139/154 个特性，是能力短板</span></div>
        <div class="fam-row">
  <div class="fam-head"><span class="strong">扣压工序</span><span class="muted">139 个特性 · 168.4 万点</span></div>
  <div class="fam-bar-row">
    <div class="score-track lg"><div class="score-fill" style="width:15.1%;background:#DC2626"></div></div>
    <span class="strong" style="color:#DC2626">15.1%</span>
  </div>
  <div class="fam-meta">Cpk 达标 21/139　中位 Cpk <b>0.82</b>　超差 207 点　判异日点 63.1%</div>
</div><div class="fam-row">
  <div class="fam-head"><span class="strong">装配工序</span><span class="muted">11 个特性 · 13.1 万点</span></div>
  <div class="fam-bar-row">
    <div class="score-track lg"><div class="score-fill" style="width:54.5%;background:#D97706"></div></div>
    <span class="strong" style="color:#D97706">54.5%</span>
  </div>
  <div class="fam-meta">Cpk 达标 6/11　中位 Cpk <b>1.71</b>　超差 97 点　判异日点 66.9%</div>
</div><div class="fam-row">
  <div class="fam-head"><span class="strong">半卷</span><span class="muted">2 个特性 · 1.8 万点</span></div>
  <div class="fam-bar-row">
    <div class="score-track lg"><div class="score-fill" style="width:100.0%;background:#16A34A"></div></div>
    <span class="strong" style="color:#16A34A">100.0%</span>
  </div>
  <div class="fam-meta">Cpk 达标 2/2　中位 Cpk <b>2.89</b>　超差 0 点　判异日点 11.4%</div>
</div><div class="fam-row">
  <div class="fam-head"><span class="strong">锁紧螺母</span><span class="muted">2 个特性 · 1.8 万点</span></div>
  <div class="fam-bar-row">
    <div class="score-track lg"><div class="score-fill" style="width:100.0%;background:#16A34A"></div></div>
    <span class="strong" style="color:#16A34A">100.0%</span>
  </div>
  <div class="fam-meta">Cpk 达标 2/2　中位 Cpk <b>7.09</b>　超差 0 点　判异日点 10.1%</div>
</div>
      </div>
      <div class="card">
        <div class="card-h"><h3>SPC 判异结构（日均值 I-MR 控制图）</h3><span class="h-note">规则 R1–R5 · 事件段口径</span></div>
        <div class="mini-stats">
          <div class="mini red"><div class="m-v">476</div><div class="m-l">判异事件（次/年，154 特性）</div></div>
          <div class="mini amber"><div class="m-v">62.2%</div><div class="m-l">判异日点占比（4,259/6,850）</div></div>
          <div class="mini"><div class="m-v">3.09</div><div class="m-l">次/特性·年</div></div>
          <div class="mini green"><div class="m-v">0.0164%</div><div class="m-l">超差率（304/1,850,085 点）</div></div>
        </div>
        <div class="bar-row rule-row">
  <div class="bar-label"><span class="rule-tag">R1</span> 超 3σ 控制限</div>
  <div class="bar-track"><div class="bar-fill" style="width:71.7%;background:#3B82F6"></div></div>
  <div class="bar-val">2,221 点 · 535 次</div>
</div><div class="bar-row rule-row">
  <div class="bar-label"><span class="rule-tag">R2</span> 3 点中 2 点超 2σ 同侧</div>
  <div class="bar-track"><div class="bar-fill" style="width:98.6%;background:#3B82F6"></div></div>
  <div class="bar-val">3,056 点 · 408 次</div>
</div><div class="bar-row rule-row">
  <div class="bar-label"><span class="rule-tag">R3</span> 5 点中 4 点超 1σ 同侧</div>
  <div class="bar-track"><div class="bar-fill" style="width:100.0%;background:#3B82F6"></div></div>
  <div class="bar-val">3,098 点 · 411 次</div>
</div><div class="bar-row rule-row">
  <div class="bar-label"><span class="rule-tag">R4</span> 连续 9 点同侧</div>
  <div class="bar-track"><div class="bar-fill" style="width:61.6%;background:#3B82F6"></div></div>
  <div class="bar-val">1,907 点 · 261 次</div>
</div><div class="bar-row rule-row">
  <div class="bar-label"><span class="rule-tag">R5</span> 连续 6 点递增/递减</div>
  <div class="bar-track"><div class="bar-fill" style="width:4.6%;background:#3B82F6"></div></div>
  <div class="bar-val">144 点 · 97 次</div>
</div>
        <div class="callout warn" style="margin-top:10px">
          <b>解读：</b>过程超差极少（0.016%），但日均值频繁触发 R2/R3/R4——说明日间水平漂移/分层普遍，属于特殊原因主导的波动，而非单纯随机噪声；这也是整体 Cpk 被拉低的主因之一。
        </div>
      </div>
    </div>

    <div class="callout warn mt14">
      <div class="ct">关键发现：同特性存在“设定值/阶段水平切换”，全窗口 Cpk 混合了多个总体</div>
      以 <code>2930120X8W0100</code>（左前空气弹簧总成）· L11线扣压起伏活塞 · <b>位移7</b> 为例：日均值由 2025-12 的 <b>0.58</b> → 2026-01~03 的 <b>0.45</b> → 2026-04~05 的 <b>0.70</b> → 2026-10 的 <b>0.75</b>，而规格限为 0.40–0.80 mm；全窗口均值 0.547、σ 0.118，Cpk 仅 0.42，但并不代表单一稳定工艺的真实能力。
      <br>敏感性：若每特性仅取<b>最新 300 个测点</b>，Cpk 达标率由 <b>20.1%</b> 升至 <b>45.5%</b>，中位 Cpk 由 0.83 升至 1.25；说明近期能力有改善，但历史分层/漂移和过程稳定性仍是主要风险，需按产品状态/工装/班次拆分后再做 SPC 与能力评价。
    </div>

      <div class="fold-extra">
        <details class="fold-inner">
          <summary class="fold-inner-summary">月度 SPC / Cpk 明细（2025-12 ~ 2026-12 · 附件 8 张工作表 · 点击展开）</summary>
          <div class="fold-inner-body"><BaolongSpcData /></div>
        </details>
      </div>

    </div>
  </details>
<details class="fold-section">
    <summary class="sec-head fold-summary">
      <div class="sec-title">
        <div class="sec-no">03</div>
        <div><h2>交付履约</h2><p>交付履约仍缺承诺交期 / 签收日期 / 应收数量，准时交付率、平均延迟天数、缺件率 3 项均暂无法计算（原始权重 14%）</p></div>
      </div>
      <div class="sec-score"><div class="dot" style="background:#94A3B8">03</div><div class="txt">维度得分 <b>数据缺失</b> · 权重 14%</div></div>
    
      <span class="fold-toggle" aria-hidden="true"></span>
    </summary>
    <div class="fold-body">
<div class="card gap-card">
        <div class="card-h"><h3>交付履约 <span class="gap-badge">数据缺失 0/3</span></h3><span class="h-note">原始权重 14%</span></div>
        <div class="table-wrap">
          <table class="gap-table">
            <thead><tr><th style="width:17%">指标</th><th style="width:13%">状态</th><th>无法计算原因</th><th style="width:27%">需补充字段</th></tr></thead>
            <tbody><tr><td class="strong">准时交付率</td><td><span class="status missing">无法计算</span></td><td>检验表无采购订单承诺交期/要求到货日，也无到货签收日期</td><td>采购订单号、承诺交期、实际到货日期/签收时间</td></tr><tr><td class="strong">平均延迟天数</td><td><span class="status missing">无法计算</span></td><td>缺少承诺交期基准，无法判定提前/延迟</td><td>承诺交期、实际到货日期</td></tr><tr><td class="strong">缺件率</td><td><span class="status missing">无法计算</span></td><td>到货数=合格数+不合格数（4,198/4,198 一致），但无送货单/订单应收数量，无法识别短装</td><td>送货单应收数量、订单数量、实收数量</td></tr></tbody>
          </table>
        </div>
        <div class="proxy">
          <div class="pbox"><div class="pv">2.41 天</div><div class="pl">送货单内嵌日期 → 报检创建：中位（P90 9.68 天，最大 88.4 天，n=4,198）</div></div>
          <div class="pbox"><div class="pv">100%</div><div class="pl">到货数 = 合格数 + 不合格数（4,198/4,198 批一致），但无应收数量，无法识别短装</div></div>
        </div>
        <div class="callout muted-card" style="margin-top:12px;border-left-color:#94A3B8">
          <b>说明：</b>“送货单→报检间隔”仅反映物流/报检节奏，<b>没有承诺交期基准</b>，不纳入评分；补入采购订单交期与签收日期后即可计算准时交付率与平均延迟天数，补入应收/实收数量后即可计算缺件率。
        </div>
      </div>
    </div>
  </details>
<details class="fold-section">
    <summary class="sec-head fold-summary">
      <div class="sec-title">
        <div class="sec-no">04</div>
        <div><h2>整改及时率</h2><p>按 SRM改进QR单 4 指标加权评分 11.46 分（闭环率 30% + 超期工单数 20% + 8D 及时率 30% + 复发次数 20%），已纳入综合评分；有效完成样本 n=2，置信度低</p></div>
      </div>
      <div class="sec-score"><div class="dot" style="background:#D97706">04</div><div class="txt">维度得分 <b>11.5</b> / 100 · 原始权重 1%</div></div>
    
      <span class="fold-toggle" aria-hidden="true"></span>
    </summary>
    <div class="fold-body">
<div class="card gap-card partial srm-card" style="border-top-color:#D97706">
        <div class="card-h"><h3>整改及时率 <span class="gap-badge partial">已评分 11.5 · 样本有限（n=2）</span></h3><span class="h-note">SRM改进QR单 11 条 · 原始权重 1% · 归一权重 1.8%</span></div>
        <div class="table-wrap">
          <table class="gap-table">
            <thead><tr><th style="width:16%">指标（权重）</th><th style="width:18%">得分 / 实测</th><th>测算依据 / 口径</th><th style="width:22%">需补充字段</th></tr></thead>
            <tbody><tr class="okrow"><td class="strong">闭环率<br><span class="muted">权重 30%</span></td><td><span class="status scored">18.2 分</span><div class="srm-note" style="margin-top:4px">18.2%（2/11 单已完成）</div></td><td>已完成 2/11；已终止 7 单（无完成日期与终止原因）、处理中 1 单、待处理 1 单。</td><td>终止原因/终止日期、有效整改单考核口径</td></tr><tr class="okrow"><td class="strong">超期工单数<br><span class="muted">权重 20%</span></td><td><span class="status scored">20.0 分</span><div class="srm-note" style="margin-top:4px">4 单</div></td><td>已完成逾期 2 单（D8 超 1 / 8 天）+ 处理中 D1/D2 超期 1 单 + 待处理滞留 100 天 1 单；按节点日期推算（“是否超期”字段全空）。</td><td>要求完成时间、实际关闭时间、超期/延期字段</td></tr><tr class="okrow"><td class="strong">8D 及时率<br><span class="muted">权重 30%</span></td><td><span class="status scored">0.0 分</span><div class="srm-note" style="margin-top:4px">0.0%（0/2）</div></td><td>已完成 2 单的 D8 实际完成均晚于计划（平均逾期 4.5 天），D1 平均逾期 10.0 天。</td><td>完整 8D 节点时间与审核记录、样本需覆盖完整年度</td></tr><tr class="okrow"><td class="strong">复发次数<br><span class="muted">权重 20%</span></td><td><span class="status scored">10.0 分</span><div class="srm-note" style="margin-top:4px">6 次（来料重复批次；SRM 重复单 1 单）</div></td><td>来料重复不合格 6 批（3 种物料，第 2 批起计）；SRM 改进单“发生频次=重复”1 单（ZLGJD2026120700005）作交叉参考、不重复计分。</td><td>统一来料批次与 SRM 单的复发标识</td></tr></tbody>
          </table>
        </div>
        <div class="callout danger" style="margin-top:12px">
          <div class="ct">整改及时率维度得分 11.46 / 100（已纳入综合评分）</div>
          闭环率 18.2%（2/11）→ 18.20 分；超期/滞留 4 单 → 20.00 分；8D 及时率 0%（0/2）→ 0.00 分；复发 6 次 → 10.00 分。加权合计 11.46 分（权重 1%，归一 1.8%，贡献 0.20 分）。<b>有效完成样本仅 n=2，置信度低</b>，建议补全节点/关闭/终止原因后重算。
        </div>
        <div class="callout" style="margin-top:10px">
          <b>交叉印证：</b>SRM 单中唯一“重复”问题单 <code>ZLGJD2026120700005</code>（外观 / B 级，2026-12 发生）仍处理中且 D1 超 7 天、D2 超 1 天；来料检验侧复发 6 批（雨量传感器占 5 批），说明重复问题未形成按期闭环。另 18 个不合格批次中 7 批（2026-11）“无供应商报告”，与整改闭环薄弱一致。
        </div>
      </div>

    
    <div class="card mt14 srm-card">
      <div class="card-h">
        <h3>SRM 改进QR单明细 · 整改及时率维度评分</h3>
        <span class="h-note">数据源：SRM改进QR单.xls · 发生日期 2026-04-26 ~ 2026-12-07（发生日期） · 11 条全部为 HW0005 · 导出快照 2026-12-16 10:02</span>
      </div>
      <div class="mini-stats">
        <div class="mini red"><div class="m-v">11.5<small> 分</small></div><div class="m-l">整改及时率维度得分（4 指标加权；归一权重 1.8%）</div></div>
        <div class="mini"><div class="m-v">11 单</div><div class="m-l">整改单总量（2026-04-26 ~ 12-07，样本 n=2）</div></div>
        <div class="mini amber"><div class="m-v">18.2%</div><div class="m-l">闭环率 2/11（已完成 2、已终止 7、处理中 1、待处理 1）</div></div>
        <div class="mini red"><div class="m-v">0.0%</div><div class="m-l">按期关闭率 0/2 · 平均周期 15.5 天</div></div>
      </div>

      <div class="grid-2 uneven">
        <div>
          <div class="sub-h">已完成 2 单：全部逾期关闭</div>
          <div class="table-wrap">
            <table class="srm-table">
              <thead><tr><th>单号</th><th>类型/级</th><th>发生</th><th>D1 计划 → 实际</th><th>D8 计划 → 实际</th><th class="num">周期</th></tr></thead>
              <tbody><tr>
  <td><code>ZLGJD2026102900018</code></td>
  <td>外观 / C</td>
  <td>2026-10-29</td>
  <td>2026-11-01 → 2026-11-06 <span class="ovd">超 5 天</span></td>
  <td>2026-11-10 → 2026-11-11 <span class="ovd">超 1 天</span></td>
  <td class="num">13 天</td>
</tr><tr>
  <td><code>ZLGJD2026052100048</code></td>
  <td>外观 / C</td>
  <td>2026-05-21</td>
  <td>2026-05-21 → 2026-06-05 <span class="ovd">超 15 天</span></td>
  <td>2026-05-31 → 2026-06-08 <span class="ovd">超 8 天</span></td>
  <td class="num">18 天</td>
</tr></tbody>
            </table>
          </div>
          <div class="callout warn" style="margin-top:10px">
            <b>按期口径：</b>只有 D8 实际完成不晚于 D8 计划才算按期关闭。两单 D1 分别超 5 / 15 天、D8 分别超 1 / 8 天，<b>按期关闭率 0%（0/2）</b>；按 D1 节点口径同样为 0%（2/2 逾期）。
          </div>
        </div>
        <div>
          <div class="sub-h">未闭环风险单：节点超期与长期滞留</div>
          <div class="table-wrap">
            <table class="srm-table">
              <thead><tr><th>单号</th><th>状态</th><th>类型/级</th><th>发生</th><th>节点情况（截至 2026-12-16）</th></tr></thead>
              <tbody><tr>
  <td><code>ZLGJD2026120700005</code></td>
  <td><span class="status partial">处理中</span></td>
  <td>外观 / B · <b>重复</b></td>
  <td>2026-12-07</td>
  <td>D1 计划 12-09 已超期未提交（超 7 天）；D2 计划 12-15 已超期未提交（超 1 天）；D3 计划 12-16 当天待提交；D8 计划 12-27 未到期</td>
</tr><tr>
  <td><code>ZLGJD2026090700022</code></td>
  <td><span class="status missing">待处理</span></td>
  <td>性能 / B</td>
  <td>2026-09-07</td>
  <td>D0 待提交，无 D1/D8 计划及完成日期，已滞留 100 天</td>
</tr></tbody>
            </table>
          </div>
          <div class="callout danger" style="margin-top:10px">
            <b>已终止 7 单（占 63.6%）：</b><code>ZLGJD2026120700008</code>、<code>ZLGJD2026111300020</code>、<code>ZLGJD2026111000014</code>、<code>ZLGJD2026100800062</code>、<code>ZLGJD2026082400024</code>、<code>ZLGJD2026042800017</code>、<code>ZLGJD2026042800016</code>。全部仅有 D0 日期、无完成/终止日期与终止原因，系统状态为“已终止”，无法判断是有效整改关闭还是取消/搁置，<b>不能计作按期闭环</b>。
          </div>
        </div>
      </div>

      <div class="grid-2 uneven mt14">
        <div>
          <div class="sub-h">按发生月份分布（11 单）</div>
          <div class="table-wrap">
            <table class="srm-table">
              <thead><tr><th>月份</th><th class="num">发生</th><th class="num">已完成</th><th class="num">按期</th><th class="num">逾期完成</th><th class="num">处理中</th><th class="num">待处理</th><th class="num">已终止</th></tr></thead>
              <tbody><tr>
  <td>2026-04</td><td class="num">2</td><td class="num">0</td>
  <td class="num">0</td><td class="num">0</td>
  <td class="num">0</td><td class="num">0</td><td class="num">2</td>
</tr><tr>
  <td>2026-05</td><td class="num">1</td><td class="num">1</td>
  <td class="num">0</td><td class="num">1</td>
  <td class="num">0</td><td class="num">0</td><td class="num">0</td>
</tr><tr>
  <td>2026-08</td><td class="num">1</td><td class="num">0</td>
  <td class="num">0</td><td class="num">0</td>
  <td class="num">0</td><td class="num">0</td><td class="num">1</td>
</tr><tr>
  <td>2026-09</td><td class="num">1</td><td class="num">0</td>
  <td class="num">0</td><td class="num">0</td>
  <td class="num">0</td><td class="num">1</td><td class="num">0</td>
</tr><tr>
  <td>2026-10</td><td class="num">2</td><td class="num">1</td>
  <td class="num">0</td><td class="num">1</td>
  <td class="num">0</td><td class="num">0</td><td class="num">1</td>
</tr><tr>
  <td>2026-11</td><td class="num">2</td><td class="num">0</td>
  <td class="num">0</td><td class="num">0</td>
  <td class="num">0</td><td class="num">0</td><td class="num">2</td>
</tr><tr>
  <td>2026-12</td><td class="num">2</td><td class="num">0</td>
  <td class="num">0</td><td class="num">0</td>
  <td class="num">1</td><td class="num">0</td><td class="num">1</td>
</tr><tr class="srm-total">
  <td class="strong">合计</td><td class="num">11</td><td class="num">2</td>
  <td class="num">0</td><td class="num">2</td>
  <td class="num">1</td><td class="num">1</td>
  <td class="num">7</td>
</tr></tbody>
            </table>
          </div>
          <div class="srm-note">问题类型：外观 7、外观标识 2、尺寸 1、性能 1；严重度 B 6 / C 5（无 A 级）；发生频次 初次 10 / 重复 1；是否申请延期 11/11 为“未延期”。</div>
        </div>
        <div>
          <div class="sub-h">数据质量与口径限制</div>
          <ul class="srm-list"><li>“是否超期(BH)”11 条全部为空，不能直接取用；需由计划时间与实际完成时间计算。</li><li>“D0计划时间(AG)”全空；“D0完成时间(AH)”有 10 条日期但其中 7 条状态为待提交，疑为系统预填期限而非实际完成。</li><li>D1 状态仅 3 条有值（已审核 2、已超期未提交 1）；D8 状态仅 2 条“已审核”；D2–D7 状态全部为字符串 null；“D3 历史审核状态”全部为“否”。</li><li>无独立的“要求整改完成日期”“实际整改完成/关闭日期”“终止日期及终止原因”字段；7 条已终止单仅有 D0 日期，无完成与终止信息。</li><li>日期存储不统一：发生日期/创建时间/集成时间为 Excel 日期序列，D0/D1/D8 节点时间为文本日期；集成时间全为导出快照时间，不是业务时间。</li></ul>
          <div class="sub-h" style="margin-top:10px">补数建议</div>
          <ul class="srm-list"><li>要求整改完成日期/承诺节点、实际整改完成日期、关闭日期</li><li>终止原因与终止日期、有效整改单考核口径（已终止单是否计入分母）</li><li>是否超期/是否延期及延期审批后日期</li><li>完整 D0–D8 节点状态、提交时间与审核时间</li><li>与来料不合格批次/SRM 改进单的关联单号及统一复发标识</li></ul>
        </div>
      </div>

      <div class="callout danger" style="margin-top:12px">
        <div class="ct">结论：按 4 指标加权得 11.46 分，已纳入综合评分（样本有限、置信度低）</div>
        SRM改进QR单 11 条（2026-04-26 ~ 2026-12-07）中仅 2 单已完成且均逾期（D8 按期关闭率 0/2，平均整改周期 15.5 天），7 单已终止（无完成/终止原因），1 单处理中节点超期、1 单待处理滞留 100 天；数据质量上“是否超期”全空、无独立整改完成日期。按闭环率 30%、超期工单数 20%、8D 及时率 30%、复发次数 20% 加权得 11.46 分（有效完成样本 n=2，置信度低），已纳入综合评分。<br>
        <b>评分处理：</b>按 4 指标加权评分 11.46 分：闭环率 18.2%→18.20 分（权重 30%）、超期/滞留 4 单→20 分（20%）、8D 及时率 0%→0 分（30%）、复发 6 次→10 分（20%）；已纳入综合评分。 权重仅 1%（归一 1.8%）：若整改及时率按 0 分计综合分约 59.9，按 100 分计约 61.7；因有效完成样本仅 n=2，得分置信度低，补全要求完成/实际关闭/终止原因后应重算。
      </div>
    </div>

    <div class="skip-band">
      <div class="sb"><b>变更频次</b>（原始权重 1%）：按要求本次不做。指标为变更/让步接收批次、涉及物料种类。</div>
      <div class="sb"><b>索赔</b>（原始权重 1%）：按要求本次不做。指标为退货批次、质量损失金额。</div>
      <div class="sb"><b>补数优先级</b>：① ERP/SRM 采购订单承诺交期与签收日期（交付 14%）② SRM 整改单补充要求完成日期/实际关闭日期/终止原因/D0–D8 节点与延期审批（整改 1%，已评分 11.5、样本有限需重算）③ 过程参数补充设备/班次/设定值/公差字段（提升 Cpk 分层准确性）。</div>
    </div>
    </div>
  </details>
<details class="fold-section">
    <summary class="sec-head fold-summary">
      <div class="sec-title">
        <div class="sec-no">05</div>
        <div><h2>结论与行动建议</h2><p>按“先止血、再攻坚、后补数”的顺序推进；优先处理近期集中异常与扣压工序能力短板</p></div>
      </div>
    
      <span class="fold-toggle" aria-hidden="true"></span>
    </summary>
    <div class="fold-body">

    <div class="actions">
      <div class="action">
        <div class="no">1</div>
        <h4><span class="tag p0">P0 止血</span>雨量传感器与 2026-11 集中异常专项 8D</h4>
        <p>针对 <code>5205110X8V0100</code>（5 批 / 563 件 / 4 次复发）与 11 月 7 批“无供应商报告”的外观标识问题，要求供应商 48h 内提交遏制措施、14 天内提交 8D；将“重复不合格”纳入复发红牌，复发即升级至 QMS 超期工单管理。</p>
      </div>
      <div class="action">
        <div class="no">2</div>
        <h4><span class="tag p1">P1 攻坚</span>扣压工序过程能力提升</h4>
        <p>扣压工序占 139/154 个可评特性，Cpk 达标率仅 15.1%（中位 0.82）；优先处理 L07 线装配气嘴扭矩（Cpk 0.34、87 个超差测点）与 L11 线扣压起伏活塞的位移/压力（Cpk 0.42–0.47），排查扭矩传感器毛刺、夹紧力中心偏移与工装磨损。</p>
      </div>
      <div class="action">
        <div class="no">3</div>
        <h4><span class="tag p1">P1 方法</span>按设定值/状态分层重做 SPC 与 Cpk</h4>
        <p>同一特性存在明显阶段水平切换（示例位移7：0.45↔0.70↔0.75）；应在数据中补充设备/班次/配方/设定值，按稳定段分别建立控制限后再评价能力。仅取最新 300 点时 Cpk 达标率回升至 45.5%，说明近期改善明显但历史分层拉低全窗口结果。</p>
      </div>
      <div class="action">
        <div class="no">4</div>
        <h4><span class="tag p2">P2 数据</span>过程参数数据治理</h4>
        <p>检验结果字段与规格判定严重不一致（18,796 行超差却标“1/合格”，6,889 行标“2”却未超差）；气密性检测 36,862 行零宽规格无法评价；统一按规格限自动判定结果并补齐气密性公差。</p>
      </div>
      <div class="action wide">
        <div class="no">5</div>
        <h4><span class="tag p2">P2 补数</span>补齐交付履约数据，并将 SRM 整改单纳入月度闭环治理</h4>
        <p>当前 60.1 分（D 待改进）基于来料 28% + 过程 28% + 整改 1% 三个维度，占截图 73% 权重的 78.1%；交付履约（14%）仍缺承诺交期/签收日期/应收数量。整改及时率（1%）已按 SRM改进QR单 11 单评分 11.5 分（闭环率 18.2%、超期/滞留 4 单、8D 按期 0%、复发 6 批；有效完成 n=2，置信度低），暴露“终止单失管、节点超期、无完成/关闭日期”的闭环漏洞。建议从 ERP/SRM 抽取字段形成月度自动画像：采购订单号、承诺交期、实际到货/签收日期、订单数量、实收数量、整改单号、要求完成时间、实际完成/关闭时间、终止原因、D0–D8 节点时间、是否延期、是否复发。</p>
      </div>
    </div>
  
    </div>
  </details>
<details class="fold-section">
    <summary class="sec-head fold-summary">
      <div class="sec-title">
        <div class="sec-no">06</div>
        <div><h2>附录：口径与数据质量</h2><p>本报告所有指标可复现；脚本位于 scripts/，口径与原始数据校验见下</p></div>
      </div>
    
      <span class="fold-toggle" aria-hidden="true"></span>
    </summary>
    <div class="fold-body">

    <div class="appendix">
      <div class="def-grid">
        <div class="def-row"><div class="dk">批次合格率</div><div class="dv">检验结果=“合格”的批次数 / 总批次数（4,180 / 4,198）。</div></div>
        <div class="def-row"><div class="dk">不合格 PPM</div><div class="dv">不合格数量合计 / 到货数量合计 × 1,000,000（979 / 311,308）。</div></div>
        <div class="def-row"><div class="dk">致命缺陷数</div><div class="dv">缺陷等级 = A 的缺陷批次数；本次为 0（B 级 11 批 / C 级 7 批）。</div></div>
        <div class="def-row"><div class="dk">重复不合格率</div><div class="dv">同一物料编码 ≥2 个不合格批次时，第 2 批起记为重复；重复批次 / 不合格批次（6 / 18 = 33.3%；按总批次口径 0.14%）。</div></div>
        <div class="def-row"><div class="dk">Cpk</div><div class="dv">按“物料图号+工序类别+检验项+单位+规格上限+规格下限”分组；Cpk = min((USL−μ)/(3σ), (μ−LSL)/(3σ))，σ 为样本标准差，要求 n≥30。</div></div>
        <div class="def-row"><div class="dk">SPC 红灯数</div><div class="dv">参与评价测点中检测值超出规格限（&gt;USL 或 &lt;LSL）的测点数；同时报告超差率（304 / 1,850,085 = 0.0164%）。</div></div>
        <div class="def-row"><div class="dk">判异次数</div><div class="dv">每特性按生产日聚合日均值，采用 I-MR 控制限（MR̄/1.128）与 Nelson 规则 R1–R5；同一事件内连续触发的规则合并为 1 次事件段；判异日点为任一规则触发的日点数。</div></div>
        <div class="def-row"><div class="dk">整改及时率（已评分）</div><div class="dv">SRM改进QR单 11 条（全为 HW0005，2026-04-26 ~ 12-07）：① 闭环率 = 已完成 / 总单数 = 2/11 = 18.2%，权重 30% → 18.20 分；② 超期工单数 = 已完成逾期 2 + 处理中节点超期 1 + 待处理滞留 100 天 1 = 4 单，权重 20% → 20 分；③ 8D 及时率 = D8 实际完成 ≤ 计划 / 已完成单 = 0/2 = 0%，权重 30% → 0 分；④ 复发次数 = 来料重复不合格 6 批（第 2 批起计；SRM 重复单 1 单仅交叉参考），权重 20% → 10 分。加权得分 = 18.20×30% + 20×20% + 0×30% + 10×20% = 11.46 分。</div></div>
        <div class="def-row"><div class="dk">评分分档规则</div><div class="dv">闭环率：0→0、20%→20、40%→45、60%→70、80%→90、≥95%→100；超期工单数：0→100、1→80、2→60、3→40、4→20、≥5→0；8D 及时率：0→0、20%→15、40%→35、60%→55、80%→75、90%→88、≥95%→100；复发次数：0→100、1→85、2→70、3→55、4→40、5→25、≥6→10。有效完成样本仅 n=2，得分置信度低。</div></div>
        <div class="def-row"><div class="dk">评分与权重</div><div class="dv">截图维度权重：来料 28% / 过程 28% / 交付 14% / 整改 1% / 变更 1%（不做）/ 索赔 1%（不做），合计 73%。已评维度 = 来料 28 + 过程 28 + 整改 1 = 57，归一后 49.1% / 49.1% / 1.8%；综合得分 = Σ(维度得分×归一权重) = 75.43×49.1% + 46.57×49.1% + 11.46×1.8% = 60.1。交付履约补数后再纳入完整评分卡。</div></div>
        <div class="def-row"><div class="dk">来料子权重</div><div class="dv">批次合格率 40%、不合格 PPM 30%、致命缺陷数 15%、重复不合格率 15%。</div></div>
        <div class="def-row"><div class="dk">过程子权重</div><div class="dv">最小 Cpk 30%、SPC 红灯数 20%、判异次数 20%、Cpk 达标特性占比 30%。</div></div>
      </div>

      <div style="margin-top:18px">
        <h3 style="margin:0 0 8px;font-size:16px;line-height:24px;font-weight:500;color:var(--ink)">数据质量与校验</h3>
        <ul class="dq-list">
          <li><b>来料检验完整性：</b>4,198 批全部为 HW0005，检验单号唯一；到货数=合格数+不合格数 100% 校验通过；18 个不合格批次全部能在缺陷表中匹配到父表记录（18/18）。</li><li><b>缺陷数量与不合格数差异：</b>缺陷明细数量合计 934 件，检验不合格数合计 979 件，差 45 件；差异来自 2025-03-10 批次（判定不合格 46 件，缺陷仅登记 1 件）。</li><li><b>过程参数口径/字段：</b>过程参数共 3,794,829 行；时间范围 2025-03-05 10:20:12 ~ 2026-12-01 06:35:03；近 12 个月窗口 1,887,550 行。检验结果字段与前向规格判定不一致：18,796 行超差但结果为 1/合格，6,889 行结果为 2/非合格但未超差；能力/红灯判断统一以规格上下限为准。</li><li><b>过程参数清洗：</b>窗口内剔除：空规格 382 行、零宽/无效规格带 36,862 行（主要为气密性检测）、零值/负值 95 行、超出规格带 ±5 倍带宽的极端采集值 18 行；剩余 1,850,193 行进入 [图号+工序+检验项+规格] 分组（234 组），剔除 n&lt;30 的 80 组（108 行），最终 154 个特性 / 1,850,085 测点参评。</li><li><b>同特性分层/设定值切换：</b>按 图号+工序+检验项+规格 归并后，部分特性在不同生产阶段存在明显水平切换（如 2930120X8W0100 / L11线扣压起伏活塞 / 位移7 的日均值由 0.58→0.45→0.71→0.75），全窗口 Cpk 混合多水平；若仅取每特性最新 300 点，Cpk 达标率由 20.1% 升至 45.5%，中位 Cpk 由 0.83 升至 1.25。</li><li><b>过程数据时间覆盖：</b>窗口内每特性仅覆盖 38–53 个生产日、8224–19692 个测点，并非连续时间序列；日聚合判异按已有生产日的日均值序列计算。</li><li><b>交付履约数据缺口：</b>1203inspection.csv 无承诺交期、应收数量字段；交付履约 3 项指标（准时交付率、平均延迟天数、缺件率）仍无法计算。</li><li><b>整改及时率（SRM 改进QR单）：</b>新增 SRM改进QR单.xls 共 11 单（2026-04-26 ~ 2026-12-07（发生日期）），全部为 HW0005；状态：已完成 2、处理中 1、待处理 1、已终止 7。2 单已完成均逾期（D8 按期率 0/2，平均整改周期 15.5 天），1 单处理中 D1/D2 已超期、1 单待处理滞留 100 天；“是否超期”字段 11 条全空，无独立整改完成/关闭日期及终止原因。已按 4 指标加权评分 11.46 分并纳入综合评分（权重 1%，归一 1.8%）；有效完成样本仅 n=2，置信度低。</li>
        </ul>
      </div>

      <div style="margin-top:18px">
        <h3 style="margin:0 0 8px;font-size:16px;line-height:24px;font-weight:500;color:var(--ink)">复核方式与交付文件</h3>
        <div class="files">
          <div class="file"><b>HTML</b> 本报告（单文件，可离线打开/打印）</div>
          <div class="file"><b>XLSX</b> output/保隆_供应商画像数据.xlsx（9 个工作表）</div>
          <div class="file"><b>XLSX</b> output/保隆_月度SPC_CPK明细.xlsx（月度 SPC/Cpk，8 个工作表）</div>
          <div class="file"><b>JSON</b> output/profile_data.json（全部指标与明细）</div>
          <div class="file"><b>JSON</b> output/srm_rectification.json（SRM 整改单测算快照）</div>
          <div class="file"><b>PY</b> scripts/compute_profile.py（数据计算，~25s）</div>
          <div class="file"><b>PY</b> scripts/build_excel.py + scripts/render_report.py（生成附录与报告）</div>
        </div>
        <div class="callout" style="margin-top:12px">
          <b>复跑命令（Windows / Python 3.13）：</b><br>
          <code>python scripts/compute_profile.py</code> → <code>python scripts/build_excel.py</code> → <code>python scripts/render_report.py</code>
        </div>
      </div>
    </div>
  
    </div>
  </details>
    </div>
    <MetricDrilldownDrawer
      v-model="drill.open"
      :code="drill.code"
      :supplier-name="drill.name"
      :metric-key="drill.metricKey"
      :start="drill.start"
      :end="drill.end"
      :snapshot-date="drill.snapshotDate"
      source="report"
    />
  </div>
</template>

<script setup>
import { reactive } from 'vue';
import { useLocale } from '@/i18n';
import BaolongSpcData from './BaolongSpcData.vue';
import MetricDrilldownDrawer from './MetricDrilldownDrawer.vue';

const { t } = useLocale();
const DRILL_KEYS = new Set(['iqc_pass_rate', 'iqc_ppm', 'iqc_critical_cnt', 'iqc_repeat_rate']);
const drill = reactive({
  open: false,
  code: 'HW0005',
  name: '上海保隆汽车科技（安徽）有限公司',
  metricKey: 'iqc_pass_rate',
  start: '2026-12-03',
  end: '2026-12-03',
  snapshotDate: '',
});

function openDrill(key) {
  drill.metricKey = DRILL_KEYS.has(key) ? key : 'iqc_pass_rate';
  drill.open = true;
}
</script>

<style scoped>

.bl-report{
  --navy:#0B2545; --navy2:#13315C; --ink:#0F172A; --body:#334155; --muted:#64748B;
  --line:#E2E8F0; --line2:#EEF2F7; --bg:#F1F5F9; --card:#FFFFFF;
  --blue:#2563EB; --teal:#0F766E; --green:#16A34A; --amber:#D97706; --red:#DC2626;
  --radius:16px;
}
*{box-sizing:border-box}

.bl-report{margin:0;background:var(--bg);color:var(--body);font-family:"Microsoft YaHei UI","Microsoft YaHei","PingFang SC","Segoe UI",system-ui,sans-serif;font-size:14px;line-height:1.65;-webkit-font-smoothing:antialiased;width:100%}
.page{max-width:1240px;margin:0 auto;padding:24px 24px 56px}
a{color:inherit}
code{font-family:"Cascadia Code","Consolas","SFMono-Regular",monospace;font-size:12px;background:#F1F5F9;border:1px solid #E2E8F0;border-radius:5px;padding:1px 5px;color:#0F172A;white-space:nowrap}
.muted{color:var(--muted)}
.strong{font-weight:700;color:var(--ink)}
.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.center{text-align:center}

/* Hero */
.hero{position:relative;overflow:hidden;border-radius:24px;background:radial-gradient(1100px 500px at 88% -10%,rgba(37,99,235,.42),transparent 60%),linear-gradient(135deg,#081A33 0%,#0B2545 46%,#13315C 100%);color:#fff;padding:38px 42px 34px;box-shadow:0 24px 60px -28px rgba(11,37,69,.6)}
.hero::before{content:"";position:absolute;inset:0;background-image:linear-gradient(rgba(255,255,255,.045) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.045) 1px,transparent 1px);background-size:44px 44px;mask-image:linear-gradient(to bottom,rgba(0,0,0,.8),transparent 78%);pointer-events:none}
.hero-inner{position:relative;display:flex;gap:36px;align-items:flex-start;justify-content:space-between}
.eyebrow{font-size:12px;letter-spacing:.2em;text-transform:uppercase;color:#93C5FD;font-weight:700}
.hero h1{font-size:var(--fs-page);line-height:var(--lh-page);margin:12px 0 8px;font-weight:var(--fw-regular);letter-spacing:.01em}
.hero-sub{font-size:14px;color:#CBD5E1;margin-bottom:20px}
.hero-chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:16px}
.chip{display:inline-flex;align-items:center;gap:6px;border:1px solid rgba(255,255,255,.16);background:rgba(255,255,255,.07);padding:5px 11px;border-radius:999px;font-size:12px;color:#E2E8F0}
.chip b{color:#fff;font-weight:700}
.hero-score{flex:0 0 200px;text-align:center;padding-top:4px}
.hero-score .ring{width:172px;height:172px;display:block;margin:0 auto}
.hero-score .cap{font-size:12px;color:#CBD5E1;margin-top:8px;line-height:1.5}
.hero-score .cap b{color:#fff}
.hero-meta{position:relative;display:flex;flex-wrap:wrap;gap:20px;margin-top:26px;padding-top:18px;border-top:1px solid rgba(255,255,255,.12);font-size:12px;color:#CBD5E1}
.hero-meta span b{color:#fff;font-weight:700}

/* KPI strip */
.kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;margin:16px 0 8px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:15px 15px 13px;position:relative;overflow:hidden;box-shadow:0 6px 18px -14px rgba(15,23,42,.25)}
.kpi::before{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;background:var(--k,#2563EB)}
.kpi .k-label{font-size:12px;color:var(--muted);letter-spacing:.02em}
.kpi .k-val{font-size:var(--fs-page);font-weight:var(--fw-bold);color:var(--ink);line-height:var(--lh-page);margin:4px 0 2px;font-variant-numeric:tabular-nums}
.kpi .k-val small{font-size:12px;font-weight:500;color:var(--muted);margin-left:2px}
.kpi .k-sub{font-size:12px;color:var(--muted);line-height:1.45}
.kpi.bad{--k:#DC2626}.kpi.mid{--k:#D97706}.kpi.good{--k:#16A34A}.kpi.blue{--k:#2563EB}.kpi.slate{--k:#64748B}
.kpi.bad .k-val{color:#B91C1C}.kpi.mid .k-val{color:#B45309}.kpi.good .k-val{color:#15803D}

/* Section */
section{margin-top:34px}
.sec-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin-bottom:14px;flex-wrap:wrap}
.sec-title{display:flex;gap:13px;align-items:flex-start}
.sec-no{flex:0 0 38px;height:38px;border-radius:11px;background:linear-gradient(135deg,#1D4ED8,#0B2545);color:#fff;font-weight:700;font-size:12px;display:flex;align-items:center;justify-content:center;letter-spacing:.02em;box-shadow:0 8px 16px -8px rgba(29,78,216,.55)}
.sec-title h2{margin:0;font-size:var(--fs-title);line-height:var(--lh-title);color:var(--navy);font-weight:var(--fw-bold);letter-spacing:.01em}
.sec-title p{margin:3px 0 0;font-size:12px;color:var(--muted)}
.sec-score{display:flex;align-items:center;gap:10px;background:#fff;border:1px solid var(--line);border-radius:999px;padding:5px 14px 5px 6px;box-shadow:0 6px 16px -12px rgba(15,23,42,.3)}
.sec-score .dot{width:30px;height:30px;border-radius:50%;display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700;font-size:12px}
.sec-score .txt{font-size:12px;color:var(--muted)}
.sec-score .txt b{font-size:14px;color:var(--ink)}

.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:20px 22px;box-shadow:0 10px 28px -22px rgba(15,23,42,.28)}
.card-h{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px}
.card-h h3{margin:0;font-size:var(--fs-subtitle);line-height:var(--lh-subtitle);color:var(--ink);font-weight:var(--fw-medium)}
.card-h .h-note{font-size:12px;color:var(--muted)}
.grid-2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.grid-2.uneven{grid-template-columns:1.12fr .88fr}
.grid-3{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.mt14{margin-top:14px}.mt18{margin-top:18px}

/* dimension table */
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12px}
th{font-size:12px;color:#475569;font-weight:700;text-align:left;padding:10px 10px;background:#F8FAFC;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:10px 10px;border-bottom:1px solid var(--line2);vertical-align:middle}
tr:last-child td{border-bottom:none}
tbody tr:hover td{background:#F8FAFC}
td.inds{color:var(--body);font-size:12px}
.dim-score{font-size:var(--fs-title);line-height:var(--lh-title);font-weight:var(--fw-bold);font-variant-numeric:tabular-nums}
.dim-missing td{background:#FFFBF5}
.dim-skip td{color:#94A3B8;background:#FAFBFC}
.dim-skip .strong{color:#94A3B8}
.status{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:700;white-space:nowrap}
.status.scored{background:#DCFCE7;color:#15803D}
.status.missing{background:#FEE2E2;color:#B91C1C}
.status.partial{background:#FEF3C7;color:#B45309}
.status.skipped{background:#F1F5F9;color:#64748B}

.judgement{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-top:14px}
.jcard{border-radius:14px;padding:16px 17px;border:1px solid var(--line);background:#fff}
.jcard .jt{font-size:12px;font-weight:700;letter-spacing:.04em;margin-bottom:5px}
.jcard .jh{font-size:var(--fs-subtitle);font-weight:var(--fw-medium);color:var(--ink);margin-bottom:4px;line-height:var(--lh-subtitle)}
.jcard .jd{font-size:12px;color:var(--muted);line-height:1.6}
.jcard.red{background:linear-gradient(180deg,#FFF7F7,#fff);border-color:#FECACA}.jcard.red .jt{color:#B91C1C}
.jcard.amber{background:linear-gradient(180deg,#FFFBEB,#fff);border-color:#FDE68A}.jcard.amber .jt{color:#B45309}
.jcard.blue{background:linear-gradient(180deg,#EFF6FF,#fff);border-color:#BFDBFE}.jcard.blue .jt{color:#1D4ED8}

/* charts */
.chart{width:100%;height:auto;display:block;overflow:visible}
.ind-table td{padding:11px 8px;font-size:12px}
.ind-table td:nth-child(2){font-size:12px;color:#475569}
.score-line{display:flex;align-items:center;gap:9px;font-weight:700;font-size:12px;font-variant-numeric:tabular-nums}
.score-track{flex:1;height:7px;border-radius:99px;background:#EEF2F7;overflow:hidden;min-width:52px}
.score-track.lg{height:9px}
.score-fill{height:100%;border-radius:99px}
.pill{display:inline-block;padding:2px 8px;border-radius:7px;font-weight:700;font-size:12px;font-variant-numeric:tabular-nums}

/* bars */
.bar-row{display:flex;align-items:center;gap:10px;padding:6px 0}
.bar-label{flex:0 0 188px;font-size:12px;color:var(--body);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar-track{flex:1;height:9px;background:#EEF2F7;border-radius:99px;overflow:hidden}
.bar-fill{height:100%;border-radius:99px}
.bar-val{flex:0 0 108px;text-align:right;font-size:12px;color:var(--muted);white-space:nowrap;font-variant-numeric:tabular-nums}
.rule-tag{display:inline-block;width:24px;text-align:center;font-size:12px;font-weight:700;color:#1D4ED8;background:#DBEAFE;border-radius:5px;padding:1px 0;margin-right:4px}
.rule-row .bar-label{flex-basis:200px}
.rule-row .bar-val{flex-basis:118px}

.mini-stats{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:14px}
.mini{background:#F8FAFC;border:1px solid var(--line2);border-radius:11px;padding:10px 12px}
.mini .m-v{font-size:var(--fs-title);font-weight:var(--fw-bold);color:var(--ink);line-height:var(--lh-title);font-variant-numeric:tabular-nums}
.mini .m-v small{font-size:var(--fs-aux);line-height:var(--lh-aux);font-weight:var(--fw-regular)}
.mini .m-l{font-size:12px;color:var(--muted);line-height:1.4}
.mini.red .m-v{color:#B91C1C}.mini.amber .m-v{color:#B45309}.mini.green .m-v{color:#15803D}

/* callout */
.callout{border-radius:14px;padding:14px 18px;background:#F8FAFC;border:1px solid var(--line);border-left:4px solid var(--blue);font-size:12px;color:#334155;line-height:1.7}
.callout b{color:var(--ink)}
.callout.warn{background:#FFFBEB;border-color:#FDE68A;border-left-color:#D97706}
.callout.danger{background:#FEF2F2;border-color:#FECACA;border-left-color:#DC2626}
.callout.info{background:#EFF6FF;border-color:#BFDBFE;border-left-color:#2563EB}
.callout .ct{font-weight:var(--fw-medium);font-size:var(--fs-aux);line-height:var(--lh-aux);margin-bottom:3px;color:var(--ink)}

/* funnel */
.funnel-step{display:flex;align-items:center;gap:12px;padding:10px 0;border-bottom:1px dashed var(--line)}
.funnel-step:last-child{border-bottom:none}
.funnel-no{flex:0 0 28px;height:28px;border-radius:8px;background:#EFF6FF;color:#1D4ED8;font-weight:700;font-size:12px;display:flex;align-items:center;justify-content:center}
.funnel-main{flex:1}
.funnel-name{font-size:12px;font-weight:700;color:var(--ink)}
.funnel-sub{font-size:12px;color:var(--muted);line-height:1.45}
.funnel-val{font-size:var(--fs-subtitle);font-weight:var(--fw-bold);color:var(--navy);font-variant-numeric:tabular-nums;white-space:nowrap}

/* family */
.fam-row{padding:11px 0;border-bottom:1px dashed var(--line)}
.fam-row:last-child{border-bottom:none;padding-bottom:0}
.fam-head{display:flex;justify-content:space-between;font-size:12px;margin-bottom:5px}
.fam-head .muted{font-size:12px}
.fam-bar-row{display:flex;align-items:center;gap:10px}
.fam-bar-row .score-track{flex:1}
.fam-bar-row span{width:48px;text-align:right;font-variant-numeric:tabular-nums;font-size:12px}
.fam-meta{font-size:12px;color:var(--muted);margin-top:5px}

/* gap */
.gap-card{border-top:3px solid #DC2626}
.gap-card.partial{border-top-color:#D97706}
.gap-badge{font-size:12px;font-weight:700;padding:3px 10px;border-radius:999px;background:#FEE2E2;color:#B91C1C}
.gap-badge.partial{background:#FEF3C7;color:#B45309}
.gap-table td{font-size:12px;vertical-align:top}
.gap-table td:nth-child(3){color:#475569}
.gap-table td:nth-child(4){color:var(--muted);font-size:12px}
.gap-table .status{font-size:12px}
.okrow td{background:#F7FEF9!important}
.proxy{display:flex;gap:10px;flex-wrap:wrap;margin-top:12px}
.proxy .pbox{flex:1;min-width:150px;background:#F8FAFC;border:1px solid var(--line2);border-radius:10px;padding:9px 12px}
.proxy .pbox .pv{font-size:var(--fs-subtitle);font-weight:var(--fw-bold);color:var(--navy)}
.proxy .pbox .pl{font-size:12px;color:var(--muted)}
.skip-band{margin-top:14px;display:flex;gap:12px;flex-wrap:wrap}
.skip-band .sb{flex:1;min-width:220px;background:#fff;border:1px dashed #CBD5E1;border-radius:12px;padding:11px 15px;font-size:12px;color:var(--muted)}
.skip-band .sb b{color:#475569}
.sub-h{font-size:var(--fs-body);line-height:var(--lh-body);font-weight:var(--fw-medium);color:var(--ink);margin-bottom:8px;padding-left:9px;border-left:3px solid var(--blue)}
.srm-card{border-top:3px solid #D97706}
.srm-table td,.srm-table th{padding:8px 8px;font-size:12px;vertical-align:top}
.ovd{color:#B91C1C;font-weight:700;white-space:nowrap}
.srm-total td{background:#F8FAFC;font-weight:700}
.srm-note{font-size:12px;color:var(--muted);margin-top:8px;line-height:1.65}
.srm-list{margin:0;padding-left:18px;font-size:12px;color:#475569;line-height:1.7}
.srm-list li{margin-bottom:4px}

/* actions */
.actions{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.action{position:relative;background:#fff;border:1px solid var(--line);border-radius:14px;padding:17px 18px 16px 58px}
.action .no{position:absolute;left:17px;top:17px;width:28px;height:28px;border-radius:9px;background:var(--navy);color:#fff;font-weight:700;font-size:12px;display:flex;align-items:center;justify-content:center}
.action h4{margin:0 0 5px;font-size:var(--fs-body);color:var(--ink);font-weight:var(--fw-medium);line-height:var(--lh-body)}
.action p{margin:0;font-size:12px;color:var(--muted);line-height:1.7}
.action .tag{display:inline-block;font-size:12px;font-weight:700;border-radius:5px;padding:1px 7px;margin-right:6px;vertical-align:1px}
.tag.p0{background:#FEE2E2;color:#B91C1C}.tag.p1{background:#FEF3C7;color:#B45309}.tag.p2{background:#DBEAFE;color:#1D4ED8}.tag.p3{background:#F1F5F9;color:#475569}
.action.wide{grid-column:1 / -1}

/* appendix */
.appendix{background:#fff;border:1px solid var(--line);border-radius:var(--radius);padding:22px 24px}
.def-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px 28px}
.def-row{display:flex;gap:12px;padding:7px 0;border-bottom:1px dashed var(--line);font-size:12px}
.def-row .dk{flex:0 0 118px;font-weight:700;color:var(--ink)}
.def-row .dv{color:var(--muted);line-height:1.65}
.dq-list{margin:14px 0 0;padding:0;list-style:none}
.dq-list li{position:relative;padding:7px 0 7px 15px;font-size:12px;color:#475569;line-height:1.65;border-bottom:1px dashed var(--line2)}
.dq-list li:last-child{border-bottom:none}
.dq-list li::before{content:"";position:absolute;left:0;top:15px;width:5px;height:5px;border-radius:50%;background:#94A3B8}
.dq-list li b{color:var(--ink)}
.files{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px}
.file{display:flex;align-items:center;gap:8px;background:#F8FAFC;border:1px solid var(--line);border-radius:9px;padding:7px 12px;font-size:12px;color:#334155}
.file b{color:var(--navy)}
.foot{margin-top:26px;text-align:center;font-size:12px;color:#94A3B8;line-height:1.8}

@media (max-width:1060px){
  .kpis{grid-template-columns:repeat(3,1fr)}
  .grid-2,.grid-2.uneven,.grid-3,.judgement,.actions{grid-template-columns:1fr}
  .hero-inner{flex-direction:column-reverse}
  .hero-score{flex-basis:auto;width:100%}
  .action.wide{grid-column:auto}
  .def-grid{grid-template-columns:1fr}
}
@media (max-width:640px){
  .page{padding:14px 12px 40px}
  .hero{padding:24px 20px}
  .hero h1{font-size:var(--fs-page)}
  .kpis{grid-template-columns:repeat(2,1fr)}
  .bar-label{flex-basis:120px}
  .mini-stats{grid-template-columns:repeat(2,1fr)}
  .card{padding:15px 14px}
}
@media print{
  .bl-report{background:#fff}
  .page{max-width:none;padding:0}
  .card,.hero,.appendix{box-shadow:none}
  section{page-break-inside:avoid}
  .no-print{display:none}
}

.grade-chips{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:6px}
.gchip{font-size:12px;padding:4px 10px;border-radius:999px;font-weight:500}
.gchip b{font-size:12px;font-weight:700}

/* ── 折叠交互（除画像总览外，其余维度/章节默认收起） ── */
.bl-report .fold-section{margin-top:18px}
.bl-report .fold-section[open]{margin-top:26px}
.bl-report .fold-summary{list-style:none;cursor:pointer;margin-bottom:0;padding:14px 18px;background:#fff;border:1px solid var(--line);border-radius:16px;box-shadow:0 8px 22px -20px rgba(15,23,42,.28);transition:.16s;align-items:center}
.bl-report .fold-summary::-webkit-details-marker{display:none}
.bl-report .fold-summary:hover{border-color:#BFDBFE;box-shadow:0 10px 24px -18px rgba(29,78,216,.35)}
.bl-report .fold-section[open]>.fold-summary{border-radius:16px 16px 0 0;border-bottom-color:transparent;background:#F8FAFC}
.bl-report .fold-summary .sec-title{align-items:center}
.bl-report .fold-summary .sec-title h2{font-size:var(--fs-title);line-height:var(--lh-title)}
.bl-report .fold-summary .sec-title p{margin-top:1px}
.bl-report .fold-toggle{flex:0 0 auto;margin-left:auto;font-size:12px;font-weight:700;color:#1D4ED8;background:#EFF6FF;border:1px solid #BFDBFE;border-radius:999px;padding:5px 12px;white-space:nowrap}
.bl-report .fold-toggle::before{content:"展开 ▾"}
.bl-report .fold-section[open]>.fold-summary .fold-toggle::before{content:"收起 ▴"}
.bl-report .fold-body{padding-top:14px}
.bl-report .fold-section[open]>.fold-body{border-top:1px dashed var(--line);padding-top:16px}
.bl-report .fold-extra{margin-top:18px;padding-top:4px}
.bl-report .fold-inner{border:1px solid #BFDBFE;border-radius:14px;background:#F8FBFF;overflow:hidden}
.bl-report .fold-inner-summary{list-style:none;cursor:pointer;padding:13px 16px;font-size:14px;font-weight:700;color:#1D4ED8;display:flex;align-items:center;justify-content:space-between;gap:10px}
.bl-report .fold-inner-summary::-webkit-details-marker{display:none}
.bl-report .fold-inner-summary::after{content:"展开 ▾";font-size:12px;font-weight:700;color:#64748B}
.bl-report .fold-inner[open]>.fold-inner-summary::after{content:"收起 ▴"}
.bl-report .fold-inner-body{padding:0 14px 14px}
.bl-report .fold-inner[open]>.fold-inner-body{border-top:1px solid #DBEAFE;padding-top:14px}

/* ── 实时明细入口 ── */
.live-banner{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px 18px;margin:18px 0 6px;padding:12px 16px;border-radius:14px;background:#EFF6FF;border:1px solid #BFDBFE;color:#1E3A8A}
.live-banner-main{display:flex;align-items:flex-start;gap:10px;min-width:260px;flex:1}
.live-banner-main b{font-size:13px}
.live-banner-main p{margin:2px 0 0;font-size:12px;line-height:1.55;color:#1E40AF}
.live-dot{flex:0 0 auto;margin-top:1px;padding:1px 7px;border-radius:999px;background:#16A34A;color:#fff;font-size:10px;font-weight:800;letter-spacing:.08em}
.live-banner-actions{display:flex;flex-wrap:wrap;gap:6px}
.drill-btn{display:inline-flex;align-items:center;justify-content:center;margin-left:6px;padding:1px 8px;border-radius:999px;border:1px solid #FCA5A5;background:#FEF2F2;color:#B91C1C;font-size:11px;font-weight:600;line-height:1.55;cursor:pointer;white-space:nowrap;vertical-align:baseline}
.drill-btn:hover{background:#FEE2E2;border-color:#F87171}
.drill-btn.solid{margin-left:0;padding:5px 11px;border-color:#B91C1C;background:#B91C1C;color:#fff;font-size:12px}
.drill-btn.solid:hover{background:#991B1B;border-color:#991B1B}
@media print{.live-banner,.drill-btn{display:none !important}}

</style>
