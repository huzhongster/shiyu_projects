/**
 * 英文词条 · 第 6 部分：智能问答（新交互）
 *
 * 键 = 源码里的中文字面量（`t('…')`），值 = 英文译文；`{n}` 等占位符两侧必须一致。
 * 场景卡片的标题/描述来自 `config/askSuggests.js`，经 `t(s.title)` 取值，
 * 扫描脚本看不到，但运行时同样需要词条。
 */
export default {
  /* ---------- 欢迎区 ---------- */
  '涂装车间工艺质量智能问答': 'Paint shop process & quality Q&A',
  '涂装质量与制造全链路智能问答': 'Cross-domain Q&A for paint quality & manufacturing',
  '覆盖统一质量数据底座、过程质量追溯、四维根因分析、质量智能质检赋能、供应商质量画像与风险预警、质量数据存证与追溯、设备预测性维护、协同整改闭环管理、例行巡检中心、本体知识库与全AI智能问答等业务场景。':
    'Covers the unified quality data foundation, process quality traceability, four-dimension root cause analysis, intelligent quality inspection empowerment, supplier quality profiling & risk alerting, quality data attestation & traceability, equipment predictive maintenance, collaborative rectification closed-loop management, routine inspection center, ontology knowledge base and Full AI Q&A.',
  '问数据、问归因、问处置：涂料批次追溯、面漆色差、中涂炉温、设备健康、供应商风险、Cpk 与合格率、整改闭环，都能用一句话问出来。':
    'Ask about data, causes, or actions — paint batch traceability, topcoat color deviation, primer oven temperature, equipment health, supplier risk, Cpk and pass rate, rectification closure — all in one sentence.',
  '热门问题': 'Popular questions',
  '按当前数据实时生成': 'Generated live from current data',
  '返回全部场景': 'Back to all scenarios',
  '{n} 个常用问题': '{n} common questions',
  '{n} 条常用问题': '{n} questions',
  '{n} 张真实表': '{n} real tables',
  '{n} 个工艺参数点': '{n} process points',
  '{n} 个技能': '{n} skills',
  '{n} 个确定性工具': '{n} deterministic tools',
  '{n} 个子代理': '{n} subagents',

  /* ---------- 场景卡片 ---------- */
  '涂料批次追溯': 'Paint batch traceability',
  '按 VIN / 批次号串起车身-涂料-工艺参数-检测结果，定位同批次影响面。':
    'Link body, paint, process parameters and inspection results by VIN / batch to size the impact of one batch.',
  '面漆色差根因': 'Topcoat color deviation root cause',
  'ΔE 超差按「涂料/工艺/设备/环境」四维归因，给出可落地的调整量。':
    'Attribute ΔE outliers across paint / process / equipment / environment and give actionable adjustment values.',
  '中涂炉温波动': 'Primer oven temperature drift',
  '炉温曲线 / 保温时间与膜厚、附着力、橘皮的因果链，含异常时段定位。':
    'Causal chain from oven curve and holding time to film thickness, adhesion and orange peel, with anomaly windows.',
  '设备健康预警': 'Equipment health warning',
  '喷涂机器人、烘炉、输送链的振动/电流/温度趋势与剩余可用寿命。':
    'Vibration / current / temperature trends and remaining useful life for robots, ovens and conveyors.',
  '供应商质量风险': 'Supplier quality risk',
  '涂料/辅料供应商的 PPM、批次合格率、T1 二级供应商穿透与风险预警。':
    'PPM, batch pass rate, T1 sub-tier penetration and risk alerts for paint and auxiliary material suppliers.',
  'Cpk 与涂装合格率': 'Cpk and paint pass rate',
  '关键特性 Cpk、控制图失控点、一次合格率与缺陷帕累托。':
    'Cpk of key characteristics, out-of-control points, first-pass yield and defect Pareto.',
  '整改闭环': 'Rectification closure',
  '8D / 整改单进度、超期项、重复发生问题与效果验证。':
    '8D / corrective action progress, overdue items, recurring issues and effectiveness checks.',
  '工艺规范与知识库': 'Process specs & knowledge base',
  '本体知识库 + 图谱检索：工艺窗口、缺陷手册、历史案例。':
    'Ontology knowledge base and graph retrieval: process windows, defect handbook, historical cases.',
  '数据底座与质量': 'Data foundation & quality',
  '统一质量数据底座的覆盖度、缺失、口径一致性与数据质量评分。':
    'Coverage, gaps, definition consistency and data quality score of the unified quality data foundation.',
  '设备预测性维护': 'Predictive equipment maintenance',
  '结合 TDengine 时序与健康度快照，查设备风险、异常检测与维护建议。':
    'Combine TDengine time-series with health snapshots to query equipment risk, anomaly detection and maintenance advice.',
  '过程质量追溯': 'Process quality traceability',
  '围绕 ToolsNet 拧紧结果、扭矩/角度曲线与过程能力，追溯超差工位与枪。':
    'Use ToolsNet tightening results, torque/angle curves and process capability to trace out-of-tolerance stations and guns.',
  '四维根因分析': 'Four-dimension root cause analysis',
  '从参数、硬件、工况、运维四层归因，输出证据链与可执行决策建议。':
    'Attribute causes across parameters, hardware, operating conditions and maintenance, with evidence chains and actionable advice.',
  '区块链存证与溯源': 'Blockchain evidence & traceability',
  '登记存证台账、核验链上哈希，并查看追溯链路中的存证节点。':
    'Register evidence records, verify on-chain hashes and inspect evidence nodes along the traceability chain.',
  '供应商质量画像与风险预警': 'Supplier quality profiling & risk alerting',
  '查看供应商六维画像、来料质量、风险预警规则与 T1/T2 穿透。':
    'Review six-dimension supplier profiles, incoming quality, risk alert rules and T1/T2 penetration.',
  'SPC / CPK 过程质量': 'SPC / CPK process quality',
  '查控制图判异、过程能力和合格率，定位需要优先改进的关键特性。':
    'Inspect control chart rules, process capability and pass rate to prioritize key characteristics for improvement.',
  '质量数据存证与追溯': 'Quality data attestation & traceability',
  '按 VIN、批次或车身串起正向与反向链路，确认影响面和断链点。':
    'Link forward and backward chains by VIN, batch or body to determine impact scope and broken links.',
  '协同整改闭环管理': 'Collaborative rectification closed-loop management',
  '跟踪整改工单进度、超期项、重复问题和效果验证，形成闭环。':
    'Track rectification progress, overdue items, recurring issues and effectiveness checks through closure.',
  '本体知识库': 'Ontology knowledge base',
  '用本体知识图谱检索工艺窗口、失效模式、缺陷手册和历史案例。':
    'Search process windows, failure modes, defect handbooks and historical cases via the ontology graph.',

  /* ---------- 输入区 ---------- */
  '输入问题，回车发送；可拖入图片 / Word / Excel / PDF 作为附件':
    'Ask a question, press Enter to send; drag in images / Word / Excel / PDF as attachments',
  '可直接发送，或补充一句问题…': 'Send as is, or add a question…',
  '支持图片 / Word / Excel / PDF / 文本，单次最多 {n} 个':
    'Images / Word / Excel / PDF / text supported, up to {n} per message',
  '松开即可上传附件': 'Release to upload',
  '生成中，可点「停止」或按 Esc 中断…': 'Generating — click Stop or press Esc to abort…',
  '停止生成': 'Stop',
  '解析中 {n}%': 'Parsing {n}%',

  /* ---------- 消息 / 操作 ---------- */
  '智能问答': 'AI Q&A',
  '生成中': 'Generating',
  '生成中…': 'Generating…',
  '生成失败': 'Generation failed',
  '已停止生成。': 'Generation stopped.',
  '已停止生成，以上为已产出的内容。': 'Generation stopped; the content above is what was produced.',
  '生成超时': 'Generation timed out',
  '生成长时间无响应': 'Generation stalled',
  '生成超时，以上为已产出的内容。': 'Generation timed out; the content above is what was produced.',
  '复制': 'Copy',
  '复制回答': 'Copy answer',
  '已复制': 'Copied',
  '重新生成': 'Regenerate',
  '{n} 字': '{n} chars',
  '回到最新': 'Jump to latest',
  '连接保持中，模型还在推理…': 'Connection kept alive, the model is still reasoning…',

  /* ---------- 执行过程 ---------- */
  '推理': 'Reasoning',
  '工具': 'Tool',
  '技能': 'Skill',
  '子代理': 'Subagent',
  '展开': 'Expand',
  '收起': 'Collapse',
  '第 {n} 次推理': 'Reasoning round {n}',
  '执行过程（{n} 步失败）': 'Execution ({n} steps failed)',
  '本次消耗 {n} tokens': '{n} tokens used',
  '这一步没有可展开的详情': 'No further details for this step',

  /* ---------- 报告卡片 ---------- */
  'Markdown 文档': 'Markdown document',
  'HTML 文档': 'HTML document',
  '未命名报告': 'Untitled report',
  '下载': 'Download',
  '下载报告': 'Download report',
  '下载失败': 'Download failed',
  '该报告缺少可下载的文件路径': 'This report has no downloadable file path',

  /* ---------- 历史会话（侧栏） ---------- */
  '新对话': 'New chat',
  '删除': 'Delete',
  '未命名会话': 'Untitled chat',
  '没有匹配的会话': 'No matching chats',
  '昨天': 'Yesterday',
  '{n} 天前': '{n} days ago',
  '清空': 'Clear',

  /* ---------- 会话级错误 ---------- */
  '会话加载失败': 'Failed to load conversation',
  '回答由模型基于真实数据字典生成，涉及口径与数值请点开「执行过程」核对来源。':
    'Answers are generated by the model from the real data dictionary; open “Execution” to verify definitions and numbers.',
};
