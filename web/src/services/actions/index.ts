import { registerActionHandler, registerFallbackActionHandler } from '@/composables/useActionBus'
import type { ActionContext, ActionHandler } from '@/composables/useActionBus'
import { useToast } from '@/composables/useToast'
import { termMenu, termText } from '@/composables/useTerm'
import { useActionUiStore } from '@/stores/actionUi'
import { allColumnsOf } from '../columns'
import { pageMetas, requirePageMeta } from '../pageMeta'
import { pageTermKeys } from '../pageTermKeys'
import { adapterOf } from '../resourceAdapters'
import { currentQuery, goBack, goTo } from '../routerBridge'

/**
 * 通用动作实现。
 *
 * 每个 id 都对应 backend/docs/02 的真实接口语义（注释里标注），
 * 当前由本文件的适配器落到前端可变数据层，切换后端时只需替换 `adapterOf`。
 */

type Row = Record<string, unknown>

const EXPORT_TITLES: Record<string, string> = {
  id: '主键',
  code: '编号',
  name: '名称',
  category: '分类',
  owner: '负责人',
  status: '状态',
  quantity: '数量',
  amount: '金额',
  createdAt: '创建时间',
  updatedAt: '更新时间',
  productCode: '产品编号',
  productName: '产品名称',
  specification: '产品规格',
  unit: '单位',
  plannedStart: '计划开始时间',
  plannedEnd: '计划结束时间',
  delayed: '是否延期',
  urgent: '是否加急',
  reportCount: '报工次数',
  remark: '备注',
  enabled: '是否启用',
  warehouse: '仓库',
  location: '库位',
  phone: '联系电话',
  address: '地址',
}

function idOf(row: Row): string {
  return String(row.id ?? '')
}

function codeOf(row: Row): string {
  return String(row.code ?? row.name ?? row.id ?? '')
}

function contextOf(context: ActionContext) {
  const meta = requirePageMeta(context.pageId)
  return { meta, adapter: adapterOf(meta.resource, meta.label) }
}

function targets(context: ActionContext): Row[] {
  if (context.action.scope === 'bulk') return context.selectedRows
  return context.row ? [context.row] : []
}

/**
 * D 类详情页的行内动作没有 `row`（页面级按钮），用 `?id=` 从适配器补齐，
 * 这样「编辑 / 查看」能打开真实记录而不是空表单。
 */
function rowOf(context: ActionContext): Row | undefined {
  if (context.row) return context.row
  const id = currentQuery().id
  if (!id) return undefined
  const { meta, adapter } = contextOf(context)
  return adapter.find(id) ?? { id, name: meta.label }
}

function exportColumns(rows: Row[], pageId?: string): Array<{ key: string; title: string }> {
  const termKeys = pageId ? pageTermKeys(pageId) : undefined
  const titleOf = (key: string): string => {
    const fallback = EXPORT_TITLES[key] ?? key
    const dictKey = termKeys?.[key]
    return dictKey ? termText(dictKey, fallback) : fallback
  }
  const first = rows[0]
  if (!first) {
    return Object.entries(EXPORT_TITLES).map(([key, title]) => ({ key, title: titleOf(key) || title }))
  }
  return Object.keys(first)
    .filter((key) => !['version', 'isDeleted', 'processes'].includes(key))
    .map((key) => ({ key, title: titleOf(key) }))
}

function defaultListPath(context: ActionContext, prefix: string): string {
  const candidate = pageMetas.find((meta) => meta.module === requirePageMeta(context.pageId).module && meta.kind === 'L')
  return candidate?.path ?? prefix
}

/* ------------------------------ 动作实现 ------------------------------ */

const handlers: Record<string, ActionHandler> = {
  /** ui-spec A09 · `POST /{resource}` 或跳转独立建单页 */
  async create(context) {
    const { meta } = contextOf(context)
    if (meta.createTarget) {
      goTo(meta.createTarget)
      return
    }
    useActionUiStore().show('record', {
      pageId: meta.id,
      resource: meta.resource,
      label: meta.label,
      title: `新建${termMenu(meta.id, meta.label)}`,
      mode: 'create',
    })
  },

  /** 详情页 / 只读抽屉 */
  async view(context) {
    const { meta } = contextOf(context)
    const row = rowOf(context)
    if (!row) return
    if (meta.viewTarget) {
      goTo(`${meta.viewTarget}?id=${encodeURIComponent(idOf(row))}`)
      return
    }
    useActionUiStore().show('record', {
      pageId: meta.id,
      resource: meta.resource,
      label: meta.label,
      title: `${termMenu(meta.id, meta.label)}详情`,
      mode: 'view',
      row,
    })
  },

  /** 编辑页 / 可写抽屉 */
  async edit(context) {
    const { meta } = contextOf(context)
    const row = rowOf(context)
    if (meta.editTarget) {
      goTo(`${meta.editTarget}${row ? `?id=${encodeURIComponent(idOf(row))}` : ''}`)
      return
    }
    useActionUiStore().show('record', {
      pageId: meta.id,
      resource: meta.resource,
      label: meta.label,
      title: `编辑${termMenu(meta.id, meta.label)}`,
      mode: 'edit',
      ...(row ? { row } : {}),
    })
  },

  /** `DELETE /{resource}/{id}` · 支持批量，失败逐条汇总 */
  async delete(context) {
    const { adapter } = contextOf(context)
    const rows = targets(context)
    if (rows.length === 0) return
    const result = adapter.remove(rows.map(idOf))
    await context.refresh()
    context.clearSelection()
    if (result.failed.length === 0) {
      useToast().success(`已删除 ${result.success.length} 条`)
      return
    }
    useActionUiStore().show('batchResult', {
      title: '删除结果',
      total: rows.length,
      successCount: result.success.length,
      failures: result.failed.map((item) => {
        const source = rows.find((row) => idOf(row) === item.id)
        return { id: item.id, code: source ? codeOf(source) : item.id, message: item.message }
      }),
    })
  },

  /** `POST /export-jobs` · ui-spec A17 */
  async export(context) {
    const { meta, adapter } = contextOf(context)
    const rows = adapter.list(context.query)
    useActionUiStore().show('exportDialog', {
      pageId: meta.id,
      label: meta.label,
      resource: meta.resource,
      rows,
      columns: exportColumns(rows, meta.id),
    })
  },

  /** `POST /import-jobs` · ui-spec A18 */
  async import(context) {
    const { meta } = contextOf(context)
    useActionUiStore().show('importWizard', {
      pageId: meta.id,
      label: meta.label,
      resource: meta.resource,
    })
  },

  /** `GET|PUT /config/views/{listKey}` · ui-spec A05 / A23 */
  async columns(context) {
    const { meta } = contextOf(context)
    useActionUiStore().show('columns', { pageId: meta.id, label: meta.label })
  },

  /** `POST /config/filter-schemes/search` · ui-spec A02 / A03 */
  async 'filter-schemes'(context) {
    const { meta } = contextOf(context)
    useActionUiStore().show('filterSchemes', { pageId: meta.id, label: meta.label })
  },

  /** F / C 页面保存 · `POST|PUT /{resource}` */
  async save(context) {
    const { meta, adapter } = contextOf(context)
    const values = context.values
    const filled = Object.entries(values).filter(([, value]) => String(value ?? '').trim() !== '')
    if (filled.length === 0) {
      useToast().warning('请先填写表单内容')
      return
    }
    // F / C / M 表单页要求编号必填（与 schemaFactory 的 required 保持一致）
    if (meta.kind !== 'L' && !String(values.code ?? '').trim()) {
      useToast().warning('请填写编号')
      return
    }
    const id = currentQuery().id
    if (id) adapter.update(id, values)
    else adapter.create(values)
    useToast().success('保存成功')
    if (meta.kind !== 'L') goTo(defaultListPath(context, meta.pathPrefix))
  },

  /** F / C 页面取消 */
  async cancel(context) {
    useToast().info('已取消编辑')
    if (window.history.length > 1) goBack()
    else goTo(defaultListPath(context, requirePageMeta(context.pageId).pathPrefix))
  },

  /** C 页面预览 */
  async preview(context) {
    const { meta } = contextOf(context)
    useActionUiStore().show('preview', {
      pageId: meta.id,
      title: `${meta.label}预览`,
      values: context.values,
      columns: allColumnsOf(meta.id).map((column) => ({ key: column.key, title: column.title })),
    })
  },

  /** B / R 页面刷新 */
  async refresh(context) {
    await context.refresh()
    useToast().success('数据已刷新')
  },

  /** M 页面提交 · `POST /work-reports` 等 */
  async submit(context) {
    const { adapter } = contextOf(context)
    const values = context.values
    if (Object.values(values).every((value) => String(value ?? '').trim() === '')) {
      useToast().warning('请先填写表单内容')
      return
    }
    if (!String(values.code ?? '').trim()) {
      useToast().warning('请填写编号')
      return
    }
    adapter.create(values)
    useToast().success('提交成功')
    // 移动端页面本身就是单屏操作台，提交后停留在当前页，避免无落点可返回
  },

  /** M 页面扫码 */
  async scan(context) {
    const { meta } = contextOf(context)
    useActionUiStore().show('scan', { pageId: meta.id, label: meta.label })
  },

  /** `POST /work-orders/{id}/start` · ui-spec A29 */
  async start(context) {
    const { adapter } = contextOf(context)
    const rows = targets(context)
    if (rows.length === 0) return
    rows.forEach((row) => adapter.update(idOf(row), { status: '执行中' }, Number(row.version ?? 0)))
    await context.refresh()
    context.clearSelection()
    useToast().success(rows.length > 1 ? `已开始 ${rows.length} 张工单` : '工单已开始')
  },

  /** `POST /work-orders/{id}/withdraw` · ui-spec A11 */
  async withdraw(context) {
    const { adapter } = contextOf(context)
    const rows = targets(context)
    rows.forEach((row) => adapter.update(idOf(row), { status: '草稿' }, Number(row.version ?? 0)))
    await context.refresh()
    context.clearSelection()
    useToast().success(`已撤回 ${rows.length} 张工单`)
  },

  /** `POST /work-orders/{id}/finish` · ui-spec A13 */
  async finish(context) {
    const { adapter } = contextOf(context)
    const rows = targets(context)
    rows.forEach((row) => adapter.update(idOf(row), { status: '已结束' }, Number(row.version ?? 0)))
    await context.refresh()
    context.clearSelection()
    useToast().success(`已结束 ${rows.length} 张工单`)
  },

  /** `POST /work-orders/{id}/cancel` · ui-spec A32（二次确认由 SchemaPage.confirm 完成） */
  async 'cancel-order'(context) {
    const { adapter } = contextOf(context)
    const rows = targets(context)
    rows.forEach((row) => adapter.update(idOf(row), { status: '已取消' }, Number(row.version ?? 0)))
    await context.refresh()
    context.clearSelection()
    useToast().success(`已取消 ${rows.length} 张工单`)
  },

  /** `POST /work-orders/{id}/copy` · ui-spec A35 */
  async copy(context) {
    const { adapter } = contextOf(context)
    const row = context.row
    if (!row) return
    const source = String(row.code ?? '')
    const suffix = 'R'
    let code = `${source}${suffix}`
    let guard = 1
    while (adapter.list({ page: 1, pageSize: 100000, filters: {} }).some((item) => String(item.code) === code)) {
      guard += 1
      code = `${source}${suffix}${guard}`
    }
    adapter.create({ ...row, id: undefined, code, status: '草稿' })
    await context.refresh()
    useToast().success(`已复制为 ${code}`)
  },

  /** ui-spec A21 · `GET /config/print-templates` */
  async print(context) {
    useActionUiStore().show('printTemplate', { ...(context.row ? { row: context.row } : {}) })
  },

  /** ui-spec A10/A22 · `POST /{resource}/batch` */
  async 'batch-start'(context) {
    const { adapter } = contextOf(context)
    const rows = context.selectedRows
    if (rows.length === 0) return
    const failures: Array<{ id: string; code: string; message: string }> = []
    let success = 0
    rows.forEach((row) => {
      const status = String(row.status ?? '')
      if (status && status !== '草稿' && status !== '待处理') {
        failures.push({ id: idOf(row), code: codeOf(row), message: `当前状态「${status}」不允许开始` })
        return
      }
      try {
        adapter.update(idOf(row), { status: '执行中' }, Number(row.version ?? 0))
        success += 1
      } catch (error) {
        failures.push({ id: idOf(row), code: codeOf(row), message: error instanceof Error ? error.message : '未知错误' })
      }
    })
    await context.refresh()
    context.clearSelection()
    if (failures.length === 0) {
      useToast().success(`成功 ${success} 条`)
      return
    }
    useActionUiStore().show('batchResult', {
      title: '批量开始结果',
      total: rows.length,
      successCount: success,
      failures,
    })
  },
}

/**
 * 页面级特化：同一个 actionId 在不同页面语义不同时，用 `pageId:actionId`
 * 覆盖通用实现（`useActionBus.execute` 优先命中页面级键）。
 */
const pageOverrides: Array<{ pageId: string; actionId: string; handler: ActionHandler }> = [
  {
    pageId: 'RPT-03',
    actionId: 'delete',
    handler: async (context) => {
      const { adapter } = contextOf(context)
      const rows = targets(context)
      rows.forEach((row) => adapter.update(idOf(row), { status: '已审批' }, Number(row.version ?? 0)))
      await context.refresh()
      context.clearSelection()
      useToast().success(`已审批 ${rows.length} 条`)
    },
  },
  {
    pageId: 'SYS-03',
    actionId: 'edit',
    handler: async (context) => {
      const row = context.row
      if (!row) return
      useActionUiStore().show('record', {
        pageId: 'SYS-03',
        resource: 'users',
        label: '用户',
        title: `编辑用户 ${codeOf(row)}`,
        mode: 'edit',
        row,
      })
    },
  },
]

let registered = false

export function registerAllActions(): void {
  if (registered) return
  registered = true
  Object.entries(handlers).forEach(([actionId, handler]) => {
    registerFallbackActionHandler(actionId, handler)
  })
  pageOverrides.forEach(({ pageId, actionId, handler }) => {
    registerActionHandler(pageId, actionId, handler)
  })
}

export { handlers as actionHandlers }
