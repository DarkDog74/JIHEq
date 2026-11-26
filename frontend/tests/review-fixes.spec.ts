import { test, expect } from '@playwright/test'

test('groups missing materials and separates skipped and manual review from failures', async ({ page }) => {
  const item = (id: string, status: string, message: string) => ({ item_id: id, item_name: id === 'STB-00' ? '三同步材料检查' : '资产类型检查', status, message, source_documents: [], issues: [], extracted_summary: [] })
  const summary = { generated_at: '2026-11-25T10:00:00+08:00', system: { id: 'review', name: '文件核验回归', department: '测试', source_path: '/fixture' },
    parse: { file_count: 2, failed_file_count: 0 }, audit: { item_count: 2, counts: { skipped: 1, needs_review: 1 },
      material_checks: [{ material: '资产清单', status: 'missing', message: '材料缺失或未被识别', files: [], affected_items: ['ZIC-02'], blocked_items: ['ZIC-02'] }],
      items: [item('ZIC-02', 'skipped', '未执行，依赖材料不可用：资产清单'), item('STB-00', 'needs_review', '存在Excel候选，需人工校核')] } }
  await page.route('**/api/auth/me', r => r.fulfill({ json: { user: { id: 'review-user', username: 'tester', role: 'user' }, csrf_token: 'fixture' } }))
  await page.route('**/api/health', r => r.fulfill({ json: { ok: true, audit_item_count: 54 } }))
  await page.route('**/api/systems', r => r.fulfill({ json: [{ id: 'review', display_name: '文件核验回归', source_path: '/fixture', department: '测试' }] }))
  await page.route('**/api/systems/review/summary', r => r.fulfill({ json: summary }))
  await page.goto('/')
  await page.locator('.recent-row').click()
  await expect(page.getByRole('region', { name: '文件核验' })).toBeVisible()
  await expect(page.locator('.material-check')).toHaveCount(1)
  await expect(page.locator('.material-check')).toContainText('ZIC-02')
  await expect(page.locator('.metric-card').filter({ hasText: /^不通过/ }).locator('strong')).toHaveText('0')
  await expect(page.locator('.audit-row .status-pill.skipped')).toHaveText('未执行')
  await expect(page.locator('.audit-row .status-pill.needs_review')).toHaveText('需人工校核')
  await page.locator('.filters select').last().selectOption('needs_review')
  await expect(page.locator('.audit-row')).toHaveCount(1)
  await expect(page.locator('.audit-row')).toContainText('STB-00')
  // Wait for the staggered entrance animation before capturing visual evidence.
  await page.waitForTimeout(1200)
  await expect.poll(() => page.locator('.metric-card').evaluateAll(nodes => nodes.every(el => Number(getComputedStyle(el).opacity) > 0.99))).toBe(true)
  await page.screenshot({ path: '../output/review_fix_20261125/文件核验页面.png', fullPage: true })
})
