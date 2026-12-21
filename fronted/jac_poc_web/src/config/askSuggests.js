/**
 * 智能问答欢迎区的「场景卡片」配置（江淮涂装域）。
 *
 * 本轮按「TDengine 时序测点 + 当前 Skill」重写：9 个场景卡片全部围绕
 * paint_ts.st_equip_metric 的设备、测点与当前实际数据窗口，以及
 * jac-tdengine-skill / paint-anomaly-scan / jac-data-quality /
 * paint-diagnose 等当前已交付能力。问题里的设备码、子表名不写死日期，
 * 具体数据范围与天数由 Agent 按当前 TDengine 实时查询结果确定。
 *
 * 约定：
 * - `id` 稳定，用作 DOM key 与埋点；
 * - `title` / `desc` 走 `t()` 翻译，`questions` 是**数据**，不翻译；
 * - `domain` 保留给 /qa/suggestions?domain= 过滤，取不到时静默降级为静态文案。
 */

/** 每个场景 10 个问题，覆盖「查点 → 检测 → 诊断/报告」三段 */
export const ASK_SUGGESTS = [
  {
    id: 'td-overview',
    title: '时序库总览',
    desc: '先确认 TDengine paint_ts 里有什么：设备、测点、时间范围、数据量。',
    domain: 'overview',
    icon: '🗄',
    questions: [
      'TDengine paint_ts 里现在有多少台设备、多少条有效序列、数据覆盖到什么时间范围？',
      'paint_ts.st_equip_metric 的 8 个测点列分别是什么，哪些列有读数？',
      '100 台设备分别属于哪些工序/区域？按前处理电泳、面漆喷房排风分组列一下。',
      '子表 d_spmt02_eau102fan061_ma1 对应哪台设备？它有哪些测点？',
      '设备 EAU102FAN061_MA1 的子表名和当前数据窗口内的读数条数是多少？',
      'TDengine 里 voltage_v 为什么全是 NULL？',
      '按工段统计当前数据窗口内的振动均值，哪个工段最高？',
      '哪些设备有 bearing_temp_c 读数，哪些只有 bearing_index？',
      '当前数据窗口内每台设备的运行样本占比是多少？停机时段怎么识别？',
      '把 TDengine 的设备/测点清单整理成表格。',
    ],
  },
  {
    id: 'td-profile',
    title: '单设备六测点画像',
    desc: '按子表名查看温度/电流/转速/振动/不平衡/轴承温度的趋势、极值、CV 与停机占比。',
    domain: 'equipment',
    icon: '📈',
    questions: [
      '查看 d_spmt02_eau102fan061_ma1 的 bearing_temp_c 在当前数据窗口内的趋势。',
      'EAU102 的轴承温度在当前数据窗口内升高了多少？斜率是多少？',
      'd_ed01_pe201pp101 的 current_a 在当前数据窗口内的均值、最大值、CV 和停机占比是多少？',
      'd_spmt02_eau103fan061_ma1 的 vib_mm_s 在运行态下的 P95 和最大值是多少？',
      'PE201PP101 的电流异常时段为什么先跌到 3.5A 又冲到 37A？',
      '对比 EAU103 的 VIB 和 UNB 在异常时段的走势。',
      'ASU603 的 speed_rpm 在异常时段的振荡幅度多大？',
      'EW101 的 bearing_temp_c 尖峰出现在什么时间、峰值是多少？',
      'EAU101 的 vib_mm_s 单点跳变出现在什么时间、值是多少？',
      '把 EAU102 的温度、电流、转速、振动四条曲线放在一起比较。',
    ],
  },
  {
    id: 'td-limit',
    title: '越限与阈值告警',
    desc: '用静态/相对阈值找持续越限段，区分“孤立越限点”和“达到 dwell 的告警段”。',
    domain: 'equipment',
    icon: '🚨',
    questions: [
      'EAU102 的 bearing_temp_c 在当前数据窗口内哪些时间段超过 70℃？',
      'PE201PP101 的 current_a 异常时段是越下限还是越上限？',
      'EW101 的 bearing_temp_c 尖峰是否达到越上限 dwell？',
      'EAU103 的 vib_mm_s 在当前数据窗口内有几个持续越限段？',
      '当前 CUR 的相对阈值是多少？为什么正常电流也会出现越限点？',
      '哪些设备的轴承温度在当前数据窗口内持续高于 70℃？',
      '按越限段数排序，当前数据窗口内哪些设备最需要关注？',
      '越限点和越限段的区别是什么？dwell 门槛怎么算？',
      '把 EAU102 的越限段合并成连续高值区间。',
      '用 paint-anomaly-scan 对 EAU102 做当前数据窗口的越限检测，列出段和时间。',
    ],
  },
  {
    id: 'td-jitter',
    title: '抖动与异常抖动',
    desc: '用 JI/FR/AJI 区分普通抖动与幅度放大的异常抖动，给出段起止时间和峰值。',
    domain: 'equipment',
    icon: '〰',
    questions: [
      'EAU103 的 vib_mm_s 在异常时段是普通抖动还是异常抖动？',
      'ASU603 的 speed_rpm 在当前数据窗口内命中了哪些抖动段？',
      '抖动 JIT 和异常抖动 AJIT 的判据有什么区别？',
      'EAU103 的 UNB 为什么没有报抖动？',
      '用 paint-anomaly-scan 扫描 EAU103 的 VIB 异常时段。',
      '把 JI、FR、AJI 三个指标解释一下，并给出本次命中的值。',
      '抖动检测为什么要用 2 小时原始基线，不能用小时均值？',
      '哪些设备在当前数据窗口内出现 jitter 或 ajit？按时间排序。',
      'ASU603 的异常抖动段为什么是分开的？',
      '抖动段和异常抖动段的等级分别是什么？',
    ],
  },
  {
    id: 'td-outlier',
    title: '野值·漂移·卡滞',
    desc: '识别单点毛刺、连续台阶、慢漂移和死值；含基线、斜率、R²、robustZ 证据。',
    domain: 'equipment',
    icon: '⚠',
    questions: [
      'EAU101 的 vib_mm_s 单点跳变是野值吗？robustZ 多少？',
      'PE201PP101 的 current_a 骤降又冲高是野值还是真实台阶？',
      'EW101 的 bearing_temp_c 尖峰为什么被判成 shift？',
      'EAU102 的 bearing_temp_c 在当前数据窗口内漂移的斜率和 R² 是多少？',
      '哪些设备在当前数据窗口内出现持续漂移？列出点位和时间段。',
      '卡滞/死值怎么判断？哪些点位命中了 TS-STUCK？',
      '缺测和停机怎么区分？run_state=1 后还会报 missing 吗？',
      '野值点、台阶、漂移三者的时间尺度有什么不同？',
      '把当前数据窗口内所有野值点按设备汇总，给出时间和 robustZ。',
      '用 paint-anomaly-scan 对 EAU101 做野值检测。',
    ],
  },
  {
    id: 'td-diagnose',
    title: '异常根因诊断',
    desc: '用 paint-diagnose 对一条告警/曲线做判类、四维根因候选和建议动作。',
    domain: 'rca',
    icon: '🔎',
    questions: [
      '用 paint-diagnose 解释 EAU103 的振动异常，给出根因候选。',
      'EAU103 的 VIB 和 UNB 同步异常，是否支持叶轮积漆？',
      'PE201PP101 电流骤降又冲高，可能是泵空转还是传感器问题？',
      'EW101 轴承温度尖峰，结合 FMEA 应该先查什么？',
      'EAU102 轴承温度缓升，最可能的硬件原因和检查顺序是什么？',
      '把一条 ts_limit 告警转成诊断结论：EAU102 轴承温度越限。',
      'paint-diagnose 能看哪些相关测点和健康快照？',
      'EAU103 的异常需要立即停机吗？给出证据强度和局限。',
      '对 ASU603 的转速振荡做四维根因分析。',
      '把 EAU102 的诊断结论整理成现场处置建议。',
    ],
  },
  {
    id: 'td-maintenance',
    title: '设备健康与退化趋势',
    desc: '把 TDengine 时序与健康度快照交叉验证，判断退化、维护窗口和提前量。',
    domain: 'equipment',
    icon: '🛠',
    questions: [
      'EAU102 的轴承温度趋势和健康度快照是否一致？',
      '哪些设备健康分最低？结合 TDengine 的振动/温度看是否吻合。',
      '预测维护技能能不能用当前 TDengine 数据做退化判断？',
      'EAU102 的维护窗口和置信度是多少？',
      '把设备健康分最低的 10 台和它们的关键测点列出来。',
      '当前 TDengine 数据窗口能支持多长周期的退化趋势？',
      'EAU103 清叶轮后振动是否下降？用 TDengine 数据验证。',
      '哪些设备轴承温度在升高但健康分还没报警？',
      '帮我生成一份设备预测性维护周报。',
      '健康度快照和 TDengine 时序的口径差异是什么？',
    ],
  },
  {
    id: 'td-quality',
    title: '时序口径与数据质量',
    desc: 'run_state、quality、temp_c 双语义、bearing_temp_c/bearing_index、缺测和空列怎么问。',
    domain: 'overview',
    icon: '✅',
    questions: [
      'TDengine 宽表当前有多少行、等于多少测点读数？',
      'quality=2 是坏数据吗？bearing_index 的语义是什么？',
      'temp_c 的双语义怎么分？OVEN/PRETREAT/EXHAUST 的均值差多少？',
      'bearing_temp_c 和 bearing_index 有什么区别，能套同一套阈值吗？',
      'run_state=0 的停机样本会怎样污染振动极值？',
      '哪些测点列全为 NULL？voltage_v 为什么不能算平均电压？',
      '当前数据窗口内哪些设备有缺测？缺测率是多少？',
      'TDengine 的 ts 是本地时间还是 UTC？为什么不能直接截前 10 位？',
      '用 jac-data-quality 检查 TDengine 行数、序列数和空列。',
      '给我一份时序数据质量报告，含覆盖率和停机占比。',
    ],
  },
  {
    id: 'td-skill',
    title: 'Skill 使用与报告',
    desc: '按技能名直接发起扫描/自检/报告，明确设备、测点、区间和检测方法。',
    domain: 'overview',
    icon: '🧰',
    questions: [
      '用 jac-tdengine-skill 的 check 检查当前 TDengine 数据口径。',
      '用 paint-anomaly-scan scan 检测 d_spmt02_eau103fan061_ma1 的 vib_mm_s，区间取当前数据窗口内的振动异常时段。',
      '用 paint-anomaly-scan device 检测 EAU102 的全部六测点。',
      '用 paint-anomaly-scan check 自检 EAU102 的 bearing_temp_c 数据窗口。',
      '用 jac-tdengine-skill profile 看 EAU102 的 temp_c 趋势。',
      '用 jac-tdengine-skill agg 对比 PE201PP101 电流的全样本和生产样本极值。',
      '用 jac-data-quality 的 ts 检查跑一遍数据质量门禁。',
      '把 EAU102 当前数据窗口的漂移检测结果导出成 Markdown 报告。',
      '当前有哪些 Skill 可以查 TDengine？分别适合什么问题？',
      '给我一份“设备+测点+区间+方法”的标准提问模板。',
    ],
  },
];

/** 只展示前 9 个（第 10 个起留给后续迭代，避免首屏卡片过多） */
export const VISIBLE_SUGGESTS = ASK_SUGGESTS.slice(0, 9);

/** 按 id 取场景（欢迎区二级列表 / 埋点回填用） */
export const suggestById = (id) =>
  ASK_SUGGESTS.find((s) => s.id === id) || null;

/**
 * 顶层 AI 问答欢迎区的跨业务 9 宫格。
 *
 * 与设备维护下的 9 张设备时序卡片相互独立：保留 `ASK_SUGGESTS` 原样不动，
 * 这里覆盖设备预测维护、拧紧质量、根因分析、区块链存证、供应商、SPC/CPK、
 * 质量追溯、整改闭环与知识库。问题只引用平台已交付的页面/能力，不写死日期。
 */
export const ASK_SUGGESTS_GLOBAL = [
  {
    id: 'g-maintenance',
    title: '设备预测性维护',
    desc: '结合 TDengine 时序与健康度快照，查设备风险、异常检测与维护建议。',
    domain: 'equipment',
    icon: '🛠',
    questions: [
      '当前涂装车间哪些设备健康度最低？请列出关键测点和退化趋势。',
      'EAU102 轴承温度近期趋势如何？是否命中了越限或漂移告警？',
      '用 paint-anomaly-scan 对 EAU102 做一次异常检测，并解释结果。',
      'EAU103 振动异常的可能根因是什么？给出检查顺序。',
      '哪些设备同时存在振动异常和轴承温度升高？按风险排序。',
      'TDengine 里各工段设备的运行样本占比和停机时段怎么分布？',
      '设备预测性维护周报包含哪些内容？请基于当前数据生成一份。',
      '健康度快照和时序异常结果不一致时，应该以哪个为准？',
    ],
  },
  {
    id: 'g-tightening',
    title: '过程质量追溯',
    desc: '围绕 ToolsNet 拧紧结果、扭矩/角度曲线与过程能力，追溯超差工位与枪。',
    domain: 'spc',
    icon: '⚙',
    questions: [
      '最近一批拧紧结果的 Cpk 和合格率如何？哪些枪或工位能力不足？',
      '拧紧曲线中扭矩和角度超差分别集中在哪些工位？',
      '按枪统计拧紧合格率，列出最需要关注的 5 把枪。',
      '哪些拧紧工位的过程能力低于目标值？给出改进建议。',
      '拧紧结果明细里有哪些异常点？如何按 VIN 追踪？',
      '拧紧质量根因分析能从哪些维度解释超差？',
      '对比不同班次的拧紧 Cpk，是否有明显波动？',
      '用拧紧质量数据生成一份过程能力分析报告。',
    ],
  },
  {
    id: 'g-rootcause',
    title: '四维根因分析',
    desc: '从参数、硬件、工况、运维四层归因，输出证据链与可执行决策建议。',
    domain: 'rca',
    icon: '◎',
    questions: [
      '对当前 SPC 判异项做四维根因分析，列出参数、硬件、工况、运维层候选。',
      '面漆色差 ΔE 超差可能由哪些根因导致？应该先验证什么？',
      '根因分析引擎的证据链和置信度分别如何计算？',
      '帮我把一条异常告警转成根因分析报告。',
      '决策建议里哪些措施优先级最高？预期改善幅度是多少？',
      '中涂炉温波动和膜厚异常之间有什么因果关系？',
      '当前未闭环的根因分析任务有哪些？',
      '如何区分参数设置问题和设备硬件故障导致的异常？',
    ],
  },
  {
    id: 'g-blockchain',
    title: '区块链存证与溯源',
    desc: '登记存证台账、核验链上哈希，并查看追溯链路中的存证节点。',
    domain: 'trace',
    icon: '⬢',
    questions: [
      '区块链存证台账里目前登记了哪些类型的质量数据？',
      '如何校验某条存证记录的链上哈希是否一致？',
      '质量追溯链路中哪些关键节点已经上链？',
      '区块链存证看板的存证数量和最近上链记录是什么？',
      '如果链上校验失败，应该如何定位原始数据差异？',
      '哪些整改记录可以生成区块链存证？',
      '存证记录包含哪些字段？如何通过接口查询存证溯源信息？',
      '解释一下从数据生成、哈希计算到链上登记的完整流程。',
    ],
  },
  {
    id: 'g-supplier',
    title: '供应商质量画像与风险预警',
    desc: '查看供应商六维画像、来料质量、风险预警规则与 T1/T2 穿透。',
    domain: 'supplier',
    icon: '⊞',
    questions: [
      '当前供应商质量风险排名如何？哪些供应商需要优先关注？',
      '查看主要涂料供应商的六维画像和近期质量表现。',
      '哪些供应商的来料批次合格率下降？请结合风险预警说明原因。',
      '供应商 PPM 和延期交付情况如何？帮我生成风险清单。',
      '对比不同供应商的质量评分和 SPC 过程能力。',
      '一级供应商的风险是否穿透到了二级供应商？',
      '哪些供应商触发了风险预警规则？分别命中什么条件？',
      '帮我整理一份本周供应商质量风险简报。',
    ],
  },
  {
    id: 'g-spc',
    title: 'SPC / CPK 过程质量',
    desc: '查控制图判异、过程能力和合格率，定位需要优先改进的关键特性。',
    domain: 'spc',
    icon: '∿',
    questions: [
      '当前 SPC 控制图有哪些失控点和判异规则命中？',
      '关键质量特性的 Cpk 和 PpK 分别是多少？哪些低于目标？',
      '哪些参数最近出现了连续同侧或趋势判异？',
      '按控制图告警等级统计当前异常数量。',
      '解释一下当前判异项对应的 SPC 规则和改进方向。',
      '涂装合格率与关键过程参数的过程能力有什么关系？',
      '帮我生成一份 SPC/CPK 过程质量分析报告。',
      '哪些特性需要优先做过程能力提升？',
    ],
  },
  {
    id: 'g-trace',
    title: '质量数据存证与追溯',
    desc: '按 VIN、批次或车身串起正向与反向链路，确认影响面和断链点。',
    domain: 'trace',
    icon: '⇄',
    questions: [
      '按 VIN 查询车辆从车身、涂料批次到工艺参数和检测结果的完整链路。',
      '某个涂料批次影响了哪些 VIN？做一次正向追溯。',
      '某台车身出现色差超差，反向追溯涉及哪些批次、设备和参数？',
      '追溯链路中哪些环节的数据存在缺失或断链？',
      '如何查看一个批次的同批次影响面？',
      '正向追溯和反向追溯分别适合什么场景？',
      '把本次追溯结果整理成影响面清单。',
      '追溯链路里的关键质量节点是否都有存证？',
    ],
  },
  {
    id: 'g-rectify',
    title: '协同整改闭环管理',
    desc: '跟踪整改工单进度、超期项、重复问题和效果验证，形成闭环。',
    domain: 'rectify',
    icon: '✎',
    questions: [
      '当前整改工单有多少待处理、进行中和已闭环？',
      '哪些整改任务已经超期？请列出责任人和剩余期限。',
      '查看某条整改单的 8D 分析进度和效果验证结果。',
      '哪些问题重复发生？整改措施是否真正有效？',
      '帮我生成整改闭环周报，包含超期项和重复问题。',
      '整改完成后如何验证措施有效性并关闭工单？',
      '按责任部门统计整改完成率和平均闭环时长。',
      '有哪些整改记录可以关联根因分析或区块链存证？',
    ],
  },
  {
    id: 'g-knowledge',
    title: '本体知识库',
    desc: '用本体知识图谱检索工艺窗口、失效模式、缺陷手册和历史案例。',
    domain: 'overview',
    icon: '❖',
    questions: [
      '在知识图谱里查询涂装工艺参数窗口和缺陷关联关系。',
      '某个失效模式对应的原因、检测方法和改进措施是什么？',
      '知识库中有哪些与面漆色差相关的历史案例？',
      '工艺规范和 FMEA 中关于膜厚、附着力、橘皮的要求是什么？',
      '如何通过本体知识库检索设备、工序和质量缺陷之间的关系？',
      '帮我汇总某个工艺问题的规范依据和历史处置案例。',
      '知识图谱覆盖了哪些实体类型和关系？',
      '有哪些工艺标准或操作规程可以作为当前整改建议的依据？',
    ],
  },
];

/** 顶层 AI 问答欢迎区展示的 9 张跨业务卡片 */
export const VISIBLE_GLOBAL_SUGGESTS = ASK_SUGGESTS_GLOBAL.slice(0, 9);

/** 按 id 取顶层场景 */
export const globalSuggestById = (id) =>
  ASK_SUGGESTS_GLOBAL.find((s) => s.id === id) || null;
