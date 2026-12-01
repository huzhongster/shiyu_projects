import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  {
    id: 'RD-17',
    title: '变更单',
    kind: 'C',
    module: 'rd',
    moduleLabel: '工程变更',
    breadcrumbs: ['工程变更', '变更单'],
  },
  {
    id: 'RD-18',
    title: '影响分析',
    kind: 'C',
    module: 'rd',
    moduleLabel: '工程变更',
    breadcrumbs: ['工程变更', '影响分析'],
  },
  {
    id: 'RD-19',
    title: '变更台账',
    kind: 'C',
    module: 'rd',
    moduleLabel: '工程变更',
    breadcrumbs: ['工程变更', '变更台账'],
  },
  {
    id: 'RD-20',
    title: '图纸台账',
    kind: 'C',
    module: 'rd',
    moduleLabel: '工程变更',
    breadcrumbs: ['工程变更', '图纸台账'],
  },
  {
    id: 'RD-21',
    title: '图纸访问与派工快照',
    kind: 'C',
    module: 'rd',
    moduleLabel: '工程变更',
    breadcrumbs: ['工程变更', '图纸访问与派工快照'],
  },
]
