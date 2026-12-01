import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'KIO-01', title: '报工工作台', kind: 'B', module: 'terminal', moduleLabel: '终端与大屏', breadcrumbs: ['终端与大屏', '报工工作台'], device: 'kiosk' as const },
  { id: 'KIO-03', title: 'PDA 扫码', kind: 'B', module: 'terminal', moduleLabel: '终端与大屏', breadcrumbs: ['终端与大屏', 'PDA 扫码'], device: 'kiosk' as const },
  { id: 'SCR-01', title: '数据大屏·播放态', kind: 'B', module: 'terminal', moduleLabel: '终端与大屏', breadcrumbs: ['终端与大屏', '数据大屏·播放态'], device: 'screen' as const },
  { id: 'SCR-02', title: '安灯看板', kind: 'B', module: 'terminal', moduleLabel: '终端与大屏', breadcrumbs: ['终端与大屏', '安灯看板'], device: 'screen' as const },
]
