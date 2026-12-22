"""预置业务内容的英文译文目录（按稳定业务键索引）。

回填脚本 ``app.i18n.backfill`` 读取本目录，把译文写入 content_translations。
键约定：
- 单实体：业务唯一键（project_code / phase_code / role_code / member_code / wbs_code / code / username）
- 带 track 的：``track:wbs_code``（交付物）或 ``track:中文标题``（会议）
- 子实体：``gate_code:seq_no``（整改措施）、``gate_code:member_code``（决策票）
- 无业务键的台账：中文 name / phase_label
"""

PROJECT_EN = {
    "PRJ-FAU-2026-018": {
        "name": "Seat Frame Welding Line · Volkswagen Anhui Q6",
        "customer_name": "Volkswagen (Anhui) Co., Ltd.",
        "plant": "Hefei Plant · Welding Line 2",
        "current_phase": "Phase 3 Production Set-up",
        "gate_status": "GR3 In progress",
    },
}

PHASE_EN = {
    "Phase 1": {
        "phase_name": "Acquisition",
        "phase_scope": (
            "Customer RFQ (RFQA) → Bid → Award: customer requirement review and feasibility, "
            "initial IBP business plan, initial BOM / initial process flowchart, "
            "initial special characteristics list"
        ),
        "apqp_phase": "Phase 1",
        "apqp_phase_name": "Plan and Define Program",
        "apqp_tools": (
            "Voice of the Customer, Business Plan/Marketing Strategy, Product/Process Concept, "
            "Feasibility Commitment, Initial BOM, Initial Process Flowchart, "
            "Initial List of Product and Process Special Characteristics"
        ),
        "gate_review": "RFQA→Award",
        "commercial_milestone": "S1 Customer Contract",
    },
    "Phase 2A": {
        "phase_name": "Product & Process Design",
        "phase_scope": (
            "Parallel product digital definition and process concept development: initial concept, "
            "prototypes, key characteristics (KC), D-FMEA, DVP plan, 1:1 cardboard workshop simulation, "
            "CAR capital request, process definition release, P-FMEA, design supplier APQP kickoff, "
            "industrial footprint"
        ),
        "apqp_phase": "Phase 2 + Early Phase 3",
        "apqp_phase_name": "Product Design & Development + Process Design & Development",
        "apqp_tools": (
            "DFMEA, Design for Manufacturing and Assembly (DFM/DFA), Prototype Build Control Plan, "
            "Engineering Drawings/Material Specifications, Special Product and Process Characteristics, "
            "New Equipment/Tooling/Facility Requirements, Process Flowchart, Shop Floor Layout, "
            "PFMEA, Capacity Analysis"
        ),
        "gate_review": "GR2A",
        "commercial_milestone": "S2 Prototype Price Agreement",
    },
    "Phase 2B": {
        "phase_name": "Design Verification",
        "phase_scope": (
            "Execute DVP design verification, freeze product definition (D6), start serial tooling/investment, "
            "order BOP, tooling, equipment and gauges, and prepare the prototype control plan"
        ),
        "apqp_phase": "Phase 2 Verification",
        "apqp_phase_name": "Product Design Verification",
        "apqp_tools": (
            "Design Verification (DVP), Drawing and Specification Review, Prototype Control Plan"
        ),
        "gate_review": "GR2B",
        "commercial_milestone": "—",
    },
    "Phase 3": {
        "phase_name": "Production Set-up",
        "phase_scope": (
            "Validate production means: equipment/tooling/gauges in place (M7), standardized work and training, "
            "pre-production/production control plan, key characteristic process capability Cpk (M8), MSA, "
            "PT/MPT trial production, supplier Run@Rate, PPAP approval, PVP production validation"
        ),
        "apqp_phase": "Late Phase 3 + Phase 4",
        "apqp_phase_name": "Process Design & Development + Product and Process Validation",
        "apqp_tools": (
            "Process Instructions, Trial Production Control Plan, Initial Process Capability Study, "
            "Measurement System Analysis (MSA), Trial Production (MPT), Production Validation Test (PVP), "
            "PPAP Submission and Approval"
        ),
        "gate_review": "GR3",
        "commercial_milestone": "S3 Tooling/Pre-series Price Agreement",
    },
    "Phase 4": {
        "phase_name": "Launch and Ramp-up",
        "phase_scope": (
            "Customer Full PPAP → SOP start of production → ramp-up to full capacity: supplier transfer to serial, "
            "project handover to plant (Transfer to Serial), lessons learned (LLS), finance closeout"
        ),
        "apqp_phase": "Late Phase 4 + Phase 5",
        "apqp_phase_name": "Product and Process Validation + Feedback, Assessment and Corrective Action",
        "apqp_tools": (
            "Production Validation, Delivery and Service, Variation Reduction, "
            "Capture Lessons Learned (LLS)"
        ),
        "gate_review": "GR4",
        "commercial_milestone": "S4 Serial Order; S5 Accounts Receivable Settlement",
    },
}

ROLE_EN = {
    "PM": {
        "role_name": "Program Manager",
        "full_name": "Program Manager",
        "responsibility": (
            "Own project QCD (quality/cost/delivery) targets, chair gate reviews, "
            "and ensure the PMS process is implemented in every phase"
        ),
        "key_nodes": "End-to-end, all gate reviews",
    },
    "PSL": {
        "role_name": "Program Sales Leader",
        "full_name": "Program Sales Leader",
        "responsibility": (
            "Commercial quotation and contract, S1-S5 milestones, customer interface and price agreements"
        ),
        "key_nodes": "S1-S5, Full PPAP",
    },
    "PDL": {
        "role_name": "Program Development Leader",
        "full_name": "Program Development Leader",
        "responsibility": "Product design, prototypes, DVP, D-FMEA, product definition freeze",
        "key_nodes": "Phase 2A/2B",
    },
    "PML": {
        "role_name": "Program Manufacturing Leader",
        "full_name": "Program Manufacturing Leader",
        "responsibility": (
            "Process development, CAR investment, equipment in place, trial production, "
            "process capability Cpk, ramp-up"
        ),
        "key_nodes": "Phase 2A-4",
    },
    "PPL": {
        "role_name": "Program Purchasing Leader",
        "full_name": "Program Purchasing Leader",
        "responsibility": (
            "Supplier APQP, BOP/tooling/equipment ordering, Run@Rate, transfer to serial"
        ),
        "key_nodes": "Phase 2A-4",
    },
    "PQL": {
        "role_name": "Program Quality Leader",
        "full_name": "Program Quality Leader",
        "responsibility": "Quality planning, control plan, KC, MSA, PPAP, PVP",
        "key_nodes": "Phase 1-4",
    },
}

MEMBER_EN = {
    "M-PM": {
        "name": "Shuling Fan",
        "title": "Program Manager",
        "duty": "Overall project lead · planning / gate review convener",
    },
    "M-PSL": {
        "name": "Hao Zhang",
        "title": "Program Sales Leader",
        "duty": "Commercial contract · S1-S5 milestones",
    },
    "M-PDL": {
        "name": "Wenbo Li",
        "title": "Program Development Leader",
        "duty": "Product design · D-FMEA · design verification",
    },
    "M-PML": {
        "name": "Jianguo Wang",
        "title": "Program Manufacturing Leader",
        "duty": "Process/equipment · trial production · ramp-up",
    },
    "M-PPL": {
        "name": "Xiaofeng Chen",
        "title": "Program Purchasing Leader",
        "duty": "Supplier development · open orders · PPAP",
    },
    "M-PQL": {
        "name": "Yaqin Zhao",
        "title": "Program Quality Leader",
        "duty": "Quality planning · control plan · MSA",
    },
    "M-SUN": {
        "name": "Zhiqiang Sun",
        "title": "Production Supervisor",
        "duty": "Shift organization · frontline execution",
    },
    "M-LIU": {
        "name": "Yang Liu",
        "title": "Logistics Supervisor",
        "duty": "Material flow · EDI · inbound pull",
    },
    "M-ZHOU": {
        "name": "Ming Zhou",
        "title": "Equipment Maintenance Supervisor",
        "duty": "Equipment maintenance · OEE improvement",
    },
    "M-HE": {
        "name": "Li He",
        "title": "Frontline Team Leader",
        "duty": "Standardized work · training certification",
    },
    "M-FENG": {
        "name": "Dezhu Feng",
        "title": "General Manager",
        "duty": "Project decision-making · resource assurance",
        "pmc_role": "Decision Maker · Chair",
    },
    "M-MA": {
        "name": "Jun Ma",
        "title": "Plant Manager",
        "duty": "Manufacturing resources · capacity commitment",
        "pmc_role": "Decision Maker",
    },
    "M-HAN": {
        "name": "Xuesong Han",
        "title": "Quality Director",
        "duty": "Quality system · PPAP release",
        "pmc_role": "Decision Maker",
    },
    "M-JIANG": {
        "name": "Weidong Jiang",
        "title": "Manufacturing Director",
        "duty": "Process capability · production readiness",
        "pmc_role": "Decision Maker",
    },
    "M-GU": {
        "name": "Ming Gu",
        "title": "Finance Controller",
        "duty": "Investment budget · cost baseline",
        "pmc_role": "Decision Maker",
    },
    "M-QIN": {
        "name": "Li Qin",
        "title": "Customer Purchasing Manager (Volkswagen Anhui)",
        "duty": "Customer nomination and commercial terms",
        "pmc_role": "Customer Representative",
    },
}

USER_EN = {
    "fan.shuling": {"display_name": "Shuling Fan"},
    "zhang.hao": {"display_name": "Hao Zhang"},
    "li.wenbo": {"display_name": "Wenbo Li"},
    "wang.jianguo": {"display_name": "Jianguo Wang"},
    "chen.xiaofeng": {"display_name": "Xiaofeng Chen"},
    "zhao.yaqin": {"display_name": "Yaqin Zhao"},
    "feng.dezhu": {"display_name": "Dezhu Feng"},
    "admin": {"display_name": "System Administrator"},
}

COMMERCIAL_MILESTONE_EN = {
    "S1": {"name": "Customer Contract (Award)"},
    "S2": {"name": "Prototype Price Agreement"},
    "S3": {"name": "Tooling/Pre-series Price Agreement"},
    "S4": {"name": "Serial Order"},
    "S5": {"name": "Accounts Receivable Settlement"},
}

TRACKER_EN = {
    "投产团队 + Launch Charter": {
        "icon": "L",
        "name": "Launch Team + Launch Charter",
        "window_text": "W1 · Released",
    },
    "投产主计划 Master Launch Plan": {
        "icon": "P",
        "name": "Master Launch Plan",
        "window_text": "W2 · Approved",
    },
    "M7 设备/工装/量具就位": {
        "icon": "E",
        "name": "M7 Equipment/Tooling/Gauges in Place",
        "window_text": "W5-9 · Closing this week",
    },
    "PT 试产": {
        "icon": "T",
        "name": "PT Trial Production",
        "window_text": "W16-20 · In progress",
    },
    "GR3 门评审": {
        "icon": "G",
        "name": "GR3 Gate Review",
        "window_text": "W20-21 · 5 open items",
    },
    "SOP 量产启动": {
        "icon": "S",
        "name": "SOP Start of Production",
        "window_text": "W24 · 2026-12-28",
    },
    "满产 100% + GR4 移交": {
        "icon": "F",
        "name": "Full Capacity 100% + GR4 Handover",
        "window_text": "W36 · 2027-01-18",
    },
}

PROGRESS_EN = {
    "Phase 1 获取": {"phase_label": "Phase 1 Acquisition"},
    "Phase 2A/2B 设计": {"phase_label": "Phase 2A/2B Design"},
    "Phase 3 生产建立": {"phase_label": "Phase 3 Production Set-up"},
    "Phase 4 启动爬坡": {"phase_label": "Phase 4 Launch & Ramp-up"},
}

TASK_EN = {
    "P1-01": {
        "task_name": "Bid and Nomination Decision",
        "key_points": (
            "Receive the customer RFQ package (RFQ/SOW/drawings), assess feasibility and prepare "
            "a commercial quotation, and form the bid decision"
        ),
        "input_desc": "Customer RFQ package, market and strategy inputs",
        "output_desc": "Quotation proposal, bid decision",
        "support_roles": "PM, PDL",
        "apqp_phase": "Phase 1",
        "apqp_element": "Plan and Define Program (Project Evaluation)",
        "milestone": "Milestone: RFQA",
    },
    "P1-02": {
        "task_name": "Customer Requirements Review and Feasibility Assessment",
        "key_points": (
            "Identify the Voice of the Customer and product concept, assess product/process feasibility, "
            "and deliver a risk list"
        ),
        "input_desc": "Customer technical requirements, benchmark/experience data",
        "output_desc": "Feasibility assessment report, risk list",
        "support_roles": "PML, PQL",
        "apqp_phase": "Phase 1",
        "apqp_element": "Voice of the Customer, Product/Process Concept, Feasibility Commitment",
        "milestone": "—",
    },
    "P1-03": {
        "task_name": "Initial IBP Business Plan",
        "key_points": (
            "Prepare the initial business plan based on quoted cost and investment estimates; "
            "submit to Group within 2 weeks after nomination"
        ),
        "input_desc": "Quoted cost, investment estimate, performance KPIs",
        "output_desc": "Initial IBP business plan",
        "support_roles": "Cost Estimating, Finance",
        "apqp_phase": "Phase 1",
        "apqp_element": "Business Plan/Marketing Strategy",
        "milestone": "—",
    },
    "P1-04": {
        "task_name": "Initial BOM and Initial Process Flowchart",
        "key_points": (
            "Deliver the preliminary bill of materials and initial process flowchart as the baseline "
            "for subsequent planning"
        ),
        "input_desc": "Preliminary product definition",
        "output_desc": "Initial BOM, initial process flowchart",
        "support_roles": "PML",
        "apqp_phase": "Phase 1",
        "apqp_element": "Initial BOM, Initial Process Flowchart",
        "milestone": "—",
    },
    "P1-05": {
        "task_name": "Initial Special Characteristics List",
        "key_points": (
            "Identify initial special characteristics based on customer requirements and the D-FMEA draft"
        ),
        "input_desc": "Customer special-characteristic requirements, D-FMEA draft",
        "output_desc": "Initial special characteristics list",
        "support_roles": "PDL",
        "apqp_phase": "Phase 1",
        "apqp_element": "Initial List of Product and Process Special Characteristics",
        "milestone": "—",
    },
    "P1-06": {
        "task_name": "S1 Customer Contract Signing",
        "key_points": (
            "Complete commercial negotiation and sign the customer contract for formal nomination"
        ),
        "input_desc": "Commercial negotiation results, nomination intent",
        "output_desc": "Customer contract (Award)",
        "support_roles": "PM, Legal",
        "apqp_phase": "Phase 1",
        "apqp_element": "Management Support",
        "milestone": "Commercial Milestone: S1",
    },
    "P2A-01": {
        "task_name": "D1 Initial Product Concept",
        "key_points": (
            "Define the product concept covering function, serviceability, cost, recycling, and other requirements"
        ),
        "input_desc": "Customer requirements, benchmark analysis",
        "output_desc": "Product concept proposal",
        "support_roles": "PML",
        "apqp_phase": "Phase 2",
        "apqp_element": "Product Design",
        "milestone": "—",
    },
    "P2A-02": {
        "task_name": "D2 Prototype and Product Definition",
        "key_points": (
            "Pre-validate the product through physical/digital prototypes and deliver the product "
            "definition for DVP"
        ),
        "input_desc": "Product concept proposal",
        "output_desc": "Prototypes, product definition for DV",
        "support_roles": "PQL",
        "apqp_phase": "Phase 2",
        "apqp_element": "Prototype Build Control Plan, Engineering Drawings/Material Specifications",
        "milestone": "—",
    },
    "P2A-03": {
        "task_name": "D3 Key Characteristics (KC) List",
        "key_points": (
            "Establish the list of measurable key characteristics to be monitored in manufacturing"
        ),
        "input_desc": "D-FMEA, customer requirements",
        "output_desc": "KC list (FAU-S-DSG-3530)",
        "support_roles": "PQL",
        "apqp_phase": "Phase 2",
        "apqp_element": "Special Product and Process Characteristics",
        "milestone": "—",
    },
    "P2A-04": {
        "task_name": "D5 D-FMEA",
        "key_points": (
            "Perform design failure mode and effects analysis across the full product lifecycle"
        ),
        "input_desc": "Product definition, historical LLS",
        "output_desc": "D-FMEA (FAU-S-DSG-3040)",
        "support_roles": "PQL",
        "apqp_phase": "Phase 2",
        "apqp_element": "DFMEA",
        "milestone": "—",
    },
    "P2A-05": {
        "task_name": "D4 DVP Design Verification Plan",
        "key_points": (
            "Develop the design verification test matrix and define verification environments "
            "and operating conditions"
        ),
        "input_desc": "Product definition, KC list",
        "output_desc": "DVP design verification plan",
        "support_roles": "PQL",
        "apqp_phase": "Phase 2",
        "apqp_element": "Design Verification Plan",
        "milestone": "—",
    },
    "P2A-06": {
        "task_name": "M1 FES Acquisition Workshop",
        "key_points": (
            "Hold concept workshops for non-standard products/processes to reduce product and process risks"
        ),
        "input_desc": "Non-standard product/process list",
        "output_desc": "Process concept proposal",
        "support_roles": "PDL",
        "apqp_phase": "Phase 2",
        "apqp_element": "Design for Manufacturing and Assembly (DFM/DFA)",
        "milestone": "—",
    },
    "P2A-07": {
        "task_name": "M3 Cardboard Workshop",
        "key_points": (
            "Use a 1:1 cardboard line to simulate future line layout and logistics, "
            "and provide improvement recommendations"
        ),
        "input_desc": "Process concept, layout concept",
        "output_desc": "Layout/logistics optimization plan (video record)",
        "support_roles": "Plant Team",
        "apqp_phase": "Phase 3",
        "apqp_element": "Shop Floor Layout, Process Flowchart",
        "milestone": "—",
    },
    "P2A-08": {
        "task_name": "M4 CAR Capital Authorization Request",
        "key_points": (
            "Prepare and obtain approval for the capital investment request, consistent with "
            "the IBP investment basis"
        ),
        "input_desc": "Equipment/tooling investment requirements",
        "output_desc": "CAR-approved investment budget",
        "support_roles": "Finance",
        "apqp_phase": "Phase 2",
        "apqp_element": "New Equipment, Tooling and Facility Requirements",
        "milestone": "—",
    },
    "P2A-09": {
        "task_name": "M5 Process Definition Release",
        "key_points": (
            "Release the process flowchart, workstation layout, capacity analysis, "
            "and standard work combination sheet"
        ),
        "input_desc": "Product definition, capacity requirements",
        "output_desc": "Process package (flowchart/layout/capacity/SW combination sheet)",
        "support_roles": "Plant Process",
        "apqp_phase": "Phase 3",
        "apqp_element": "Process Flowchart, Capacity Analysis",
        "milestone": "—",
    },
    "P2A-10": {
        "task_name": "M6 P-FMEA",
        "key_points": (
            "Perform process failure mode and effects analysis for the manufacturing process"
        ),
        "input_desc": "Process definition, historical LLS",
        "output_desc": "P-FMEA (FAU-S-DSG-3040)",
        "support_roles": "PQL",
        "apqp_phase": "Phase 3",
        "apqp_element": "PFMEA",
        "milestone": "—",
    },
    "P2A-11": {
        "task_name": "B1 Design Supplier Contract and APQP Kickoff",
        "key_points": "Sign the design supplier contract and launch the 31-step APQP process",
        "input_desc": "BOP list, supplier scope",
        "output_desc": "Design supplier contract, APQP kickoff",
        "support_roles": "SQA",
        "apqp_phase": "Phase 2",
        "apqp_element": "Supplier APQP Kickoff",
        "milestone": "—",
    },
    "P2A-12": {
        "task_name": "O1 Industrial Footprint",
        "key_points": (
            "Determine production plant selection and industrial layout according to the BG strategy"
        ),
        "input_desc": "BG industrial strategy",
        "output_desc": "Industrial footprint plan (plant site selection)",
        "support_roles": "Group/BG",
        "apqp_phase": "Phase 1/2",
        "apqp_element": "Management Support",
        "milestone": "—",
    },
    "P2A-13": {
        "task_name": "GR2A Gate Review",
        "key_points": (
            "Review Phase 2A deliverables and decide whether to release to Design Verification"
        ),
        "input_desc": "All Phase 2A deliverables",
        "output_desc": "GR2A approval",
        "support_roles": "Core Team",
        "apqp_phase": "Phase 2",
        "apqp_element": "Team Feasibility Commitment",
        "milestone": "Gate Review: GR2A",
    },
    "P2A-14": {
        "task_name": "S2 Prototype Price Agreement",
        "key_points": (
            "Confirm prototype pricing and engineering change request (ECR) pricing with the customer"
        ),
        "input_desc": "Prototype quotation",
        "output_desc": "Prototype price agreement",
        "support_roles": "Finance",
        "apqp_phase": "Phase 2",
        "apqp_element": "—",
        "milestone": "Commercial Milestone: S2",
    },
    "P2B-01": {
        "task_name": "DVP Execution and Design Verification",
        "key_points": (
            "Execute verification tests per DVP, produce reports, and confirm the design meets specifications"
        ),
        "input_desc": "DVP plan, prototypes",
        "output_desc": "DVP test report, design confirmation",
        "support_roles": "PQL",
        "apqp_phase": "Phase 2",
        "apqp_element": "Design Verification",
        "milestone": "—",
    },
    "P2B-02": {
        "task_name": "D6 Product Definition Freeze",
        "key_points": (
            "Confirm the design meets engineering/manufacturing/cost/quality constraints, "
            "freeze the definition, and start serial tooling investment"
        ),
        "input_desc": "DVP results, manufacturing feasibility",
        "output_desc": "Frozen product definition",
        "support_roles": "PML, PQL",
        "apqp_phase": "Phase 2",
        "apqp_element": "Drawing and Specification Review, Release",
        "milestone": "—",
    },
    "P2B-03": {
        "task_name": "B2 BOP and Tooling/Equipment/Gauge Ordering",
        "key_points": (
            "Place purchase orders; long-lead items may be procured before GR2A"
        ),
        "input_desc": "Frozen definition, procurement package",
        "output_desc": "Purchase order (PO)",
        "support_roles": "SQA",
        "apqp_phase": "Phase 2/3",
        "apqp_element": "New Equipment/Tooling/Gauge Requirements",
        "milestone": "—",
    },
    "P2B-04": {
        "task_name": "Q1 Prototype Control Plan",
        "key_points": "Prepare the control plan for the prototype manufacturing process",
        "input_desc": "Prototype manufacturing process",
        "output_desc": "Prototype control plan",
        "support_roles": "PML",
        "apqp_phase": "Phase 2",
        "apqp_element": "Prototype Control Plan",
        "milestone": "—",
    },
    "P2B-05": {
        "task_name": "GR2B Gate Review",
        "key_points": (
            "Review Phase 2B deliverables and decide whether to release to Production Set-up"
        ),
        "input_desc": "All Phase 2B deliverables",
        "output_desc": "GR2B approval",
        "support_roles": "Core Team",
        "apqp_phase": "Phase 2",
        "apqp_element": "—",
        "milestone": "Gate Review: GR2B",
    },
    "P3-01": {
        "task_name": "M7 Equipment/Tooling/Gauges in Place",
        "key_points": (
            "Equipment installed and commissioned on site, gauges in place, "
            "and key metrics such as DLE achieved"
        ),
        "input_desc": "Equipment/tooling/gauge delivery",
        "output_desc": "Equipment-in-place confirmation",
        "support_roles": "Maintenance, Plant",
        "apqp_phase": "Phase 3",
        "apqp_element": "Trial Production Preparation",
        "milestone": "—",
    },
    "P3-02": {
        "task_name": "O2 Standardized Work and Training",
        "key_points": (
            "Prepare standard work instructions and an operator training plan"
        ),
        "input_desc": "Process package (SW definition)",
        "output_desc": "Standard work instruction (FAU-S-PSG-5025), training plan",
        "support_roles": "Plant FES",
        "apqp_phase": "Phase 3",
        "apqp_element": "Process Instructions",
        "milestone": "—",
    },
    "P3-03": {
        "task_name": "Q4 Pre-production/Production Control Plan",
        "key_points": "Prepare the pre-production and production control plans",
        "input_desc": "Trial production process definition",
        "output_desc": "Pre-production/production control plan",
        "support_roles": "PML",
        "apqp_phase": "Phase 3",
        "apqp_element": "Trial Production Control Plan",
        "milestone": "—",
    },
    "P3-04": {
        "task_name": "M8 Process Capability Achievement",
        "key_points": (
            "Verify that process capability Cpk for key characteristics (KC) meets targets"
        ),
        "input_desc": "Trial production data",
        "output_desc": "KC process capability report (FAU-F-DSG-3530)",
        "support_roles": "PQL",
        "apqp_phase": "Phase 4",
        "apqp_element": "Initial Process Capability Study",
        "milestone": "—",
    },
    "P3-05": {
        "task_name": "Measurement System Analysis (MSA)",
        "key_points": "Conduct GRR analysis on gauges/measurement systems",
        "input_desc": "Gauges, measurement systems",
        "output_desc": "MSA report (GRR)",
        "support_roles": "PML",
        "apqp_phase": "Phase 4",
        "apqp_element": "Measurement System Analysis",
        "milestone": "—",
    },
    "P3-06": {
        "task_name": "O3 PT/MPT Trial Production",
        "key_points": (
            "Run production trials and mass trial production (MPT) to verify capacity and quality"
        ),
        "input_desc": "Equipment in place, standardized work",
        "output_desc": "Trial parts, capacity verification results",
        "support_roles": "Plant Team",
        "apqp_phase": "Phase 4",
        "apqp_element": "Trial Production (MPT)",
        "milestone": "—",
    },
    "P3-07": {
        "task_name": "B3 Supplier Run@Rate and Interim PPAP",
        "key_points": (
            "Verify daily capacity and quality at the supplier site and submit interim PPAP"
        ),
        "input_desc": "Supplier production line, risk classification",
        "output_desc": "Run@Rate report, interim PPAP",
        "support_roles": "SQA",
        "apqp_phase": "Phase 4",
        "apqp_element": "Supplier PPAP",
        "milestone": "—",
    },
    "P3-08": {
        "task_name": "D7 PVP Production Validation Plan",
        "key_points": (
            "Use mass trial parts to validate the impact of the manufacturing process on the product"
        ),
        "input_desc": "MPT trial parts",
        "output_desc": "PVP validation report",
        "support_roles": "PDL",
        "apqp_phase": "Phase 4",
        "apqp_element": "Production Validation Test",
        "milestone": "—",
    },
    "P3-09": {
        "task_name": "B5 Full PPAP Approval",
        "key_points": (
            "Compile and submit the PPAP package and obtain approval"
        ),
        "input_desc": "PPAP package",
        "output_desc": "PPAP approval",
        "support_roles": "PPL, PSL",
        "apqp_phase": "Phase 4",
        "apqp_element": "PPAP Submission and Approval",
        "milestone": "—",
    },
    "P3-10": {
        "task_name": "B4 Supplier Open Orders",
        "key_points": (
            "Set up supplier open orders via EDI to support pre-series delivery"
        ),
        "input_desc": "Pre-series delivery requirements",
        "output_desc": "EDI open orders",
        "support_roles": "Logistics",
        "apqp_phase": "Phase 4",
        "apqp_element": "Delivery Preparation",
        "milestone": "—",
    },
    "P3-11": {
        "task_name": "GR3 Gate Review",
        "key_points": (
            "Review Phase 3 deliverables and decide whether to release to Launch & Ramp-up"
        ),
        "input_desc": "All Phase 3 deliverables",
        "output_desc": "GR3 approval",
        "support_roles": "Core Team",
        "apqp_phase": "Phase 4",
        "apqp_element": "—",
        "milestone": "Gate Review: GR3",
    },
    "P3-12": {
        "task_name": "S3 Tooling/Pre-series Price Agreement",
        "key_points": (
            "Confirm tooling and pre-series pricing and ECRs with the customer"
        ),
        "input_desc": "Tooling/pre-series quotation",
        "output_desc": "Tooling/pre-series price agreement",
        "support_roles": "Finance",
        "apqp_phase": "Phase 3/4",
        "apqp_element": "—",
        "milestone": "Commercial Milestone: S3",
    },
    "P4-01": {
        "task_name": "Customer Full PPAP",
        "key_points": (
            "Obtain customer full approval (Full PPAP) for serial delivery parts"
        ),
        "input_desc": "PPAP package, validation results",
        "output_desc": "Customer Full PPAP approval",
        "support_roles": "PSL",
        "apqp_phase": "Phase 4",
        "apqp_element": "PPAP (Customer Approval)",
        "milestone": "Customer Milestone: Full PPAP",
    },
    "P4-02": {
        "task_name": "SOP Start of Production",
        "key_points": "Start serial delivery according to customer requirements",
        "input_desc": "Full PPAP approval",
        "output_desc": "SOP start of production",
        "support_roles": "Plant General Manager",
        "apqp_phase": "Phase 4",
        "apqp_element": "Production Validation",
        "milestone": "Customer Milestone: SOP",
    },
    "P4-03": {
        "task_name": "Ramp-up to Full Capacity",
        "key_points": (
            "Increase capacity per the ramp-up plan and achieve OEE/yield targets"
        ),
        "input_desc": "SOP, ramp-up plan",
        "output_desc": "Full capacity, performance targets achieved",
        "support_roles": "Plant FES",
        "apqp_phase": "Phase 5",
        "apqp_element": "Reduce Variation, Continuous Improvement",
        "milestone": "—",
    },
    "P4-04": {
        "task_name": "B6 Supplier Transfer to Serial",
        "key_points": (
            "Transfer supplier information to serial purchasing and capture supplier APQP lessons learned"
        ),
        "input_desc": "PPAP completion, supplier performance",
        "output_desc": "Transfer to serial handover",
        "support_roles": "Serial Purchasing, SQA",
        "apqp_phase": "Phase 5",
        "apqp_element": "Supplier Management Handover",
        "milestone": "—",
    },
    "P4-05": {
        "task_name": "P5 Transfer to Serial",
        "key_points": (
            "Formally transfer the project to the plant: hand over the LLS list and development information"
        ),
        "input_desc": "LLS list, development records",
        "output_desc": "Project handover, knowledge transfer",
        "support_roles": "Plant Team",
        "apqp_phase": "Phase 5",
        "apqp_element": "Feedback, Assessment and Corrective Action",
        "milestone": "—",
    },
    "P4-06": {
        "task_name": "Lessons Learned (LLS) Capture",
        "key_points": (
            "Consolidate technical/economic issues from all phases into a lessons learned list"
        ),
        "input_desc": "Issue records from each phase",
        "output_desc": "LLS list (FAU-F-LSG-0240)",
        "support_roles": "All Core Team",
        "apqp_phase": "Phase 5",
        "apqp_element": "Capture Lessons Learned",
        "milestone": "—",
    },
    "P4-07": {
        "task_name": "S4 Serial Order",
        "key_points": "Confirm serial pricing and order effectiveness",
        "input_desc": "Serial delivery",
        "output_desc": "Serial order effective",
        "support_roles": "Finance",
        "apqp_phase": "Phase 4/5",
        "apqp_element": "—",
        "milestone": "Commercial Milestone: S4",
    },
    "P4-08": {
        "task_name": "S5 Accounts Receivable Settlement",
        "key_points": (
            "Confirm no outstanding receivables for prototype/tooling/pre-series costs"
        ),
        "input_desc": "Delivery and acceptance records",
        "output_desc": "S5 no outstanding receivables",
        "support_roles": "Finance",
        "apqp_phase": "Phase 5",
        "apqp_element": "—",
        "milestone": "Commercial Milestone: S5",
    },
    "P4-09": {
        "task_name": "GR4 Gate Review / Project Closure",
        "key_points": (
            "Review Phase 4 deliverables, close the project, and hand over to FES operations"
        ),
        "input_desc": "All Phase 4 deliverables",
        "output_desc": "GR4 approval, project closure",
        "support_roles": "Core Team, Plant FES",
        "apqp_phase": "Phase 5",
        "apqp_element": "Management Support",
        "milestone": "Gate Review: GR4",
    },
}

LAUNCH_TASK_EN = {
    "L0-01": {"task_name": "Establish Launch Team + Launch Charter", "milestone": "—"},
    "L0-02": {"task_name": "Master Launch Plan", "milestone": "—"},
    "L0-03": {"task_name": "Ramp-up Baseline Definition (OEE/Takt/Headcount)", "milestone": "—"},
    "L0-04": {"task_name": "Launch Meeting Cadence (Daily Stand-up/Weekly Meeting)", "milestone": "—"},
    "L0-05": {"task_name": "Plant Capacity Confirmation (Capacity)", "milestone": "—"},
    "L0-06": {"task_name": "Critical Path and Risk List", "milestone": "—"},
    "P3-01": {"task_name": "M7 Equipment/Tooling/Gauges in Place", "milestone": "—"},
    "P3-02": {"task_name": "Equipment Commissioning DLE (with Parameter Baseline)", "milestone": "—"},
    "P3-03": {"task_name": "SW Standardized Work Release", "milestone": "—"},
    "P3-04": {"task_name": "Training and Qualification Certification", "milestone": "—"},
    "P3-05": {"task_name": "Control Plan Q4 Update Release", "milestone": "—"},
    "P3-06": {"task_name": "Gauge Calibration + MSA GRR", "milestone": "Pre-GR3"},
    "P3-07": {"task_name": "PT Trial Production (Process Validation)", "milestone": "Pre-GR3"},
    "P3-08": {"task_name": "MPT Mass Trial Production", "milestone": "Pre-GR3"},
    "P3-09": {"task_name": "Cpk (M8) Process Capability Validation", "milestone": "Pre-GR3"},
    "P3-10": {"task_name": "PVP Process Validation Report", "milestone": "Pre-GR3"},
    "P3-11": {"task_name": "Supplier Run@Rate", "milestone": "Blocker"},
    "P3-12": {"task_name": "Interim PPAP (Pre-series)", "milestone": "Pre-GR3"},
    "P3-13": {"task_name": "Full PPAP + PSW Submission", "milestone": "GR3"},
    "P3-14": {"task_name": "GR3 Gate Review Approved", "milestone": "GR3"},
    "L4-01": {"task_name": "SOP Start of Production", "milestone": "SOP"},
    "L4-02": {"task_name": "Ramp-up 30%→100%", "milestone": "Full Capacity"},
    "L4-03": {"task_name": "Optimize OEE to 85%", "milestone": "Full Capacity"},
    "L4-04": {"task_name": "Clear All Open Issues", "milestone": "GR4"},
    "L4-05": {"task_name": "Transfer to Serial", "milestone": "GR4"},
    "L4-06": {"task_name": "LLS Low-Cost Automation", "milestone": "—"},
    "L4-07": {"task_name": "S4/S5 Commercial Closeout", "milestone": "GR4"},
    "L4-08": {"task_name": "GR4 Gate Review + Handover to Serial", "milestone": "GR4"},
}

DELIVERABLE_EN = {
    "project:P1-06": {
        "name": "Customer Contract (Award)",
        "verification": "Commercial Sign-off",
        "milestone": "S1",
    },
    "project:P1-05": {
        "name": "Initial Special Characteristics List",
        "verification": "PDL Countersign",
        "milestone": "—",
    },
    "project:P2A-04": {
        "name": "D-FMEA (FAU-S-DSG-3040)",
        "verification": "PQL Countersign",
        "milestone": "—",
    },
    "project:P2A-10": {
        "name": "P-FMEA (FAU-S-DSG-3040)",
        "verification": "PQL Countersign",
        "milestone": "—",
    },
    "project:P2A-13": {
        "name": "GR2A Gate Review Record",
        "verification": "Gate Review Approved",
        "milestone": "GR2A",
    },
    "project:P2B-05": {
        "name": "GR2B Gate Review Record",
        "verification": "Gate Review Approved",
        "milestone": "GR2B",
    },
    "project:P2B-04": {
        "name": "Prototype Control Plan",
        "verification": "PML Countersign",
        "milestone": "—",
    },
    "project:P3-01": {
        "name": "Equipment/Tooling/Gauges In-Place Confirmation",
        "verification": "On-site Verification",
        "milestone": "—",
    },
    "project:P3-02": {
        "name": "Standard Work Instruction SW (FAU-S-PSG-5025)",
        "verification": "FES Review & Release",
        "milestone": "—",
    },
    "project:P3-05": {
        "name": "MSA Report (GRR)",
        "verification": "GRR Acceptance Criteria",
        "milestone": "Pre-GR3",
    },
    "project:P3-04": {
        "name": "KC Process Capability Report (FAU-F-DSG-3530)",
        "verification": "Cpk ≥ 1.67 (Safety Part)",
        "milestone": "Pre-GR3",
    },
    "project:P3-07": {
        "name": "Supplier Run@Rate Report + Interim PPAP",
        "verification": "SQA Audit",
        "milestone": "Blocker",
    },
    "project:P3-09": {
        "name": "PPAP Package (PSW)",
        "verification": "All 18 Elements Complete",
        "milestone": "GR3",
    },
    "project:P3-11": {
        "name": "GR3 Gate Review Record",
        "verification": "Gate Review Approved",
        "milestone": "GR3",
    },
    "project:P4-01": {
        "name": "Customer Full PPAP Approval",
        "verification": "Customer Approval",
        "milestone": "Full PPAP",
    },
    "project:P4-05": {
        "name": "Project Handover Record (Transfer to Serial)",
        "verification": "Plant FES Acceptance",
        "milestone": "GR4",
    },
    "project:P4-09": {
        "name": "GR4 Gate Review Record + Project Closure",
        "verification": "Gate Review Approved",
        "milestone": "GR4",
    },
    "launch:L0-01": {
        "name": "Launch Charter",
        "verification": "Management Sign-off",
        "milestone": "W1",
    },
    "launch:L0-02": {
        "name": "Master Launch Plan",
        "verification": "Core Team Review",
        "milestone": "W2",
    },
    "launch:L0-03": {
        "name": "Ramp-up Baseline (OEE/Takt/Headcount)",
        "verification": "Finance + Manufacturing Countersign",
        "milestone": "W3",
    },
    "launch:P3-01": {
        "name": "M7 Equipment/Tooling/Gauges In-Place Confirmation",
        "verification": "On-site Verification",
        "milestone": "W9",
    },
    "launch:P3-02": {
        "name": "DLE Commissioning Report + Parameter Baseline",
        "verification": "Parameter & Baseline Comparison",
        "milestone": "W13",
    },
    "launch:P3-03": {
        "name": "Standardized Work SW (All Stations)",
        "verification": "FES Review & Release",
        "milestone": "W14",
    },
    "launch:P3-04": {
        "name": "Training Certification Records",
        "verification": "100% Qualification Exam Pass Rate",
        "milestone": "W16",
    },
    "launch:P3-06": {
        "name": "MSA Report (GRR)",
        "verification": "GRR Acceptance Criteria",
        "milestone": "W20",
    },
    "launch:P3-09": {
        "name": "Cpk Process Capability Report (M8)",
        "verification": "Cpk ≥ 1.67 (Safety Part)",
        "milestone": "W22",
    },
    "launch:P3-11": {
        "name": "Supplier Run@Rate Report + Interim PPAP",
        "verification": "SQA Audit",
        "milestone": "W20",
    },
    "launch:P3-13": {
        "name": "PPAP Package (PSW)",
        "verification": "All 18 Elements Complete",
        "milestone": "W24",
    },
    "launch:P3-14": {
        "name": "GR3 Gate Review Record",
        "verification": "Gate Review Approved",
        "milestone": "W21",
    },
    "launch:L4-02": {
        "name": "Ramp-up Curve 30%-100%",
        "verification": "Weekly Baseline Comparison",
        "milestone": "W34",
    },
    "launch:L4-08": {
        "name": "GR4 Gate Review + Handover Record",
        "verification": "Gate Review Approved + LLS Closeout",
        "milestone": "W36",
    },
}

GATE_EN = {
    "GR2A": {
        "name": "GR2A · Concept/Acquisition Review",
        "transition": "Phase 1→2A",
        "outcome_summary": (
            "All gate conditions met: customer nomination contract, initial special characteristics list, "
            "and APQP plan approved. Monitor supplier quotation collection rate in Phase 2A."
        ),
        "chair": "Dezhu Feng",
    },
    "GR2B": {
        "name": "GR2B · Design Verification Review",
        "transition": "Phase 2B→3",
        "outcome_summary": (
            "Design verification complete and GRR baseline established. Condition: the 3% investment budget "
            "reserve awaits Board confirmation; the Finance Director has committed to follow up."
        ),
        "chair": "Dezhu Feng",
    },
    "GR3": {
        "name": "GR3 · Production Set-up Review",
        "transition": "Phase 3→4",
        "outcome_summary": "",
        "chair": "Dezhu Feng",
    },
    "GR4": {
        "name": "GR4 · Launch and Ramp-up Review",
        "transition": "End of Phase 4",
        "outcome_summary": "",
        "chair": "Dezhu Feng",
    },
}

GATE_ACTION_EN = {
    "GR2A:1": {"content": "Supplier RFQ quotation collection rate ≥ 90%"},
    "GR2A:2": {"content": "D-FMEA initial release"},
    "GR2B:1": {"content": "Investment budget reserve confirmation"},
    "GR3:1": {"content": "Close supplier Run@Rate and interim PPAP (P3-07)"},
    "GR3:2": {"content": "Set up EDI open orders (P3-10)"},
    "GR3:3": {"content": "Complete Cpk (M8) and obtain approval (P3-04)"},
    "GR3:4": {"content": "Complete MSA GRR and obtain approval (P3-05)"},
    "GR3:5": {"content": "Close PT/MPT trial production data (P3-06)"},
}

GATE_DECISION_EN = {
    "GR3:M-FENG": {
        "member_title": "Decision Maker · Chair",
        "comments": "Confirm the path to achieving 85% ramp-up OEE before releasing the gate.",
    },
    "GR3:M-MA": {"member_title": "Decision Maker", "comments": ""},
    "GR3:M-HAN": {
        "member_title": "Decision Maker",
        "comments": "Cpk and MSA approval documents must be completed by 10-15.",
    },
    "GR3:M-JIANG": {"member_title": "Decision Maker", "comments": ""},
    "GR3:M-GU": {"member_title": "Decision Maker", "comments": ""},
    "GR3:M-QIN": {
        "member_title": "Customer Representative",
        "comments": "Confirm the pre-series PPAP package is complete by 10-08.",
    },
}

INVITATION_EN = {
    "GR3 门评审 · 冒烟测试": {"meeting_label": "GR3 Gate Review · Smoke Test"},
}

MEETING_EN = {
    "project:周例会 #38": {
        "series": "Project Weekly Meeting",
        "title": "Weekly Meeting #38",
        "schedule_text": "Every Thursday 14:00-15:00",
        "location": "Hefei Plant 2F Meeting Room + Feishu Meeting",
        "agenda": "Run@Rate supplier status · Cpk progress",
        "attendee_scope": "All Project Team",
    },
    "project:周例会 #39": {
        "series": "Project Weekly Meeting",
        "title": "Weekly Meeting #39",
        "schedule_text": "Every Thursday 14:00-15:00",
        "location": "Hefei Plant 2F Meeting Room + Feishu Meeting",
        "agenda": "MPT trial production preparation · red task escalation",
        "attendee_scope": "All Project Team",
    },
    "project:周例会 #40": {
        "series": "Project Weekly Meeting",
        "title": "Weekly Meeting #40",
        "schedule_text": "Every Thursday 14:00-15:00",
        "location": "Hefei Plant 2F Meeting Room + Feishu Meeting",
        "agenda": "GR3 gate review pre-check · tasks due this week",
        "attendee_scope": "All Project Team",
    },
    "project:周例会 #41": {
        "series": "Project Weekly Meeting",
        "title": "Weekly Meeting #41",
        "schedule_text": "Every Thursday 14:00-15:00",
        "location": "Hefei Plant 2F Meeting Room + Feishu Meeting",
        "agenda": "GR3 closure · ramp-up plan",
        "attendee_scope": "All Project Team",
    },
    "project:GR2A 门评审": {
        "series": "Phase Gate Meeting",
        "title": "GR2A Gate Review",
        "schedule_text": "Planned meeting",
        "location": "Hefei Plant 1F Large Meeting Room",
        "agenda": "Phase 1→2A · Decision makers: Management Committee",
        "attendee_scope": "Project Team + Management Committee",
    },
    "project:GR2B 门评审": {
        "series": "Phase Gate Meeting",
        "title": "GR2B Gate Review",
        "schedule_text": "Planned meeting",
        "location": "Hefei Plant 1F Large Meeting Room",
        "agenda": "Phase 2B→3 · Decision makers: Management Committee",
        "attendee_scope": "Project Team + Management Committee",
    },
    "project:GR3 门评审": {
        "series": "Phase Gate Meeting",
        "title": "GR3 Gate Review",
        "schedule_text": "Planned meeting",
        "location": "Hefei Plant 1F Large Meeting Room",
        "agenda": "Phase 3→4 · 5 open items",
        "attendee_scope": "Project Team + Management Committee",
    },
    "project:SOP 前生产准备会": {
        "series": "Phase Gate Meeting",
        "title": "Pre-SOP Production Readiness Meeting",
        "schedule_text": "Planned meeting",
        "location": "Hefei Plant 2F Meeting Room",
        "agenda": "Ramp-up baseline confirmation · OEE target",
        "attendee_scope": "All Project Team",
    },
    "project:GR4 门评审": {
        "series": "Phase Gate Meeting",
        "title": "GR4 Gate Review",
        "schedule_text": "Planned meeting",
        "location": "Hefei Plant 1F Large Meeting Room",
        "agenda": "End of Phase 4 · handover to serial",
        "attendee_scope": "Project Team + Management Committee",
    },
    "launch:投产每日站会（爬坡期）": {
        "series": "Launch Weekly Meeting",
        "title": "Daily Launch Stand-up (Ramp-up)",
        "schedule_text": "Daily 08:00-08:20, W24-W36 after SOP",
        "location": "Shop-floor Kanban Area",
        "agenda": "OEE / Open Issues / line stops",
        "attendee_scope": "Launch Team",
    },
    "launch:投产周例会（与项目周会合并）": {
        "series": "Launch Weekly Meeting",
        "title": "Launch Weekly Meeting (combined with project weekly)",
        "schedule_text": "Every Thursday 14:00",
        "location": "Hefei Plant 2F Meeting Room",
        "agenda": "Milestone deviations / red tasks",
        "attendee_scope": "Project + Launch Team",
    },
    "launch:GR3 门评审（投产+项目联合）": {
        "series": "Launch Meeting",
        "title": "GR3 Gate Review (Launch + Project Joint)",
        "schedule_text": "Joint review",
        "location": "Hefei Plant 1F Large Meeting Room",
        "agenda": "5 open items · Decision: Management Committee",
        "attendee_scope": "Project Team + Management Committee",
    },
    "launch:SOP 前生产准备会": {
        "series": "Launch Meeting",
        "title": "Pre-SOP Production Readiness Meeting",
        "schedule_text": "Planned meeting",
        "location": "Hefei Plant 2F Meeting Room",
        "agenda": "Ramp-up baseline confirmation · OEE target · resource readiness",
        "attendee_scope": "Launch + Project Team",
    },
    "launch:SOP 量产启动仪式": {
        "series": "Launch Meeting",
        "title": "SOP Production Launch Ceremony",
        "schedule_text": "Launch ceremony",
        "location": "Hefei Plant Welding Line 2",
        "agenda": "W24 · Customer/management attendance",
        "attendee_scope": "Project Team + Management Committee",
    },
    "launch:GR4 门评审 + 移交": {
        "series": "Launch Meeting",
        "title": "GR4 Gate Review + Handover",
        "schedule_text": "Joint review",
        "location": "Hefei Plant 1F Large Meeting Room",
        "agenda": "W36 · Transfer to serial · Decision: Management Committee",
        "attendee_scope": "Project Team + Management Committee",
    },
}


def catalog() -> dict[str, dict[str, dict[str, str]]]:
    """返回 ``{entity: {business_key: {field: en_text}}}``。"""
    return {
        "project": PROJECT_EN,
        "pms_phase": PHASE_EN,
        "role": ROLE_EN,
        "team_member": MEMBER_EN,
        "user": USER_EN,
        "commercial_milestone": COMMERCIAL_MILESTONE_EN,
        "milestone_tracker": TRACKER_EN,
        "project_phase_progress": PROGRESS_EN,
        "task": TASK_EN,
        "launch_task": LAUNCH_TASK_EN,
        "deliverable": DELIVERABLE_EN,
        "gate_review": GATE_EN,
        "gate_action": GATE_ACTION_EN,
        "gate_decision": GATE_DECISION_EN,
        "meeting": MEETING_EN,
        "invitation": INVITATION_EN,
    }
