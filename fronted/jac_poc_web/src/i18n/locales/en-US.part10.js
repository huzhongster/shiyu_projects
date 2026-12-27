/**
 * 中→英扁平字典 · 第 10 批（拧紧质量分析与过程能力评估）
 *
 * 拧紧分析的 5 个子页 + 2 个公共组件用到的中文原句。注意跟 `/spc`
 * （涂装参数）不同：这里的"规格限来源""控制限/规格限"是两套独立概念，
 * 英文也必须分开译（spec limits vs control limits），否则英文界面会把
 * 「受控但能力不足」读成「超规格」。
 */
export default {
  /* ── 菜单 / 页面标题（语义键已在 en-US.js 的 menu/title/sub 里） ── */
  '拧紧实时曲线（扭矩 / 角度 / 旋入角）': 'Tightening realtime trend (torque / angle / rundown)',
  '拧紧实时曲线加载失败': 'Failed to load tightening trend',
  '拧紧 SPC 控制图与过程能力': 'Tightening SPC control chart & process capability',
  '拧紧结果明细与超差标记': 'Tightening result detail & out-of-spec flags',
  '按拧紧枪汇总与横向比较': 'Per-tool summary & benchmark',
  '根因分析（供应商下层穿透）': 'Root cause analysis (supplier drill-down)',
  '拧紧筛选项加载失败：': 'Failed to load tightening filters: ',

  /* ── 时间区间选择条 ── */
  '时间区间快选': 'Time range presets',
  '近 1 小时': 'Last 1 h',
  '近 8 小时': 'Last 8 h',
  '近 24 小时': 'Last 24 h',
  '近 7 天': 'Last 7 days',
  '近 30 天': 'Last 30 days',
  '全部数据': 'All data',
  '开始时间': 'Start time',
  '结束时间': 'End time',
  '聚合粒度': 'Aggregation',
  '状态过滤': 'Status filter',
  '全部状态': 'All statuses',
  '仅 OK': 'OK only',
  '仅 NOK': 'NOK only',
  '原始点': 'Raw points',
  '每 {n} 分钟': 'Every {n} min',
  '每 {n} 小时': 'Every {n} h',
  '{n} 小时': '{n} h',
  '{n} 天': '{n} d',
  '应用': 'Apply',
  '加载中…': 'Loading…',
  '回到最新': 'Back to latest',
  '数据可用区间 {min} ~ {max}（共 {n} 条结果）。窗口默认以最新数据时间为锚点，而不是本机当前时间。':
    'Available data range {min} ~ {max} ({n} results). Default windows anchor to the latest data timestamp, not the local clock.',
  '图表内拖动缩放手柄只影响视图，不重新取数；要换统计区间请用上面的按钮或时间框。':
    'Dragging the zoom handles inside a chart only changes the view; use the buttons or time inputs above to change the statistics window.',
  '单次取数上限 {n} 条，超出只加载最近的部分并在上方提示。':
    'One request loads at most {n} rows; anything beyond is trimmed to the most recent part and flagged above.',

  /* ── 数据点过多（截断）黄条 ── */
  '数据点过多：单次最多加载 {limit} 条，已截断为最近 {returned} 条':
    'Too many data points: at most {limit} rows per request, truncated to the {returned} most recent',
  '所选区间 {hours} 小时，实际覆盖 {start} ~ {end}。控制限与 Cpk 只代表这一段样本，仅供参考。':
    'Requested window: {hours} h; actually covered {start} ~ {end}. Control limits and Cpk describe this tail only — for reference only.',
  '请缩小时间范围，或改用更大的聚合粒度后重试。':
    'Narrow the time range, or switch to a coarser aggregation, and try again.',
  '改为 1 小时聚合': 'Use 1-hour aggregation',

  /* ── 共用：选择器 / 表头 ── */
  '选择拧紧枪': 'Select tightening tool',
  '选择指标': 'Select metric',
  '刷新': 'Refresh',
  '重新加载': 'Reload',
  '时间': 'Time',
  '数值': 'Value',
  '聚合样本': 'Aggregated samples',
  '桶内最小': 'Bucket min',
  '桶内最大': 'Bucket max',
  '按时间倒序': 'Newest first',
  '按时间升序': 'Oldest first',
  '按样本量降序': 'By sample size, descending',
  '样本 n': 'Sample n',
  '均值': 'Mean',
  'σ（组内）': 'σ (within)',
  'σ（整体）': 'σ (overall)',
  '极值': 'Min ~ max',
  '规格限': 'Spec limits',
  '规格限来源': 'Spec limit source',
  '能力等级': 'Capability grade',
  '超规格': 'Out of spec',
  '超上限': 'Over USL',
  '低于下限': 'Below LSL',
  '超物理上限': 'Over physical cap',
  '样本不足，暂不评价能力': 'Insufficient samples; capability not evaluated',
  '枪级覆盖': 'Tool override',
  '程序参数': 'Program parameters',
  '配置基准': 'Config baseline',
  '统计退化': 'Statistical fallback',
  '无': 'None',

  /* ── 实时曲线页 ── */
  '三个指标联动': 'All three metrics',
  '窗口内 {n} 条结果：OK {ok} / NOK {nok} / 其他 {other}':
    'Window has {n} results: OK {ok} / NOK {nok} / other {other}',
  '窗口内最近 {n} 条结果': 'Latest {n} results in window',
  '统计与过程能力（随所选区间实时计算）':
    'Statistics & capability (computed for the selected window)',
  '该区间没有可统计的样本': 'No samples to summarise in this window',
  '该区间没有拧紧结果': 'No tightening results in this window',
  '该区间没有拧紧结果，试试放大时间范围或改用「全部状态」':
    'No tightening results in this window; widen the range or switch to "all statuses"',
  '{n} 点': '{n} pts',

  /* ── 控制图页 ── */
  '控制图加载失败': 'Failed to load control chart',
  '控制限（CL/UCL/LCL）由窗口内数据按移动极差 σ 现算，反映「过程是否稳定」；规格限（USL/LSL）来自程序参数或配置基准，反映「是否满足要求」。两者叠加才能区分「受控但能力不足」与「失控」。':
    'Control limits (CL/UCL/LCL) are computed from the window using the moving-range sigma and describe process stability; spec limits (USL/LSL) come from program parameters or the config baseline and describe conformance. Only both together separate "in control but incapable" from "out of control".',
  '过程能力（Cp / Cpk / Pp / Ppk）': 'Process capability (Cp / Cpk / Pp / Ppk)',
  '判异规则命中（Nelson 规则，共 {n} 条规则被触发）':
    'Rule violations (Nelson rules, {n} triggered)',
  '存在红灯级判异': 'Red-level violations present',
  '无红灯级判异': 'No red-level violations',
  '规则': 'Rule',
  '说明': 'Description',
  '命中点数': 'Points hit',
  '级别': 'Level',
  '该区间未触发判异规则': 'No rules triggered in this window',
  '判异点位明细（最多列出 100 条）': 'Rule-violation points (up to 100 rows)',
  '序号': '#',
  '命中规则': 'Rules hit',
  '无判异点位': 'No violating points',
  '该区间没有可绘制控制图的样本（至少需要 8 个点）':
    'Not enough samples for a control chart (at least 8 points)',

  /* ── 逐枪汇总页 ── */
  '汇总数据加载失败': 'Failed to load summary',
  '共 {n} 把枪 / {rows} 条结果': '{rows} tools · {n} results',
  '统一规格限 {lsl} ~ {usl}（来源：{src}）': 'Common spec limits {lsl} ~ {usl} (source: {src})',
  '显示前': 'Show top',
  '把枪': 'tools',
  '最差枪（Cpk 最低）': 'Worst tool (lowest Cpk)',
  '最好枪（Cpk 最高）': 'Best tool (highest Cpk)',
  '序列号': 'Serial number',
  'Cpk / 等级': 'Cpk / grade',
  'NOK 率': 'NOK rate',
  '逐枪统计（点击行查看该枪结果明细）':
    'Per-tool statistics (click a row for its result detail)',
  '点击查看该枪明细': "Click to view this tool's detail",
  '设备标识': 'Identifier',
  '等级': 'Grade',
  '上限': 'Max torque',

  /* ── 明细页 ── */
  '明细加载失败': 'Failed to load detail',
  '共 {n} 条结果，当前第 {p} / {pages} 页': '{n} results · page {p} / {pages}',
  '共 {n} 条': '{n} records',
  '判定依据 {lsl} ~ {usl}': 'Judged against {lsl} ~ {usl}',
  '每页': 'Per page',
  '结果ID': 'Result ID',
  '程序': 'Program',
  '台位 / 工位': 'Unit / position',
  '扭矩 (Nm)': 'Torque (Nm)',
  '角度 (°)': 'Angle (°)',
  '旋入角 (°)': 'Rundown angle (°)',
  '判定': 'Verdict',
  '合格': 'In spec',
  '超差': 'Out of spec',
  '状态': 'Status',
  '明细分页': 'Detail pagination',

  /* ── 根因分析占位页 ── */
  '能力未交付': 'Not delivered yet',
  '拧紧质量的根因链需要把「单条拧紧结果」串到「紧固件批次」再到「供应商」，本页的数据依赖尚未接入，因此当前只做占位说明，不产出任何结论。':
    'A tightening root-cause chain needs each result linked to a fastener lot and then to a supplier. Those links are not connected yet, so this page only explains the gap and draws no conclusions.',
  '当前已具备 / 仍缺失的数据': 'Data available / still missing',
  '环节': 'Stage',
  '数据来源': 'Data source',
  '已具备': 'Available',
  '待接入': 'Not connected',
  '接口探测结果': 'Endpoint probe result',
  '重新探测': 'Probe again',
  '探测中…': 'Probing…',
  '接口返回：': 'Endpoint returned: ',
  '错误码': 'Error code',
  '交付阶段': 'Delivery phase',
  '缺失依赖': 'Missing dependency',
  '接口已可用，可在此接入供应商穿透分析。':
    'Endpoint is available; supplier drill-down can be wired in here.',
  '拧紧结果（扭矩 / 角度 / 旋入角）': 'Tightening results (torque / angle / rundown)',
  '枪 / 程序 / 台位': 'Tool / program / unit',
  '紧固件批次': 'Fastener lot',
  '紧固件 → 供应商': 'Fastener → supplier',
  '结果 → VIN 车辆': 'Result → VIN',
  '已接入，本页所有曲线与能力指数均源于此':
    'Connected; every curve and capability index on this page comes from it',
  '已接入，逐枪分组与程序限值判定可用':
    'Connected; per-tool grouping and program-limit judging work',
  '需要 MES 上料记录按台位+时间窗回填批次号':
    'Needs MES loading records to backfill lot numbers per unit and time window',
  '供应商穿透分析的最后一跳，缺失时无法归因到来料':
    'The last hop of supplier drill-down; without it nothing can be attributed to incoming material',
  '缺少时无法回答"哪几台车受影响"':
    'Without it we cannot answer which vehicles are affected',

  /* ── 明细页：判定依据 / 状态依据 ── */
  '判定依据': 'Verdict basis',
  '状态依据': 'Status basis',
  '判定依据：配置限 {range} {unit}': 'Verdict basis: config limit {range} {unit}',
  '判定依据：{metric} 实测值 {value} 在配置规格限 {range} {unit} 内':
    'Verdict basis: {metric} measured {value} is within config spec limits {range} {unit}',
  '判定依据：{metric} 实测值 {value} 超出配置规格限 {range} {unit}':
    'Verdict basis: {metric} measured {value} is outside config spec limits {range} {unit}',
  '判定依据：缺少实测值或规格限，无法判定':
    'Verdict basis: missing measured value or spec limits; cannot judge',
  '按当前指标「{metric}」的指标级配置规格限 {range} {unit} 逐行比对（来源 conf/tightening_limits.json，不使用 ProgramParameter 限值）：实测值在区间内判为合格，低于下限或高于上限判为超差；与 ToolsNet 状态码相互独立。':
    'Compares each row against the metric-level configured spec limits {range} {unit} for “{metric}” (source: conf/tightening_limits.json; ProgramParameter limits are not used): within range = in spec, below LSL or above USL = out of spec. Independent of the ToolsNet status code.',
  '状态依据：LanguageConstant 白名单': 'Status basis: LanguageConstant whitelist',
  '状态码取自 ToolsNet ACDC.ResultStatusType.LanguageConstant（不按状态 ID 判定），颜色按配置白名单归类：绿色=OK 组，红色=NOK 组，灰色=其他过程状态（不参与良品率统计）。':
    'Status code comes from ToolsNet ACDC.ResultStatusType.LanguageConstant (not status ID), classified by configured whitelist: green = OK group, red = NOK group, gray = other process status (excluded from yield statistics).',
  'OK 白名单': 'OK whitelist',
  'NOK 白名单': 'NOK whitelist',
  '非拧紧/其他状态': 'Non-tightening / other',
  '状态依据：{code} 命中 OK 白名单（按 LanguageConstant 匹配）':
    'Status basis: {code} is in the OK whitelist (matched by LanguageConstant)',
  '状态依据：{code} 命中 NOK 白名单（按 LanguageConstant 匹配）':
    'Status basis: {code} is in the NOK whitelist (matched by LanguageConstant)',
  '状态依据：{code} 不在 OK/NOK 白名单，归为其他状态（不计入良品率）':
    'Status basis: {code} is not in the OK/NOK whitelist and is classified as other (excluded from yield)',
  '状态依据：无状态码，归为其他状态': 'Status basis: no status code; classified as other',
  '未判定': 'Not judged',
  '实测值': 'Measured value',
  '无实测值/规格限': 'No value / spec limits',
  '无实测值': 'No measured value',
  '{v} < 下限 {limit}': '{v} < LSL {limit}',
  '{v} > 上限 {limit}': '{v} > USL {limit}',
  '{v} 在 {range} 内': '{v} within {range}',
  '{v} ≥ 下限 {limit}': '{v} ≥ LSL {limit}',
  '{v} ≤ 上限 {limit}': '{v} ≤ USL {limit}',
};
