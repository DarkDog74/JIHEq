import { chromium, expect } from '@playwright/test'
const browser=await chromium.launch({headless:true,channel:'msedge'})
try {
  const context=await browser.newContext()
  const base='http://127.0.0.1:8768/chuilei/jihe'
  const login=await context.request.post(base+'/api/auth/login',{data:{username:'report_demo',password:process.env.REPORT_DEMO_PASSWORD}})
  if (!login.ok()) throw new Error('Login failed')
  const page=await context.newPage()
  await page.route('**/api/report-generation/writing-guidance',route=>route.fulfill({json:{elements:[],classification_path:[],mapping_note:'',source_issues:[]}}))
  const input='完整输入开头'+ '测试内容'.repeat(1000)+'完整输入结尾'
  const output='完整输出开头'+'返回内容'.repeat(1000)+'完整输出结尾'
  await page.route('**/api/report-generation/model-traces',route=>route.fulfill({json:[{id:'test',operation:'填写说明生成',started_at:new Date().toISOString(),status:'error',elapsed_ms:1000,request:{body:{model:'test-model',messages:[{role:'system',content:input}],max_tokens:30000}},raw_response:output,response_status:200,finish_reason:'length',result:null,error:'模拟模型输出长度限制'}]}))
  await page.goto(base+'/#generation')
  await page.locator('.gen-steps button').filter({hasText:'定级依据'}).click()
  const panel=page.locator('.gen-model-debug')
  await expect(panel).toBeVisible()
  await panel.locator('summary').click()
  await expect(panel.locator('pre').nth(0)).toContainText('完整输入结尾')
  await expect(panel.locator('pre').nth(1)).toContainText('完整输出结尾')
  await expect(panel).toContainText('模拟模型输出长度限制')
  await page.route('**/api/auth/me',async route=>{
    const response=await route.fetch();const data=await response.json();data.user.role='user'
    await route.fulfill({response,json:data})
  })
  await page.reload()
  await page.locator('.gen-steps button').filter({hasText:'定级依据'}).click()
  await expect(page.locator('.gen-model-debug')).toHaveCount(0)
  console.log('PASS administrator full input/output/error rendering; normal user has no debug panel')
} finally { await browser.close() }
