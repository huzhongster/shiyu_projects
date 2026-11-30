/**
 * 智能问答空会话的推荐卡片。
 *
 * 设计约束（改这里之前先读一遍）：
 * 1. **零依赖**。本文件不 import 任何模块，这样 `scripts/ask-suggests.test.mjs`
 *    可以脱离 Vite / Vue 直接 `import` 做结构与字段校验。
 * 2. **prompt 会被原样发给模型**，所以里面出现的表名、列名必须是
 *    `skills/fmg-mes-dict/assets/data_dict.json` 里真实存在的标识符——写错的表名
 *    会让模型去猜字段。测试会逐个扫描 prompt 里的拉丁标识符并对照字典断言。
 * 3. `title` / `desc` 走 `t()`，中文原文即 key，英译在
 *    `src/i18n/locales/en-US.part6.js`。**`t()` 的参数是变量，`npm run test:i18n`
 *    扫不到它们**，漏译不会报错，只会在英文界面静默显示中文，所以测试里单独校验。
 * 4. 12 张卡对应 12 种业务类型，每张都挂在一支真实技能上（`skill` 字段），
 *    测试会断言 `skills/<skill>/SKILL.md` 真的存在，技能改名时这里会立刻挂掉。
 * 5. 每张卡带 10 条常用问题（`questions`）：点卡片不会直接提问，而是先展开二级
 *    面板列出这 10 条，点中哪条才回填输入框。问题文本**刻意不做英译**——它会被
 *    原样发给模型，中文提问才能命中业务词表；卡片标题 / 描述仍然中英双语。
 * 6. 问题样例**要短**：二级面板一行一条，长句会折行、读起来也像一整篇需求。
 *    当前长度控制在 24～约 70 字（大致是早期版本的三分之二），只删背景描述，
 *    保留关键表名 / 列名——那是模型取数的锚点，不能为了短把标识符去掉。
 * 7. `hide: true` 的卡片是**数据保留、首页不展示**：`VISIBLE_SUGGESTS` 会过滤掉
 *    它们。这样字典 / SPC / 工单三类的样例与技能映射还在（测试仍会校验），
 *    要重新上首页只需删掉那个标记。
 */

/** @typedef {{ id: string, title: string, desc: string, skill: string, hide?: boolean, questions: ReadonlyArray<string> }} AskSuggest */

/** @type {ReadonlyArray<AskSuggest>} */
export const ASK_SUGGESTS = Object.freeze([
  // 1 追溯 · fmg-mes-trace
  {
    id: 'trace',
    title: '电池包全链路追溯',
    desc: '从电芯到 PACK 的工步、参数、测试记录',
    skill: 'fmg-mes-trace',
    questions: [
      '电池包条码全链路追溯到电芯，按工步列出关键参数和测试结果',
      '这个 BatteryPackCode 在 Pack_StationCrossInfo 里走了哪些 StationCode？各站停留多久',
      '在 Pack_RouteProcessLifeCycle 查这个包的工步链，标出 AttemptNo 大于 1 的重试工步',
      '这个包的 ModuleBarcode 用了哪些电芯？按 CellPosition 列 MaterialBarcode 和 LotNo',
      'Module_CellIncomingData 里这些电芯的电压、内阻、容量分布偏低吗',
      'Pack_BatteryScrew 里每次拧紧的 Torque 和 Angle 是否在上下限内？超差的是哪几个',
      '把实际走过的 StationCode 对齐 Pack_RouteProcess 的 ProcessSort，哪些工步被跳过',
      '这个包 EndTime 减 StartTime 多久？扣掉进出站间隔后真正加工多久',
      'Pack_TestEOL、Pack_TestDCR、Pack_TestProcessInsulate 里这个包的 TestResult 是什么',
      '只有 DataMatrixCode 没有 BatteryPackCode 时，怎么定位到同一个包',
    ],
  },
  // 2 产能 · fmg-mes-oee
  {
    id: 'oee',
    title: 'OEE 与节拍口径',
    desc: '可用率 / 性能 / 良率 怎么算，瓶颈在哪',
    skill: 'fmg-mes-oee',
    questions: [
      '按最近 7 天给我 OEE、节拍和瓶颈工位口径，并给出 SQL',
      '用 Pack_RouteProcessLifeCycle 的 CycleSeconds 算各 StationCode 节拍，瓶颈在哪',
      'Pack_EquipmentStatus 里怎么按停机时长算可用率？给出取数口径',
      'OEE 良率用 Pack_TestEOL 还是 Pack_RouteProcessLifeCycle 的 Result？差多少',
      '按 WorkOrderCode 分组，用 EndTime 对比 Factory_WorkOrder 的 RequiredQty 与 ProducedQty',
      'Pack_RouteProcessLifeCycle 的 Status 和 Result 哪些算有效加工，哪些该剔除',
      '算 UPH 时，Pack_StationCrossInfo 和 Pack_BatteryPackInfo 的时间字段哪个准',
      '同一条产线白班和夜班节拍差多少？按 StartTime 小时段分组',
      '按 ProcessSort 串起工步后，理论节拍和 CycleSeconds 差在哪一站',
      'CycleSeconds 有空值时，用 EndTime 减 StartTime 补算合理吗',
    ],
  },
  // 3 质量指标 · fmg-mes-test-quality
  {
    id: 'fpy',
    title: '一次通过率 FPY',
    desc: '首测事件口径，按测试表与时间范围',
    skill: 'fmg-mes-test-quality',
    questions: [
      '最近 30 天各测试表的一次通过率多少？说清分子分母',
      'Pack_TestEOL、Pack_TestDCR、Pack_TestSoftFlashing 的 TestResult 怎么归一化',
      'Pack_TestOCV 的 IsRetest 怎么参与首测口径？复测包剔不剔',
      '按 StationCode 和 Channel 看，Pack_TestProcessInsulate 的 NG 集中在一个通道吗',
      'Pack_TestCapacity 用 FinishTime 去重会不会影响首测',
      'Pack_TestBoxAir 和 Pack_BoxAirFirstCheck 统计气密该用哪张表',
      'Pack_AppearanceTesting 的 Appearance 和 Result 怎么对应？常见缺陷有哪些',
      'Pack_BatteryCamera 里 IsRework 为真的包，返修复测通过率多少',
      '同一 BatteryPackCode 在测试表有多条记录时，怎么只取首测那条',
      '把外观、气密、绝缘、EOL 四道关做成漏斗，哪一关损失最大',
    ],
  },
  // 4 元数据 · fmg-mes-dict（hide：字典类问题偏运维，不进首页样例）
  {
    id: 'dict',
    title: '数据字典与字段关系',
    desc: '表结构、字段含义、业务关联',
    skill: 'fmg-mes-dict',
    hide: true,
    questions: [
      'Pack_BatteryScrew、Pack_RouteProcess、Pack_BatteryPackInfo 三张表怎么关联？各自的业务键和字段含义是什么',
      'Pack_BatteryPackInfo 的 PackStatus 有哪些取值？每个值的业务含义和流转顺序是什么',
      'Basic_DataDictionary 里的 Code 和 ParentCode 是怎么组织层级码的？给我几个实际例子',
      'Pack_RouteProcessLifeCycle 和 Pack_StationCrossInfo 有什么区别？各自记录的是什么粒度的事件',
      'Factory_WorkOrder 的 FFMDLCXDM、FFMDLGGDM 这些字段是厂级 ERP 带过来的吗？对应什么业务含义',
      'Module_CellIncomingData 和 Module_CellOcvTestData 的电芯主键分别是什么？怎么一一对应',
      'Pack_BatteryMaterial 和 Pack_BatteryMaterialBatch 是什么关系？LotNo 在两边的语义一致吗',
      '哪些表用了 IsDeleted 软删除？统计时忘了过滤会多算多少',
      'Pack_GlueData 里 GlueSpeed 和 GlueSpeedA、GlueSpeedB、GlueSpeedU、GlueSpeedL 的差别是什么',
      'Pack_Welding 和 Pack_WeldingTest 怎么配成一对？有没有唯一键能保证一对一',
    ],
  },
  // 5 统计过程控制 · fmg-mes-spc-cpk（列名 Torque / ScrewBoltNo 属 Pack_BatteryScrew；hide：首页不展示）
  {
    id: 'cpk',
    title: 'CPK / SPC 过程能力',
    desc: 'Cpk、超差 ppm 与双峰识别',
    skill: 'fmg-mes-spc-cpk',
    hide: true,
    questions: [
      'OP30 拧紧扭矩的 Cpk 是多少？按 ScrewBoltNo 分组列出最差的 3 个点位，给出样本量、超差 ppm 和判定档位',
      'Pack_BatteryScrew 的 Torque 用 TorqueMin 和 TorqueMax 当规格上下限算 Cpk 合理吗？还是该用 Pack_RouteProcess 的 ScrewTorqueMin 和 ScrewTorqueMax',
      '按 EquipmentCode 分组对比 Torque 的 Cpk，是不是某台拧紧枪明显更差',
      'Pack_BatteryWeigh 的 Weight 做 SPC 控制图，用移动极差还是均值极差？给出建议的子组大小',
      'Pack_GlueData 的 GlueWidth 画控制图，有没有连续 7 点同侧的规则外异常',
      'Pack_BatteryScrew 的 Angle 分布是不是双峰？按 ScrewProgramNo 分组看是不是来自两套配方',
      'Pack_PoleAddressing 的 TermZDev 做过程能力分析，规格上下限该取哪张配置表',
      'Pp 和 Ppk 跟 Cpk 的差别是什么？用 Pack_Welding 的 WeldOuterPower 举例算一次',
      '包装线有哪些数值列适合做 SPC？按 Pack_RouteProcessParameter 的 UpperControlLimit 和 LowerControlLimit 反查',
      'Pack_TestOCV 的 KMax 和 KMin 做趋势分析，有没有随季节漂移',
    ],
  },
  // 6 根因诊断 · fmg-mes-ng-rootcause
  {
    id: 'rootcause',
    title: 'NG 根因分析',
    desc: '时间→工站→设备→批次 逐层下钻',
    skill: 'fmg-mes-ng-rootcause',
    questions: [
      '最近 7 天 Pack_TestEOL 的 NG 是突变还是渐变？按 StationCode、EquipmentCode 下钻',
      'Pack_AppearanceTesting 的 NG 集中哪类 Appearance 缺陷？是同一批吗',
      'Pack_BatteryCamera 判 NG 的包，是否集中在某个 ProgramNumber',
      '把 Pack_GlueData 的 GelRuptureResult 和 GluingPathResult 拆开，谁是主因',
      'Pack_PoleAddressing 的 MesResult 为 NG 时，PoleCount 和 TermZDev 异常吗',
      '按 WorkOrderCode 和 LotNo 交叉看，NG 跟着某个物料批次走吗',
      'Pack_RouteProcessLifeCycle 里 Result 为 NG 的工步，卡在同一个 ProcessCode 吗',
      'NGCount 大于 0 的工步，下一步在 Pack_TestEOL 更容易 NG 吗',
      '用 ReworkId 挑出返修包，返修前后 NG 原因同类吗',
      '某天 NG 率翻倍，按 EquipmentCode 到站到小时段三步定位',
    ],
  },
  // 7 涂胶工艺 · fmg-mes-gluing（列名均属 Pack_GlueData）
  {
    id: 'gluing',
    title: '涂胶工艺异常',
    desc: '断胶、偏移、宽度超差与参数对照',
    skill: 'fmg-mes-gluing',
    questions: [
      '涂胶 NG 的包，GlueSpeed、GluePressureA、GlueAmountA 跟 OK 包差多少？有断胶吗',
      '按 ProgramCode 分组对比 GlueWidth 和 GlueSpacing 分布，换程序后才变差吗',
      'GelPortTemperature 有没有漂移？胶温异常跟 GlueRatio 偏差同步吗',
      'GlueSpeedA 和 GlueSpeedB 差多少算异常？给个对照口径',
      'LeftMargin 加 RightMargin 是否等于 GlueWidth？校验一下',
      'GelRuptureResult 判 NG 的包，胶量和压力是不是都偏小',
      '不同 EquipmentCode 的涂胶 NG 率对比，哪台设备更差',
      'GlueStartTime 到 GlueEndTime 用时长的包更易 NG 吗',
      '按 TrolleyCode 看涂胶偏移，台车定位是不是主因',
      '用最近一个月数据给我一张涂胶参数与边距的相关性排序',
    ],
  },
  // 8 焊接工艺 · fmg-mes-welding（Pack_Welding × Pack_WeldingTest 配对）
  {
    id: 'welding',
    title: '焊接参数与缺陷',
    desc: '功率、离焦、保护气 对照 熔深与偏移',
    skill: 'fmg-mes-welding',
    questions: [
      '把 Pack_Welding 的 WeldOuterPower 和 Pack_WeldingTest 的 WeldSunken_Min 配对看趋势',
      'WeldShieldGasFlow 低于多少算异常？按设备看趋势',
      'WeldDefocus 和 WeldDefocusComp 的区别是什么',
      'WeldOuterPower 和 WeldInnerPower 的比值稳定吗？偏离时 WeldBulge_Max 变大吗',
      'Pack_PoleCleaning 的 CleanPower 与 WeldOffset_Max 有相关性吗',
      'WeldType 怎么和 WeldFreq、WeldAmp 组合？参数区间多少',
      'Pack_WeldingTest 判 NG 的记录里，WeldLength_Min 极差偏大吗',
      '按 StationCode 和 Location 看焊接 NG 分布，集中在哪',
      'WeldNum 和 WeldSunken_Min 是什么关系',
      '焊接参数没有规格上下限，该去 Pack_RouteProcessParameter 还是 Pack_StationParamInfo 取',
    ],
  },
  // 9 计划 / BOM · fmg-mes-workorder-bom（hide：首页不展示）
  {
    id: 'workorder',
    title: '工单进度与齐套',
    desc: '实际下线口径、超产与缺料清单',
    skill: 'fmg-mes-workorder-bom',
    hide: true,
    questions: [
      '这单工单做到哪了？按 Pack_BatteryPackInfo 实际下线算完成率，找出零产出和超产，再按 BOM 列缺料清单',
      '把 Factory_WorkOrder 的 PlanStart 和 PlanEnd 跟实际下线时间比一比，哪些工单已经逾期',
      'OrderStatus 和 OrderType 有哪些取值？哪些状态算已关闭，不能再报工',
      '按 Factory_BomItem 展开这单工单的物料，Quantity 乘 RequiredQty 得到理论用量，再和 Pack_BatteryMaterial 的实际消耗对账',
      'Factory_BomMain 的 Version 和 IsDisable 怎么用？工单绑定的是哪一版的 BOM',
      '同一个 WorkOrderCode，在 Pack_BatteryPackInfo 里的下线数和 Factory_WorkOrder 的 ProducedQty 差多少',
      'IslastOrder 标记的包是什么含义？尾单统计要不要单独处理',
      '按计划开工时间排产，哪些工单的物料还没齐套，缺料明细按 MaterialCode 汇总',
      'Factory_Product 的 BomCode 和 PathCode 怎么把工单、BOM 和工艺路线串起来',
      '给我一张工单执行看板：计划量、下线量、良品量、齐套率，四个数分别从哪张表取',
    ],
  },
  // 10 物料批次 · fmg-mes-material-bind
  {
    id: 'material',
    title: '物料批次与超期上料',
    desc: '批次消耗、过期料、未解绑对账',
    skill: 'fmg-mes-material-bind',
    questions: [
      '某个 LotNo 的物料装到哪些包？有过期或未解绑的吗，数量对得上吗',
      'Pack_BatteryMaterialBatch 里 IsRunout 和 IsDown 什么口径',
      'ConsumeNum 和 Quantity 的差值代表什么？有超耗吗',
      'Module_ModuleMaterial 里 BindTime 有值、UnbindTime 为空的电芯怎么算',
      '按 MaterialType 看用量和报废，哪类损耗最高',
      'LotCount 和 DownQuantity 对不上时，问题出在哪',
      'IsForced 为真的批次算强制上料吗？过期风险怎么统计',
      '同一个 MaterialSerialNo 出现在多个包上，是重复绑定吗',
      'Factory_Material 和 Pack_BatteryMaterial 关联，有没有用未建档物料',
      '上料防错：LotNo 和 ProductNo 不匹配的记录有多少',
    ],
  },
  // 11 系统集成 · fmg-mes-integration
  {
    id: 'integration',
    title: '接口推送健康度',
    desc: '报工、工单、叫料 成功率与积压',
    skill: 'fmg-mes-integration',
    questions: [
      '昨天报工接口成功率多少？PushStatus 不等于 1 且 RetryCount 大于等于 3 的积压有哪些',
      'LOG_StationCrossPushLog 进站和出站哪侧失败率高',
      'LOG_TransportRequestPushLog 里重试多的叫料任务集中在某处吗',
      'LOG_WorkOrderReceiveLog 的 TotalCount 和 SuccessCount 对不上时怎么定位',
      'Factory_BhTraceLog 的 IsSuccess 为假时，PushCount 说明什么',
      'Module_MesCellFetchLog 的 elapsed_ms 有没有变慢',
      'mes_upload_log_mes_log 里 http 非 200 的记录集中在哪',
      '按 PushStatus 和 ResponseCode 交叉统计，哪类错误最多',
      'FirstPushTime 到 LastPushTime 就是重试耗时吗',
      '接口漏推怎么排查？给我一段按产品码对账的 SQL',
    ],
  },
  // 12 数据治理 · fmg-mes-data-audit（列名均属 Pack_BatteryPackInfo）
  {
    id: 'dataquality',
    title: '数据质量体检',
    desc: '孤儿码、重复键、时序倒挂与空值',
    skill: 'fmg-mes-data-audit',
    questions: [
      '做一次数据质量体检：孤儿码、重复包码、时序倒挂各有多少',
      'Pack_BatteryPackInfo 里 PackStatus 和 EndTime 是否自相矛盾',
      'Pack_RouteProcessLifeCycle 里 Status 无效但 InvalidReason 为空的有多少',
      '子表有 BatteryPackCode 但主表没有的孤儿记录有多少',
      'Pack_StationCrossInfo 里 InBoundTime 有值但 OutBoundTime 为空的卡在哪站',
      '各表 CreateTime 和 ModifyTime 倒挂的记录有多少',
      'Module_ModuleMaterial 的 CellPosition 有没有重复占用',
      'Pack_BatteryPackInfo 里 IsUnbind 和 PackStatus 有哪些非法组合',
      '统计各表最近 30 天的新增记录量，看哪张表停了',
      '给一份数据质量评分：完整性、唯一性、时序、引用四项',
    ],
  },
]);

export default ASK_SUGGESTS;

/** 首页实际展示的卡片：过滤掉 `hide: true` 的，其余顺序不变 */
export const VISIBLE_SUGGESTS = Object.freeze(ASK_SUGGESTS.filter((s) => !s.hide));
