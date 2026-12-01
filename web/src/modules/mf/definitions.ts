import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  {
    id: 'MF-01',
    title: '排产甘特',
    kind: 'C',
    module: 'mf',
    moduleLabel: '排产与异常',
    breadcrumbs: ['排产与异常', '排产甘特'],
  },
  {
    id: 'MF-02',
    title: '产能日历',
    kind: 'C',
    module: 'mf',
    moduleLabel: '排产与异常',
    breadcrumbs: ['排产与异常', '产能日历'],
  },
  {
    id: 'MF-03',
    title: '异常安灯',
    kind: 'C',
    module: 'mf',
    moduleLabel: '排产与异常',
    breadcrumbs: ['排产与异常', '异常安灯'],
  },
]
