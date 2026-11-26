// Isolated browser session; never saves or overwrites the user's drafts.
import { chromium, expect } from '@playwright/test'
const browser = await chromium.launch({ headless: true, channel: 'msedge' })
try {
  const context = await browser.newContext()
  const login = await context.request.post('http://127.0.0.1:8768/chuilei/jihe/api/auth/login', {
    data: { username: 'report_demo', password: process.env.REPORT_DEMO_PASSWORD },
  })
  if (!login.ok()) throw new Error('Demo login failed: ' + login.status())
  const page = await context.newPage()
  page.on('dialog', dialog => dialog.accept())
  await page.route('**/api/report-generation/writing-guidance',route=>route.fulfill({json:{elements:[],classification_path:[],mapping_note:'',source_issues:[]}}))
  await page.goto('http://127.0.0.1:8768/chuilei/jihe/#generation')
  await page.getByRole('button', { name: '载入演示数据', exact: true }).click()
  await page.locator('.gen-steps button').nth(4).click()
  const recommend = page.getByRole('button', { name: '推荐 I / R / V 分数', exact: true })
  // Success and score adoption (transport mocked, actual API tested separately).
  await page.route('**/api/report-generation/recommend', route => route.fulfill({ json: {
    status: 'needs_information',
    elements: ['I','R','V'].map(element => ({ element, value: element === 'V' ? null : 2, reason: element === 'V' ? '请补充重要性排名' : '界面测试理由' })),
  } }))
  await recommend.click()
  await expect(page.getByText('I · 建议赋值 2', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '采纳此分数' }).first().click()
  await expect(page.locator('.gen-field').filter({ hasText: '社会影响力 I' }).locator('select')).toHaveValue('2')
  await expect(page.getByText('查看描述证据和标准依据',{exact:true})).toHaveCount(0)
  console.log('PASS concise results, missing info in reason, accept score')
  // Failure remains visible while normal form validation runs.
  await page.unroute('**/api/report-generation/recommend')
  await page.route('**/api/report-generation/recommend', route => route.fulfill({ status: 502, json: { detail: '模型响应超时（65秒），请重试' } }))
  await recommend.click()
  await expect(page.locator('.gen-recommend [role=alert]')).toContainText('65秒')
  await page.locator('.gen-field').filter({ hasText: '社会影响力赋值理由' }).locator('textarea').fill('新的测试理由触发普通校验')
  await expect(page.locator('.gen-recommend [role=alert]')).toContainText('65秒')
  console.log('PASS independent error message')
  // Cancellation of an intentionally pending request.
  await page.unroute('**/api/report-generation/recommend')
  await page.route('**/api/report-generation/recommend', () => {})
  await recommend.click()
  await expect(page.getByRole('button', { name: '取消等待' })).toBeVisible()
  await page.getByRole('button', { name: '取消等待' }).click()
  await expect(page.locator('.gen-recommend [role=alert]')).toContainText('已取消')
  await expect(recommend).toBeEnabled()
  console.log('PASS cancel and recover button')
  // Accelerated clock verifies front-end deadline without waiting 80 seconds.
  await page.clock.install()
  await recommend.click()
  await page.clock.fastForward(81000)
  await expect(page.locator('.gen-recommend [role=alert]')).toContainText('等待超时')
  await expect(recommend).toBeEnabled()
  console.log('PASS front-end timeout and recover button')
  await context.close()
} finally { await browser.close() }
