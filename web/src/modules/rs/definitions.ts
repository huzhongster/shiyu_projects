import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'RS-01', title: '生产进度表', kind: 'L', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '生产进度表'] },
  { id: 'RS-02', title: '产量统计', kind: 'L', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '产量统计'] },
  { id: 'RS-03', title: '生产报表', kind: 'L', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '生产报表'] },
  { id: 'RS-04', title: '在制品报表', kind: 'L', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '在制品报表'] },
  { id: 'RS-05', title: '不良品项分析', kind: 'L', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '不良品项分析'] },
  { id: 'RS-06', title: '员工绩效', kind: 'L', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '员工绩效'] },
  { id: 'RS-07', title: '工资报表', kind: 'L', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '工资报表'] },
  { id: 'RS-08', title: '进销存报表', kind: 'L', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '进销存报表'] },
  { id: 'RS-09', title: '自定义报表', kind: 'C', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '自定义报表'] },
  { id: 'RS-10', title: '车间看板', kind: 'B', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '车间看板'] },
  { id: 'RS-11', title: '数据大屏·设计态', kind: 'C', module: 'rs', moduleLabel: '报表看板', breadcrumbs: ['报表看板', '数据大屏·设计态'] },
]
