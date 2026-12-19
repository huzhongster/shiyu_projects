<template>
  <div class="rc-report rc-report--m">


<nav class="rc-nav">
  <div class="rc-nav-in">
    <div class="rc-brand"><i></i>根因分析穿透 <span>/ M 车型 · 左前门总装拧紧</span></div>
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

<!-- ============ HERO ============ -->
<header class="rc-hero">
  <div>
    <div class="rc-overline">JMES Torque &amp; Angle · Root Cause Penetration · X6M</div>
    <h1>拧紧 JMES 数据异常<br><em>如何穿透到一、二级供应商</em></h1>
    <p class="rc-lead">以 <b>M 车型工艺对应的 5 个零件号</b>为关联锚点，用 6,801 条 JMES 拧紧记录做参数层判异，沿「<b>工位 → 零件/BOM → 来料批次 → 一级供应商 → 二级/三级供应商</b>」逐级下钻，输出可直接派单的红灯结论卡与证据链。</p>
    <div class="rc-meta">
      <span class="rc-mchip">数据源 <b>4</b> 份</span>
      <span class="rc-mchip">拧紧记录 <b>6,801</b></span>
      <span class="rc-mchip">VIN <b>2,262</b></span>
      <span class="rc-mchip">来料台账 <b>865</b> 条</span>
      <span class="rc-mchip">BOM 零件 <b>2,808</b> 个</span>
      <span class="rc-mchip">T1 月度指标 <b>24</b> 个月</span>
      <span class="rc-mchip">匹配口径 <b>子串 contains</b></span>
      <span class="rc-mchip">工位映射 <b>FL_21L / FL_22L</b></span>
    </div>
  </div>
  <aside class="rc-lamp-card">
    <div class="rc-lamp"></div>
    <div class="rc-st">红 灯</div>
    <div class="rc-ss">参数层判异已触发 · 待闭环</div>
    <div class="rc-div"></div>
    <div class="rc-row"><span>超规记录</span><b>6 / 6,801</b></div>
    <div class="rc-row"><span>异常车辆</span><b>5 / 2,262</b></div>
    <div class="rc-row"><span>规格缺失漏判</span><b>2 条 (0/0)</b></div>
    <div class="rc-row"><span>复拧放行</span><b>13 台</b></div>
    <div class="rc-row"><span>T1 风险信号</span><b>2 家</b></div>
  </aside>
</header>

<!-- ============ SUMMARY ============ -->
<div class="rc-stats">
  <div class="rc-stat rc-r"><div class="rc-v">6</div><div class="rc-k">条拧紧记录超出规格</div><div class="rc-s">限位器 4 · 铰链 2</div></div>
  <div class="rc-stat rc-r"><div class="rc-v">5</div><div class="rc-k">台车受异常影响</div><div class="rc-s">0.22% of 2,262 VIN</div></div>
  <div class="rc-stat rc-a"><div class="rc-v">13</div><div class="rc-k">台限位器二次拧紧</div><div class="rc-s">其中 4 台首拧 NG</div></div>
  <div class="rc-stat rc-a"><div class="rc-v">2</div><div class="rc-k">条记录规格下限为 0</div><div class="rc-s">扭矩 0/0 · 规则漏判</div></div>
  <div class="rc-stat rc-g"><div class="rc-v">2</div><div class="rc-k">家 T1 供应商可实证穿透</div><div class="rc-s">HW0035 · HW0129</div></div>
</div>

<!-- ============ 01 零件锚点 ============ -->
<section class="rc-sec" id="s1" :class="{ 'is-open': open.s1 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.s1 ? 'true' : 'false'" @click="toggle('s1')" @keydown.enter.prevent="toggle('s1')" @keydown.space.prevent="toggle('s1')">
    <div class="rc-sec-no">01 零件锚点</div>
    <h2>零件—工位锚点：把 JMES 工位翻译成 BOM 零件</h2>
    <p>匹配规则：按 <b>子串包含（contains）</b> 归族，不要求零件号/批次号完全相等；工位→BOM→来料台账三路都用子串复核。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.s1 ? 'true' : 'false'" @click.stop="toggle('s1')">{{ open.s1 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.s1">

  <div class="rc-tw">
    <table>
      <thead><tr><th>拧紧工位</th><th>工艺描述</th><th>对应零件</th><th>名称 / 规格</th><th>BOM 层级 · 用量 · 车间</th><th>一级供应商 (T1)</th><th>来料台账实证</th></tr></thead>
      <tbody>
        <tr>
          <td class="rc-mono"><span class="rc-code">SCR_FL_21L_002</span></td>
          <td>(MPV) 固定左门限位器到车身<br><span class="rc-dim rc-mono">2,275 条 · 1 条/车</span></td>
          <td class="rc-mono"><span class="rc-code">6109100X8V010A</span></td>
          <td>左前门限位器总成<br><span class="rc-dim">VPPS 前侧车门限位机构 55.01.05</span></td>
          <td>L1 · 1 件 · <b>总装</b></td>
          <td>斯泰必鲁斯（浙江）<br><span class="rc-mono rc-dim">HW0129 · 当前 V 版</span></td>
          <td><span class="rc-ok">精确 94 批 / 8,935 件 / 0 NG</span><br><span class="rc-dim">子串 6109100 族：132 批 / 12,821 件 / 1 NG</span></td>
        </tr>
        <tr>
          <td class="rc-mono"><span class="rc-code">SCR_FL_21L_002</span></td>
          <td>(MPV) 固定左门限位器到车身</td>
          <td class="rc-mono"><span class="rc-code">Q1840820F62SM</span></td>
          <td>六角法兰面螺栓 · M8×20 标准件<br><span class="rc-dim">精确命中 BOM 第 1618 / 1619 行</span></td>
          <td colspan="2"><span class="rc-chip rc-green">BOM 精确命中 2 行</span> L1 · 总装 · VPPS <b>冷却模块 30.01.01</b><br><span class="rc-dim">1618：FNA 1300-A0044 进水管总成18 ↔ 左前减振器安装板（1 颗/车）；1619：FNA 1300-A0049 三通阀2 ↔ 变速器总成（2 颗/车）<br><b>与限位器功能位不一致</b>：BOM 中 VPPS 前侧车门限位机构的螺栓为 Q1840820F71S（L1·2 件·总装），需核对清单—BOM 料号对应</span></td>
          <td><span class="rc-bad">0 条</span> · Q184 子串仍 0<br><span class="rc-dim">紧固件未入外协件台账</span></td>
        </tr>
        <tr>
          <td class="rc-mono"><span class="rc-code">SCR_FL_22L_002</span></td>
          <td>(MPV) 固定铰链锁紧螺栓到车身（左）<br><span class="rc-dim rc-mono">4,526 条 · 2 条/车</span></td>
          <td class="rc-mono"><span class="rc-code">6106103X8W0100</span></td>
          <td>车门铰链锁紧螺栓<br><span class="rc-dim">FNA：前侧车门侧铰链页片与车身侧页片连接</span></td>
          <td>L1 · 2 件 · <b>总装</b></td>
          <td><span class="rc-mut">台账无该物料</span><br><span class="rc-dim">BOM 精确命中 6 行（左右各 3）</span></td>
          <td><span class="rc-bad">0 条</span> · 子串 6106103 亦 0<br><span class="rc-dim">名称含「螺栓 / 锁紧」0 条</span></td>
        </tr>
        <tr>
          <td class="rc-mono"><span class="rc-code">SCR_FL_22L_002</span></td>
          <td>(MPV) 固定铰链锁紧螺栓到车身（左）</td>
          <td class="rc-mono"><span class="rc-code">6106100X8V0100</span></td>
          <td>左前门上铰链总成</td>
          <td>L3 · 1 件 · <b>焊装</b></td>
          <td>安徽爱德夏汽车零部件<br><span class="rc-mono rc-dim">HW0035</span></td>
          <td><span class="rc-warn">精确 42 批 / 9,484 件 / 8 NG</span><br><span class="rc-dim">子串 6106100 族：198 批 / 54,934 件 / 11 NG</span></td>
        </tr>
        <tr>
          <td class="rc-mono"><span class="rc-code">SCR_FL_22L_002</span></td>
          <td>(MPV) 固定铰链锁紧螺栓到车身（左）</td>
          <td class="rc-mono"><span class="rc-code">6106300X8V0100</span></td>
          <td>左前门下铰链总成</td>
          <td>L3 · 1 件 · <b>焊装</b></td>
          <td>安徽爱德夏汽车零部件<br><span class="rc-mono rc-dim">HW0035</span></td>
          <td><span class="rc-warn">41 批 / 9,484 件 / 18 NG</span><br><span class="rc-dim">子串 6106300 族同（仅一个版本）</span></td>
        </tr>
      </tbody>
    </table>
  </div>
  <p class="rc-note"><b>口径说明：</b>BOM 文件（左前车门）中同一零件存在多行重复（不同配置/版本），上表按「零件号 + 层级 + 车间 + VPPS」去重后展示。「层级」取 BOM 原值：限位器/铰链锁紧螺栓为 L1、上下铰链总成为 L3；上下铰链总成在 <b>焊装</b> 装配，但铰链锁紧螺栓与限位器在 <b>总装</b> 拧紧，与 JMES 两个工位的工艺描述一致。<br><b>清单与匹配口径（2026-12-17 更新）：</b>按最新清单，标准件螺栓为 <b>Q1840820F62SM</b>，在 BOM Sheet1 <b>精确命中第 1618、1619 行</b>；工位号取自总装 JMES 系统（图 1：FL_21L = SCR_FL_21L_002 固定左前门限位器到车身，FL_22L = SCR_FL_22L_002 固定铰链锁紧螺栓到车身·左），与 JMES 的工位编号、工艺描述逐字一致。<br><b>子串口径复核：</b>① 限位器族 6109100* 除当前 6109100X8V010A（斯泰必鲁斯，94 批 0 NG）外，还含 6109100X8X0100（9 批 198 件）、6109100X8X0100-3.0（5 批 109 件）与 6109100X8W0100（嘉兴敏惠，24 批 3,579 件、1 NG，2025-05 旧版）；② Q1840820F62SM 的 BOM 两行全部在<b>冷却模块</b>（进水管总成18 / 三通阀2，合计 3 颗/车），而 BOM 中「前侧车门限位机构」的功能位螺栓是 <b>Q1840820F71S</b>（2 件/车）——清单把 F62SM 列在限位器工艺下，与 BOM 功能位不一致，列为待主数据核对项，不自行替换；③ BOM 用量比对：限位器功能位 BOM 2 件/车而 JMES 限位器工位仅 1 条/车，需核实是双轴枪合并记录还是漏记 1 颗；铰链锁紧螺栓 BOM 2 件/车、JMES 2 条/车，一致。</p>

  <h3 class="rc-sub">子串匹配复核（精确 vs 包含）：哪些断点被消除、哪些仍然成立</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>子串键</th><th>方式</th><th>BOM 命中</th><th>台账命中</th><th>结论</th></tr></thead>
      <tbody>
        <tr><td class="rc-mono"><span class="rc-code">6109100</span></td><td>物料编码 contains</td><td>3 行 → 6109100X8V010A</td><td class="rc-num">132 行 / 4 版本 / 12,821 件 / 1 NG</td><td><span class="rc-chip rc-green">口径扩大</span> 族 = 精确 94 + X8X 9 + X8X-3.0 5 + X8W 24；NG 仅嘉兴敏惠 20250514 批 1 件</td></tr>
        <tr><td class="rc-mono"><span class="rc-code">6106100</span></td><td>物料编码 contains</td><td>4 行 → 6106100X8V0100</td><td class="rc-num">198 行 / 3 版本 / 54,934 件 / 11 NG</td><td><span class="rc-chip rc-green">口径扩大</span> 全部爱德夏；X8V 42 批 8 NG + X8W 148 批 3 NG + X8X 8 批 0 NG</td></tr>
        <tr><td class="rc-mono"><span class="rc-code">6106300</span></td><td>物料编码 contains</td><td>4 行 → 6106300X8V0100</td><td class="rc-num">41 行 / 9,484 件 / 18 NG</td><td>仅一个版本，与精确一致；铰链族合计 239 行 / 64,418 件 / 29 NG</td></tr>
        <tr><td class="rc-mono"><span class="rc-code">6106103</span></td><td>物料编码 contains</td><td>6 行（左右各 3）</td><td class="rc-num rc-bad">0 行</td><td><span class="rc-chip rc-red">断点仍在</span> 6106102 / 6106104 子串同样 0 行</td></tr>
        <tr><td class="rc-mono"><span class="rc-code">Q1840820F62SM</span></td><td>物料编码 精确</td><td>2 行（1618 / 1619）</td><td class="rc-num rc-bad">0 行</td><td><span class="rc-chip rc-green">BOM 精确命中</span> 用量 1+2=3 颗/车（冷却模块进水管18 / 三通阀2）；限位器 BOM 功能位为 Q1840820F71S → 料号—功能位待核对；台账 Q184 0 条</td></tr>
        <tr><td class="rc-mono"><span class="rc-code">Q1840820</span></td><td>物料编码 contains（仅背景）</td><td>52 行 / 6 个料号</td><td class="rc-num rc-bad">0 行</td><td>同族背景：F61 / F62 / F62SM / F71 / F71S / TF61；不再作为本报告锚点</td></tr>
        <tr><td>螺栓 / 锁紧 / 法兰 / 标准件</td><td>物料名称 contains</td><td>—</td><td class="rc-num rc-bad">0 行</td><td>台账 347 个物料编码中无任何紧固件类物料 → <b>覆盖问题，不是匹配问题</b></td></tr>
        <tr><td class="rc-mono"><span class="rc-code">261C0000</span></td><td>批次号 contains</td><td>—</td><td class="rc-num">80 行 / 9,484×2 套 / NG 26</td><td>与精确一致（无复合写法）；全期 NG = 2026-02-11 1 件 + 2026-08-10 25 件</td></tr>
        <tr><td class="rc-mono"><span class="rc-code">261C</span></td><td>批次号 contains</td><td>—</td><td class="rc-num">83 行</td><td>多命中 3 行 6104130X8V0100（其他零件），不纳入本次穿透</td></tr>
      </tbody>
    </table>
  </div>

  </div>
</section>
<section class="rc-sec" id="s2" :class="{ 'is-open': open.s2 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.s2 ? 'true' : 'false'" @click="toggle('s2')" @keydown.enter.prevent="toggle('s2')" @keydown.space.prevent="toggle('s2')">
    <div class="rc-sec-no">02 穿透链路</div>
    <h2>六层穿透链路：每一跳带什么键、落在哪张表、证据强度如何</h2>
    <p>从 L0 参数判异出发，逐层收敛到 L4 供应商月度指标；L5 二级/三级供应商在本批数据中无系统字段，只能以「待穿透清单 + 验证动作」呈现，不虚构。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.s2 ? 'true' : 'false'" @click.stop="toggle('s2')">{{ open.s2 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.s2">


  <div class="rc-ladder">
    <div class="rc-lv rc-l0">
      <div class="rc-lv-badge"><div class="rc-lv-dot">L0</div></div>
      <div class="rc-lv-body">
        <div class="rc-t"><b>监控告警 · JMES 拧紧记录</b><span class="rc-chip rc-red">事实</span></div>
        <div class="rc-d">按「扭矩 / 角度 实测值 vs 上下限」逐条判异；同时看同 VIN 多次记录（复拧）、连续同向偏移、Cpk 漂移。本次命中 <b>6 条超规 / 5 台车</b>，另有 <b>2 条规格 0/0</b> 无法判异。</div>
        <div class="rc-f"><span class="rc-fld">车身号</span><span class="rc-fld">VIN</span><span class="rc-fld">工位编号</span><span class="rc-fld">工艺描述</span><span class="rc-fld">JOB号</span><span class="rc-fld">批次号</span><span class="rc-fld">扭矩∈min/max/实测</span><span class="rc-fld">角度∈min/max/实测</span><span class="rc-fld">拧紧号</span></div>
      </div>
      <div class="rc-lv-side"><span class="rc-src">SOURCE / JMES 拧紧数据</span><span class="rc-chip rc-gray">6,801 行 · 2 工位</span></div>
    </div>
    <div class="rc-connector"><div class="rc-arrow"></div><div class="rc-key"><span>工位编号 + VIN + 拧紧号</span><em>定位到单台车、单把枪的一次拧紧循环</em></div><div></div></div>

    <div class="rc-lv rc-l1">
      <div class="rc-lv-badge"><div class="rc-lv-dot">L1</div></div>
      <div class="rc-lv-body">
        <div class="rc-t"><b>工序 / 设备 / 程序</b><span class="rc-chip rc-amber">推断</span><span class="rc-chip rc-gray">缺设备主数据</span></div>
        <div class="rc-d">用 <b>JOB号、批次号、拧紧号连续性</b> 还原现场事件：批次号仅取 11 / 12，且随生产顺序阶段性切换（限位器 59 次切换），判断为<b>拧紧程序/参数组号</b>而非物料批次；拧紧号相邻 + 同 VIN 多次记录 = 复拧/返修。设备编号、时间戳、程序版本在本批数据中缺失。</div>
        <div class="rc-f"><span class="rc-fld">拧紧号序列</span><span class="rc-fld">同 VIN 记录数</span><span class="rc-fld">JOB号=11</span><span class="rc-fld">程序组 11/12</span><span class="rc-fld">扭矩-角度形态</span></div>
      </div>
      <div class="rc-lv-side"><span class="rc-src">SOURCE / JMES + MES 设备台账</span><span class="rc-chip rc-amber">证据等级 B</span></div>
    </div>
    <div class="rc-connector"><div class="rc-arrow"></div><div class="rc-key"><span>工位编号 → 工艺对应零件号</span><em>按工艺描述匹配 BOM（见 01 节）</em></div><div></div></div>

    <div class="rc-lv rc-l2">
      <div class="rc-lv-badge"><div class="rc-lv-dot">L2</div></div>
      <div class="rc-lv-body">
        <div class="rc-t"><b>零件 / BOM 结构</b><span class="rc-chip rc-green">确证</span></div>
        <div class="rc-d">锁定 5 个零件号：限位器总成 + 标准件螺栓（工位 21L）；铰链锁紧螺栓 + 上/下铰链总成（工位 22L）。输出 BOM 层级、用量、使用车间、VPPS/FNA，明确「哪些件由 T1 总成供货、哪些是 T1 内部子件（T2 穿透入口）」。</div>
        <div class="rc-f"><span class="rc-fld">编号</span><span class="rc-fld">名称</span><span class="rc-fld">层级</span><span class="rc-fld">数量</span><span class="rc-fld">使用车间</span><span class="rc-fld">VPPS 55.01.05 / 55.01.11</span><span class="rc-fld">FNA</span></div>
      </div>
      <div class="rc-lv-side"><span class="rc-src">SOURCE / 左前车门 BOM 清单</span><span class="rc-chip rc-green">证据等级 A</span></div>
    </div>
    <div class="rc-connector"><div class="rc-arrow"></div><div class="rc-key"><span>物料编码</span><em>零件号 → 来料检验台账物料编码</em></div><div></div></div>

    <div class="rc-lv rc-l3">
      <div class="rc-lv-badge"><div class="rc-lv-dot">L3</div></div>
      <div class="rc-lv-body">
        <div class="rc-t"><b>来料批次 / 入厂检验</b><span class="rc-chip rc-green">确证</span><span class="rc-chip rc-amber">批次粒度粗</span></div>
        <div class="rc-d">按<b>子串</b>回查台账：铰链族（6106100* + 6106300*）<b>239 条 / 64,418 件 / 29 NG</b>，限位器族（6109100*）<b>132 条 / 12,821 件 / 1 NG</b>；螺栓族 6106103 / Q184 子串<b>仍 0 条</b>。批次 261C0000 子串命中 <b>80 条</b>（与精确一致，无复合写法），2026-08-10 两报告合计 <b>25/480 件不合格</b>、全期 26 NG；但 <b>261C0000 横跨 2026-02-11 ~ 2026-12-09、9,484×2 套</b>，批次号粒度过粗。</div>
        <div class="rc-f"><span class="rc-fld">报告编号</span><span class="rc-fld">批次号</span><span class="rc-fld">到货数量</span><span class="rc-fld">合格数</span><span class="rc-fld">不良数</span><span class="rc-fld">抽样方案</span><span class="rc-fld">检验员</span><span class="rc-fld">报检日期</span><span class="rc-fld">收货地点</span></div>
      </div>
      <div class="rc-lv-side"><span class="rc-src">SOURCE / 检验完成台账</span><span class="rc-chip rc-green">证据等级 A-</span></div>
    </div>
    <div class="rc-connector"><div class="rc-arrow"></div><div class="rc-key"><span>供应商编码 HW0035 / HW0129</span><em>台账供应商 → 月度指标供应商简称</em></div><div></div></div>

    <div class="rc-lv rc-l4">
      <div class="rc-lv-badge"><div class="rc-lv-dot">L4</div></div>
      <div class="rc-lv-body">
        <div class="rc-t"><b>一级供应商（T1）· 厂级质量画像</b><span class="rc-chip rc-green">确证</span><span class="rc-chip rc-amber">厂级非物料级</span></div>
        <div class="rc-d"><b>安徽爱德夏：</b>PPM 2026-08 = 5,454 → 2026-09 = 21,927（18 个月峰值），单件合格率 97.6%，批次合格率 91.1% / 94.7%，与台账 8 月 NG 时间吻合。<br><b>斯泰必鲁斯：</b>2026-01~11 单件/批次几乎全 100%，2026-12 骤降至 <b>94.8% / 88.9%</b>（PPM 仍为 0）——信号真实但属厂级，含该供应商全部物料，需按物料级展开后才能归因。</div>
        <div class="rc-f"><span class="rc-fld">供应商简称</span><span class="rc-fld">指标日期</span><span class="rc-fld">单件合格率</span><span class="rc-fld">批次合格率</span><span class="rc-fld">PPM 值</span></div>
      </div>
      <div class="rc-lv-side"><span class="rc-src">SOURCE / 3 张月度指标导出</span><span class="rc-chip rc-green">证据等级 B+</span></div>
    </div>
    <div class="rc-connector"><div class="rc-arrow"></div><div class="rc-key"><span>供应商 BOM 拆解 + 采购件清单</span><em>本批数据无 T2 字段 → 只能给待穿透清单</em></div><div></div></div>

    <div class="rc-lv rc-l5">
      <div class="rc-lv-badge"><div class="rc-lv-dot">L5</div></div>
      <div class="rc-lv-body">
        <div class="rc-t"><b>二级 / 三级供应商（T2 / T3）</b><span class="rc-chip rc-amber">缺口 · 待穿透</span></div>
        <div class="rc-d">按 T1 总成拆解：页片冲压、销轴、衬套、螺纹孔加工、热处理、表面涂覆、钢材炉号；限位器内部弹簧/壳体/臂与紧固件。需通过 8D、材质证明、过程能力报告、螺纹通止规与摩擦系数试验补齐（详见 06 节清单）。</div>
        <div class="rc-f"><span class="rc-fld">材质证明 / 炉号</span><span class="rc-fld">热处理硬度</span><span class="rc-fld">螺纹通止规</span><span class="rc-fld">同轴度</span><span class="rc-fld">摩擦系数</span><span class="rc-fld">过程能力 Cpk</span></div>
      </div>
      <div class="rc-lv-side"><span class="rc-src">SOURCE / 8D · 供应商质量门户</span><span class="rc-chip rc-amber">0% 系统数据</span></div>
    </div>
  </div>

  <h3 class="rc-sub">穿透判据：先看「扭矩—角度形态」，再决定先打哪一层</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>异常形态（本次实测）</th><th>物理机理</th><th>首查层级</th><th>责任倾向</th><th>对应记录</th></tr></thead>
      <tbody>
        <tr><td><b>扭矩 ↓↓ + 角度 ≈ 0°</b></td><td>未咬合 / 空转 / 批头打滑 / 漏装 / 返修退拧</td><td>L1 设备 · 防错 · 复拧</td><td>总装工艺 / 设备</td><td class="rc-mono">7.61 N·m / 0° · 5.15 N·m / 0°<br>12.4 N·m / 2°</td></tr>
        <tr><td><b>扭矩 ↓ + 角度正常</b></td><td>摩擦系数低 / 螺纹滑牙 / 螺栓强度不足</td><td>L2/L3 螺栓 · T1</td><td>紧固件 T1（需螺栓批次）</td><td class="rc-mono">10.75 N·m / 7° · 11.83 N·m / 23°</td></tr>
        <tr><td><b>扭矩正常 + 角度 ↓</b></td><td>贴合面浮高 / 异物 / 支架变形</td><td>L2 限位器 / 车身支架</td><td>T1 限位器 或 焊装件</td><td class="rc-mono">27.21 N·m / 15°（下限 17°）</td></tr>
        <tr><td><b>扭矩 ↑ + 角度 ↑</b></td><td>退拧后复紧，螺纹摩擦上升</td><td>L1 返修事件</td><td>制造（非供应商）</td><td class="rc-mono">复拧 26.97 ~ 31.53 N·m</td></tr>
        <tr><td><b>扭矩 ↑ + 角度 ↓</b></td><td>螺纹孔堵塞 / 涂装残漆 / 错牙</td><td>L2/L3 铰链总成（涂装后）</td><td>T1 铰链</td><td class="rc-mono">本批 4,526 条中未命中</td></tr>
      </tbody>
    </table>
  </div>
  <div class="rc-callout"><b>核心判断：</b>JMES 超规不能直接等于「供应商来料不良」。本次 6 条超规里，<b>全部</b>在同一 VIN 的 1–2 个拧紧号内紧跟一次合格复拧；先按形态区分「复拧/退拧事件」「首拧未建立」「贴合异常」，才能避免把总装返修误判成 T1/T2 责任。</div>

  </div>
</section>
<section class="rc-sec" id="s3" :class="{ 'is-open': open.s3 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.s3 ? 'true' : 'false'" @click="toggle('s3')" @keydown.enter.prevent="toggle('s3')" @keydown.space.prevent="toggle('s3')">
    <div class="rc-sec-no">03 参数画像</div>
    <h2>参数层画像：6 条超规、13 台复拧、2 条漏判</h2>
    <p>所有数值由 拧紧JMES数据.xlsx 原始 6,801 行直接计算；扭矩单位 N·m，角度单位 °。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.s3 ? 'true' : 'false'" @click.stop="toggle('s3')">{{ open.s3 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.s3">


  <div class="rc-grid2">
    <div class="rc-panel"><svg viewBox="0 0 560 236" class="rc-chart" role="img" aria-label="SCR_FL_21L_002 · 左前门限位器扭矩分布"><text x="52" y="20" class="rc-ct">SCR_FL_21L_002 · 左前门限位器扭矩分布</text><text x="52" y="34" class="rc-cs">n=2,275 ｜ 均值 28.10 ｜ σ 0.90 ｜ 异常 4 条：7.61 / 10.75 / 11.83 N·m + 1 条角度 15°</text><rect x="402.1" y="40" width="141.9" height="146" fill="rgba(47,212,138,0.07)"/><line x1="402.1" y1="40" x2="402.1" y2="186" stroke="#2fd48a" stroke-dasharray="3 3" stroke-width="1" opacity="0.7"/><text x="473.0" y="52" text-anchor="middle" class="rc-cband">下限 24.5 · 上限 45 N·m</text><line x1="52" y1="186.0" x2="544" y2="186.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="190.0" text-anchor="end" class="rc-cl">0</text><line x1="52" y1="149.5" x2="544" y2="149.5" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="153.5" text-anchor="end" class="rc-cl">200</text><line x1="52" y1="113.0" x2="544" y2="113.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="117.0" text-anchor="end" class="rc-cl">400</text><line x1="52" y1="76.5" x2="544" y2="76.5" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="80.5" text-anchor="end" class="rc-cl">600</text><line x1="52" y1="40.0" x2="544" y2="40.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="44.0" text-anchor="end" class="rc-cl">800</text><line x1="52" y1="186" x2="544" y2="186" stroke="#64748b" stroke-width="1"/><rect x="75.9" y="184.5" width="9" height="1.5" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="142.1" y="184.5" width="9" height="1.5" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="161.0" y="184.5" width="9" height="1.5" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="426.0" y="184.5" width="9" height="1.5" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="435.4" y="182.2" width="9" height="3.8" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="444.9" y="160.8" width="9" height="25.2" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="454.3" y="104.6" width="9" height="81.4" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="463.8" y="42.6" width="9" height="143.4" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="473.3" y="84.7" width="9" height="101.3" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="482.7" y="142.2" width="9" height="43.8" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="492.2" y="174.3" width="9" height="11.7" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="501.7" y="183.4" width="9" height="2.6" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="511.1" y="184.5" width="9" height="1.5" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="520.6" y="184.5" width="9" height="1.5" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="530.0" y="184.5" width="9" height="1.5" rx="1.5" fill="#3b82f6" opacity="0.9"/><rect x="78.0" y="180.0" width="9" height="6" rx="1.5" fill="#ff5a5f"/><text x="82.5" y="175.0" text-anchor="middle" class="rc-co">7.61</text><rect x="137.4" y="180.0" width="9" height="6" rx="1.5" fill="#ff5a5f"/><text x="141.9" y="175.0" text-anchor="middle" class="rc-co">10.75</text><rect x="157.8" y="180.0" width="9" height="6" rx="1.5" fill="#ff5a5f"/><text x="162.3" y="175.0" text-anchor="middle" class="rc-co">11.83</text><text x="52.0" y="202.0" text-anchor="middle" class="rc-cl">6</text><text x="127.7" y="202.0" text-anchor="middle" class="rc-cl">10</text><text x="203.4" y="202.0" text-anchor="middle" class="rc-cl">14</text><text x="279.1" y="202.0" text-anchor="middle" class="rc-cl">18</text><text x="354.8" y="202.0" text-anchor="middle" class="rc-cl">22</text><text x="430.5" y="202.0" text-anchor="middle" class="rc-cl">26</text><text x="506.2" y="202.0" text-anchor="middle" class="rc-cl">30</text><text x="544" y="228" text-anchor="end" class="rc-cl">扭矩 N·m · 异常点以红色标注</text></svg></div>
    <div class="rc-panel"><svg viewBox="0 0 560 236" class="rc-chart" role="img" aria-label="SCR_FL_22L_002 · 左前门铰链锁紧螺栓扭矩分布"><text x="52" y="20" class="rc-ct">SCR_FL_22L_002 · 左前门铰链锁紧螺栓扭矩分布</text><text x="52" y="34" class="rc-cs">n=4,526 ｜ 均值 23.54 ｜ σ 0.48 ｜ 异常 2 条：12.4 / 5.15 N·m，角度 2° / 0°</text><rect x="380.0" y="40" width="123.0" height="146" fill="rgba(47,212,138,0.07)"/><line x1="380.0" y1="40" x2="380.0" y2="186" stroke="#2fd48a" stroke-dasharray="3 3" stroke-width="1" opacity="0.7"/><line x1="503.0" y1="40" x2="503.0" y2="186" stroke="#2fd48a" stroke-dasharray="3 3" stroke-width="1" opacity="0.7"/><text x="441.5" y="52" text-anchor="middle" class="rc-cband">规格 20 – 26 N·m</text><line x1="52" y1="186.0" x2="544" y2="186.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="190.0" text-anchor="end" class="rc-cl">0</text><line x1="52" y1="149.5" x2="544" y2="149.5" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="153.5" text-anchor="end" class="rc-cl">500</text><line x1="52" y1="113.0" x2="544" y2="113.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="117.0" text-anchor="end" class="rc-cl">1000</text><line x1="52" y1="76.5" x2="544" y2="76.5" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="80.5" text-anchor="end" class="rc-cl">1500</text><line x1="52" y1="40.0" x2="544" y2="40.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="44.0" text-anchor="end" class="rc-cl">2000</text><line x1="52" y1="186" x2="544" y2="186" stroke="#64748b" stroke-width="1"/><rect x="437.0" y="82.6" width="9" height="103.4" rx="1.5" fill="#22d3ee" opacity="0.9"/><rect x="447.2" y="97.7" width="9" height="88.3" rx="1.5" fill="#22d3ee" opacity="0.9"/><rect x="457.5" y="47.4" width="9" height="138.6" rx="1.5" fill="#22d3ee" opacity="0.9"/><rect x="71.1" y="180.0" width="9" height="6" rx="1.5" fill="#ff5a5f"/><text x="75.6" y="175.0" text-anchor="middle" class="rc-co">5.15</text><rect x="219.7" y="180.0" width="9" height="6" rx="1.5" fill="#ff5a5f"/><text x="224.2" y="175.0" text-anchor="middle" class="rc-co">12.4</text><text x="52.0" y="202.0" text-anchor="middle" class="rc-cl">4</text><text x="134.0" y="202.0" text-anchor="middle" class="rc-cl">8</text><text x="216.0" y="202.0" text-anchor="middle" class="rc-cl">12</text><text x="298.0" y="202.0" text-anchor="middle" class="rc-cl">16</text><text x="380.0" y="202.0" text-anchor="middle" class="rc-cl">20</text><text x="462.0" y="202.0" text-anchor="middle" class="rc-cl">24</text><text x="544.0" y="202.0" text-anchor="middle" class="rc-cl">28</text><text x="544" y="228" text-anchor="end" class="rc-cl">扭矩 N·m · 异常点以红色标注</text></svg></div>
  </div>

  <h3 class="rc-sub">过程能力与正常基线</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>工位 · 控制方式</th><th>扭矩均值 / σ</th><th>扭矩规格</th><th>Cpk（下限 / 上限）</th><th>角度均值 / 范围</th><th>正常态特征</th></tr></thead>
      <tbody>
        <tr>
          <td><b>SCR_FL_21L_002</b> 限位器<br><span class="rc-dim">角度控制法：转角 20° 定扭，扭矩为监控量</span></td>
          <td class="rc-num">28.10 / 0.90<br><span class="rc-dim">剔除异常后 σ=0.62</span></td>
          <td class="rc-num">24.5 – 45</td>
          <td class="rc-num">1.33 / 6.24<br><span class="rc-dim">正常态 1.95 / 9.11</span></td>
          <td class="rc-num">20.0° / 17–23°<br><span class="rc-dim">2,249/2,275 条 = 20°</span></td>
          <td>扭矩高度集中 27–29；角度几乎恒为 20°</td>
        </tr>
        <tr>
          <td><b>SCR_FL_22L_002</b> 铰链锁紧螺栓<br><span class="rc-dim">扭矩控制法：23.5 N·m 定扭，角度为监控量</span></td>
          <td class="rc-num">23.54 / 0.48<br><span class="rc-dim">剔除异常后 σ=0.36</span></td>
          <td class="rc-num">20 – 26</td>
          <td class="rc-num">2.46 / <span class="rc-warn">1.71</span><br><span class="rc-dim">正常态 3.31 / 2.29</span></td>
          <td class="rc-num">73.8° / 正常 38–119°<br><span class="rc-dim">σ=12.7°</span></td>
          <td>在上限一侧堆积（23–24 N·m 占 99.96%），上限为能力短板</td>
        </tr>
      </tbody>
    </table>
  </div>
  <p class="rc-note"><b>解读：</b>两条过程在正常态下能力充足（Cpk 均 &gt; 1.33）；铰链扭矩 Cpk 上限 1.71 是唯一低于 2 的指标，均值 23.54 距上限 26 仅 2.46 N·m，若来料摩擦系数上升或复拧，容易先撞上限。限位器均值为 28.10，而异常样本 7.61–11.83 偏离 &gt; 5σ，属「事件型」而非「漂移型」异常。</p>

  <h3 class="rc-sub">超规记录明细（6 条 / 5 台车）</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>车身号 / VIN</th><th>工位</th><th>规格（扭矩/角度）</th><th>实测</th><th>偏离</th><th>拧紧号</th><th>紧随复拧记录</th><th>形态判定</th></tr></thead>
      <tbody>
        <tr><td class="rc-mono">JTV0012714<br><span class="rc-dim">LJ1H6B3U4TH104889</span></td><td class="rc-mono">21L_002</td><td class="rc-mono"><span class="rc-bad">0 / 0</span> · 20–300</td><td class="rc-num rc-bad">10.75 N·m / 7°</td><td>扭矩 -62%<br>规格缺失</td><td class="rc-num">53697</td><td class="rc-mono rc-ok">53698 → 28.68 / 20°</td><td><span class="rc-chip rc-red">首拧未建立</span><br><span class="rc-chip rc-amber">规格 0/0 漏判</span></td></tr>
        <tr><td class="rc-mono">JTV0012841<br><span class="rc-dim">LJ1H6B3U5TH105016</span></td><td class="rc-mono">22L_002</td><td class="rc-mono">20–26 · 10–250</td><td class="rc-num rc-bad">12.4 N·m / 2°<br>5.15 N·m / 0°</td><td>扭矩 -47% / -78%<br>角度 ≈ 0</td><td class="rc-num">100766<br>100767</td><td class="rc-mono rc-ok">100769 → 23.87 / 61°</td><td><span class="rc-chip rc-red">连续双次未建立</span><br><span class="rc-chip rc-amber">返修复拧</span></td></tr>
        <tr><td class="rc-mono">JTV0012948<br><span class="rc-dim">LJ1H6B3U6TH105123</span></td><td class="rc-mono">21L_002</td><td class="rc-mono">24.5–45 · <span class="rc-bad">0 / 0</span></td><td class="rc-num rc-bad">7.61 N·m / 0°</td><td>扭矩 -73%<br>角度规格缺失</td><td class="rc-num">53932</td><td class="rc-mono rc-ok">53934 → 28.45 / 20°</td><td><span class="rc-chip rc-red">空转/未咬合</span><br><span class="rc-chip rc-amber">角度规格 0/0</span></td></tr>
        <tr><td class="rc-mono">JTV0013109<br><span class="rc-dim">LJ1H6B3U8TH105284</span></td><td class="rc-mono">21L_002</td><td class="rc-mono">24.5–45 · 17–23</td><td class="rc-num rc-bad">27.21 N·m / 15°</td><td>角度 -2°<br>低于下限</td><td class="rc-num">54147</td><td class="rc-mono rc-ok">54149 → 28.47 / 20°</td><td><span class="rc-chip rc-amber">贴合异常</span></td></tr>
        <tr><td class="rc-mono">JTV0014675<br><span class="rc-dim">LJ1H6B3U7TH106605</span></td><td class="rc-mono">21L_002</td><td class="rc-mono"><span class="rc-bad">0 / 0</span> · 20–300</td><td class="rc-num rc-bad">11.83 N·m / 23°</td><td>扭矩 -58%<br>规格缺失</td><td class="rc-num">56223</td><td class="rc-mono rc-ok">56224 → 26.97 / 20°</td><td><span class="rc-chip rc-red">首拧未建立</span><br><span class="rc-chip rc-amber">规格 0/0 漏判</span></td></tr>
      </tbody>
    </table>
  </div>

  <h3 class="rc-sub">复拧事件全景：13 台限位器二次拧紧，首拧 NG 的 4 台全部「复拧合格」</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>#</th><th>车身号</th><th>程序组</th><th>首拧 扭矩 / 角度</th><th>首拧判定</th><th>复拧 扭矩 / 角度</th><th>拧紧号</th></tr></thead>
      <tbody>
        <tr><td class="rc-num">1</td><td class="rc-mono">JTV0012708</td><td class="rc-num">12</td><td class="rc-num">27.59 / 17°</td><td><span class="rc-chip rc-amber">角度触下限(17°)</span></td><td class="rc-num">29.34 / 20°</td><td class="rc-mono rc-dim">53691 → 53693</td></tr>
        <tr><td class="rc-num">2</td><td class="rc-mono">JTV0012714</td><td class="rc-num">12</td><td class="rc-num rc-bad">10.75 / 7°</td><td><span class="rc-chip rc-red">超规 · 规格 0/0</span></td><td class="rc-num">28.68 / 20°</td><td class="rc-mono rc-dim">53697 → 53698</td></tr>
        <tr><td class="rc-num">3</td><td class="rc-mono">JTV0012757</td><td class="rc-num">12</td><td class="rc-num">27.77 / 20°</td><td><span class="rc-chip rc-gray">合格</span></td><td class="rc-num">30.39 / 20°</td><td class="rc-mono rc-dim">53798 → 53800</td></tr>
        <tr><td class="rc-num">4</td><td class="rc-mono">JTV0012914</td><td class="rc-num">12</td><td class="rc-num">27.59 / 20°</td><td><span class="rc-chip rc-gray">合格</span></td><td class="rc-num">27.33 / 20°</td><td class="rc-mono rc-dim">53894 → 53896</td></tr>
        <tr><td class="rc-num">5</td><td class="rc-mono">JTV0012917</td><td class="rc-num">12</td><td class="rc-num">28.56 / 20°</td><td><span class="rc-chip rc-gray">合格</span></td><td class="rc-num">30.44 / 20°</td><td class="rc-mono rc-dim">53898 → 53900</td></tr>
        <tr><td class="rc-num">6</td><td class="rc-mono">JTV0012924</td><td class="rc-num">12</td><td class="rc-num">28.21 / 20°</td><td><span class="rc-chip rc-gray">合格</span></td><td class="rc-num">31.53 / 20°</td><td class="rc-mono rc-dim">53915 → 53917</td></tr>
        <tr><td class="rc-num">7</td><td class="rc-mono">JTV0012948</td><td class="rc-num">12</td><td class="rc-num rc-bad">7.61 / 0°</td><td><span class="rc-chip rc-red">超规 · 空转</span></td><td class="rc-num">28.45 / 20°</td><td class="rc-mono rc-dim">53932 → 53934</td></tr>
        <tr><td class="rc-num">8</td><td class="rc-mono">JTV0013034</td><td class="rc-num">12</td><td class="rc-num">27.85 / 20°</td><td><span class="rc-chip rc-gray">合格</span></td><td class="rc-num">29.89 / 20°</td><td class="rc-mono rc-dim">54025 → 54027</td></tr>
        <tr><td class="rc-num">9</td><td class="rc-mono">JTV0013109</td><td class="rc-num">12</td><td class="rc-num rc-bad">27.21 / 15°</td><td><span class="rc-chip rc-red">超规 · 角度低</span></td><td class="rc-num">28.47 / 20°</td><td class="rc-mono rc-dim">54147 → 54149</td></tr>
        <tr><td class="rc-num">10</td><td class="rc-mono">JTV0013735</td><td class="rc-num">12</td><td class="rc-num">28.03 / 17°</td><td><span class="rc-chip rc-amber">角度触下限(17°)</span></td><td class="rc-num">31.46 / 20°</td><td class="rc-mono rc-dim">55067 → 55069</td></tr>
        <tr><td class="rc-num">11</td><td class="rc-mono">JTV0014124</td><td class="rc-num">12</td><td class="rc-num">27.43 / 17°</td><td><span class="rc-chip rc-amber">角度触下限(17°)</span></td><td class="rc-num">28.76 / 20°</td><td class="rc-mono rc-dim">55361 → 55363</td></tr>
        <tr><td class="rc-num">12</td><td class="rc-mono">JTV0014407</td><td class="rc-num">12</td><td class="rc-num">28.25 / 20°</td><td><span class="rc-chip rc-gray">合格</span></td><td class="rc-num">30.77 / 20°</td><td class="rc-mono rc-dim">55821 → 55823</td></tr>
        <tr><td class="rc-num">13</td><td class="rc-mono">JTV0014675</td><td class="rc-num">11</td><td class="rc-num rc-bad">11.83 / 23°</td><td><span class="rc-chip rc-red">超规 · 规格 0/0</span></td><td class="rc-num">26.97 / 20°</td><td class="rc-mono rc-dim">56223 → 56224</td></tr>
      </tbody>
    </table>
  </div>
  <p class="rc-note"><b>看点：</b>① 13 台复拧中 9 台首拧本身合格仍被二次拧紧，复拧扭矩普遍高于首拧（最高 31.53 N·m），符合「退拧后复紧、摩擦上升」特征；② 3 台首拧角度压在 17° 下限、1 台 15° 超下限，说明贴合/旋入阶段本就不稳；③ 3 条记录规格为 0/0（扭矩 2 条、角度 1 条），按现行判异逻辑直接「不报警」，属规则漏判而非数据噪声。</p>

  </div>
</section>
<section class="rc-sec" id="s4" :class="{ 'is-open': open.s4 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.s4 ? 'true' : 'false'" @click="toggle('s4')" @keydown.enter.prevent="toggle('s4')" @keydown.space.prevent="toggle('s4')">
    <div class="rc-sec-no">04 穿透证据</div>
    <h2>逐层证据链：哪些已确证、哪些只是推断、哪些是缺口</h2>
    <p>证据等级：A = 源表直接可核对；B = 由字段/时序推断；C = 无数据仅假设。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.s4 ? 'true' : 'false'" @click.stop="toggle('s4')">{{ open.s4 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.s4">

  <div class="rc-tw">
    <table>
      <thead><tr><th>层级</th><th>穿透对象</th><th>本批数据实证</th><th>等级</th><th>结论指向</th></tr></thead>
      <tbody>
        <tr><td class="rc-mono">L0 参数</td><td>JMES 拧紧记录</td><td>6 条超规（限位器 4 / 铰链 2），5 台 VIN；全部紧跟 1 次合格复拧；Cpk 正常态 &gt; 1.7</td><td><span class="rc-chip rc-green">A 确证</span></td><td>事件型失效，不是过程漂移</td></tr>
        <tr><td class="rc-mono">L1 设备/程序</td><td>拧紧枪 / 程序组 / 复拧</td><td>JOB 11；限位器程序组 12（早段 1,584 条）→ 11（后段 691 条），59 次切换；铰链全为 11；复拧拧紧号 +1~+2</td><td><span class="rc-chip rc-amber">B 推断</span></td><td>复拧/返修事件；缺设备编号与时间戳，无法闭合到单把枪</td></tr>
        <tr><td class="rc-mono">L2 零件/BOM</td><td>5 个零件号</td><td>6109100X8V010A（L1·总装）、6106100X8V0100 / 6106300X8V0100（L3·焊装）、6106103X8W0100（L1·2 件·总装）；Q1840820F62SM 在 BOM <b>精确命中 2 行</b>（1618 / 1619，冷却模块 30.01.01，3 颗/车）；BOM 限位器功能位为 Q1840820F71S（L1·2 件·总装）</td><td><span class="rc-chip rc-green">A 确证</span></td><td>零件—工序映射成立；Q184 料号—功能位存在差异待核对，6106103 台账仍断点</td></tr>
        <tr><td class="rc-mono">L3 来料批次</td><td>261C0000 / 限位器 49 批</td><td>爱德夏 261C0000：上铰链 8/240（3.3%）、下铰链 17/240（7.1%），合计 25/480 = 5.2%（2026-08-10）；子串族：铰链 239 条 29 NG、限位器 132 条 1 NG；螺栓 6106103 / Q184 仍 0 条</td><td><span class="rc-chip rc-green">A- 确证</span></td><td>T1 批次存在质量波动，但与异常 VIN 无法绑定；紧固件无台账</td></tr>
        <tr><td class="rc-mono">L4 T1 供应商</td><td>安徽爱德夏 HW0035<br>斯泰必鲁斯 HW0129</td><td>爱德夏 PPM 2026-08 5,454 → 2026-09 21,927；单件 97.6%；批次 91.1% / 94.7%。斯泰必鲁斯 2026-12 单件 94.8%、批次 88.9%，PPM 0</td><td><span class="rc-chip rc-green">B+ 确证</span></td><td>两家 T1 均有月度级风险信号，需按物料级展开归因</td></tr>
        <tr><td class="rc-mono">L5 T2/T3</td><td>页片/销轴/螺纹孔/涂覆/钢材</td><td>本批 4 份文件均无 T2 字段；台账仅到 T1 供应商编码</td><td><span class="rc-chip rc-amber">C 缺口</span></td><td>只能给待穿透清单与验证动作，不虚构责任方</td></tr>
      </tbody>
    </table>
  </div>

  <div class="rc-grid2" style="margin-top:18px">
    <div class="rc-panel"><svg viewBox="0 0 560 232" class="rc-chart" role="img" aria-label="安徽爱德夏（T1）· 月度 PPM 趋势"><text x="52" y="20" class="rc-ct">安徽爱德夏（T1）· 月度 PPM 趋势</text><text x="52" y="34" class="rc-cs">2025-07 ~ 2026-12 ｜ 2026-08=5,454 → 2026-09=21,927，为近 18 个月峰值</text><line x1="52" y1="186.0" x2="546" y2="186.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="190.0" text-anchor="end" class="rc-cl">0</text><line x1="52" y1="150.0" x2="546" y2="150.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="154.0" text-anchor="end" class="rc-cl">6000</text><line x1="52" y1="114.0" x2="546" y2="114.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="118.0" text-anchor="end" class="rc-cl">12000</text><line x1="52" y1="78.0" x2="546" y2="78.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="82.0" text-anchor="end" class="rc-cl">18000</text><line x1="52" y1="42.0" x2="546" y2="42.0" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="44" y="46.0" text-anchor="end" class="rc-cl">24000</text><line x1="52" y1="186" x2="546" y2="186" stroke="#64748b" stroke-width="1"/><rect x="58.0" y="67.2" width="15.4" height="118.8" rx="2" fill="#2fd48a" opacity="0.92"/><text x="65.7" y="201.0" text-anchor="middle" class="rc-cl">25-07</text><rect x="85.5" y="156.7" width="15.4" height="29.3" rx="2" fill="#2fd48a" opacity="0.92"/><rect x="112.9" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><text x="120.6" y="201.0" text-anchor="middle" class="rc-cl">25-09</text><rect x="140.4" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><rect x="167.8" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><text x="175.5" y="201.0" text-anchor="middle" class="rc-cl">25-11</text><rect x="195.3" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><rect x="222.7" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><text x="230.4" y="201.0" text-anchor="middle" class="rc-cl">26-01</text><rect x="250.1" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><rect x="277.6" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><text x="285.3" y="201.0" text-anchor="middle" class="rc-cl">26-03</text><rect x="305.0" y="178.5" width="15.4" height="7.5" rx="2" fill="#2fd48a" opacity="0.92"/><rect x="332.5" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><text x="340.2" y="201.0" text-anchor="middle" class="rc-cl">26-05</text><rect x="359.9" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><rect x="387.4" y="184.3" width="15.4" height="1.7" rx="2" fill="#2fd48a" opacity="0.92"/><text x="395.1" y="201.0" text-anchor="middle" class="rc-cl">26-07</text><rect x="414.8" y="153.3" width="15.4" height="32.7" rx="2" fill="#ff5a5f" opacity="0.92"/><text x="422.5" y="148.3" text-anchor="middle" class="rc-co">5454</text><rect x="442.3" y="54.4" width="15.4" height="131.6" rx="2" fill="#ff5a5f" opacity="0.92"/><text x="449.9" y="49.4" text-anchor="middle" class="rc-co">21927</text><text x="449.9" y="201.0" text-anchor="middle" class="rc-cl">26-09</text><rect x="469.7" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><rect x="497.1" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><text x="504.8" y="201.0" text-anchor="middle" class="rc-cl">26-11</text><rect x="524.6" y="184.5" width="15.4" height="1.5" rx="2" fill="#2fd48a" opacity="0.92"/><text x="546" y="224" text-anchor="end" class="rc-cl">PPM（个）</text></svg></div>
    <div class="rc-panel"><svg viewBox="0 0 560 232" class="rc-chart" role="img" aria-label="斯泰必鲁斯（T1）· 月度检验合格率"><text x="46" y="20" class="rc-ct">斯泰必鲁斯（T1）· 月度检验合格率</text><text x="46" y="34" class="rc-cs">2026-12 单件 94.8%（-5.2pt）、批次 88.9%（-11.1pt），同步跌破 95%/90%</text><line x1="46" y1="177.6" x2="544" y2="177.6" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="38" y="181.6" text-anchor="end" class="rc-cl">85%</text><line x1="46" y1="135.9" x2="544" y2="135.9" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="38" y="139.9" text-anchor="end" class="rc-cl">90%</text><line x1="46" y1="94.1" x2="544" y2="94.1" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="38" y="98.1" text-anchor="end" class="rc-cl">95%</text><line x1="46" y1="52.4" x2="544" y2="52.4" stroke="rgba(148,163,184,0.14)" stroke-width="1"/><text x="38" y="56.4" text-anchor="end" class="rc-cl">100%</text><text x="46.0" y="202.0" text-anchor="middle" class="rc-cl">26-01</text><text x="136.5" y="202.0" text-anchor="middle" class="rc-cl">26-03</text><text x="227.1" y="202.0" text-anchor="middle" class="rc-cl">26-05</text><text x="317.6" y="202.0" text-anchor="middle" class="rc-cl">26-07</text><text x="408.2" y="202.0" text-anchor="middle" class="rc-cl">26-09</text><text x="498.7" y="202.0" text-anchor="middle" class="rc-cl">26-11</text><path d="M46.0,52.4 L91.3,52.4 L136.5,52.4 L181.8,52.4 L227.1,53.2 L272.4,52.4 L317.6,52.4 L362.9,52.4 L408.2,52.4 L453.5,52.4 L498.7,52.4 L544.0,95.8" fill="none" stroke="#ffb020" stroke-width="2.2" stroke-linejoin="round"/><circle cx="46.0" cy="52.4" r="2.2" fill="#ffb020"/><circle cx="91.3" cy="52.4" r="2.2" fill="#ffb020"/><circle cx="136.5" cy="52.4" r="2.2" fill="#ffb020"/><circle cx="181.8" cy="52.4" r="2.2" fill="#ffb020"/><circle cx="227.1" cy="53.2" r="2.2" fill="#ffb020"/><circle cx="272.4" cy="52.4" r="2.2" fill="#ffb020"/><circle cx="317.6" cy="52.4" r="2.2" fill="#ffb020"/><circle cx="362.9" cy="52.4" r="2.2" fill="#ffb020"/><circle cx="408.2" cy="52.4" r="2.2" fill="#ffb020"/><circle cx="453.5" cy="52.4" r="2.2" fill="#ffb020"/><circle cx="498.7" cy="52.4" r="2.2" fill="#ffb020"/><circle cx="544.0" cy="95.8" r="4" fill="#ffb020"/><text x="540.0" y="86.8" text-anchor="end" class="rc-co" fill="#ffb020">单件合格率 94.8%</text><path d="M46.0,52.4 L91.3,52.4 L136.5,52.4 L181.8,52.4 L227.1,83.3 L272.4,52.4 L317.6,52.4 L362.9,52.4 L408.2,52.4 L453.5,52.4 L498.7,52.4 L544.0,145.1" fill="none" stroke="#4c8dff" stroke-width="2.2" stroke-linejoin="round"/><circle cx="46.0" cy="52.4" r="2.2" fill="#4c8dff"/><circle cx="91.3" cy="52.4" r="2.2" fill="#4c8dff"/><circle cx="136.5" cy="52.4" r="2.2" fill="#4c8dff"/><circle cx="181.8" cy="52.4" r="2.2" fill="#4c8dff"/><circle cx="227.1" cy="83.3" r="2.2" fill="#4c8dff"/><circle cx="272.4" cy="52.4" r="2.2" fill="#4c8dff"/><circle cx="317.6" cy="52.4" r="2.2" fill="#4c8dff"/><circle cx="362.9" cy="52.4" r="2.2" fill="#4c8dff"/><circle cx="408.2" cy="52.4" r="2.2" fill="#4c8dff"/><circle cx="453.5" cy="52.4" r="2.2" fill="#4c8dff"/><circle cx="498.7" cy="52.4" r="2.2" fill="#4c8dff"/><circle cx="544.0" cy="145.1" r="4" fill="#4c8dff"/><text x="540.0" y="136.1" text-anchor="end" class="rc-co" fill="#4c8dff">批次合格率 88.9%</text><text x="544" y="224" text-anchor="end" class="rc-cl">斯泰必鲁斯（T1）· 2026-01 ~ 2026-12</text></svg></div>
  </div>
  <p class="rc-note"><b>交叉验证：</b>爱德夏 PPM 的 2026-08 / 09 峰值与台账 2026-08-10 的 25 件不合格在时间上同向，构成「来料检验 → 厂级 PPM」的双源印证；斯泰必鲁斯 2026-12 的指标下跌则与台账 2026-12 限位器 4 批 480 件全合格不一致，说明该下跌来自其<b>其他物料</b>，不能直接算到 6109100X8V010A 头上——这正是「厂级指标不能替代物料级穿透」的现成例子。</p>

  </div>
</section>
<section class="rc-sec" id="s5" :class="{ 'is-open': open.s5 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.s5 ? 'true' : 'false'" @click="toggle('s5')" @keydown.enter.prevent="toggle('s5')" @keydown.space.prevent="toggle('s5')">
    <div class="rc-sec-no">05 告警卡</div>
    <h2>分析结论卡：按示例结构输出的三条闭环结论</h2>
    <p>版式复刻「事件信息 → 根因描述（四维根因分析）→ 追溯分析 → 备注/结论 → 整改联动」；告警编号与工单号为演示编号。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.s5 ? 'true' : 'false'" @click.stop="toggle('s5')">{{ open.s5 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.s5">


  <!-- CARD 1 -->
  <article class="rc-alert">
    <div class="rc-ac-top">
      <div class="rc-light"><i></i>红灯</div>
      <div class="rc-ac-title">
        <b>左前门铰链锁紧螺栓 扭矩/角度连续双次超下限</b>
        <span>JTV0012841 · VIN LJ1H6B3U5TH105016 · 工位 SCR_FL_22L_002 · 拧紧号 100766 / 100767</span>
      </div>
      <div class="rc-ac-id">ALM-JMES-001 · TR-001</div>
    </div>
    <div class="rc-ac-grid">
      <div class="rc-ac-col">
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">◈</span>事件信息</div>
          <dl class="rc-kv">
            <dt>告警编号</dt><dd><b>ALM-JMES-001</b></dd>
            <dt>触发时间</dt><dd>数据快照 2026-12-10（JMES 无时间戳，按拧紧号 100766/100767 定位）</dd>
            <dt>监控点位</dt><dd><b>SCR_FL_22L_002</b>（固定铰链锁紧螺栓到车身·左）</dd>
            <dt>来源</dt><dd>JMES 拧紧记录判异 · 扭矩规格 20–26 N·m / 角度 10–250°</dd>
            <dt>当前状态</dt><dd><span class="rc-chip rc-red">待闭环</span></dd>
          </dl>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">◎</span>根因描述（四维根因分析）</div>
          <div class="rc-tags">
            <span class="rc-chip rc-blue">参数层置信度 100%</span>
            <span class="rc-chip rc-red">责任方 总装工艺（复拧/返修）· 设备</span>
            <span class="rc-chip rc-amber">并行风险 T1 安徽爱德夏 261C0000</span>
          </div>
          <p class="rc-rc-txt"><b>根因：</b>同一 VIN 的 4 条记录中，第 1 次 23.84 N·m / 73° 合格；随后连续两次仅 <b>12.4 N·m / 2°</b> 与 <b>5.15 N·m / 0°</b>（扭矩为下限的 62% / 26%，转角≈0），判定为<b>拧紧未建立</b>——批头未完全啮合/打滑，或车门调整后的退拧返修事件；第 4 次复拧 23.87 N·m / 61° 合格。属过程/复拧型失效，不是铰链本体尺寸型失效。</p>
          <p class="rc-rc-sub"><b>标注依据：</b>拧紧号相邻连续（100765 → 100766 → 100767 → 100769）+ 角度≈0 + 同 VIN 复拧成功；T1 同批次号 261C0000 于 2026-08-10 抽检不合格 25/480 件，为并行风险而非本次直接因果。</p>
        </div>
      </div>
      <div class="rc-ac-col">
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">⇄</span>追溯分析</div>
          <div class="rc-steps">
            <div class="rc-step rc-batch"><div class="rc-n">批</div><div class="rc-c">物料批次：<span class="rc-g">261C0000</span> / 26AD0000（<b>待 VIN—批次绑定确认</b>；JMES 无零件批次字段）<small>子串命中 80 条（无复合写法）· 全期 NG 26 件 · 跨 2026-02-11 ~ 2026-12-09 · 9,484×2 套</small></div></div>
            <div class="rc-step"><div class="rc-n">1</div><div class="rc-c">铰链锁紧螺栓 · 6106103X8W0100<small>BOM L1 · 用量 2 · 总装 · VPPS 55.01.11 · FNA 6106-A0003；台账 6106103 子串 0 条（紧固件未入台账）</small></div></div>
            <div class="rc-step"><div class="rc-n">2</div><div class="rc-c">一级供应商 <b>安徽爱德夏</b>（HW0035）<small>上铰链 6106100X8V0100 / 下铰链 6106300X8V0100（BOM L3 · 焊装）；子串族 239 条 / 64,418 件 / 29 NG</small></div></div>
            <div class="rc-step"><div class="rc-n">3</div><div class="rc-c">二级供应商 <span class="rc-chip rc-amber">待穿透</span> 页片冲压 / 销轴 / 螺纹孔加工<small>本批数据无 T2 字段，需 8D + BOM 拆解</small></div></div>
            <div class="rc-step"><div class="rc-n">4</div><div class="rc-c">三级供应商 <span class="rc-chip rc-amber">待穿透</span> 钢材炉号 / 热处理 / 表面涂覆<small>需材质证明与过程能力报告</small></div></div>
            <div class="rc-step"><div class="rc-n">5</div><div class="rc-c">拧紧参数 <b>12.4 N·m / 2°</b>、<b>5.15 N·m / 0°</b><small>双次低于下限 20 N·m / 10°，随后 23.87 N·m / 61° 复拧合格</small></div></div>
          </div>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">备</span>关联对象</div>
          <dl class="rc-kv">
            <dt>关联设备</dt><dd>SCR_FL_22L_002 拧紧枪 · JOB 11 · 程序组 11（<span class="rc-mut">设备编号待补</span>）</dd>
            <dt>受影响车辆</dt><dd><b>1 台</b>（JTV0012841）；同批次标识 261C0000 累计到货 9,484×2 套待判定</dd>
          </dl>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">结</span>追溯结论</div>
          <p class="rc-rc-txt">参数层 100% 确证为<b>复拧未建立</b>；来料批次 261C0000 的 25 件 NG 为并行风险。链路 <b>TR-001</b> · 待 MES 绑定 + 设备日志确认</p>
        </div>
      </div>
    </div>
    <div class="rc-ac-foot">
      <div>
        <div class="rc-ac-h"><span class="rc-ic">✎</span>整改联动</div>
        <p><b>关联工单：</b>RW-001 / RW-002　<b>责任部门：</b>总装工艺 · 设备 · 质量部</p>
        <p style="margin-top:6px"><b>整改措施：</b>调取该 VIN 拧紧枪 100765–100769 曲线与 PLC 报警；核查复拧/退拧程序是否纳入返修工时与放行规则；同批次标识 261C0000 铰链总成隔离复检（螺纹通止规 + 同轴度 + 启闭力矩）。</p>
      </div>
      <div>
        <div class="rc-ac-h"><span class="rc-ic">✓</span>验证结果</div>
        <p>待验证：曲线与 PLC 日志调阅中；261C0000 在库复检未完成。</p>
        <p style="margin-top:8px"><span class="rc-chip rc-red">未闭环</span></p>
      </div>
    </div>
  </article>

  <!-- CARD 2 -->
  <article class="rc-alert">
    <div class="rc-ac-top">
      <div class="rc-light"><i></i>红灯</div>
      <div class="rc-ac-title">
        <b>左前门限位器首拧扭矩不足（7.61 N·m / 0°）且规格下限缺失漏判</b>
        <span>JTV0012948 主例 · 同类 JTV0012714 / JTV0013109 / JTV0014675 · 工位 SCR_FL_21L_002</span>
      </div>
      <div class="rc-ac-id">ALM-JMES-002 · TR-002</div>
    </div>
    <div class="rc-ac-grid">
      <div class="rc-ac-col">
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">◈</span>事件信息</div>
          <dl class="rc-kv">
            <dt>告警编号</dt><dd><b>ALM-JMES-002</b></dd>
            <dt>触发时间</dt><dd>数据快照 2026-12-10（拧紧号 53932，复拧 53934）</dd>
            <dt>监控点位</dt><dd><b>SCR_FL_21L_002</b>（固定左门限位器到车身）</dd>
            <dt>来源</dt><dd>JMES 拧紧判异 + 规格主数据巡检（0/0 规则）</dd>
            <dt>当前状态</dt><dd><span class="rc-chip rc-red">已复拧放行 · 待闭环</span></dd>
          </dl>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">◎</span>根因描述（四维根因分析）</div>
          <div class="rc-tags">
            <span class="rc-chip rc-blue">参数层置信度 100%</span>
            <span class="rc-chip rc-red">责任方 工艺主数据 + 总装复拧</span>
            <span class="rc-chip rc-amber">T1 斯泰必鲁斯 2026-12 指标下滑</span>
          </div>
          <p class="rc-rc-txt"><b>根因：</b>4 台限位器首拧失效——扭矩 7.61–11.83 N·m（正常均值 28.10，低 58%~73%）或角度 15° &lt; 17° 下限；全部在 1–2 个拧紧号内被复拧覆盖（28.45 / 28.68 / 28.47 / 26.97 N·m，20° 合格）。其中 <b>2 条规格为 0/0</b>（JTV0012714、JTV0014675 扭矩规格缺失）、1 条角度规格 0/0（JTV0012948）→ 判异规则分母为 0、系统无法报警，属<b>漏判</b>：现场失效与主数据缺口叠加。</p>
          <p class="rc-rc-sub"><b>标注依据：</b>同 VIN 双记录（13 台/2,262 台二次拧紧，4 台首拧 NG）；NG 扭矩/角度偏离正常态 −58%~−73%；0/0 规格逐行核对；复拧扭矩偏高（至 31.53 N·m）符合退拧复紧特征；Q1840820F62SM 精确命中 BOM 第 1618/1619 行（冷却模块），与限位器功能位 Q1840820F71S 的差异待核对。</p>
        </div>
      </div>
      <div class="rc-ac-col">
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">⇄</span>追溯分析</div>
          <div class="rc-steps">
            <div class="rc-step rc-batch"><div class="rc-n">批</div><div class="rc-c">物料批次：49 个批次（26C72713 / 26C62712 等）；2026-12 在库 480 件全合格<small>精确 94 批 · 8,935 件 · 0 NG；子串 6109100 族 132 批 · 12,821 件 · 1 NG（NG 在嘉兴敏惠 X8W 旧版）</small></div></div>
            <div class="rc-step"><div class="rc-n">1</div><div class="rc-c">左前门限位器总成 · 6109100X8V010A<small>BOM L1 · 用量 1 · 总装 · VPPS 55.01.05 · FNA 6109100</small></div></div>
            <div class="rc-step"><div class="rc-n">2</div><div class="rc-c">标准件螺栓 Q1840820F62SM <span class="rc-chip rc-green">BOM 精确命中</span><small>BOM 1618/1619：冷却模块 进水管总成18↔左前减振器安装板（1 颗/车）、三通阀2↔变速器总成（2 颗/车）；限位器功能位在 BOM 为 Q1840820F71S（2 件/车）→ 清单—BOM 对应待核对；台账 Q184 0 条</small></div></div>
            <div class="rc-step"><div class="rc-n">3</div><div class="rc-c">一级供应商 <b>斯泰必鲁斯（浙江）</b>（HW0129）<small>2026-12 单件合格率 94.8%（-5.2pt）· 批次合格率 88.9%（-11.1pt）· PPM 0；族 108 条 9,242 件 0 NG</small></div></div>
            <div class="rc-step"><div class="rc-n">4</div><div class="rc-c">二级供应商 <span class="rc-chip rc-amber">待穿透</span> 限位器内部件（弹簧 / 壳体 / 臂）/ 紧固件<small>本批数据无 T2 字段</small></div></div>
            <div class="rc-step"><div class="rc-n">5</div><div class="rc-c">拧紧参数 <b>7.61 N·m / 0°</b>、10.75 N·m / 7°、11.83 N·m / 23°、27.21 N·m / 15°<small>首拧全部由复拧覆盖合格</small></div></div>
          </div>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">备</span>关联对象</div>
          <dl class="rc-kv">
            <dt>关联设备</dt><dd>SCR_FL_21L_002 拧紧枪 · JOB 11 · 程序组 11 / 12（<span class="rc-mut">设备编号待补</span>）</dd>
            <dt>受影响车辆</dt><dd><b>4 台首拧 NG</b>（全量 13 台二次拧紧，占 2,262 台的 0.57%）</dd>
          </dl>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">结</span>追溯结论</div>
          <p class="rc-rc-txt">首拧失效被复拧掩盖，规格 0/0 导致 2 条超规未触发告警；T1 斯泰必鲁斯 2026-12 为厂级并行信号（含全部物料，需物料级展开）。链路 <b>TR-002</b></p>
        </div>
      </div>
    </div>
    <div class="rc-ac-foot">
      <div>
        <div class="rc-ac-h"><span class="rc-ic">✎</span>整改联动</div>
        <p><b>关联工单：</b>RW-003 / RW-004　<b>责任部门：</b>工艺 · 数字化（主数据）· 质量部</p>
        <p style="margin-top:6px"><b>整改措施：</b>补齐返修/复拧程序的扭矩—角度上下限并禁止 0/0 规格启用；13 台复拧车加做复拧后扭矩抽检与标记；向斯泰必鲁斯索取 2026-12 批次检验明细与 8D；补 Q1840820F62SM 检验规则，并核对限位器功能位料号（BOM 为 Q1840820F71S）。</p>
      </div>
      <div>
        <div class="rc-ac-h"><span class="rc-ic">✓</span>验证结果</div>
        <p>待验证：规格补录与复检清单下发中；供应商 8D 未回复。</p>
        <p style="margin-top:8px"><span class="rc-chip rc-red">未闭环</span></p>
      </div>
    </div>
  </article>

  <!-- CARD 3 -->
  <article class="rc-alert rc-amber">
    <div class="rc-ac-top">
      <div class="rc-light"><i></i>黄灯</div>
      <div class="rc-ac-title">
        <b>铰链总成批次 261C0000 来料质量异常（T1 安徽爱德夏）</b>
        <span>2026-08-10 报告 JHJY-20260810-0550 / -0530 · 上铰链 8/240 · 下铰链 17/240</span>
      </div>
      <div class="rc-ac-id">ALM-T1-003 · TR-003</div>
    </div>
    <div class="rc-ac-grid">
      <div class="rc-ac-col">
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">◈</span>事件信息</div>
          <dl class="rc-kv">
            <dt>告警编号</dt><dd><b>ALM-T1-003</b></dd>
            <dt>触发时间</dt><dd>2026-08-10（报检 2026-08-09）</dd>
            <dt>监控点位</dt><dd>来料检验 · 外购外协件 · 尊界 VMI 库</dd>
            <dt>来源</dt><dd>检验完成台账 + 供应商月度指标（PPM / 合格率）</dd>
            <dt>当前状态</dt><dd><span class="rc-chip rc-amber">已隔离 · 8D 待回复</span></dd>
          </dl>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">◎</span>根因描述（四维根因分析）</div>
          <div class="rc-tags">
            <span class="rc-chip rc-blue">来料层置信度 100%</span>
            <span class="rc-chip rc-red">责任方 安徽爱德夏（T1）</span>
            <span class="rc-chip rc-amber">T2 待穿透</span>
          </div>
          <p class="rc-rc-txt"><b>根因：</b>同批次 261C0000、同日到货上/下铰链总成各 240 件，正常抽检不合格 <b>8 件（3.3%）</b>与 <b>17 件（7.1%）</b>，合计 <b>25/480 = 5.2%</b>，远超该物料常态（全量 18,968 件仅 26 NG，0.14%）。月度指标同步恶化：PPM 2026-08 5,454 → 2026-09 21,927（18 个月峰值），批次合格率 91.1% / 94.7%。</p>
          <p class="rc-rc-sub"><b>标注依据：</b>2 条不合格报告（JHJY-20260810-0550 检验员储嘉；-0530 检验员崔雅丽）+ 3 张供应商月度指标，时间同向、双源印证。</p>
        </div>
      </div>
      <div class="rc-ac-col">
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">⇄</span>追溯分析</div>
          <div class="rc-steps">
            <div class="rc-step rc-batch"><div class="rc-n">批</div><div class="rc-c">物料批次：<span class="rc-g">261C0000</span><small>子串 80 条（无复合写法）· 9,484×2 套 · 全期 NG 26 件 · 批次号粒度粗，需真实生产批/炉号</small></div></div>
            <div class="rc-step"><div class="rc-n">1</div><div class="rc-c">左前门上铰链总成 6106100X8V0100（L3 · 1 件 · 焊装）<small>族 6106100* 198 批 · 54,934 件 · 11 NG（当前 V 版 42 批 · 9,484 件 · 8 NG）</small></div></div>
            <div class="rc-step"><div class="rc-n">2</div><div class="rc-c">左前门下铰链总成 6106300X8V0100（L3 · 1 件 · 焊装）<small>族 6106300* 41 批 · 9,484 件 · 18 NG（含 2026-02-11 的 1 件）</small></div></div>
            <div class="rc-step"><div class="rc-n">3</div><div class="rc-c">一级供应商 <b>安徽爱德夏</b>（HW0035）<small>PPM 2026-08 5,454 · 2026-09 21,927 · 单件 99.7% / 97.6% · 批次 91.1% / 94.7%</small></div></div>
            <div class="rc-step"><div class="rc-n">4</div><div class="rc-c">二级供应商 <span class="rc-chip rc-amber">待穿透</span> 页片冲压 / 销轴 / 衬套 / 螺纹孔加工<small>需 8D 与过程能力报告</small></div></div>
            <div class="rc-step"><div class="rc-n">5</div><div class="rc-c">三级供应商 <span class="rc-chip rc-amber">待穿透</span> 钢材 / 热处理 / 电泳涂覆<small>需炉号与材质证明</small></div></div>
          </div>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">备</span>关联对象</div>
          <dl class="rc-kv">
            <dt>关联设备</dt><dd>来料检验工位（抽样方案：正常；抽样比例由检验员按标准执行）</dd>
            <dt>受影响范围</dt><dd>2026-08 到货 3,120×2 件；261C0000 累计 9,484×2 套在库/在途待判定</dd>
          </dl>
        </div>
        <div class="rc-ac-sec">
          <div class="rc-ac-h"><span class="rc-ic">结</span>追溯结论</div>
          <p class="rc-rc-txt">T1 批次级质量波动已证；与 JTV0012841 的直接因果<b>尚未建立</b>（缺 VIN—批次绑定）。链路 <b>TR-003</b></p>
        </div>
      </div>
    </div>
    <div class="rc-ac-foot">
      <div>
        <div class="rc-ac-h"><span class="rc-ic">✎</span>整改联动</div>
        <p><b>关联工单：</b>RW-005 / RW-006　<b>责任部门：</b>SQE · 来料检验 · 焊装</p>
        <p style="margin-top:6px"><b>整改措施：</b>冻结 261C0000 在库与在途；加严抽检（螺纹通止规、同轴度、启闭力矩）；要求爱德夏 7 日内提交 8D、真实生产批/炉号与过程能力数据。</p>
      </div>
      <div>
        <div class="rc-ac-h"><span class="rc-ic">✓</span>验证结果</div>
        <p>当日到货 480 件已隔离，复检合格后放行；8D 待回复，批次级追溯未完成。</p>
        <p style="margin-top:8px"><span class="rc-chip rc-amber">处理中</span></p>
      </div>
    </div>
  </article>

  </div>
</section>
<section class="rc-sec" id="s6" :class="{ 'is-open': open.s6 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.s6 ? 'true' : 'false'" @click="toggle('s6')" @keydown.enter.prevent="toggle('s6')" @keydown.space.prevent="toggle('s6')">
    <div class="rc-sec-no">06 供应商清单</div>
    <h2>二级 / 三级供应商穿透清单：要什么数据、怎么验、判什么</h2>
    <p>本批数据止步于 T1；下表是把链路推到 T2/T3 所需的最小数据集，按优先级可直接向 SQE / 供应商索取。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.s6 ? 'true' : 'false'" @click.stop="toggle('s6')">{{ open.s6 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.s6">

  <div class="rc-tw">
    <table>
      <thead><tr><th>层级</th><th>穿透对象</th><th>需索取数据</th><th>验证方法</th><th>判定阈值</th><th>状态</th></tr></thead>
      <tbody>
        <tr><td><span class="rc-chip rc-red">T1</span></td><td>安徽爱德夏（铰链总成）</td><td>261C0000 的 8D、真实生产批/炉号、页片与销轴尺寸报告、螺纹通止规记录、启闭力矩</td><td>现场审核 + 到货复检</td><td>0 缺陷；通止规 100% 通规；启闭力矩图纸区间</td><td><span class="rc-chip rc-amber">待索取</span></td></tr>
        <tr><td><span class="rc-chip rc-amber">T2</span></td><td>页片冲压</td><td>模具履历、孔位/同轴度 CPK、毛刺与翻边记录</td><td>尺寸复测 + 过程能力</td><td>Cpk ≥ 1.33；孔位同轴度按图</td><td><span class="rc-chip rc-amber">待穿透</span></td></tr>
        <tr><td><span class="rc-chip rc-amber">T2</span></td><td>销轴 / 衬套</td><td>材质、热处理硬度、配合间隙、盐雾</td><td>材质证明 + 硬度 + 间隙</td><td>按图纸与材料标准</td><td><span class="rc-chip rc-amber">待穿透</span></td></tr>
        <tr><td><span class="rc-chip rc-amber">T2</span></td><td>螺纹孔加工 / 涂装</td><td>螺纹通止规记录、电泳膜厚、堵漆/残漆检查</td><td>通止规 + 膜厚 + 剖切</td><td>通规 100% 通过；膜厚按工艺</td><td><span class="rc-chip rc-amber">待穿透</span></td></tr>
        <tr><td><span class="rc-chip rc-amber">T2</span></td><td>限位器内部件（斯泰必鲁斯）</td><td>弹簧力值、壳体/臂尺寸、铆接与润滑记录</td><td>来料复检 + 台架</td><td>按图纸；弹簧力 Cpk ≥ 1.33</td><td><span class="rc-chip rc-amber">待穿透</span></td></tr>
        <tr><td><span class="rc-chip rc-amber">T3</span></td><td>钢材 / 热处理 / 涂覆</td><td>炉号、材质证明、力学性能、热处理曲线</td><td>质保书核验 + 抽检</td><td>按材料标准与图纸</td><td><span class="rc-chip rc-amber">待穿透</span></td></tr>
        <tr><td><span class="rc-chip rc-red">紧固件</span></td><td>6106103X8W0100 / Q1840820F62SM（BOM 精确 2 行 · 冷却模块）</td><td>紧固件 T1、螺栓批次、摩擦系数、氢脆/盐雾、拧紧曲线样本</td><td>复检 + 摩擦系数试验 + 合格证/质保书</td><td>摩擦系数 0.10–0.16；无氢脆；批次可追溯</td><td><span class="rc-chip rc-red">台账 0 条</span></td></tr>
      </tbody>
    </table>
  </div>

  </div>
</section>
<section class="rc-sec" id="s7" :class="{ 'is-open': open.s7 }">
  <div class="rc-sec-head rc-sec-head--fold" role="button" tabindex="0" :aria-expanded="open.s7 ? 'true' : 'false'" @click="toggle('s7')" @keydown.enter.prevent="toggle('s7')" @keydown.space.prevent="toggle('s7')">
    <div class="rc-sec-no">07 整改与断点</div>
    <h2>整改联动与数据断点：让下一次穿透能一步到底</h2>
    <p>本次已闭环参数层判定；未闭环的除了现场整改，还有 6 个系统性数据断点。</p>
  
    <button type="button" class="rc-fold-btn" :aria-expanded="open.s7 ? 'true' : 'false'" @click.stop="toggle('s7')">{{ open.s7 ? t('收起') : t('展开') }}</button>
  </div>
  <div class="rc-sec-body" v-show="open.s7">


  <h3 class="rc-sub">整改工单（按示例规则编排）</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>工单</th><th>对应告警</th><th>责任部门</th><th>整改措施</th><th>验证方式</th><th>状态</th></tr></thead>
      <tbody>
        <tr><td class="rc-mono">RW-001</td><td class="rc-mono">ALM-JMES-001</td><td>总装工艺 · 设备</td><td>调取 JTV0012841 拧紧枪 100765–100769 曲线与 PLC 报警；确认复拧/退拧程序与放行规则</td><td>曲线复核 + 返修工时记录</td><td><span class="rc-chip rc-red">未闭环</span></td></tr>
        <tr><td class="rc-mono">RW-002</td><td class="rc-mono">ALM-JMES-001</td><td>SQE · 来料检验</td><td>261C0000 铰链总成隔离复检：螺纹通止规、同轴度、启闭力矩；向爱德夏发 8D</td><td>复检报告 + 8D 关闭</td><td><span class="rc-chip rc-amber">处理中</span></td></tr>
        <tr><td class="rc-mono">RW-003</td><td class="rc-mono">ALM-JMES-002</td><td>工艺 · 数字化</td><td>补齐复拧/返修程序扭矩—角度上下限，禁止 0/0 规格启用；0/0 记录改判「待判定」</td><td>规格主数据核对 + 规则回放</td><td><span class="rc-chip rc-red">未闭环</span></td></tr>
        <tr><td class="rc-mono">RW-004</td><td class="rc-mono">ALM-JMES-002</td><td>质量部 · SQE</td><td>13 台复拧车复拧后扭矩抽检并标记；向斯泰必鲁斯索取 2026-12 物料级检验明细；补 Q1840820F62SM 检验规则、核对限位器螺栓料号</td><td>抽检记录 + 供应商回复</td><td><span class="rc-chip rc-amber">处理中</span></td></tr>
        <tr><td class="rc-mono">RW-005</td><td class="rc-mono">ALM-T1-003</td><td>SQE · 来料检验</td><td>冻结 261C0000 在库/在途；加严抽检直至连续 3 批合格；要求供应商拆分真实生产批/炉号</td><td>批次放行记录 + 连续批合格率</td><td><span class="rc-chip rc-amber">处理中</span></td></tr>
        <tr><td class="rc-mono">RW-006</td><td class="rc-mono">ALM-T1-003</td><td>数字化 · 焊装</td><td>MES 增加「拧紧号 ↔ 零件条码 ↔ 来料批次」扫码绑定，解决 VIN—批次断链</td><td>绑定覆盖率 ≥ 98% 抽查</td><td><span class="rc-chip rc-amber">待排期</span></td></tr>
      </tbody>
    </table>
  </div>

  <h3 class="rc-sub">数据断点与打通建议</h3>
  <div class="rc-tw">
    <table>
      <thead><tr><th>#</th><th>断点</th><th>对穿透的影响</th><th>建议动作</th><th>优先级</th></tr></thead>
      <tbody>
        <tr><td class="rc-num">1</td><td>JMES 无「VIN ↔ 零件批次 / 供应商」绑定</td><td>异常车无法判定用料批次，T1/T2 只能停在并行风险；子串匹配无法补（JMES 无批次字段、台账无 VIN 字段）</td><td>拧紧工位增加零件条码扫码，写入「拧紧号—条码—来料批次」关系表</td><td><span class="rc-chip rc-red">P0</span></td></tr>
        <tr><td class="rc-num">2</td><td>6106103X8W0100、Q1840820F62SM 无来料台账（<b>已按子串复核，仍 0 条</b>）</td><td>6106103 / 6106104 / 6106102 / Q184 / Q18 子串均 0 条；台账 347 个物料编码中名称含「螺栓 / 锁紧 / 法兰 / 标准件」0 条 → 紧固件未纳入外协件台账，链路止于 T1 前</td><td>紧固件纳入来料检验或单建紧固件批次台账（批次、质保书、摩擦系数、盐雾）；BOM 中 F62SM 用于冷却模块 2 个安装点，限位器功能位为 Q1840820F71S → 由主数据核对清单与 BOM 的料号对应</td><td><span class="rc-chip rc-red">P0</span></td></tr>
        <tr><td class="rc-num">3</td><td>规格 0/0（扭矩 2 条、角度 1 条）</td><td>超规记录被系统判「合格」，异常被静默</td><td>规格主数据强校验：程序启用前必须维护上下限；0/0 记录输出「待判定」告警</td><td><span class="rc-chip rc-red">P0</span></td></tr>
        <tr><td class="rc-num">4</td><td>批次号 261C0000 跨 10 个月、9,484×2 套（子串复核 80 条不变）</td><td>批次隔离范围过大，无法精准召回；台账存在「A, B」复合批次写法，等值匹配会漏，本次 261C0000 恰好无复合写法</td><td>要求 T1 按生产批/炉号编码，到货批次与生产批 1:1 或可拆分</td><td><span class="rc-chip rc-amber">P1</span></td></tr>
        <tr><td class="rc-num">5</td><td>JMES 无时间戳、设备编号、程序版本</td><td>无法与台账日期对齐，也无法定位到单把枪</td><td>补时间戳、工位枪号、程序号/版本；导出增加设备主数据</td><td><span class="rc-chip rc-amber">P1</span></td></tr>
        <tr><td class="rc-num">6</td><td>供应商指标为厂级（含全部物料）</td><td>斯泰必鲁斯 2026-12 下滑无法归到 6109100X8V010A</td><td>月度指标增加「物料级」维度；8D 平台在线化</td><td><span class="rc-chip rc-amber">P2</span></td></tr>
        <tr><td class="rc-num">7</td><td>JMES 的「批次号」取值为 11/12，语义是程序组</td><td>易与物料批次混淆，误判追溯对象</td><td>字段更名/字典化（程序组号），与来料批次字段分离</td><td><span class="rc-chip rc-gray">P2</span></td></tr>
      </tbody>
    </table>
  </div>

  <div class="rc-callout rc-blue"><b>一句话结论：</b>本次 JMES 超规是<b>「复拧/返修过程未建立 + 规格主数据漏判」为主、「T1 批次来料波动」为并行风险</b>的组合，而非单一供应商来料不良。按最新清单，<b>Q1840820F62SM 已在 BOM 精确命中第 1618/1619 行</b>（冷却模块进水管18 / 三通阀2，合计 3 颗/车），但 BOM 中限位器功能位螺栓为 Q1840820F71S，<b>清单—BOM 料号对应需核对</b>；限位器/铰链族台账口径为 132 / 239 条；<b>6106103 与 Q184 紧固件在台账仍 0 条</b>（覆盖问题，不是匹配问题），<b>VIN—批次绑定</b>无法靠子串补齐——这两项是穿透到 T2/T3 前必须补的主数据。</div>

  <div class="rc-footer">
    <b>数据口径：</b>全部统计由以下源文件直接计算，未做手工调整：① 拧紧JMES数据.xlsx（Sheet1，6,801 条记录 / 2,262 VIN）；② 左前车门需要BOM清单的部件.xlsx（4,869 行、2,808 个零件号）；③ 检验完成台账_拧紧JMES相关.xlsx（865 条，筛选自检验完成台账.xls 8,516 条）；④ 三张月度供应商指标导出（单件合格率 / 批次合格率 / PPM，2,806 条 / 4,139 条）。
    <br><b>匹配口径（2026-12-17 更新）：</b>零件号、批次号一律采用子串包含（contains）归族，不要求完全相等；并辅以物料名称子串（螺栓 / 锁紧 / 法兰 / 标准件）与 BOM 同族校验。工位号映射以总装 JMES 系统截图（图 1）为准：FL_21L = SCR_FL_21L_002、FL_22L = SCR_FL_22L_002；最新零件清单标准件螺栓为 Q1840820F62SM（精确命中 BOM 第 1618/1619 行）。子串复核逐条结果见 01 节表与附表 07_子串匹配复核。<br><b>标注约定：</b>「确证」= 源表可直接核对；「推断」= 由字段/时序逻辑推出；「待穿透 / 待补 / 数据断点」= 本批数据缺失项，文中未为其编造供应商名称或数值。告警编号（ALM-*）、链路编号（TR-*）、工单号（RW-*）为按示例规则编制的演示编号，落地时替换为正式系统编号。
    <br>配套明细见同目录《M车型拧紧JMES异常穿透_数据附表.xlsx》。
  </div>

  </div>
</section>

</div>

  </div>
</template>

<script setup>
/**
 * 由 docs/M车型左前门拧紧JMES根因穿透分析.html 转换而来的 Vue 报告组件（内容保持静态原样）。
 * 章节可折叠；报告导航使用按钮 + scrollIntoView，不修改 hash 路由。
 */
import { nextTick, reactive } from 'vue';
import { useLocale } from '@/i18n';

const { t } = useLocale();
const sections = [
  { id: "s1", label: "01 \u96f6\u4ef6\u951a\u70b9" },
  { id: "s2", label: "02 \u7a7f\u900f\u94fe\u8def" },
  { id: "s3", label: "03 \u53c2\u6570\u753b\u50cf" },
  { id: "s4", label: "04 \u7a7f\u900f\u8bc1\u636e" },
  { id: "s5", label: "05 \u544a\u8b66\u5361" },
  { id: "s6", label: "06 T2 \u6e05\u5355" },
  { id: "s7", label: "07 \u6574\u6539\u4e0e\u65ad\u70b9" },
];
const open = reactive({ "s1": false, "s2": false, "s3": false, "s4": false, "s5": false, "s6": false, "s7": false });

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
