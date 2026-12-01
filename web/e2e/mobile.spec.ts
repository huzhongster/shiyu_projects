/**
 * 移动端（R3 车间工人视角）：MOB-02 首页 + MOB-04 我的任务。
 *
 * 工人的权限最小（只有任务 / 报工 / 我的工资 / 只读报表），所以这组用例同时验证
 * 「移动端骨架能渲染」和「最小权限账号不会因为某个模块没权限而崩掉整页」。
 */
import { expect, gotoApp, loginAs, test } from './fixtures'

test.describe('移动端', () => {
  test('工人首页渲染工资卡与扫码/任务入口', async ({ page, request, problems }) => {
    await loginAs(page, request, 'worker')
    await gotoApp(page, '/mobile/MOB-02')

    await expect(page.getByTestId('mob-home')).toBeVisible()
    await expect(page.getByTestId('mob-wage-card')).toBeVisible()
    await expect(page.getByTestId('mob-scan-btn')).toBeVisible()
    await expect(page.getByTestId('mob-task-entry')).toBeVisible()
    expect(problems, `页面报错：\n${problems.join('\n')}`).toEqual([])
  })

  test('从首页进入我的任务列表', async ({ page, request }) => {
    await loginAs(page, request, 'worker')
    await gotoApp(page, '/mobile/MOB-02')

    await page.getByTestId('mob-task-entry').click()

    await expect(page).toHaveURL(/\/mobile\/MOB-04/)
    await expect(page.getByTestId('mob-tasks-page')).toBeVisible()
  })

  test('我的任务页可直接打开（刷新后仍可用）', async ({ page, request }) => {
    await loginAs(page, request, 'worker')
    await gotoApp(page, '/mobile/MOB-04')

    await expect(page.getByTestId('mob-tasks-page')).toBeVisible()
    await expect(page).not.toHaveURL(/\/forbidden/)
  })
})
