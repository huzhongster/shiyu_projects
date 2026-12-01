/**
 * 生产工单：列表 → 新建 → 保存回列表。
 *
 * 覆盖的是「页面能不能真的把一条工单落到后端」——后端接口本身在
 * `backend/tests/test_*` 里已经测透，这里只关心表单联动、必填校验、保存后跳转。
 */
import { expect, gotoApp, loginAs, test } from './fixtures'

test.describe('生产工单 WO-01 / WO-02', () => {
  test.beforeEach(async ({ page, request }) => {
    await loginAs(page, request, 'admin')
  })

  test('工单列表渲染新建按钮与种子工单', async ({ page, problems }) => {
    await gotoApp(page, '/wo/WO-01')

    await expect(page.getByTestId('wo-create')).toBeVisible()
    await expect(page.getByTestId('wo-keyword')).toBeVisible()
    // 种子数据里带演示工单，列表不应是空表
    await expect(page.locator('table tbody tr').first()).toBeVisible()
    expect(problems, `页面报错：\n${problems.join('\n')}`).toEqual([])
  })

  test('未填产品与数量时保存被前端拦下', async ({ page }) => {
    await gotoApp(page, '/wo/WO-01')
    await page.getByTestId('wo-create').click()
    await expect(page).toHaveURL(/\/wo\/WO-02/)

    await page.getByTestId('wo-save').click()

    await expect(page).toHaveURL(/\/wo\/WO-02/)
    await expect(page.locator('text=必填').first()).toBeVisible()
  })

  test('填产品与数量后保存，工单落库并回到列表', async ({ page }) => {
    await gotoApp(page, '/wo/WO-01')
    await page.getByTestId('wo-create').click()
    await expect(page.getByTestId('wo-product')).toBeVisible()

    // 产品下拉按编码选：种子数据 P001（已绑工艺路线，保存后会自动拆工序）
    const option = await page
      .getByTestId('wo-product')
      .locator('option', { hasText: 'P001' })
      .first()
      .getAttribute('value')
    expect(option, '产品下拉里没有种子产品 P001').toBeTruthy()

    await page.getByTestId('wo-product').selectOption(option as string)
    await page.getByTestId('wo-plan-qty').fill('7')
    await page.getByTestId('wo-save').click()

    // 成功提示里带着后端生成的工单号
    await expect(page.getByTestId('toast-text').first()).toContainText('已创建')
    await expect(page).toHaveURL(/\/wo\/WO-01/)
    await expect(page.locator('table tbody tr').first()).toBeVisible()
  })
})
