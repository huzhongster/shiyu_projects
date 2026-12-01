/**
 * 页面级权限（前端守卫）。
 *
 * 菜单按权限隐藏，守卫防守的是「手敲 URL / 旧书签」。用例挑的是权限矩阵里
 * 最典型的一对：R1 管理员有全模块，R3 车间工人连 `work_order` 模块都没有。
 */
import { expect, gotoApp, loginAs, test } from './fixtures'

test.describe('页面级权限', () => {
  test('车间工人手敲工单新建页会被拦到 403 并说明缺哪个权限码', async ({ page, request }) => {
    await loginAs(page, request, 'worker')
    await gotoApp(page, '/wo/WO-02')

    await expect(page).toHaveURL(/\/forbidden/)
    await expect(page.locator('.forbidden')).toBeVisible()
    await expect(page.getByText('当前账号没有访问这个页面的权限')).toBeVisible()
    // 缺的权限码与页面 ID 通过 query 带过来，页面据此给出可操作的解释
    const url = new URL(page.url())
    expect(url.searchParams.get('page')).toBe('WO-02')
    expect(url.searchParams.get('need')).toContain('work_order')
  })

  test('403 页的「返回可访问页面」把工人送到自己的落地页而不是死循环', async ({ page, request }) => {
    await loginAs(page, request, 'worker')
    await gotoApp(page, '/wo/WO-02')
    await expect(page.locator('.forbidden')).toBeVisible()

    await page.getByRole('button', { name: /返回可访问页面/ }).click()

    // 落地页由 `firstAvailablePath()` 按权限矩阵算出来（会随权限目录变动），
    // 所以只断言「不在 forbidden 且真的渲染出了页面」，不断言具体路径。
    await expect(page).not.toHaveURL(/\/forbidden/)
    await expect(page.locator('.forbidden')).toHaveCount(0)
    await expect(page.locator('body')).not.toBeEmpty()

    // 回跳目标必须自己也有权限，否则会陷入「403 → 落地页 → 403」的死循环
    const landed = new URL(page.url()).pathname
    expect(landed, '落地页不能还是被拦的页面').not.toContain('/wo/WO-02')
    await gotoApp(page, landed)
    await expect(page.locator('.forbidden')).toHaveCount(0)
  })

  test('工人可以打开自己有权限的移动端页面', async ({ page, request, problems }) => {
    await loginAs(page, request, 'worker')
    await gotoApp(page, '/mobile/MOB-02')

    await expect(page.getByTestId('mob-home')).toBeVisible()
    expect(problems, `页面报错：\n${problems.join('\n')}`).toEqual([])
  })

  test('管理员打开同一张工单新建页不被拦', async ({ page, request }) => {
    await loginAs(page, request, 'admin')
    await gotoApp(page, '/wo/WO-02')

    await expect(page.getByTestId('wo-save')).toBeVisible()
    await expect(page).not.toHaveURL(/\/forbidden/)
  })
})
