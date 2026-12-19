<template>
  <div class="rc-report rc-report--q">


<nav class="rc-nav">
  <div class="rc-nav-in">
    <div class="rc-brand"><i></i>上下游根因穿透 <span>/ Q1840820F62SM · 冷却模块螺栓</span></div>
    <div class="rc-links">
      <button v-for="sec in sections" :key="sec.id" type="button" class="rc-nav-link" :class="{ 'is-open': open[sec.id] }" @click="openAndScroll(sec.id)">{{ sec.label }}</button>
    </div>
    <div class="rc-nav-actions">
      <button type="button" class="rc-nav-act" @click="expandAll">{{ t('全部展开') }}</button>
      <button type="button" class="rc-nav-act" @click="collapseAll">{{ t('全部收起') }}</button>
    </div>
  </div>
</nav>

<div class="rc-wrap">

<header class="rc-hero">
  <div>
    <div class="rc-overline">Anchor Part · Q1840820F62SM · 上下游根因穿透</div>
    <h1>Q1840820F62SM 六角法兰面螺栓<br><em>上游制造链 × 下游冷却模块影响链</em></h1>
    <p class="rc-lead">唯一锚点：<b>Q1840820F62SM</b>（最新清单中的标准件螺栓）在《左前车门需要BOM清单的部件.xlsx》Sheet1 <b>精确命中第 1618、1619 行</b>（第 3 列编号 / 第 4 列版本件号，共 4 个单元格）。本报告只沿这一个料号向<b>上游</b>（紧固件制造 → 原材料）与<b>下游</b>（两个安装点 → 被连接件 → 冷却系统 → 整车）展开穿透，不再引入其他子串匹配。</p>
    <div class="rc-meta">
      <span class="rc-mchip">BOM 锚点 <b>2 行</b></span>
      <span class="rc-mchip">用量 <b>3 颗/车</b></span>
      <span class="rc-mchip">安装点 <b>2 处</b></span>
      <span class="rc-mchip">同涂层 F62SM（冷却模块）<b>9 颗/车</b></span>
      <span class="rc-mchip">JMES 记录 <b>0</b></span>
      <span class="rc-mchip">台账记录 <b>0</b></span>
    </div>
  </div>
  <aside class="rc-lamp-card">
    <div class="rc-lamp"></div>
    <div class="rc-st">锚点锁定</div>
    <div class="rc-ss">上游数据断档 · 下游影响待验证</div>
    <div class="rc-div"></div>
    <div class="rc-row"><span>BOM 行</span><b>1618 · 1619</b></div>
    <div class="rc-row"><span>用量（FNA 1300-A0044/49）</span><b>1 + 2 颗/车</b></div>
    <div class="rc-row"><span>下游被连接件</span><b>进水管18 · 三通阀2</b></div>
    <div class="rc-row"><span>对侧件</span><b>左前减振器安装板 · 变速器</b></div>
    <div class="rc-row"><span>T1 紧固件供应商</span><b>待补</b></div>
  </aside>
</header>

<div class="rc-stats">
  <div class="rc-stat rc-c"><div class="rc-v">2</div><div class="rc-k">BOM 命中行</div><div class="rc-s">Sheet1 row 1618 / 1619</div></div>
  <div class="rc-stat"><div class="rc-v">3</div><div class="rc-k">颗 / 车（两个安装点）</div><div class="rc-s">FNA 1300-A0044 1 + 1300-A0049 2</div></div>
  <div class="rc-stat rc-a"><div class="rc-v">9</div><div class="rc-k">颗/车 同涂层 F62SM（冷却模块）</div><div class="rc-s">3 料号 · 6 安装点</div></div>
  <div class="rc-stat rc-r"><div class="rc-v">0</div><div class="rc-k">JMES 该螺栓拧紧记录</div><div class="rc-s">JMES 仅 2 个工位</div></div>
  <div class="rc-stat rc-r"><div class="rc-v">0</div><div class="rc-k">台账上下游零件记录</div><div class="rc-s">8,516 行全量台账</div></div>
</div>

<!-- ============ 01 锚点 ============ -->
<section class="rc-sec" id="a1" :class="{ 'is-open': open.a1 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.a1 ? 'true' : 'false'" @click="toggle('a1')" @keydown.enter.prevent="toggle('a1')" @keydown.space.prevent="toggle('a1')">
    <div class="rc-sec-no">01 锚点</div>
    <h2>锚点证据：Q1840820F62SM 的两条安装位置</h2>
    <p>两行均为 采购件-Buy、L1、总装、VPPS 冷却模块 30.01.01；生效日期差 16 天（2026-09-02 / 2026-09-18）。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.a1 ? 'true' : 'false'" @click.stop="toggle('a1')">{{ open.a1 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.a1">

  <div class="rc-tw">
    <table>
      <thead><tr><th>BOM 行</th><th>编号 / 名称</th><th>层级 · 用量 · 车间</th><th>VPPS</th><th>FNA · 安装功能</th><th>对侧零件（下游）</th><th>状态 · 生效</th></tr></thead>
      <tbody>
        <tr>
          <td class="rc-mono">Sheet1 · 1618<br><span class="rc-dim">第 3 / 4 列</span></td>
          <td><span class="rc-code">Q1840820F62SM</span><br>六角法兰面螺栓</td>
          <td>L1 · <b>1 颗</b> · 总装</td>
          <td>冷却模块<br><span class="rc-mono rc-dim">30.01.01</span></td>
          <td><span class="rc-mono">1300-A0044</span><br>螺栓：散热器进水管总成18与左前减振器安装板连接</td>
          <td>散热器进水管总成18<br><span class="rc-code">1303390X8V0100</span><br><span class="rc-dim">+ 左前减振器安装板组件</span><br><span class="rc-code">8401121X8V0100</span></td>
          <td><span class="rc-chip rc-green">生效</span><br><span class="rc-mono rc-dim">2026-09-18</span></td>
        </tr>
        <tr>
          <td class="rc-mono">Sheet1 · 1619<br><span class="rc-dim">第 3 / 4 列</span></td>
          <td><span class="rc-code">Q1840820F62SM</span><br>六角法兰面螺栓</td>
          <td>L1 · <b>2 颗</b> · 总装</td>
          <td>冷却模块<br><span class="rc-mono rc-dim">30.01.01</span></td>
          <td><span class="rc-mono">1300-A0049</span><br>螺栓：三通阀2与变速器总成连接</td>
          <td>三通阀2<br><span class="rc-code">1305120X8V0100</span><br><span class="rc-dim">+ 变速器总成（不在本 BOM 文件）</span></td>
          <td><span class="rc-chip rc-green">生效</span><br><span class="rc-mono rc-dim">2026-09-02</span></td>
        </tr>
      </tbody>
    </table>
  </div>
  <p class="rc-note"><b>匹配口径：</b>按最新清单，标准件螺栓为 Q1840820F62SM，在 BOM Sheet1 精确命中第 1618、1619 行（编号、版本件号两列共 4 个单元格），<b>该命中即作为本报告唯一锚点</b>。<b>需要提示的对应关系：</b>该料号两行都属于<b>冷却模块 30.01.01</b>（进水管18 / 三通阀2，合计 3 颗/车），而清单把它列在「固定左门限位器到车身」工艺下；BOM 中「前侧车门限位机构 55.01.05」的功能位螺栓为 <b>Q1840820F71S</b>（L1·2 件·总装）。两者不一致，列为待主数据核对项，本报告不自行替换料号。</p>

  </div>
</section>
<section class="rc-sec" id="a2" :class="{ 'is-open': open.a2 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.a2 ? 'true' : 'false'" @click="toggle('a2')" @keydown.enter.prevent="toggle('a2')" @keydown.space.prevent="toggle('a2')">
    <div class="rc-sec-no">02 双向链路</div>
    <h2>双向穿透：上游四层追到盘条与涂覆，下游四层追到系统与整车</h2>
    <p>中心为锚点螺栓；左侧上游按「螺栓 ← 紧固件 T1 ← 制造工艺 T2 ← 原材料 T3」，右侧下游按「安装点 → 被连接件 → 系统 → 整车影响」。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.a2 ? 'true' : 'false'" @click.stop="toggle('a2')">{{ open.a2 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.a2">


  <div class="rc-bi">
    <!-- upstream column -->
    <div class="rc-bi-col rc-bi-up">
      <div class="rc-bi-cap"><i></i>UPSTREAM · 上游（制造链）</div>
      <div class="rc-bi-box">
        <div class="rc-lv">U3 · 三级 / 原材料</div>
        <b>冷镦钢盘条 · 涂层材料</b>
        <small>钢种（如 10B21 / SWRCH35K，待图纸）、钢厂炉号、镀层/润滑剂；<span class="rc-mono">数据 0 条</span></small>
      </div>
      <div class="rc-bi-arrow">↑ 材质证明 / 炉号 / 力学性能</div>
      <div class="rc-bi-box">
        <div class="rc-lv">U2 · 二级 / 制造工艺</div>
        <b>冷镦 → 搓丝 → 热处理 → 表面涂覆（F62SM）</b>
        <small>头下 R、螺纹精度、氢脆风险、涂覆厚度与摩擦系数；<span class="rc-mono">数据 0 条</span></small>
      </div>
      <div class="rc-bi-arrow">↑ 过程参数 / 8D / 摩擦系数</div>
      <div class="rc-bi-box">
        <div class="rc-lv">U1 · 一级 / 紧固件制造商</div>
        <b>紧固件 T1（待补）</b>
        <small>全量台账 8,516 行无 Q184 / 螺栓 / 标准件记录；采购订单与紧固件库需补</small>
      </div>
      <div class="rc-bi-arrow">↑ 批次 / 质保书 / 通止规</div>
      <div class="rc-bi-box">
        <div class="rc-lv">U0 · 零件本体</div>
        <b>Q1840820F62SM 六角法兰面螺栓</b>
        <small>BOM 行 1618 / 1619 · L1 · 采购件-Buy · 3 颗/车</small>
      </div>
    </div>

    <!-- anchor -->
    <div class="rc-bi-mid">
      <div class="rc-anchor-card">
        <div class="rc-pin">ANCHOR · 唯一锚点</div>
        <div class="rc-pn">Q1840820F62SM</div>
        <div class="rc-nm">六角法兰面螺栓 · M8×20<br>VPPS 冷却模块 30.01.01</div>
        <div class="rc-sp">
          <span class="rc-chip rc-cyan">BOM 1618</span><span class="rc-chip rc-cyan">BOM 1619</span>
          <span class="rc-chip rc-blue">总装</span><span class="rc-chip rc-blue">3 颗/车</span>
        </div>
        <div class="rc-ft">上游：T1/T2/T3 均待穿透<br>下游：2 安装点 → 3 总成 → 2 系统</div>
      </div>
    </div>

    <!-- downstream column -->
    <div class="rc-bi-col rc-bi-down">
      <div class="rc-bi-cap"><i></i>DOWNSTREAM · 下游（影响链）</div>
      <div class="rc-bi-box">
        <div class="rc-lv">D0 · 安装点</div>
        <b>FNA 1300-A0044（1 颗/车）· FNA 1300-A0049（2 颗/车）</b>
        <small>总装 · 冷却模块 30.01.01 · 2026-09-18 / 2026-09-02 生效</small>
      </div>
      <div class="rc-bi-arrow">↓ 被连接件</div>
      <div class="rc-bi-box">
        <div class="rc-lv">D1 · 被连接件</div>
        <b>散热器进水管总成18 · 三通阀2 · 左前减振器安装板组件 · 变速器总成</b>
        <small><span class="rc-mono">1303390X8V0100</span>（L1 总装）· <span class="rc-mono">1305120X8V0100</span>（L1 总装）· <span class="rc-mono">8401121X8V0100</span>（L3 焊装）· 变速器总成不在本 BOM</small>
      </div>
      <div class="rc-bi-arrow">↓ 系统归属</div>
      <div class="rc-bi-box">
        <div class="rc-lv">D2 · 系统</div>
        <b>冷却模块 30.01.01 · 左减震塔 50.20.01 · 变速器 10.01.02</b>
        <small>冷却液回路 / 热管理；焊装车身安装点；变速器油温回路</small>
      </div>
      <div class="rc-bi-arrow">↓ 整车后果</div>
      <div class="rc-bi-box">
        <div class="rc-lv">D3 · 整车影响</div>
        <b>冷却液渗漏 · 三通阀松动/内漏 · 热管理报警 / 动力受限</b>
        <small>进水管脱出→液位低→热管理报警；三通阀松动→回路切换失效→变速器油温高</small>
      </div>
    </div>
  </div>

  </div>
</section>
<section class="rc-sec" id="a3" :class="{ 'is-open': open.a3 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.a3 ? 'true' : 'false'" @click="toggle('a3')" @keydown.enter.prevent="toggle('a3')" @keydown.space.prevent="toggle('a3')">
    <div class="rc-sec-no">03 上游</div>
    <h2>上游分析：螺栓本体 → 紧固件 T1 → 制造工艺 T2 → 原材料 T3</h2>
    <p>先看数据实证（本批文件能查到哪一层），再给失效机理与验证清单。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.a3 ? 'true' : 'false'" @click.stop="toggle('a3')">{{ open.a3 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.a3">


  <h3 class="rc-sub">3.1 零件本体画像（来自 BOM 两行）</h3>
  <div class="rc-grid3">
    <div class="rc-kcard"><div class="rc-kk">PART / 料号</div><b>Q1840820F62SM</b><small>六角法兰面螺栓；Q184 + 08 + 20 按编码规则推断为 M8×20（<b>待图纸确认</b>），F62SM 为表面处理/强度后缀</small></div>
    <div class="rc-kcard"><div class="rc-kk">USAGE / 用量</div><b>3 颗/车 · 2 个安装点</b><small>FNA 1300-A0044：1 颗/车；FNA 1300-A0049：2 颗/车；全部在总装冷却模块工位</small></div>
    <div class="rc-kcard"><div class="rc-kk">SOURCING / 供货</div><b>采购件-Buy · L1</b><small>无 T1 供应商记录；台账、JMES 均为 0 条；需采购订单 / 紧固件库穿透</small></div>
  </div>

  <h3 class="rc-sub">3.2 上游数据实证：四层里三层是 0 条</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>上游层级</th><th>穿透对象</th><th>本批文件命中</th><th>证据等级</th><th>结论</th></tr></thead>
      <tbody>
        <tr><td class="rc-mono">U0</td><td>螺栓本体 Q1840820F62SM</td><td>BOM Sheet1 第 1618 / 1619 行（第 3、4 列），L1·总装·冷却模块 30.01.01，用量 1 + 2 颗/车</td><td><span class="rc-chip rc-green">A 确证</span></td><td>锚点成立；两个安装功能明确</td></tr>
        <tr><td class="rc-mono">U1</td><td>紧固件制造商（T1）</td><td>全量台账 8,516 行：物料编码含 <span class="rc-mono">Q184</span> = 0 行；物料名称含 螺栓 / 标准件 = 0 行</td><td><span class="rc-chip rc-red">缺口</span></td><td>紧固件未纳入外协件来料台账；T1 名称、批次、检验记录全部缺失</td></tr>
        <tr><td class="rc-mono">U2</td><td>紧固件制造工艺（冷镦 / 搓丝 / 热处理 / 涂覆）</td><td>无工艺文件、无过程参数、无 8D</td><td><span class="rc-chip rc-red">缺口</span></td><td>需向 T1 按下方清单索取</td></tr>
        <tr><td class="rc-mono">U3</td><td>原材料（盘条 / 涂层材料）</td><td>无材质证明、无炉号、无钢厂信息</td><td><span class="rc-chip rc-red">缺口</span></td><td>需材质证明 + 炉号追溯到钢厂</td></tr>
      </tbody>
    </table>
  </div>
  <div class="rc-callout rc-blue"><b>上游结论：</b>BOM 能精确回答「这个螺栓装在哪、装几颗、和谁连接」，但<b>一条供应商数据都没有</b>。上游穿透不是分析问题，而是数据接入问题：先把紧固件纳入来料/批次台账（或打通采购订单与紧固件库），才谈得上追到 T1/T2。</div>

  <h3 class="rc-sub">3.3 上游失效机理 × 验证方法（假设该螺栓发生拧紧/紧固失效）</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>失效机理</th><th>JMES 可能形态</th><th>关联上游层</th><th>需索取数据 / 验证</th><th>判定阈值</th></tr></thead>
      <tbody>
        <tr><td><b>氢脆 / 延迟断裂</b></td><td>扭矩正常后数小时/数天断裂；或扭矩突降</td><td>U2 热处理 + 电镀/涂覆</td><td>氢脆试验（保载/延时）、镀层工艺、除氢记录</td><td>无氢脆断裂；按 GB/T 3098.17 类方法</td></tr>
        <tr><td><b>摩擦系数漂移</b></td><td>扭矩↑ 或 角度↓；同扭矩下夹紧力不足</td><td>U2 涂覆（F62SM）厚度/润滑</td><td>摩擦系数台架、涂覆膜厚、润滑剂批次</td><td>总摩擦系数 0.10–0.16（按图纸）</td></tr>
        <tr><td><b>螺纹精度 / 通止规不良</b></td><td>扭矩↓↓ + 角度≈0（旋入即卡）；或角度偏小</td><td>U2 搓丝 + U3 盘条</td><td>螺纹通止规 100%、环规/塞规、牙型角</td><td>通规 100% 通过，止规不进</td></tr>
        <tr><td><b>头部强度 / 头下 R 不足</b></td><td>扭矩未达目标即断头；角度骤停</td><td>U2 冷镦 + 热处理</td><td>保证载荷/拉力试验、硬度、金相、头下 R</td><td>≥ 性能等级要求；无裂纹</td></tr>
        <tr><td><b>混料 / 错涂层</b></td><td>同工位扭矩分布出现双峰或整体偏移</td><td>U1 分选 / 仓储 / 配送</td><td>批次标识、涂层色差/膜厚、入库复核</td><td>批次 100% 可追溯，无混料</td></tr>
      </tbody>
    </table>
  </div>

  <h3 class="rc-sub">3.4 风险扩散：同涂层后缀 F62SM 的螺栓在冷却模块还有 6 颗/车</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>料号</th><th>BOM 行</th><th>用量/车</th><th>VPPS</th><th>FNA · 安装功能</th><th>状态 · 生效</th></tr></thead>
      <tbody>
        <tr style="background:rgba(34,211,238,.06)"><td><span class="rc-code">Q1840820F62SM</span><br><span class="rc-dim">本报告锚点</span></td><td class="rc-mono">1618</td><td class="rc-num">1</td><td>冷却模块</td><td><span class="rc-mono">1300-A0044</span> 散热器进水管总成18 与左前减振器安装板连接</td><td>生效 2026-09-18</td></tr>
        <tr style="background:rgba(34,211,238,.06)"><td><span class="rc-code">Q1840820F62SM</span><br><span class="rc-dim">本报告锚点</span></td><td class="rc-mono">1619</td><td class="rc-num">2</td><td>冷却模块</td><td><span class="rc-mono">1300-A0049</span> 三通阀2 与变速器总成连接</td><td>生效 2026-09-02</td></tr>
        <tr><td><span class="rc-code">Q1840616F62SM</span></td><td class="rc-mono">1613</td><td class="rc-num">1</td><td>冷却模块</td><td><span class="rc-mono">1300-A0047</span> 散热器进水管总成9 与变速器总成连接</td><td>生效 2026-09-02</td></tr>
        <tr><td><span class="rc-code">Q1840616F62SM</span></td><td class="rc-mono">1614</td><td class="rc-num">3</td><td>冷却模块</td><td><span class="rc-mono">1300-A0038</span> 水加热交换器与三通阀2连接</td><td>生效 2026-09-02</td></tr>
        <tr><td><span class="rc-code">Q1840620F62SM</span></td><td class="rc-mono">1615</td><td class="rc-num">1</td><td>冷却模块</td><td><span class="rc-mono">1300-A0089</span> 散热器出水管总成17 与后副车架连接</td><td>生效 2026-09-02</td></tr>
        <tr><td><span class="rc-code">Q1840620F62SM</span></td><td class="rc-mono">1616</td><td class="rc-num">1</td><td>冷却模块</td><td><span class="rc-mono">1300-A0040</span> 散热器进水管总成17 与后副车架总成连接</td><td>生效 2026-09-02</td></tr>
      </tbody>
    </table>
  </div>
  <p class="rc-note">冷却模块（VPPS 30.01.01）内 F62SM 后缀共 <b>3 个料号、6 个安装点、9 颗/车</b>（本锚点占 3 颗/车）；若上游根因落在「涂覆/润滑/热处理」这类与后缀相关的工艺，风险面应按 9 颗/车、6 个安装点同步排查。另：全 BOM 文件中 F62SM 共 8 行 11 颗/车，多出的 2 行（Q1840616F62SM ×2，各 1 颗/车）用于高压线束系统（FNA 2105-A0030，高压后驱电缆总成与后电机壳体连接），不在冷却模块范围，仅作提示。</p>

  </div>
</section>
<section class="rc-sec" id="a4" :class="{ 'is-open': open.a4 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.a4 ? 'true' : 'false'" @click="toggle('a4')" @keydown.enter.prevent="toggle('a4')" @keydown.space.prevent="toggle('a4')">
    <div class="rc-sec-no">04 下游</div>
    <h2>下游分析：两个安装点，两条整车影响链</h2>
    <p>沿 BOM 的 FNA 功能描述向下展开：被连接件 → 所属系统 → 失效后果；对侧件不在本 BOM 的单独标注。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.a4 ? 'true' : 'false'" @click.stop="toggle('a4')">{{ open.a4 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.a4">


  <div class="rc-tw">
    <table>
      <thead><tr><th>分支</th><th>FNA · 功能</th><th>用量</th><th>下游被连接件</th><th>系统</th><th>失效链</th><th>整车后果</th><th>严重度</th></tr></thead>
      <tbody>
        <tr>
          <td><b>A</b><br><span class="rc-dim">进水管固定</span></td>
          <td><span class="rc-mono">1300-A0044</span><br>散热器进水管总成18 与左前减振器安装板连接</td>
          <td class="rc-num">1 颗/车</td>
          <td>散热器进水管总成18 <span class="rc-code">1303390X8V0100</span>（L1·总装·生效 2026-09-18）<br><span class="rc-dim">同 FNA 另有草稿版 1303390X8W1100（版本 0.2，未生效）</span><br>左前减振器安装板组件 <span class="rc-code">8401121X8V0100</span>（L3·焊装·左减震塔 50.20.01）</td>
          <td>冷却模块 30.01.01<br>左减震塔 50.20.01</td>
          <td>螺栓松动/断裂 → 进水管固定失效 → 管路振动、磨损、脱出 → 冷却液渗漏 → 液位低</td>
          <td>热管理报警；冷却不足导致电机/电池限功率；持续渗漏有热失控风险</td>
          <td><span class="rc-chip rc-red">高</span></td>
        </tr>
        <tr>
          <td><b>B</b><br><span class="rc-dim">三通阀固定</span></td>
          <td><span class="rc-mono">1300-A0049</span><br>三通阀2 与变速器总成连接</td>
          <td class="rc-num">2 颗/车</td>
          <td>三通阀2 <span class="rc-code">1305120X8V0100</span>（L1·总装·生效 2026-06-17）<br>变速器总成 <span class="rc-bad">不在本 BOM 文件</span><br><span class="rc-dim">本文件「变速器 10.01.02」仅含 4 行：驱动电机搭铁线束、搭铁螺栓 ×2、发动机与变速器连接螺栓 Q1851040TF61</span></td>
          <td>冷却模块 30.01.01<br>变速器 10.01.02</td>
          <td>螺栓松动 → 三通阀振动/阀体偏位 → 接口渗漏或内漏、阀芯卡滞 → 冷却回路切换失效 → 变速器油温升高</td>
          <td>变速器热保护、动力受限；冷却回路切换失效导致热管理策略降级</td>
          <td><span class="rc-chip rc-red">高</span></td>
        </tr>
      </tbody>
    </table>
  </div>

  <h3 class="rc-sub">4.1 下游数据实证：MES/台账都还没有这条链</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>下游要素</th><th>本批文件命中</th><th>影响</th><th>需要补的数据</th></tr></thead>
      <tbody>
        <tr><td>该螺栓的拧紧记录（JMES）</td><td><b>0 条</b>：拧紧JMES数据.xlsx 只含 SCR_FL_21L_002（限位器）与 SCR_FL_22L_002（铰链）两个工位，无冷却模块拧紧点</td><td>无法直接对该螺栓做扭矩/角度判异，也无法圈定异常 VIN</td><td>导出总装冷却模块两个安装点的 JMES：工位、JOB、拧紧号、规格上下限、实测扭矩/角度、VIN</td></tr>
        <tr><td>下游零件来料台账</td><td><b>0 条</b>：全量台账 8,516 行中 冷却 / 散热 / 三通阀 / 进水管 / 减振器 / 变速器 子串均为 0 行</td><td>进水管18、三通阀2、左前减振器安装板组件的 T1、批次、检验结果均不可得</td><td>从采购/ERP 或对应工厂检验系统补三件的供应商与批次</td></tr>
        <tr><td>对侧件：变速器总成</td><td>本 BOM 文件无「变速器总成」物料，仅 4 行相关紧固件/线束</td><td>分支 B 的对侧件层级、供应商、工位缺失</td><td>用整车 BOM 补变速器总成料号及其与三通阀2的连接结构</td></tr>
        <tr><td>下游总成：散热器进水管总成18</td><td>2 行：1303390X8V0100（生效 2026-09-18，版本 0.1）与 1303390X8W1100（草稿，版本 0.2）</td><td>版本切换点需与生产日期对齐，避免按错版本统计受影响车辆</td><td>补版本切换生效日期与装车区间</td></tr>
      </tbody>
    </table>
  </div>

  <h3 class="rc-sub">4.2 假设 JMES 出现该螺栓异常：从形态直判上游还是下游</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>JMES 形态</th><th>物理机理</th><th>先打哪一侧</th><th>责任倾向</th></tr></thead>
      <tbody>
        <tr><td><b>扭矩 ↓↓ + 角度 ≈ 0°</b></td><td>未咬合 / 滑牙 / 枪头打滑 / 漏装</td><td>先下游工位（枪、套筒、防错），再上游螺纹</td><td>总装工艺 / 设备；若螺纹止规异常则回 T1</td></tr>
        <tr><td><b>扭矩 ↓ + 角度正常</b></td><td>摩擦系数低 / 螺栓强度不足 / 滑牙</td><td>上游 U2（涂覆/润滑）→ U1 螺栓批次</td><td>紧固件 T1 / 涂覆 T2</td></tr>
        <tr><td><b>扭矩正常 + 角度 ↓</b></td><td>被连接件浮高 / 异物 / 孔位偏 / 支架变形</td><td>下游 D1（进水管支架、三通阀安装耳、减振塔孔位）</td><td>被连接件 T1 或焊装尺寸</td></tr>
        <tr><td><b>扭矩 ↑ + 角度 ↓</b></td><td>螺纹孔堵塞 / 涂装残漆 / 错牙</td><td>下游被连接件螺纹孔 → 上游螺栓螺纹</td><td>被连接件 T1 / 涂装工序</td></tr>
        <tr><td><b>扭矩 ↑ + 角度 ↑</b></td><td>退拧后复紧（返修）</td><td>下游返修事件</td><td>制造（非供应商）</td></tr>
      </tbody>
    </table>
  </div>
  <div class="rc-callout"><b>下游结论：</b>两条分支的后果都指向「冷却液渗漏 / 热管理失效 / 变速器热保护」，属于<b>高严重度</b>；但现有文件里既没有这两个拧紧点的 JMES，也没有下游三件的来料记录，<b>受影响车辆范围目前无法计算</b>——这是本链路最优先要补的两块数据。</div>

  </div>
</section>
<section class="rc-sec" id="a5" :class="{ 'is-open': open.a5 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.a5 ? 'true' : 'false'" @click="toggle('a5')" @keydown.enter.prevent="toggle('a5')" @keydown.space.prevent="toggle('a5')">
    <div class="rc-sec-no">05 结论卡</div>
    <h2>结论卡：上游紧固失效（假设触发）与下游影响预警</h2>
    <p>告警编号、链路号、工单号为演示编号；「假设」字样标注尚未取得 JMES 数据的前提。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.a5 ? 'true' : 'false'" @click.stop="toggle('a5')">{{ open.a5 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.a5">


  <!-- CARD 1 -->
  <article class="rc-alert">
    <div class="rc-ac-top">
      <div class="rc-light"><i></i>红灯</div>
      <div class="rc-ac-title">
        <b>Q1840820F62SM 冷却模块螺栓 紧固失效（上游：螺栓 / 涂覆 / 螺纹）</b>
        <span>假设 JMES 在总装冷却模块 30.01.01 两个安装点触发异常 · BOM 行 1618 / 1619 · 3 颗/车</span>
      </div>
      <div class="rc-ac-id">ALM-CM-001 · TR-CM-01</div>
    </div>
    <div class="rc-ac-grid">
      <div class="rc-ac-col">
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">◈</span>事件信息</div>
          <dl class="rc-kv">
            <dt>告警编号</dt><dd><b>ALM-CM-001</b>（假设场景）</dd>
            <dt>触发时间</dt><dd>待补：需冷却模块 JMES 导出后按拧紧号/时间戳回填</dd>
            <dt>监控点位</dt><dd>总装 · VPPS 冷却模块 30.01.01 · FNA 1300-A0044（1 颗/车）与 1300-A0049（2 颗/车）</dd>
            <dt>来源</dt><dd>JMES 拧紧判异（假设）+ BOM 反查（实证）</dd>
            <dt>当前状态</dt><dd><span class="rc-chip rc-red">上游数据断档 · 待闭环</span></dd>
          </dl>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">◎</span>根因描述（四维根因分析）</div>
          <div class="rc-tags">
            <span class="rc-chip rc-blue">锚点置信度 100%（BOM 1618/1619）</span>
            <span class="rc-chip rc-red">责任方 紧固件 T1 / 涂覆工艺（待穿透）</span>
            <span class="rc-chip rc-amber">上游数据 0 条</span>
          </div>
          <p class="rc-rc-txt"><b>根因（假设形态 → 机理）：</b>若异常形态为「扭矩正常 + 角度偏小」或「扭矩偏高」，指向 <b>F62SM 涂覆厚度/润滑导致摩擦系数偏高</b>或螺纹孔错牙；若为「扭矩偏低 + 角度≈0」，指向<b>未咬合 / 滑牙（螺纹精度、通止规不良）或枪头打滑</b>；若为扭矩达标后断裂，指向<b>氢脆 / 头下 R 或强度不足</b>。当前 BOM 锚点与用量已确证，上游 T1/T2/T3 均无数据，根因只能列假设、不能定责。</p>
          <p class="rc-rc-sub"><b>标注依据：</b>BOM Sheet1 第 1618/1619 行（精确命中 Q1840820F62SM，4 个单元格）；全量台账 8,516 行中 Q184 / 螺栓 / 标准件均 0 行；JMES 无冷却模块拧紧点；清单把 F62SM 列在限位器工位，而 BOM 限位器功能位为 Q1840820F71S，对应关系待核对。</p>
        </div>
      </div>
      <div class="rc-ac-col">
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">⇄</span>追溯分析（上游）</div>
          <div class="rc-steps">
            <div class="rc-step rc-batch"><div class="rc-n">批</div><div class="rc-c">紧固件批次：<span class="rc-g">待补</span>（台账 0 条，无批次/无质保书）<small>需从采购订单 / 紧固件库 / 供应商送货单取批次与炉号</small></div></div>
            <div class="rc-step"><div class="rc-n">1</div><div class="rc-c">螺栓 · Q1840820F62SM<small>六角法兰面螺栓 · L1 · 采购件-Buy · 总装 · 3 颗/车（1 + 2）</small></div></div>
            <div class="rc-step"><div class="rc-n">2</div><div class="rc-c">一级供应商 <span class="rc-chip rc-amber">待补</span> 紧固件制造商<small>台账无 Q184 / 螺栓 / 标准件记录，T1 名称未知</small></div></div>
            <div class="rc-step"><div class="rc-n">3</div><div class="rc-c">二级供应商 <span class="rc-chip rc-amber">待穿透</span> 冷镦 / 搓丝 / 热处理 / 表面涂覆（F62SM）<small>需 8D、过程参数、摩擦系数、氢脆与通止规记录</small></div></div>
            <div class="rc-step"><div class="rc-n">4</div><div class="rc-c">三级供应商 <span class="rc-chip rc-amber">待穿透</span> 冷镦钢盘条 / 涂层材料<small>需材质证明、炉号、力学性能</small></div></div>
            <div class="rc-step"><div class="rc-n">5</div><div class="rc-c">拧紧参数 <b>待补</b>（扭矩/角度上下限）<small>JMES 未覆盖冷却模块工位；判定阈值参考摩擦系数 0.10–0.16、通止规 100%、无氢脆</small></div></div>
          </div>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">备</span>关联对象</div>
          <dl class="rc-kv">
            <dt>关联设备</dt><dd>总装冷却模块拧紧枪（工位/枪号/JOB 待补）</dd>
            <dt>受影响范围</dt><dd>2 个安装点 3 颗/车；若根因在 F62SM 涂覆/热处理，扩至冷却模块 3 料号 6 安装点 <b>9 颗/车</b></dd>
          </dl>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">结</span>追溯结论</div>
          <p class="rc-rc-txt">锚点与下游连接关系已由 BOM 确证；<b>上游在台账层断裂</b>，需先补 T1/批次与 JMES 冷却模块拧紧记录，才能把假设形态落到具体责任层。链路 <b>TR-CM-01</b></p>
        </div>
      </div>
    </div>
    <div class="rc-ac-foot">
      <div>
        <div class="rc-ac-h"><span class="rc-ic">✎</span>整改联动</div>
        <p><b>关联工单：</b>RW-CM-01 / RW-CM-02　<b>责任部门：</b>采购 · SQE · 工艺 · 数字化</p>
        <p style="margin-top:6px"><b>整改措施：</b>① 核对清单「限位器工位—Q1840820F62SM」与 BOM 功能位（冷却模块 2 个安装点；限位器为 Q1840820F71S）的对应关系并修订主数据；② 打通紧固件 T1 名称/批次/质保书，锁定 F62SM 同涂层批次；③ 向 T1 索取材质证明、摩擦系数、氢脆、通止规与热处理记录；④ 导出冷却模块 2 个安装点的 JMES 拧紧记录。</p>
      </div>
      <div>
        <div class="rc-ac-h"><span class="rc-ic">✓</span>验证结果</div>
        <p>待验证：T1 与批次信息未取得；JMES 冷却模块工位未导出。</p>
        <p style="margin-top:8px"><span class="rc-chip rc-red">未闭环</span></p>
      </div>
    </div>
  </article>

  <!-- CARD 2 -->
  <article class="rc-alert rc-amber">
    <div class="rc-ac-top">
      <div class="rc-light"><i></i>黄灯</div>
      <div class="rc-ac-title">
        <b>下游影响：进水管总成18 脱出渗漏 / 三通阀2 松动 → 冷却液渗漏、热管理失效</b>
        <span>FNA 1300-A0044（1303390X8V0100 · 8401121X8V0100）· FNA 1300-A0049（1305120X8V0100）</span>
      </div>
      <div class="rc-ac-id">ALM-CM-002 · TR-CM-02</div>
    </div>
    <div class="rc-ac-grid">
      <div class="rc-ac-col">
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">◈</span>事件信息</div>
          <dl class="rc-kv">
            <dt>告警编号</dt><dd><b>ALM-CM-002</b>（影响预警）</dd>
            <dt>触发时间</dt><dd>前置：上游紧固失效（ALM-CM-001）或下游松动复紧</dd>
            <dt>监控点位</dt><dd>总装 · 冷却模块 30.01.01 / 左减震塔 50.20.01 / 变速器 10.01.02</dd>
            <dt>来源</dt><dd>BOM 下游展开（FNA 功能描述）</dd>
            <dt>当前状态</dt><dd><span class="rc-chip rc-amber">风险预警 · 待验证</span></dd>
          </dl>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">◎</span>根因描述（四维根因分析）</div>
          <div class="rc-tags">
            <span class="rc-chip rc-blue">结构置信度 100%（BOM）</span>
            <span class="rc-chip rc-amber">严重度 高</span>
            <span class="rc-chip rc-amber">受影响车辆待补</span>
          </div>
          <p class="rc-rc-txt"><b>根因（影响链）：</b>分支 A——1 颗 Q1840820F62SM 固定散热器进水管总成18 与左前减振器安装板；松动/断裂后进水管失去约束，振动磨损或脱出 → 冷却液渗漏 → 液位低 → 热管理报警、限功率。分支 B——2 颗固定三通阀2 与变速器总成；松动后阀体偏位/振动 → 接口渗漏、内漏或阀芯卡滞 → 冷却回路切换失效 → 变速器油温升高、热保护。</p>
          <p class="rc-rc-sub"><b>标注依据：</b>BOM 第 1618/1619 行 FNA 1300-A0044 / 1300-A0049；下游件 1303390X8V0100（L1·总装）、1305120X8V0100（L1·总装）、8401121X8V0100（L3·焊装·左减震塔）。</p>
        </div>
      </div>
      <div class="rc-ac-col">
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">⇄</span>追溯分析（下游）</div>
          <div class="rc-steps">
            <div class="rc-step"><div class="rc-n">1</div><div class="rc-c">安装点 · FNA 1300-A0044（1 颗/车）/ FNA 1300-A0049（2 颗/车）<small>总装 · 冷却模块 30.01.01 · 生效 2026-09-18 / 2026-09-02</small></div></div>
            <div class="rc-step"><div class="rc-n">2</div><div class="rc-c">被连接件 · 散热器进水管总成18 <b>1303390X8V0100</b> / 三通阀2 <b>1305120X8V0100</b><small>对侧：左前减振器安装板组件 8401121X8V0100（L3·焊装）· 变速器总成（不在本 BOM）</small></div></div>
            <div class="rc-step"><div class="rc-n">3</div><div class="rc-c">系统 · 冷却模块 30.01.01 / 左减震塔 50.20.01 / 变速器 10.01.02<small>冷却液回路、热管理、变速器油温回路</small></div></div>
            <div class="rc-step"><div class="rc-n">4</div><div class="rc-c">整车后果 · 冷却液渗漏 / 热管理报警 / 变速器热保护 / 动力受限<small>严重度 高（渗漏与热失控风险）</small></div></div>
            <div class="rc-step"><div class="rc-n">5</div><div class="rc-c">判异参数 <b>待补</b>：需冷却模块拧紧点扭矩/角度规格与实测<small>JMES 现仅含限位器与铰链两个工位</small></div></div>
          </div>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">备</span>关联对象</div>
          <dl class="rc-kv">
            <dt>关联设备</dt><dd>总装冷却模块拧紧枪（待补）；焊装左减震塔工位（8401121X8V0100）</dd>
            <dt>受影响范围</dt><dd>无法用现有数据圈定 VIN；需 JMES 冷却模块记录 + MES 装车绑定</dd>
          </dl>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">结</span>追溯结论</div>
          <p class="rc-rc-txt">下游连接关系与后果链已由 BOM 确证；下游三件（进水管18 / 三通阀2 / 左前减振器安装板）在台账均 0 条，T1 与批次不可得。链路 <b>TR-CM-02</b></p>
        </div>
      </div>
    </div>
    <div class="rc-ac-foot">
      <div>
        <div class="rc-ac-h"><span class="rc-ic">✎</span>整改联动</div>
        <p><b>关联工单：</b>RW-CM-03 / RW-CM-04　<b>责任部门：</b>总装工艺 · 热管理设计 · SQE</p>
        <p style="margin-top:6px"><b>整改措施：</b>导出冷却模块两个安装点 JMES 并设定扭矩/角度监控窗口；核对进水管支架与三通阀安装耳孔位/平面度；补 1303390X8W1100 草稿版切换计划；对 9 颗/车 F62SM 安装点做拧紧复检。</p>
      </div>
      <div>
        <div class="rc-ac-h"><span class="rc-ic">✓</span>验证结果</div>
        <p>待验证：下游件供应商与批次未取得；版本切换点未确认。</p>
        <p style="margin-top:8px"><span class="rc-chip rc-amber">预警中</span></p>
      </div>
    </div>
  </article>

  </div>
</section>
<section class="rc-sec" id="a6" :class="{ 'is-open': open.a6 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.a6 ? 'true' : 'false'" @click="toggle('a6')" @keydown.enter.prevent="toggle('a6')" @keydown.space.prevent="toggle('a6')">
    <div class="rc-sec-no">06 断点与行动</div>
    <h2>沿这条链，下一步只需要补 6 件事</h2>
    <p>按优先级排序；P0 不做，上下游都无法从假设走向定责。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.a6 ? 'true' : 'false'" @click.stop="toggle('a6')">{{ open.a6 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.a6">

  <div class="rc-tw">
    <table>
      <thead><tr><th>#</th><th>断点</th><th>影响</th><th>行动</th><th>责任方</th><th>优先级</th></tr></thead>
      <tbody>
        <tr><td class="rc-num">1</td><td>紧固件无来料/批次台账（Q184/螺栓/标准件 0 条）</td><td>上游 U1–U3 全部空白，T1 名称未知</td><td>紧固件纳入来料检验或建紧固件批次台账；打通采购订单与送货单</td><td>采购 · SQE · 数字化</td><td><span class="rc-chip rc-red">P0</span></td></tr>
        <tr><td class="rc-num">2</td><td>JMES 无冷却模块拧紧点</td><td>无法对 3 颗/车做扭矩/角度判异，无法圈定异常 VIN</td><td>导出总装冷却模块 30.01.01 两个安装点的 JMES（工位/JOB/拧紧号/规格/实测/VIN）</td><td>数字化 · 总装工艺</td><td><span class="rc-chip rc-red">P0</span></td></tr>
        <tr><td class="rc-num">3</td><td>清单把 Q1840820F62SM 列在限位器工位，但 BOM 中该料号为冷却模块 2 个安装点；BOM 限位器功能位为 Q1840820F71S</td><td>清单—BOM 料号/功能位对应不一致，无法确认限位器工位实际用料</td><td>主数据核对：确认限位器工位用料是 Q1840820F62SM 还是 Q1840820F71S，并修订清单或 BOM</td><td>研发 · 主数据</td><td><span class="rc-chip rc-red">P0</span></td></tr>
        <tr><td class="rc-num">4</td><td>下游三件台账 0 条（进水管18 / 三通阀2 / 左前减振器安装板）</td><td>下游 T1 与批次不可得，无法做同批影响评估</td><td>从采购/ERP 或对应工厂检验系统补三件的供应商、批次与检验结果</td><td>采购 · SQE</td><td><span class="rc-chip rc-amber">P1</span></td></tr>
        <tr><td class="rc-num">5</td><td>变速器总成不在本 BOM 文件</td><td>分支 B 对侧件缺失，连接结构不完整</td><td>用整车 BOM 补变速器总成料号、安装孔位与拧紧点</td><td>研发 · 数字化</td><td><span class="rc-chip rc-amber">P1</span></td></tr>
        <tr><td class="rc-num">6</td><td>1303390X8V0100 生效 2026-09-18 与 1303390X8W1100 草稿件</td><td>版本切换点不明，可能按错版本统计受影响车辆</td><td>补版本切换计划与装车区间，确认 M 车型当前在用版本</td><td>研发 · 总装工艺</td><td><span class="rc-chip rc-amber">P2</span></td></tr>
      </tbody>
    </table>
  </div>

  <div class="rc-callout rc-blue"><b>一页结论：</b>Q1840820F62SM 的两条 BOM 锚点已经把「下游」讲清楚——<b>3 颗/车分别固定进水管总成18（1 颗）与三通阀2（2 颗），指向冷却液渗漏与热管理失效</b>；同涂层 F62SM 在冷却模块的风险面是 9 颗/车。但「上游」在这 4 份文件里是空的：<b>没有 T1、没有批次、没有 JMES 拧紧记录</b>。所以本链路的正确下一步不是继续推理，而是补两张表：紧固件批次台账 + 冷却模块 JMES 导出。</div>

  <div class="rc-footer">
    <b>锚点口径：</b>本报告仅采用 Q1840820F62SM 在《左前车门需要BOM清单的部件.xlsx》Sheet1 第 1618、1619 行（第 3 列编号、第 4 列版本件号）的 4 个单元格命中；未使用 Q1840820 同族、6109100/6106100 等其他子串匹配结果。<br>
    <b>数据来源：</b>左前车门需要BOM清单的部件.xlsx（4,869 行 / 2,808 个零件号）、检验完成台账.xls（8,516 行，全量检索）、检验完成台账_拧紧JMES相关.xlsx（865 行）、拧紧JMES数据.xlsx（6,801 条，仅 SCR_FL_21L_002 / SCR_FL_22L_002 两工位）。<br>
    <b>标注约定：</b>「确证」= BOM 源表可直接核对；「假设 / 待补 / 待穿透」= 本批文件无数据，未编造供应商名称、批次、扭矩或日期；告警号（ALM-CM-*）、链路号（TR-CM-*）、工单号（RW-CM-*）为演示编号。配套明细见同目录《Q1840820F62SM上下游穿透_数据附表.xlsx》。
  </div>

  </div>
</section>

</div>

  </div>
</template>

<script setup>
/**
 * 由 docs/Q1840820F62SM冷却模块螺栓上下游穿透分析.html 转换而来的 Vue 报告组件（内容保持静态原样）。
 * 章节可折叠；报告导航使用按钮 + scrollIntoView，不修改 hash 路由。
 */
import { nextTick, reactive } from 'vue';
import { useLocale } from '@/i18n';

const { t } = useLocale();
const sections = [
  { id: "a1", label: "01 \u951a\u70b9" },
  { id: "a2", label: "02 \u53cc\u5411\u94fe\u8def" },
  { id: "a3", label: "03 \u4e0a\u6e38" },
  { id: "a4", label: "04 \u4e0b\u6e38" },
  { id: "a5", label: "05 \u7ed3\u8bba\u5361" },
  { id: "a6", label: "06 \u65ad\u70b9\u4e0e\u884c\u52a8" },
];
const open = reactive({ "a1": false, "a2": false, "a3": false, "a4": false, "a5": false, "a6": false });

function toggle(id) { open[id] = !open[id]; }
function expandAll() { for (const s of sections) open[s.id] = true; }
function collapseAll() { for (const s of sections) open[s.id] = false; }
function openAndScroll(id) {
  open[id] = true;
  nextTick(() => {
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  });
}
</script>
