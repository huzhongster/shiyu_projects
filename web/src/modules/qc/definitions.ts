import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'QC-01', title: '不良品记录', kind: 'L', module: 'qc', moduleLabel: '质量与追溯', breadcrumbs: ['质量与追溯', '不良品记录'] },
  { id: 'QC-02', title: '返工单', kind: 'L', module: 'qc', moduleLabel: '质量与追溯', breadcrumbs: ['质量与追溯', '返工单'] },
  { id: 'QC-03', title: '检验记录', kind: 'L', module: 'qc', moduleLabel: '质量与追溯', breadcrumbs: ['质量与追溯', '检验记录'] },
  { id: 'QC-04', title: '追溯查询', kind: 'D', module: 'qc', moduleLabel: '质量与追溯', breadcrumbs: ['质量与追溯', '追溯查询'] },
  { id: 'QC-05', title: 'E-SOP 作业指导书', kind: 'L', module: 'qc', moduleLabel: '质量与追溯', breadcrumbs: ['质量与追溯', 'E-SOP 作业指导书'] },
  { id: 'QC-06', title: '报废单', kind: 'L', module: 'qc', moduleLabel: '质量与追溯', breadcrumbs: ['质量与追溯', '报废单'] },
  { id: 'QC-07', title: '抽样方案', kind: 'L', module: 'qc', moduleLabel: '质量与追溯', breadcrumbs: ['质量与追溯', '抽样方案'] },
  { id: 'QC-08', title: '让步接收', kind: 'L', module: 'qc', moduleLabel: '质量与追溯', breadcrumbs: ['质量与追溯', '让步接收'] },
  { id: 'EQ-01', title: '设备台账', kind: 'L', module: 'qc', moduleLabel: '质量与追溯', breadcrumbs: ['质量与追溯', '设备台账'] },
  { id: 'EQ-02', title: '保养与点检', kind: 'L', module: 'qc', moduleLabel: '质量与追溯', breadcrumbs: ['质量与追溯', '保养与点检'] },
]
