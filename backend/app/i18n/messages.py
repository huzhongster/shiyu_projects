"""后端消息模板与枚举显示文案（zh / en）。

仅用于系统生成的文本：告警、助手回答、接口错误、规则说明等。
业务数据（任务名/会议主题等）的英文在 content_translations 表与 content_en.py 里。
"""
from __future__ import annotations

from app.i18n.locale import get_locale

# key -> (中文, English)
_MESSAGES: dict[str, tuple[str, str]] = {
    # ---- 通用 / 分隔符 ----
    "common.listSep": ("、", ", "),
    "common.none": ("—", "—"),

    # ---- 告警相对日期 ----
    "alert.tone.overdue": ("已超期 {n} 天", "Overdue by {n} days"),
    "alert.tone.today": ("今日到期", "Due today"),
    "alert.tone.remaining": ("剩余 {n} 天", "{n} days remaining"),

    # ---- 告警标题/详情模板 ----
    "alert.TASK_OVERDUE.title": (
        "任务未完成已延期：{task_name}",
        "Task overdue and incomplete: {task_name}",
    ),
    "alert.TASK_OVERDUE.detail": (
        "{wbs} · 责任人 {owner} · 计划 {due} · {tone}",
        "{wbs} · Owner {owner} · Due {due} · {tone}",
    ),
    "alert.TASK_DUE_SOON.title": (
        "任务即将到期：{task_name}",
        "Task due soon: {task_name}",
    ),
    "alert.TASK_DUE_SOON.detail": (
        "{wbs} · 责任人 {owner} · 计划 {due} · {tone}",
        "{wbs} · Owner {owner} · Due {due} · {tone}",
    ),
    "alert.TASK_NO_SCHEDULE.title": (
        "任务未建立排期：{task_name}",
        "Task has no schedule: {task_name}",
    ),
    "alert.TASK_NO_SCHEDULE.detail": (
        "{wbs} · 责任人 {owner} · 缺少计划起止日期",
        "{wbs} · Owner {owner} · Missing planned start/end dates",
    ),
    "alert.DELIVERABLE_OVERDUE.title": (
        "交付物未完成：{name}",
        "Deliverable incomplete: {name}",
    ),
    "alert.DELIVERABLE_OVERDUE.detail": (
        "{wbs} · 责任人 {owner} · 状态 {status} · 节点 {node} · {tone}",
        "{wbs} · Owner {owner} · Status {status} · Node {node} · {tone}",
    ),
    "alert.GATE_OVERDUE.title": (
        "门评审已延期未关闭：{code} {name}",
        "Gate review overdue and open: {code} {name}",
    ),
    "alert.GATE_OVERDUE.detail": (
        "{code} · 召集人 {chair} · 计划评审 {date} · 状态 {status} · {tone}",
        "{code} · Chair {chair} · Planned review {date} · Status {status} · {tone}",
    ),
    "alert.GATE_DUE_SOON.title": (
        "门评审即将召开待准备：{code} {name}",
        "Gate review upcoming: {code} {name}",
    ),
    "alert.GATE_DUE_SOON.detail": (
        "{code} · 召集人 {chair} · 计划评审 {date} · 状态 {status} · {tone}",
        "{code} · Chair {chair} · Planned review {date} · Status {status} · {tone}",
    ),
    "alert.GATE_PENDING_DECISION.title": (
        "门评审待批准：{code} {n} 位委员未投票",
        "Gate review awaiting decisions: {code}, {n} members not voted",
    ),
    "alert.GATE_PENDING_DECISION.detail": (
        "{code} · 待决策委员：{names} · 计划评审 {date}",
        "{code} · Pending members: {names} · Planned review {date}",
    ),
    "alert.GATE_ACTION_OVERDUE.title": (
        "整改措施超期：{content}",
        "Corrective action overdue: {content}",
    ),
    "alert.GATE_ACTION_OVERDUE.title_blocker": (
        "阻断项整改超期：{content}",
        "Blocking action overdue: {content}",
    ),
    "alert.GATE_ACTION_OVERDUE.detail": (
        "{code} · 责任人 {owner} · 截止 {due} · 状态 {status} · {tone}",
        "{code} · Owner {owner} · Due {due} · Status {status} · {tone}",
    ),
    "alert.GATE_ACTION_OVERDUE.blockerSuffix": (" · 阻断项", " · Blocking"),
    "alert.MILESTONE_OVERDUE.title": (
        "商务里程碑已延期：{code} {name}",
        "Commercial milestone overdue: {code} {name}",
    ),
    "alert.MILESTONE_OVERDUE.detail": (
        "{code} · 责任人 {owner} · 节点 {due} · 状态 {status} · {tone}",
        "{code} · Owner {owner} · Node {due} · Status {status} · {tone}",
    ),
    "alert.MILESTONE_DUE_SOON.title": (
        "商务里程碑即将到期：{code} {name}",
        "Commercial milestone due soon: {code} {name}",
    ),
    "alert.MILESTONE_DUE_SOON.detail": (
        "{code} · 责任人 {owner} · 节点 {due} · 状态 {status} · {tone}",
        "{code} · Owner {owner} · Node {due} · Status {status} · {tone}",
    ),
    "alert.MILESTONE_NOT_STARTED.title_nodate": (
        "里程碑未建立节点日期：{code} {name}",
        "Milestone has no node date: {code} {name}",
    ),
    "alert.MILESTONE_NOT_STARTED.detail_nodate": (
        "{code} · 责任人 {owner} · 缺少节点日期",
        "{code} · Owner {owner} · Missing node date",
    ),
    "alert.MILESTONE_NOT_STARTED.title": (
        "里程碑未启动：{code} {name}",
        "Milestone not started: {code} {name}",
    ),
    "alert.MILESTONE_NOT_STARTED.detail": (
        "{code} · 责任人 {owner} · 节点 {due} · 仍未开始 · {tone}",
        "{code} · Owner {owner} · Node {due} · Not started · {tone}",
    ),
    "alert.LAUNCH_NODE_OVERDUE.title": (
        "投产节点已延期：{name}",
        "Launch milestone overdue: {name}",
    ),
    "alert.LAUNCH_NODE_OVERDUE.detail": (
        "{window} · 节点 {node} · 状态 {status} · {tone}",
        "{window} · Node {node} · Status {status} · {tone}",
    ),
    "alert.LAUNCH_NODE_DUE_SOON.title": (
        "投产节点即将到期：{name}",
        "Launch milestone due soon: {name}",
    ),
    "alert.LAUNCH_NODE_DUE_SOON.detail": (
        "{window} · 节点 {node} · 状态 {status} · {tone}",
        "{window} · Node {node} · Status {status} · {tone}",
    ),
    "alert.PROJECT_KEYNODE.title_overdue": (
        "项目关键节点已延期：{label}",
        "Project key milestone overdue: {label}",
    ),
    "alert.PROJECT_KEYNODE.title_soon": (
        "项目关键节点临近：{label}",
        "Project key milestone approaching: {label}",
    ),
    "alert.PROJECT_KEYNODE.detail": (
        "{code} · 计划 {node} · 项目状态 {status} · {tone}",
        "{code} · Planned {node} · Project status {status} · {tone}",
    ),
    "alert.PROJECT_KEYNODE.label.sop": ("SOP 量产", "SOP"),
    "alert.PROJECT_KEYNODE.label.ramp": ("产能爬坡满产", "Full-capacity ramp-up"),

    # ---- 告警规则目录 ----
    "rule.TASK_OVERDUE.label": ("任务未完成已延期", "Task overdue and incomplete"),
    "rule.TASK_OVERDUE.description": (
        "任务截止日期已过且未完成（未上传证据并通过批准）",
        "Task due date has passed and it is not complete (no evidence uploaded and approved)",
    ),
    "rule.TASK_DUE_SOON.label": ("任务即将到期", "Task due soon"),
    "rule.TASK_DUE_SOON.description": (
        "任务截止日期临近且未完成（窗口由 alert_due_soon_days 配置）",
        "Task due date is approaching and it is not complete (window set by alert_due_soon_days)",
    ),
    "rule.TASK_NO_SCHEDULE.label": ("任务未建立排期", "Task has no schedule"),
    "rule.TASK_NO_SCHEDULE.description": (
        "任务缺少计划起止日期",
        "Task is missing planned start/end dates",
    ),
    "rule.DELIVERABLE_OVERDUE.label": ("交付物未完成", "Deliverable incomplete"),
    "rule.DELIVERABLE_OVERDUE.description": (
        "交付物关联任务的节点日期已过但交付物仍未完成",
        "The linked task milestone date has passed but the deliverable is still incomplete",
    ),
    "rule.GATE_OVERDUE.label": ("门评审已延期未关闭", "Gate review overdue and open"),
    "rule.GATE_OVERDUE.description": (
        "评审日期已过但门评审仍未关闭",
        "Review date has passed but the gate review is still open",
    ),
    "rule.GATE_DUE_SOON.label": ("门评审即将召开", "Gate review upcoming"),
    "rule.GATE_DUE_SOON.description": (
        "评审日期临近且门评审未启动",
        "Review date is approaching and the gate review has not started",
    ),
    "rule.GATE_PENDING_DECISION.label": ("门评审待批准", "Gate review awaiting decisions"),
    "rule.GATE_PENDING_DECISION.description": (
        "评审日已到，仍有委员未投票",
        "Review date reached but some committee members have not voted",
    ),
    "rule.GATE_ACTION_OVERDUE.label": ("整改措施超期", "Corrective action overdue"),
    "rule.GATE_ACTION_OVERDUE.description": (
        "门评审整改措施到期未闭环（阻断项为高级别）",
        "Gate corrective action is past due and not closed (blockers are high severity)",
    ),
    "rule.MILESTONE_OVERDUE.label": ("商务里程碑已延期", "Commercial milestone overdue"),
    "rule.MILESTONE_OVERDUE.description": (
        "S1-S5 节点日期已过仍未达成",
        "S1-S5 milestone date has passed and it is not achieved",
    ),
    "rule.MILESTONE_DUE_SOON.label": ("商务里程碑即将到期", "Commercial milestone due soon"),
    "rule.MILESTONE_DUE_SOON.description": (
        "S1-S5 节点日期临近且尚未达成",
        "S1-S5 milestone date is approaching and it is not achieved",
    ),
    "rule.MILESTONE_NOT_STARTED.label": ("里程碑未启动", "Milestone not started"),
    "rule.MILESTONE_NOT_STARTED.description": (
        "里程碑处于未开始状态，或缺少节点日期",
        "Milestone is not started, or has no milestone date",
    ),
    "rule.LAUNCH_NODE_OVERDUE.label": ("投产节点已延期", "Launch milestone overdue"),
    "rule.LAUNCH_NODE_OVERDUE.description": (
        "投产里程碑节点日期已过且未完成",
        "Launch milestone date has passed and it is incomplete",
    ),
    "rule.LAUNCH_NODE_DUE_SOON.label": ("投产节点即将到期", "Launch milestone due soon"),
    "rule.LAUNCH_NODE_DUE_SOON.description": (
        "投产里程碑节点日期临近且未完成",
        "Launch milestone date is approaching and it is incomplete",
    ),
    "rule.PROJECT_KEYNODE.label": ("项目关键节点风险", "Project key-node risk"),
    "rule.PROJECT_KEYNODE.description": (
        "SOP / 满产爬坡节点已超期或临近",
        "SOP / full-ramp milestone is overdue or approaching",
    ),
    "rule.category.未完成": ("未完成", "Incomplete"),
    "rule.category.已延期": ("已延期", "Overdue"),
    "rule.category.未建立": ("未建立", "Not established"),
    "rule.category.待批准": ("待批准", "Pending approval"),
    "rule.category.即将到期": ("即将到期", "Due soon"),

    # ---- 任务状态规则 ----
    "task.rules.text": (
        "绿：截止日期前已上传 Evidence 且获上级批准；"
        "黄：已上传 Evidence 未获批准，或无 Evidence 但有 Deviation 豁免；"
        "红：未上传 Evidence 且未获批准且无 Deviation。",
        "Green: Evidence uploaded before the due date and approved by supervisor; "
        "Amber: Evidence uploaded but not approved, or no Evidence with a Deviation waiver; "
        "Red: no Evidence uploaded, not approved, and no Deviation.",
    ),

    # ---- AI 助手 ----
    "assistant.error.empty": ("问题不能为空", "Question cannot be empty"),
    "assistant.answer.redAlerts": (
        "当前共 **{n} 项红色预警**（未上传 Evidence、未获批准、无 Deviation 豁免），其中已超期 {overdue} 项。",
        "There are **{n} red alerts** (no Evidence uploaded, not approved, no Deviation waiver), "
        "of which {overdue} are overdue.",
    ),
    "assistant.suggestion.redAlerts": (
        "红色任务建议在例会中升级处理，必要时申请 Deviation 豁免。",
        "Escalate red tasks in the weekly meeting and apply for a Deviation waiver when necessary.",
    ),
    "assistant.answer.gateNotFound": ("未找到门评审 {code}。", "Gate review {code} not found."),
    "assistant.suggestion.gateNotFound": (
        "可用门评审：GR2A / GR2B / GR3 / GR4。",
        "Available gate reviews: GR2A / GR2B / GR3 / GR4.",
    ),
    "assistant.answer.gateGap": (
        "**{code} {name}**（计划 {date}）当前 **待关闭 {open} 项**，其中阻塞项 {blockers} 项。",
        "**{code} {name}** (planned {date}) has **{open} open actions**, including {blockers} blockers.",
    ),
    "assistant.suggestion.gateBlockers": (
        "阻塞项需优先派发至 {owners}，否则无法以 Go 归档。",
        "Blockers should be dispatched to {owners} first; otherwise the gate cannot be closed with Go.",
    ),
    "assistant.suggestion.gateNoBlockers": (
        "无阻塞项，可安排汇总决策。",
        "No blockers; the decision can be summarized.",
    ),
    "assistant.answer.weeklyReport": (
        "已生成 **{start} ~ {end}** 项目周报：Phase 3 完成度 {phase3:.0f}%，"
        "{total} 项任务绿 {green} / 黄 {yellow} / 红 {red}，本周到期 {due} 项。",
        "Weekly report generated for **{start} ~ {end}**: Phase 3 progress {phase3:.0f}%, "
        "{total} tasks (Green {green} / Amber {yellow} / Red {red}), {due} due this week.",
    ),
    "assistant.suggestion.weeklyReport": (
        "可一键发送至飞书项目群或导出 PDF 汇报。",
        "You can send it to the Feishu project group or export it as a PDF.",
    ),
    "assistant.answer.dueTasks": (
        "本周（{start} ~ {end}）到期任务 **{n} 项**。",
        "Tasks due this week ({start} ~ {end}): **{n}**.",
    ),
    "assistant.suggestion.dueTasks": (
        "已按责任人生成派发清单：{items}",
        "Dispatch list by owner: {items}",
    ),
    "assistant.suggestion.dueTasksItem": ("{owner} {n} 项", "{owner}: {n}"),
    "assistant.answer.ownerMissing": (
        "请指定责任人姓名或角色代码（PM / PSL / PDL / PML / PPL / PQL）。",
        "Please specify the owner name or role code (PM / PSL / PDL / PML / PPL / PQL).",
    ),
    "assistant.answer.ownerQuery": (
        "**{name}（{role} · {title}）** 负责 {total} 项任务，其中红色 {red} 项。",
        "**{name} ({role} · {title})** owns {total} tasks, {red} of which are red.",
    ),
    "assistant.suggestion.ownerRed": (
        "优先处理红色任务：{wbs}",
        "Prioritize red tasks: {wbs}",
    ),
    "assistant.suggestion.ownerNone": ("暂无红色任务。", "No red tasks."),
    "assistant.answer.phaseInfo": (
        "PMS 共 **{n} 个阶段**，与 APQP 五阶段及 GR2A/GR2B/GR3/GR4 门评审一一对应。",
        "PMS has **{n} phases**, mapped one-to-one to the five APQP phases and GR2A/GR2B/GR3/GR4 gate reviews.",
    ),
    "assistant.suggestion.phaseInfo": (
        "可继续问「GR3 还缺什么」查看具体门评审缺口。",
        "Ask \"What is missing for GR3?\" to see the gate review gaps.",
    ),
    "assistant.answer.launchInfo": (
        "投产管理当前 **W{week}/{total_weeks}**，{total} 项投产任务绿 {green} / 黄 {yellow} / 红 {red}，"
        "爬坡目标 OEE {oee}。",
        "Launch management is at **W{week}/{total_weeks}**: {total} launch tasks "
        "(Green {green} / Amber {yellow} / Red {red}), ramp-up OEE target {oee}.",
    ),
    "assistant.suggestion.launchInfo": (
        "红色 {red} 项建议投产例会每日跟踪，GR3 前必须清零阻塞项。",
        "Track the {red} red items daily in the launch meeting; blockers must be cleared before GR3.",
    ),
    "assistant.answer.progress": (
        "整体进度：{total} 项任务绿 {green} / 黄 {yellow} / 红 {red}（绿占比 {green_pct}%）。",
        "Overall progress: {total} tasks (Green {green} / Amber {yellow} / Red {red}; "
        "green share {green_pct}%).",
    ),
    "assistant.suggestion.progress": (
        "阶段完成度详见状态看板。",
        "See the dashboard for phase completion details.",
    ),
    "assistant.answer.fallback": (
        "我理解你问的是「{q}」。我是本项目的 AI 管理助手，已接入任务清单（46 项）、红黄绿状态、"
        "门评审、派工与投产数据。",
        "I understood your question as \"{q}\". I am the project AI management assistant, "
        "connected to the task list (46 items), RAG status, gate reviews, dispatch and launch data.",
    ),
    "assistant.suggestion.fallback": (
        "可尝试问：哪些任务红色预警？/ GR3 门评审还缺什么？/ 本周有哪些任务到期？/"
        "生成本周项目周报 / 范舒玲负责哪些任务？",
        "Try asking: Which tasks are red? / What is missing for GR3? / What is due this week? / "
        "Generate the weekly report / What does Shuling Fan own?",
    ),
    "assistant.capability.redAlerts": ("红色预警盘点", "Red alert review"),
    "assistant.capability.gateGap": ("门评审缺口", "Gate review gaps"),
    "assistant.capability.dueTasks": ("本周到期任务", "Tasks due this week"),
    "assistant.capability.weeklyReport": ("项目周报", "Weekly report"),
    "assistant.capability.ownerQuery": ("责任人任务查询", "Owner task lookup"),
    "assistant.capability.phaseInfo": ("阶段与 APQP 对照", "Phases vs. APQP mapping"),
    "assistant.capability.launchInfo": ("投产状态", "Launch status"),

    # ---- 接口错误（通用） ----
    "error.internal": ("服务器内部错误", "Internal server error"),
    "error.validation": ("请求参数校验失败", "Request validation failed"),
    "error.unauthorized": ("未认证或凭证已失效", "Not authenticated or credentials have expired"),
    "error.forbidden": ("当前角色无权执行该操作", "Your role is not allowed to perform this action"),
    "error.notFound": ("资源不存在", "Resource not found"),
    "error.conflict": ("资源状态冲突", "Resource state conflict"),
    "error.rateLimited": ("请求过于频繁，请稍后重试", "Too many requests; please try again later"),
    "error.missingToken": ("缺少访问令牌", "Missing access token"),
    "error.userInactive": ("账号不存在或已停用", "Account does not exist or is inactive"),
    "error.permission": (
        "角色 {role} 无权执行 {action}",
        "Role {role} is not allowed to perform {action}",
    ),
    "error.notFound.project": ("项目不存在", "Project not found"),
    "error.notFound.projectNotInit": (
        "尚未初始化项目，请先执行数据导入",
        "Project has not been initialized; please import data first",
    ),
    "error.notFound.task": ("任务不存在", "Task not found"),
    "error.notFound.taskCode": ("任务 {wbs} 不存在", "Task {wbs} not found"),
    "error.notFound.gate": ("门评审不存在", "Gate review not found"),
    "error.notFound.gateCode": ("门评审 {code} 不存在", "Gate review {code} not found"),
    "error.notFound.action": ("整改措施不存在", "Corrective action not found"),
    "error.notFound.alert": ("告警不存在", "Alert not found"),
    "error.notFound.member": (
        "委员 {code} 不在本次门评审决策名单中",
        "Member {code} is not on this gate review's decision list",
    ),
    "error.notFound.evidence": ("证据文件不存在", "Evidence file not found"),
    "error.validation.noFields": ("没有需要更新的字段", "No fields to update"),
    "error.validation.emptyQuestion": ("问题不能为空", "Question cannot be empty"),
    "error.validation.dateFormat": ("日期格式不合法：{value}", "Invalid date format: {value}"),
    "error.validation.taskNameRequired": ("项目名称不能为空", "Project name cannot be empty"),
    "error.validation.unknownFields": (
        "不允许修改字段：{fields}",
        "Fields cannot be modified: {fields}",
    ),
    "error.validation.missingFields": (
        "缺少必填字段：{fields}",
        "Missing required fields: {fields}",
    ),
    "error.validation.wbsFormat": (
        "WBS 编号格式不合法（2–16 位字母/数字/-/.）",
        "Invalid WBS code format (2–16 letters/digits/-/.)",
    ),
    "error.conflict.wbsExists": ("WBS 编号 {wbs} 已存在", "WBS code {wbs} already exists"),
    "error.conflict.taskDeleted": (
        "任务 {wbs} 已被删除",
        "Task {wbs} has been deleted",
    ),
    "error.validation.nature": (
        "任务性质必须是 {values} 之一",
        "Task nature must be one of {values}",
    ),
    "error.validation.priority": (
        "优先级必须是 {values} 之一",
        "Priority must be one of {values}",
    ),
    "error.validation.phaseMissing": ("阶段 {code} 不存在", "Phase {code} does not exist"),
    "error.validation.scheduleOrder": (
        "排期结束周不能早于开始周",
        "Schedule end week cannot be earlier than start week",
    ),
    "error.validation.taskNotApproved": (
        "未上传 Evidence 的任务不能标记为已批准",
        "A task without uploaded Evidence cannot be marked as approved",
    ),
    "error.validation.taskNoStatusField": (
        "至少提供一个状态字段（evidence_uploaded / approved / deviation）",
        "Provide at least one status field (evidence_uploaded / approved / deviation)",
    ),
    "error.validation.roleCannotEdit": (
        "角色 {role} 无权修改任务",
        "Role {role} is not allowed to edit tasks",
    ),
    "error.validation.ownerOnly": (
        "只能修改本人负责的任务（当前任务责任人：{owner}）",
        "You can only edit tasks you own (current owner: {owner})",
    ),
    "error.validation.statusOption": (
        "状态必须是 {values} 之一",
        "Status must be one of {values}",
    ),
    "error.validation.gateClosed": (
        "{code} 已关闭，不能再提交决策",
        "{code} is closed; decisions can no longer be submitted",
    ),
    "error.validation.decisionOption": (
        "决策必须是 {values} 之一",
        "Decision must be one of {values}",
    ),
    "error.validation.gateDecisionForbidden": (
        "角色 {role} 无权提交门评审决策",
        "Role {role} is not allowed to submit gate decisions",
    ),
    "error.validation.gateNoMembers": (
        "该门评审没有配置委员，无法汇总",
        "This gate review has no committee members configured",
    ),
    "error.validation.gatePendingMembers": (
        "仍有 {n} 位委员未提交决策",
        "{n} committee members have not submitted decisions yet",
    ),
    "error.validation.gateOpenBlockers": (
        "存在未闭环的阻塞项，不能以 Go 归档",
        "Open blockers exist; the gate cannot be closed with Go",
    ),
    "error.validation.actionContentRequired": (
        "整改措施内容必填",
        "Corrective action content is required",
    ),
    "error.validation.alertStatusOption": (
        "状态必须是 未处理/已忽略/已解决 之一",
        "Status must be one of Open/Ignored/Resolved",
    ),
    "error.validation.fileType": (
        "不支持的文件类型 {suffix}",
        "Unsupported file type {suffix}",
    ),
    "error.validation.fileSize": (
        "文件超过 {mb}MB 上限",
        "File exceeds the {mb}MB limit",
    ),
    "error.validation.evidenceDeleteForbidden": (
        "角色 {role} 无权删除证据文件",
        "Role {role} is not allowed to delete evidence files",
    ),
    "error.validation.meetingFields": ("会议信息不完整", "Meeting information is incomplete"),
    "error.validation.deliverableName": ("交付物名称必填", "Deliverable name is required"),
    "error.validation.launchTaskName": ("投产任务名称必填", "Launch task name is required"),
    "error.validation.gateSummary": ("归档结论不能为空", "Finalize summary cannot be empty"),
    "error.auth.emptyCredentials": (
        "用户名与口令均为必填",
        "Username and password are required",
    ),
    "error.auth.invalidCredentials": (
        "用户名或口令错误",
        "Invalid username or password",
    ),
    "error.auth.refreshExpired": (
        "刷新令牌已失效，请重新登录",
        "Refresh token expired; please sign in again",
    ),
    "error.auth.tokenInvalid": (
        "令牌无效或已过期",
        "Invalid or expired token",
    ),
    "error.auth.tokenType": ("令牌类型不匹配", "Token type mismatch"),
    "error.validation.milestoneStatus": (
        "里程碑状态必须是 {values} 之一",
        "Milestone status must be one of {values}",
    ),
    "error.notFound.milestone": ("里程碑 {code} 不存在", "Milestone {code} not found"),
    "error.notFound.deliverable": ("交付物不存在", "Deliverable not found"),
    "error.validation.deliverableName": (
        "交付物名称不能为空",
        "Deliverable name is required",
    ),
    "error.validation.ownerRequired": ("责任人不能为空", "Owner is required"),
    "error.validation.track": (
        "轨道必须是 {values} 之一",
        "Track must be one of {values}",
    ),
    "error.conflict.deliverableDeleted": (
        "交付物「{name}」已被删除",
        "Deliverable \"{name}\" has been deleted",
    ),
    "error.validation.wbsRequired": ("WBS 编号不能为空", "WBS code is required"),
    "error.conflict.launchWbsExists": (
        "投产任务 WBS {wbs} 已存在",
        "Launch task WBS {wbs} already exists",
    ),
    "error.notFound.launchTask": ("投产任务不存在", "Launch task not found"),
    "error.conflict.launchTaskDeleted": (
        "投产任务 {wbs} 已被删除",
        "Launch task {wbs} has been deleted",
    ),
    "error.validation.meetingTitle": ("会议主题不能为空", "Meeting title is required"),
    "error.notFound.meeting": ("会议不存在", "Meeting not found"),
    "error.conflict.meetingDeleted": (
        "会议「{title}」已被删除",
        "Meeting \"{title}\" has been deleted",
    ),
    "error.validation.inviteEmpty": (
        "邀请对象不能为空",
        "Invitees cannot be empty",
    ),
    "error.validation.inviteScope": (
        "未知邀请范围 {scope}",
        "Unknown invite scope {scope}",
    ),
    "error.validation.weekWindow": (
        "周次窗口不合法：结束周不能早于开始周，且不早于 W1",
        "Invalid week window: end week cannot be earlier than start week or W1",
    ),
    "error.validation.weekOrder": (
        "周次窗口不合法：结束周不能早于开始周",
        "Invalid week window: end week cannot be earlier than start week",
    ),
    "error.validation.taskNameRequired": ("任务名称不能为空", "Task name is required"),
    "error.validation.statusAllowed": (
        "状态必须是 {values} 之一",
        "Status must be one of {values}",
    ),
    "error.validation.roleEditForbidden": (
        "角色 {role} 无权修改任务",
        "Role {role} is not allowed to edit tasks",
    ),
    "error.notFound.evidence": ("证据文件不存在", "Evidence file not found"),
    "error.validation.projectName": ("项目名称不能为空", "Project name cannot be empty"),
    "error.validation.actionStatus": (
        "整改措施状态必须是 {values} 之一",
        "Corrective action status must be one of {values}",
    ),
    "error.validation.ownerRole": (
        "只能修改本人负责的任务（当前任务责任人：{owner}）",
        "You can only edit tasks you own (current owner: {owner})",
    ),
    "error.validation.milestoneExists": (
        "里程碑 {code} 不存在",
        "Milestone {code} not found",
    ),
}


def msg(key: str, locale: str | None = None, **params) -> str:
    loc = locale or get_locale()
    pair = _MESSAGES.get(key)
    if pair is None:
        return key
    template = pair[1] if loc == "en" else pair[0]
    if not params:
        return template
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError):
        return template


def tmsg(key: str, **params) -> str:
    return msg(key, None, **params)


def list_sep(locale: str | None = None) -> str:
    pair = _MESSAGES["common.listSep"]
    return pair[1] if (locale or get_locale()) == "en" else pair[0]


# 封闭枚举显示文案（后端生成句子内嵌时使用；API 仍返回中文原值）
_ENUM_EN: dict[str, dict[str, str]] = {
    "status": {"绿": "Green", "黄": "Amber", "红": "Red"},
    "nature": {"必须项": "Mandatory", "关键项": "Key", "普通项": "Standard"},
    "deliverable": {
        "绿": "Green", "黄": "Amber", "红": "Red",
        "待评审": "Pending review", "未开始": "Not started", "进行中": "In progress",
        "已完成": "Completed", "完成": "Completed",
    },
    "gate": {
        "已关闭": "Closed", "进行中": "In progress", "待启动": "Not started",
        "已完成": "Completed", "已开启": "Open",
    },
    "gateAction": {"未闭环": "Open", "进行中": "In progress", "闭环": "Closed"},
    "milestone": {"未开始": "Not started", "进行中": "In progress", "已完成": "Completed"},
    "tracker": {
        "完成": "Completed", "进行中": "In progress", "待评审": "Pending review", "未开始": "Not started",
    },
    "meetingState": {
        "计划中": "Planned", "待召开": "Pending", "待确认": "Pending confirmation",
        "已召开": "Held", "已取消": "Cancelled", "即将召开": "Upcoming", "已通过": "Approved",
    },
    "severity": {"高": "High", "中": "Medium", "低": "Low"},
    "alertStatus": {"未处理": "Open", "已忽略": "Ignored", "已解决": "Resolved"},
    "decision": {"待决策": "Pending", "Go": "Go", "Conditional Go": "Conditional Go", "No-Go": "No-Go"},
    "track": {"project": "Project track", "launch": "Launch track"},
}


def enum_text(domain: str, value: str | None, locale: str | None = None) -> str:
    if value is None:
        return ""
    loc = locale or get_locale()
    if loc != "en":
        return value
    return _ENUM_EN.get(domain, {}).get(value, value)
