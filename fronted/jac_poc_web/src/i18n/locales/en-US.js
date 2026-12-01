/**
 * English messages.
 *
 * Two regions:
 * 1. semantic keys (`app.*`, `menu.*`, `title.*`, `sub.*`, `common.*`, `enum.*`, `unit.*`)
 * 2. a flat area keyed by the **Chinese source text**, so templates can simply write
 *    `t('总览驾驶舱')` and get `Overview Cockpit` here without inventing a key.
 *
 * Placeholders (`{n}`) must match the Chinese source exactly.
 */
import flat from './en-US.flat.js';

export default {
  ...flat,

  app: {
    title: 'Industrial Chain Collaborative Manufacturing & Quality Control Platform · Zunjie S800 POC',
    name: 'Industrial Chain Collaborative Manufacturing & Quality Control Platform',
    sub: 'Zunjie S800 · Digital Transformation POC Demo',
    loading: 'Loading Industrial Chain Collaborative Manufacturing & Quality Control Platform…',
  },

  menu: {
    overview: 'Overview Cockpit',
    datahub: 'Unified Quality Data Hub',
    spc: 'SPC / CPK Process Quality Management',
    rootcause: 'Four-Dimension Root Cause Engine',
    trace: 'Quality Data Attestation & Traceability',
    supplier: 'Quality Profile & Risk Alerting',
    maintenance: 'Production Line & Equipment Predictive Maintenance',
    rectify: 'Collaborative Rectification Loop',
    inspect: 'Routine Inspection Center',
    knowledge: 'Ontology Knowledge Base & Graph',
    qa: 'AI Q&A',
    alarm: 'Alarm Center',
  },

  title: {
    overview: 'Overview Cockpit',
    datahub: 'Unified Quality Data Hub',
    spc: 'SPC / CPK Process Quality Intelligence',
    rootcause: 'Four-Dimension Root Cause Engine',
    trace: 'Quality Data Attestation & Traceability',
    supplier: 'Quality Profile & Risk Alerting',
    maintenance: 'Production Line & Equipment Predictive Maintenance',
    rectify: 'Collaborative Rectification Loop',
    knowledge: 'Ontology Knowledge Base & Graph',
    qa: 'AI Q&A',
    alarm: 'Alarm Center',
    inspect: 'Routine Inspection Center',
  },

  sub: {
    ingest: 'Multi-Source Data Ingestion',
    govern: 'Data Governance & Quality Validation',
    service: 'Capability Service Output',
    foundation: 'Data Foundation (Time-Series Points)',
    chart: 'SPC / CPK Auto Calculation',
    alarm3: 'Three-Tier Alert & Rule-Violation Linkage',
    report: 'Natural-Language Analysis Report',
    engine: 'Four-Dimension Root Cause Analysis',
    suggest: 'Intelligent Report & Decision Suggestions',
    forward: 'Forward Traceability',
    backward: 'Backward Traceability',
    chain: 'Trace Chain & On-Chain Attestation',
    profile: 'Supplier Profile Metrics',
    portrait: 'Six-Dimension Quality Portrait & Drill-Down',
    risk: 'Risk Grading & Alert Push',
    spc: 'Supplier SPC Control Chart',
    health: 'Health Score & Failure Window',
    tsanomaly: 'Time-Series Anomaly Detection',
    graph: 'Structured Ontology Knowledge Graph',
    fmea: 'Failure Mode Library / Cause Library',
    plan: 'Inspection Plan & Scheduling',
    run: 'Inspection Execution Ledger',
    result: 'Inspection Alert Closure',
  },

  common: {
    close: 'Close',
    openMenu: 'Open menu',
    menuAria: 'Feature menu',
    reload: 'Reload',
    loading: 'Loading…',
    empty: 'No data',
    all: 'All',
    confirm: 'Confirm',
    cancel: 'Cancel',
    search: 'Search',
    reset: 'Reset',
    export: 'Export',
    copy: 'Copy',
    copied: 'Copied',
    query: 'Query',
    detail: 'Details',
    status: 'Status',
    action: 'Action',
    time: 'Time',
    none: '—',
    unitItems: 'items',
  },

  unit: {
    items: 'items',
    records: 'records',
    count: 'events',
    vehicles: 'vehicles',
    point: 'points',
    days: 'days',
    hours: 'hours',
    minutes: 'minutes',
    seconds: 'seconds',
    pcs: 'pcs',
    batches: 'batches',
    moneyWan: '10k CNY',
  },

  enum: {
    level: {
      '全部': 'All',
      '红灯': 'Red',
      '判异': 'Out-of-control',
      '预警': 'Warning',
    },
    status: {
      '待处理': 'Pending',
      '已确认': 'Acknowledged',
      '已派单': 'Dispatched',
      '进行中': 'In progress',
      '已闭环': 'Closed',
      '已静默': 'Silenced',
      '已接入': 'Connected',
      '未接入': 'Not connected',
      '已确认0': 'Acknowledged',
    },
    risk: {
      '高': 'High',
      '中': 'Medium',
      '低': 'Low',
    },
    band: {
      '红': 'Red alert',
      '黄': 'Yellow watch',
      '绿': 'Green normal',
    },
    iqc: {
      '合格': 'Accepted',
      '不合格': 'Rejected',
      '让步接收': 'Concession',
      '待检': 'Pending inspection',
    },
    yesno: {
      '是': 'Yes',
      '否': 'No',
    },
    source: {
      'SPC判异': 'SPC violation',
      '缺陷': 'Defect',
      '预测维护': 'Predictive maintenance',
      '供应商': 'Supplier',
      'IQC': 'IQC',
    },
    dim: {
      '参数层': 'Parameter',
      '硬件层': 'Hardware',
      '工况层': 'Operating condition',
      '运维层': 'Maintenance',
    },
  },
};
