import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'BAS-01', title: '单位', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '单位'] },
  { id: 'BAS-02', title: '产品定义', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '产品定义'] },
  { id: 'BAS-03', title: '物料清单 BOM', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '物料清单 BOM'] },
  { id: 'BAS-04', title: '工序', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '工序'] },
  { id: 'BAS-05', title: '工艺路线', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '工艺路线'] },
  { id: 'BAS-06', title: '不良品项', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '不良品项'] },
  { id: 'BAS-07', title: '仓库与库位', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '仓库与库位'] },
  { id: 'BAS-08', title: '员工档案', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '员工档案'] },
  { id: 'BAS-09', title: '绩效工资配置', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '绩效工资配置'] },
  { id: 'BAS-10', title: '客户档案', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '客户档案'] },
  { id: 'BAS-11', title: '供应商档案', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '供应商档案'] },
  { id: 'BAS-12', title: '客户价目表', kind: 'L', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '客户价目表'] },
  { id: 'BAS-13', title: '数据导入中心', kind: 'C', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '数据导入中心'] },
  { id: 'BAS-14', title: '员工技能矩阵', kind: 'C', module: 'bas', moduleLabel: '基础数据', breadcrumbs: ['基础数据', '员工技能矩阵'] },
]
