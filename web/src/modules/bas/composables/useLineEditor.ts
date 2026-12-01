/**
 * 明细行编辑器：BOM 用料行、工艺路线工序行、价目表阶梯行、绩效档位行共用。
 *
 * 只做「数组的形状维护」——增、删、上移下移、求和。每行内部字段的渲染交给
 * 页面自己的 `#cell` 插槽，因为四张子表的列差异很大，抽象成通用列配置反而更绕。
 *
 * 这里所有写操作都**替换数组引用**（`lines.value = [...]`）而不是 `push/splice`：
 * 一方面 Vue 3 对原数组的 `push` 也能触发更新，另一方面页面常把整份 `lines`
 * 一次性提交给后端，替换引用能避免局部变更漏掉 deep 拷贝的边界。
 */
import { computed, ref, type ComputedRef, type Ref } from 'vue'

export interface LineEditor<T extends object> {
  /** 当前行集合，可直接 `v-model` 绑定到子表组件 */
  lines: Ref<T[]>
  /** 行数 */
  count: ComputedRef<number>
  /** 用接口数据整体覆盖（逐行浅拷贝，避免直接改到列表缓存对象） */
  set(rows: readonly T[]): void
  /** 追加一行；不传则用 `blank()` 生成 */
  add(row?: T): void
  /** 删除第 index 行 */
  remove(index: number): void
  /** 上下移动：delta = -1 上移 / 1 下移；越界自动忽略 */
  move(index: number, delta: number): void
  /** 清空 */
  clear(): void
  /** 求和，`getter` 返回非数字时按 0 计 */
  sum(getter: (row: T) => number): number
}

/**
 * @param blank 生成一行空白的工厂函数
 */
export function useLineEditor<T extends object>(blank: () => T): LineEditor<T> {
  // `ref<T[]>` 的泛型展开会得到 `UnwrapRef<T>[]`，用断言把类型按原样留住。
  const lines = ref<T[]>([]) as Ref<T[]>

  const count = computed(() => lines.value.length)

  function set(rows: readonly T[]): void {
    lines.value = rows.map((row) => ({ ...(row as object) }) as T)
  }

  function add(row?: T): void {
    lines.value = [...lines.value, row ?? blank()]
  }

  function remove(index: number): void {
    lines.value = lines.value.filter((_, position) => position !== index)
  }

  function move(index: number, delta: number): void {
    const target = index + delta
    if (target < 0 || target >= lines.value.length) return
    const next = [...lines.value]
    const current = next[index] as T
    next[index] = next[target] as T
    next[target] = current
    lines.value = next
  }

  function clear(): void {
    lines.value = []
  }

  function sum(getter: (row: T) => number): number {
    return lines.value.reduce((acc, row) => {
      const value = Number(getter(row))
      return acc + (Number.isFinite(value) ? value : 0)
    }, 0)
  }

  return { lines, count, set, add, remove, move, clear, sum }
}
