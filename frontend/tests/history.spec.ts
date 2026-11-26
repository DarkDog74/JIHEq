import { test, expect } from '@playwright/test'

const summary = { generated_at: '2026-11-12T10:00:00+08:00', system: { id: 's1', name: '历史IMS系统', department: '网络部', source_path: '/deleted' },
  parse: { file_count: 1, failed_file_count: 0 }, audit: { item_count: 1, counts: { passed: 1 }, items: [
    { item_id: 'DJ-01', item_name: '定级三要素', status: 'passed', message: '历史结论', source_documents: [], issues: [], extracted_summary: [] }] } }

test.beforeEach(async ({ page }) => {
  await page.route('**/api/auth/me', r => r.fulfill({ json: { user: { id: 'history-user', username: 'tester', role: 'user' }, csrf_token: 'fixture' } }))
  await page.route('**/api/health', r => r.fulfill({ json: { ok: true, audit_item_count: 54 } }))
  await page.route('**/api/systems', r => r.fulfill({ json: [{ id: 's1', display_name: '历史IMS系统', source_path: '/deleted', department: '网络部' }] }))
})

test('opens recent stored result without revalidating source', async ({ page }) => {
  let previews = 0
  await page.route('**/api/systems/validate', r => { previews++; return r.fulfill({ status: 404, json: { detail: 'source deleted' } }) })
  await page.route('**/api/systems/s1/summary', r => r.fulfill({ json: summary }))
  await page.goto('/')
  await page.locator('.recent-row').click()
  await expect(page.locator('.results-view h1')).toHaveText('历史IMS系统')
  expect(previews).toBe(0)
})

test('history is paginated, searchable and opens task-specific detail and report', async ({ page }) => {
  const queries: URLSearchParams[] = []
  await page.route('**/api/history?*', r => {
    const params = new URL(r.request().url()).searchParams; queries.push(params)
    return r.fulfill({ json: { total: params.get('search') ? 1 : 21, items: [{ id: 'j1', system_id: 's1', display_name: '历史IMS系统', created_at: '2026-11-12', status: 'completed', result_available: true }] } })
  })
  await page.route('**/api/jobs/j1/summary', r => r.fulfill({ json: summary }))
  await page.route('**/api/jobs/j1/audits/DJ-01', r => r.fulfill({ json: { summary: summary.audit.items[0], fields: { 历史字段: '旧值' }, result: {}, ai_narration: null } }))
  await page.goto('/')
  await page.getByRole('button', { name: '历史记录', exact: true }).click()
  await expect(page.getByRole('heading', { name: '历史稽核记录' })).toBeVisible()
  await page.getByRole('button', { name: '下一页' }).click()
  await expect(page.getByText('第 2 页', { exact: false })).toBeVisible()
  expect(queries.at(-1)?.get('offset')).toBe('20')
  await page.getByRole('textbox', { name: '搜索历史记录' }).fill('IMS')
  await page.getByRole('button', { name: '搜索', exact: true }).click()
  await expect(page.getByText('共 1 条', { exact: false })).toBeVisible()
  expect(queries.at(-1)?.get('offset')).toBe('0')
  expect(queries.at(-1)?.get('search')).toBe('IMS')
  await page.getByRole('button', { name: '查看结果', exact: true }).click()
  await expect(page.locator('.results-view h1')).toHaveText('历史IMS系统')
  await expect(page.getByRole('link', { name: /下载离线汇总报告/ })).toHaveAttribute('href', '/api/jobs/j1/report')
  await page.locator('.audit-row').click()
  await expect(page.getByText('历史字段', { exact: true })).toBeVisible()
  await expect(page.getByText('旧值', { exact: true })).toBeVisible()
})

test('history deep link loads after refresh and unavailable result is disabled', async ({ page }) => {
  await page.route('**/api/history?*', r => r.fulfill({ json: { total: 1, items: [{ id: 'old', display_name: '被覆盖的系统', status: 'completed', result_available: false, result_message: '旧版本未留存快照，结果已被后续稽核覆盖' }] } }))
  await page.goto('/#history')
  await expect(page.getByText('旧版本未留存快照，结果已被后续稽核覆盖')).toBeVisible()
  await expect(page.getByRole('button', { name: '查看结果', exact: true })).toBeDisabled()
  await page.reload()
  await expect(page.getByRole('heading', { name: '历史稽核记录' })).toBeVisible()
})

test('history load failures are visible and refresh retries', async ({ page }) => {
  let attempts = 0
  await page.route('**/api/history?*', r => ++attempts === 1 ? r.fulfill({ status: 500, json: { detail: '历史读取失败' } }) : r.fulfill({ json: { total: 0, items: [] } }))
  await page.goto('/#history')
  await expect(page.getByRole('alert')).toHaveText('历史读取失败')
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(page.getByText('暂无匹配的历史记录')).toBeVisible()
})
