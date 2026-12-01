import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'INV-01', title: '库存余额', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '库存余额'] },
  { id: 'INV-02', title: '入库单', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '入库单'] },
  { id: 'INV-03', title: '出库单', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '出库单'] },
  { id: 'INV-04', title: '调拨单', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '调拨单'] },
  { id: 'INV-05', title: '盘点单', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '盘点单'] },
  { id: 'INV-06', title: '调整单', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '调整单'] },
  { id: 'INV-07', title: '库存收发明细', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '库存收发明细'] },
  { id: 'INV-08', title: '进销存汇总', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '进销存汇总'] },
  { id: 'INV-09', title: '齐套计算', kind: 'R', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '齐套计算'] },
  { id: 'INV-10', title: '库存预警', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '库存预警'] },
  { id: 'INV-11', title: '库存账龄分析', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '库存账龄分析'] },
  { id: 'INV-12', title: '批次与效期', kind: 'L', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '批次与效期'] },
  { id: 'INV-13', title: '标签打印', kind: 'C', module: 'inv', moduleLabel: '库存管理', breadcrumbs: ['库存管理', '标签打印'] },
]
