import { test, expect } from '@playwright/test'
test.beforeEach(async ({ page }) => {
  await page.route('**/api/auth/me', r => r.fulfill({ json: { user: { id: 'admin', username: 'tester', role: 'admin' }, csrf_token: 'fixture-csrf' } }))
  await page.route('**/api/health', r => r.fulfill({ json: { ok: true, audit_item_count: 34 } }))
  await page.route('**/api/systems', r => r.fulfill({ json: [] }))
})
const initial = () => ({ revision: 0, items: [
  { id: 'DJ-01', name: '定级三要素', group: '定级报告', enabled: true },
  { id: 'FX-01', name: '风险问题', group: '风险评估报告', enabled: false },
  { id: 'FHX-05', name: '一级系统风险报告', group: '符合性评测表', enabled: false },
] })
test('admin changes persist, CSRF is sent, and risk preset disables related checks', async ({ page }) => {
  let state = initial()
  await page.route('**/api/audit-config', async r => {
    if (r.request().method() === 'PUT') {
      expect(r.request().headers()['x-csrf-token']).toBe('fixture-csrf')
      const body = r.request().postDataJSON()
      expect(body.revision).toBe(state.revision)
      state = { revision: state.revision + 1, items: state.items.map(i => ({ ...i, enabled: !body.disabled_ids.includes(i.id) })) }
    }
    return r.fulfill({ json: state })
  })
  await page.goto('/#audit-config')
  await expect(page.getByRole('heading', { name: '稽核项配置', exact: true })).toBeVisible()
  await page.getByRole('checkbox', { name: /FX-01/ }).check()
  await page.getByRole('button', { name: '保存稽核项配置', exact: true }).click()
  await expect(page.getByRole('status')).toContainText('配置已保存')
  await page.reload()
  await expect(page.getByRole('checkbox', { name: /FX-01/ })).toBeChecked()
  await page.getByRole('button', { name: '停用风险评估相关项', exact: true }).click()
  await expect(page.getByRole('checkbox', { name: /FX-01/ })).not.toBeChecked()
  await expect(page.getByRole('checkbox', { name: /FHX-05/ })).not.toBeChecked()
  await page.getByRole('button', { name: '保存稽核项配置', exact: true }).click()
  await expect(page.getByRole('status')).toContainText('配置已保存')
})
test('all disabled cannot save and conflicts are visible', async ({ page }) => {
  await page.route('**/api/audit-config', r => r.request().method() === 'PUT'
    ? r.fulfill({ status: 409, json: { detail: '配置已被其他管理员更新，请刷新后重试' } }) : r.fulfill({ json: initial() }))
  await page.goto('/#audit-config')
  await page.getByRole('checkbox', { name: /DJ-01/ }).uncheck()
  await expect(page.getByRole('button', { name: '保存稽核项配置' })).toBeDisabled()
  await page.getByRole('checkbox', { name: /FX-01/ }).check()
  await page.getByRole('button', { name: '保存稽核项配置' }).click()
  await expect(page.getByRole('alert')).toContainText('配置已被其他管理员更新')
})
test('ordinary users have no configuration entry', async ({ page }) => {
  await page.route('**/api/auth/me', r => r.fulfill({ json: { user: { id: 'alice', username: 'alice', role: 'user' }, csrf_token: 'fixture' } }))
  await page.goto('/#audit-config')
  await expect(page.getByRole('button', { name: '稽核项配置', exact: true })).toHaveCount(0)
  await expect(page.getByRole('heading', { name: '稽核项配置', exact: true })).toHaveCount(0)
})
