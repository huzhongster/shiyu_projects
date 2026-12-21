/**
 * 质量数据存证与追溯 —— 正向追溯 / 反向追溯样例页内置数据。
 *
 * 数据与 `docs/质量数据存证与追溯_正向追溯样例.html`、
 * `docs/质量数据存证与追溯_反向追溯样例.html` 完全一致（两份样例的 DATA 相同）：
 *   - 5 台异常 VIN 的 JMES 拧紧记录（工位 / 拧紧号 / 规格 / 实测 / 判定）
 *   - 正向追溯的 3 个批次口径（ALL / 铰链 261C0000 / 限位器 26C72713）
 *   - 反向追溯的批次、供应商、紧固件固定节点与明细
 *
 * 富文本统一用 token 数组描述，由 `TraceRich.vue` 渲染，不使用 v-html：
 *   { t }  普通文本   { b } 加粗   { m } 等宽强调   { eq } 等宽设备号
 *   { d }  弱化文本   { ng } 危险色加粗   { wn } 警告色加粗
 */

export const VIN_DATA = {
  JTV0012841: {
    vin: 'LJ1H6B3U5TH105016',
    recs: [
      { station: 'SCR_FL_21L_002', desc: '(MPV)固定左门限位器到车身', job: 11, batch: 12, tmin: 24.5, tmax: 45, torque: 29.12, amin: 17, amax: 23, angle: 20, no: 54686, ok: true },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 23.84, amin: 10, amax: 250, angle: 73, no: 100765, ok: true },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 12.4, amin: 10, amax: 250, angle: 2, no: 100766, ok: false },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 5.15, amin: 10, amax: 250, angle: 0, no: 100767, ok: false },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 23.87, amin: 10, amax: 250, angle: 61, no: 100769, ok: true },
    ],
  },
  JTV0012948: {
    vin: 'LJ1H6B3U6TH105123',
    recs: [
      { station: 'SCR_FL_21L_002', desc: '(MPV)固定左门限位器到车身', job: 11, batch: 12, tmin: 24.5, tmax: 45, torque: 7.61, amin: 0, amax: 0, angle: 0, no: 53932, ok: false },
      { station: 'SCR_FL_21L_002', desc: '(MPV)固定左门限位器到车身', job: 11, batch: 12, tmin: 24.5, tmax: 45, torque: 28.45, amin: 17, amax: 23, angle: 20, no: 53934, ok: true },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 23.74, amin: 10, amax: 250, angle: 74, no: 99289, ok: true },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 23.11, amin: 10, amax: 250, angle: 70, no: 99290, ok: true },
    ],
  },
  JTV0012714: {
    vin: 'LJ1H6B3U4TH104889',
    recs: [
      { station: 'SCR_FL_21L_002', desc: '(MPV)固定左门限位器到车身', job: 11, batch: 12, tmin: 0, tmax: 0, torque: 10.75, amin: 20, amax: 300, angle: 7, no: 53697, ok: false },
      { station: 'SCR_FL_21L_002', desc: '(MPV)固定左门限位器到车身', job: 11, batch: 12, tmin: 24.5, tmax: 45, torque: 28.68, amin: 17, amax: 23, angle: 20, no: 53698, ok: true },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 23.02, amin: 10, amax: 250, angle: 57, no: 98838, ok: true },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 23.03, amin: 10, amax: 250, angle: 79, no: 98839, ok: true },
    ],
  },
  JTV0013109: {
    vin: 'LJ1H6B3U8TH105284',
    recs: [
      { station: 'SCR_FL_21L_002', desc: '(MPV)固定左门限位器到车身', job: 11, batch: 12, tmin: 24.5, tmax: 45, torque: 27.21, amin: 17, amax: 23, angle: 15, no: 54147, ok: false },
      { station: 'SCR_FL_21L_002', desc: '(MPV)固定左门限位器到车身', job: 11, batch: 12, tmin: 24.5, tmax: 45, torque: 28.47, amin: 17, amax: 23, angle: 20, no: 54149, ok: true },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 23.9, amin: 10, amax: 250, angle: 69, no: 99711, ok: true },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 23.89, amin: 10, amax: 250, angle: 94, no: 99712, ok: true },
    ],
  },
  JTV0014675: {
    vin: 'LJ1H6B3U7TH106605',
    recs: [
      { station: 'SCR_FL_21L_002', desc: '(MPV)固定左门限位器到车身', job: 11, batch: 11, tmin: 0, tmax: 0, torque: 11.83, amin: 20, amax: 300, angle: 23, no: 56223, ok: false },
      { station: 'SCR_FL_21L_002', desc: '(MPV)固定左门限位器到车身', job: 11, batch: 11, tmin: 24.5, tmax: 45, torque: 26.97, amin: 17, amax: 23, angle: 20, no: 56224, ok: true },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 23.01, amin: 10, amax: 250, angle: 75, no: 103788, ok: true },
      { station: 'SCR_FL_22L_002', desc: '(MPV)固定铰链锁紧螺栓到车身（左）', job: 11, batch: 11, tmin: 20, tmax: 26, torque: 23.01, amin: 10, amax: 250, angle: 63, no: 103789, ok: true },
    ],
  },
};

export const STATION_CODES = {
  HINGE: 'SCR_FL_22L_002',
  LIMITER: 'SCR_FL_21L_002',
};

/** 正向追溯批次口径（下拉 + 追溯行 + 胶囊） */
export const BATCHES = [
  {
    id: 'all',
    label: 'ALL · 全部批次（左前门两工位 · JMES 全量）',
    tag: { text: '全量口径', cls: '' },
    station: null,
    pills: [
      [{ t: '批次涉及车辆 ' }, { b: '2,262' }, { t: ' 台' }],
      [{ t: '拧紧记录 ' }, { b: '6,801' }, { t: ' 条' }],
      [{ t: 'NOK 车辆 ' }, { b: '5' }, { t: ' 台 / ' }, { b: '6' }, { t: ' 条' }],
    ],
    rows: [
      { badge: '批', k: '批次', segs: [{ m: 'ALL' }, { t: ' ' }, { d: '批次范围 · 左前门限位器 6109100X8V010A / 上·下铰链总成 6106100X8V0100、6106300X8V0100' }] },
      { badge: '供', k: '物料层级', segs: [{ t: 'T1 · 总成件（限位器总成 / 上·下铰链总成）+ 紧固件（6106103X8W0100 / Q1840820F62SM）' }] },
      { badge: '供', k: '一级供应商', segs: [{ t: '安徽爱德夏 ' }, { d: 'HW0035 · 铰链总成' }, { t: '　｜　斯泰必鲁斯（浙江） ' }, { d: 'HW0129 · 限位器总成' }] },
      { badge: '供', k: '二级/三级', segs: [{ t: '页片冲压 / 销轴 / 螺纹孔加工 / 钢材与涂覆 ' }, { d: '· 待穿透（T2/T3 无系统字段）' }] },
      { badge: '供', k: '关联设备', segs: [{ eq: 'SCR_FL_22L_002 · JOB 11 · 程序组 11' }, { t: '　/　' }, { eq: 'SCR_FL_21L_002 · JOB 11 · 程序组 11/12' }] },
      { badge: '供', k: '影响范围', segs: [{ t: '2,262 台车 · 6,801 条拧紧记录 · NOK 车辆 5 台 / 6 条（限位器 4 台、铰链 1 台）' }] },
    ],
  },
  {
    id: '261C0000',
    label: '261C0000 · 左前门上/下铰链总成（安徽爱德夏 HW0035）',
    tag: { text: '含 NG 批次 25/480', cls: 'ng' },
    station: STATION_CODES.HINGE,
    pills: [
      [{ t: '批次涉及车辆 ' }, { b: '2,262' }, { t: ' 台' }],
      [{ t: '铰链工位记录 ' }, { b: '4,526' }, { t: ' 条' }],
      [{ t: 'NOK 车辆 ' }, { b: '1' }, { t: ' 台 / ' }, { b: '2' }, { t: ' 条' }],
    ],
    rows: [
      { badge: '批', k: '铰链总成', segs: [{ t: '批次 ' }, { m: '261C0000' }, { t: ' ' }, { d: '· 左前门上铰链总成 6106100X8V0100 / 下铰链总成 6106300X8V0100 · BOM L3 · 焊装' }] },
      { badge: '供', k: '物料层级', segs: [{ t: 'T1 · 铰链总成（采购件-Buy）' }] },
      { badge: '供', k: '一级供应商', segs: [{ t: '安徽爱德夏汽车零部件 ' }, { d: 'HW0035 · PPM 2026-08 5,454 → 2026-09 21,927' }] },
      { badge: '供', k: '二级/三级', segs: [{ t: '页片冲压 / 销轴 / 衬套 / 螺纹孔加工 / 钢材与涂覆 ' }, { d: '· 待穿透' }] },
      { badge: '供', k: '关联设备', segs: [{ eq: 'SCR_FL_22L_002 · JOB 11 · 程序组 11' }, { t: ' ' }, { d: '（左铰链锁紧螺栓拧紧工位）' }] },
      { badge: '供', k: '影响范围', segs: [{ t: '2,262 台车 · 4,526 条铰链拧紧记录 · 台账 2026-08-10 抽检 25/480 NG（上 8/240、下 17/240）· NOK 车辆 1 台 / 2 条' }] },
    ],
  },
  {
    id: '26C72713',
    label: '26C72713 · 左前门限位器总成（斯泰必鲁斯（浙江） HW0129）',
    tag: { text: '合格批次 0/480', cls: 'ok' },
    station: STATION_CODES.LIMITER,
    pills: [
      [{ t: '批次涉及车辆 ' }, { b: '2,262' }, { t: ' 台' }],
      [{ t: '限位器工位记录 ' }, { b: '2,275' }, { t: ' 条' }],
      [{ t: 'NOK 车辆 ' }, { b: '4' }, { t: ' 台 / ' }, { b: '4' }, { t: ' 条' }],
    ],
    rows: [
      { badge: '批', k: '限位器总成', segs: [{ t: '批次 ' }, { m: '26C72713' }, { t: ' ' }, { d: '· 左前门限位器总成 6109100X8V010A · BOM L1 · 总装 · 2026-12 在库 480 件 0 NG（同批另 26C62712）' }] },
      { badge: '供', k: '物料层级', segs: [{ t: 'T1 · 限位器总成（采购件-Buy）+ 标准件螺栓 Q1840820F62SM（台账 0 条，待补）' }] },
      { badge: '供', k: '一级供应商', segs: [{ t: '斯泰必鲁斯（浙江） ' }, { d: 'HW0129 · 2026-12 单件 94.8% / 批次 88.9%（厂级，含全部物料）' }] },
      { badge: '供', k: '二级/三级', segs: [{ t: '限位器内部件（弹簧 / 壳体 / 臂）/ 紧固件 / 涂覆 ' }, { d: '· 待穿透' }] },
      { badge: '供', k: '关联设备', segs: [{ eq: 'SCR_FL_21L_002 · JOB 11 · 程序组 11/12' }, { t: ' ' }, { d: '（左门限位器拧紧工位）' }] },
      { badge: '供', k: '影响范围', segs: [{ t: '2,262 台车 · 2,275 条限位器拧紧记录 · 台账 94 批 / 8,935 件 / 0 NG · NOK 车辆 4 台 / 4 条' }] },
    ],
  },
];

/** 反向追溯固定节点（批次 / T1 / T2 / T3 / 紧固件） */
export const DEMO_FIXED = {
  hingeLot: {
    main: '261C0000',
    label: '待 VIN—批次绑定',
    sub: '物料批次 · 上/下铰链总成 6106100X8V0100 / 6106300X8V0100 · BOM L3 · 焊装',
    status: 'NG 25/480',
    tone: 'ng',
  },
  hingeT1: {
    main: '安徽爱德夏汽车零部件（T1）',
    sub: '供应商 · T1 · HW0035 · 左前门上/下铰链总成',
    status: 'PPM 21,927',
    tone: 'ng',
  },
  hingeT2: {
    main: '页片冲压 / 销轴 / 螺纹孔加工（T2）',
    sub: '供应商 · 二级 · 待穿透（按 T1 总成 BOM 拆解）',
    status: '待穿透',
    tone: 'warn',
  },
  hingeT3: {
    main: '钢材炉号 / 热处理 / 表面涂覆（T3）',
    sub: '供应商 · 三级 · 待穿透',
    status: '待穿透',
    tone: 'warn',
  },
  limLot: {
    main: '49 批（26C72713 / 26C62712 等）',
    label: '待 VIN—批次绑定',
    sub: '物料批次 · 6109100X8V010A 左前门限位器总成 · BOM L1 · 总装',
    status: '0 / 8,935 NG',
    tone: 'ok',
  },
  limT1: {
    main: '斯泰必鲁斯（浙江）（T1）',
    sub: '供应商 · T1 · HW0129 · 左前门限位器总成',
    status: '2026-12 批次 88.9%',
    tone: 'warn',
  },
  limT2: {
    main: '限位器内部件（弹簧 / 壳体 / 臂）（T2）',
    sub: '供应商 · 二级 · 待穿透',
    status: '待穿透',
    tone: 'warn',
  },
  fastener: {
    main: '6106103X8W0100 / Q1840820F62SM',
    sub: '紧固件 · 来料台账 0 条 · 待补',
    status: '数据缺失',
    tone: 'warn',
  },
};

/** 反向追溯节点明细（键值对：[标签, token 数组]） */
export const NODE_DETAIL = {
  hingeLot: [
    ['物料编码', [{ b: '6106100X8V0100' }, { t: ' 左前门上铰链总成 ｜ ' }, { b: '6106300X8V0100' }, { t: ' 左前门下铰链总成' }]],
    ['台账批次', [{ b: '261C0000' }, { t: '（2026-02-11 ~ 2026-12-09，80 条台账，9,484 × 2 套；批次号粒度粗）' }]],
    ['2026-08-10 抽检', [{ t: '报告 JHJY-20260810-0550：上铰链 8 / 240 NG（3.3%）；JHJY-20260810-0530：下铰链 17 / 240 NG（7.1%）；合计 ' }, { ng: '25 / 480 = 5.2%' }]],
    ['全期 NG', [{ t: '26 件（另 2026-02-11 下铰链 1 / 92）；子串族合计 239 条 / 64,418 件 / 29 NG' }]],
    ['绑定状态', [{ t: 'JMES 无零件批次字段，台账无 VIN 字段 → ' }, { b: '待 MES 扫码绑定确认' }]],
  ],
  hingeT1: [
    ['供应商', [{ t: '安徽爱德夏汽车零部件有限公司 · ' }, { b: 'HW0035' }]],
    ['PPM（2026）', [{ t: '08 月 5,454 → 09 月 ' }, { ng: '21,927' }, { t: '（18 个月峰值）→ 10~12 月 0' }]],
    ['单件合格率', [{ t: '2026-08 99.7% ｜ 2026-09 97.6% ｜ 2026-10~12 100%' }]],
    ['批次合格率', [{ t: '2026-08 91.1% ｜ 2026-09 94.7% ｜ 2026-10~12 100%' }]],
    ['来源', [{ t: '月度指标 3 张（厂级，含该供应商全部物料）' }]],
  ],
  hingeT2: [
    ['穿透方式', [{ t: '按 T1 总成的 BOM 拆解：页片冲压 / 销轴 / 衬套 / 螺纹孔加工' }]],
    ['需索取', [{ t: '8D、真实生产批 / 炉号、尺寸 CPK、螺纹通止规、启闭力矩' }]],
    ['状态', [{ t: '本批 4 份文件无 T2 字段 → 待穿透，不编造供应商名称' }]],
  ],
  hingeT3: [
    ['穿透方式', [{ t: '盘条炉号 / 热处理曲线 / 涂覆工艺（按图纸）' }]],
    ['需索取', [{ t: '材质证明、力学性能、硬度 / 金相、涂层膜厚、盐雾' }]],
    ['状态', [{ t: '待穿透' }]],
  ],
  limLot: [
    ['物料编码', [{ b: '6109100X8V010A' }, { t: ' 左前门限位器总成（BOM L1 · 1 件 · 总装 · VPPS 55.01.05）' }]],
    ['台账批次', [{ t: '49 个批次 / 94 行 / 8,935 件 / 0 NG（2026-02-12 ~ 2026-12-08）；2026-12 在库 480 件全合格' }]],
    ['子串族', [{ t: '6109100* 132 行 / 12,821 件 / 1 NG（NG 在嘉兴敏惠 X8W 旧版 20250514 批）' }]],
    ['绑定状态', [{ t: 'JMES 的「批次号」11/12 为程序组号，非物料批次 → ' }, { b: '待 MES 绑定' }]],
  ],
  limT1: [
    ['供应商', [{ t: '斯泰必鲁斯（浙江）有限公司 · ' }, { b: 'HW0129' }]],
    ['2026-12 指标', [{ t: '单件合格率 ' }, { wn: '94.8%' }, { t: '（-5.2pt）｜ 批次合格率 ' }, { wn: '88.9%' }, { t: '（-11.1pt）｜ PPM 0' }]],
    ['物料级', [{ t: '限位器 6109100X8V010A 当月 480 件 0 NG → 厂级下滑来自其他物料，需按物料级展开' }]],
    ['子串族', [{ t: '108 条 / 9,242 件 / 0 NG（含 X8X 旧版）' }]],
  ],
  limT2: [
    ['穿透方式', [{ t: '按限位器总成 BOM 拆解：内部弹簧 / 壳体 / 臂 / 铆接' }]],
    ['需索取', [{ t: '弹簧力值 Cpk、壳体尺寸、铆接与润滑记录、8D' }]],
    ['状态', [{ t: '本批文件无 T2 字段 → 待穿透' }]],
  ],
  fastener: [
    ['铰链锁紧螺栓', [{ b: '6106103X8W0100' }, { t: ' · BOM L1 · 2 件/车 · 总装 · FNA 6106-A0003（页片与车身页片连接）' }]],
    ['标准件螺栓', [{ b: 'Q1840820F62SM' }, { t: ' · BOM 精确命中第 1618/1619 行（冷却模块：进水管18 1 颗/车、三通阀2 2 颗/车）' }]],
    ['台账命中', [{ t: '全量 8,516 行：物料编码含 Q184 = 0、6106103 = 0；名称含 螺栓 / 标准件 = 0 → ' }, { ng: '紧固件未纳入外协件台账' }]],
    ['待补', [{ t: '紧固件 T1、批次、质保书、摩擦系数、氢脆 / 通止规记录' }]],
  ],
};

/** 与原型一致的数值裁剪：最多两位小数，去掉多余的 0 */
export const fmtNum = (n) => (Math.round(n * 100) / 100).toString();
