import { test, expect } from '@playwright/test'

test('shows the limited scope of a passing presence check and keeps model faults in manual review', async ({ page }) => {
  const item = { item_id: 'YJYA-03', item_name: '应急预案响应级别', status: 'passed', message: '识别到两个响应级别',
    source_documents: ['应急预案.md'], issues: [], extracted_summary: [],
    check_scope: { label: '级别存在性检查', description: '仅核验正文出现至少两个不同响应级别，不判断各级启动条件和措施是否完整。' } }
  const summary = { generated_at: '2026-11-25T12:00:00+08:00', system: { id: 'phase1', name: '稽核质量验证', department: '测试', source_path: '/fixture' },
    parse: { file_count: 1, failed_file_count: 0 }, audit: { item_count: 2, counts: { passed: 1, needs_review: 1 }, items: [item,
      { ...item, item_id: 'DJ-10', item_name: '系统分类', status: 'needs_review', reason_code: 'model_unavailable', message: '模型服务超时，需人工校核', check_scope: undefined }] } }
  await page.route('**/api/auth/me', r => r.fulfill({ json: { user: { id: 'u', username: 'tester', role: 'user' }, csrf_token: 'fixture' } }))
  await page.route('**/api/health', r => r.fulfill({ json: { ok: true, audit_item_count: 34 } }))
  await page.route('**/api/systems', r => r.fulfill({ json: [{ id: 'phase1', display_name: '稽核质量验证', source_path: '/fixture' }] }))
  await page.route('**/api/systems/phase1/summary', r => r.fulfill({ json: summary }))
  await page.route('**/api/systems/phase1/audits/YJYA-03', r => r.fulfill({ json: { summary: item, fields: { 响应级别: [1, 2] }, result: {}, ai_narration: null } }))
  await page.goto('/')
  await page.locator('.recent-row').click()
  await expect(page.locator('.audit-row').first()).toContainText('级别存在性检查')
  await expect(page.locator('.status-pill.needs_review')).toHaveText('需人工校核')
  await expect(page.locator('.metric-card').filter({ hasText: /^不通过/ }).locator('strong')).toHaveText('0')
  await page.locator('.audit-row').first().click()
  await expect(page.locator('.check-scope')).toContainText('不判断各级启动条件和措施是否完整')
  await expect(page.locator('.drawer-body')).toContainText('响应级别')
  await page.screenshot({ path: '../output/phase1_20261125/检查范围页面.png', fullPage: true })
})
