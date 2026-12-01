import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'CFG-01', title: '自定义字段', kind: 'L', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '自定义字段'] },
  { id: 'CFG-02', title: '自定义表单布局', kind: 'C', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '自定义表单布局'] },
  { id: 'CFG-03', title: '自定义编号规则', kind: 'C', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '自定义编号规则'] },
  { id: 'CFG-04', title: '表单校验规则', kind: 'C', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '表单校验规则'] },
  { id: 'CFG-05', title: '打印模板', kind: 'C', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '打印模板'] },
  { id: 'CFG-06', title: '自定义事件', kind: 'C', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '自定义事件'] },
  { id: 'CFG-07', title: '列表配置与筛选方案', kind: 'C', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '列表配置与筛选方案'] },
  { id: 'CFG-08', title: '移动端卡片设置', kind: 'C', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '移动端卡片设置'] },
  { id: 'CFG-09', title: '配置额度与套餐', kind: 'C', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '配置额度与套餐'] },
  { id: 'CFG-10', title: '配置包', kind: 'C', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '配置包'] },
  { id: 'CFG-11', title: '模板导入', kind: 'C', module: 'cfg', moduleLabel: '自定义配置', breadcrumbs: ['自定义配置', '模板导入'] },
]
