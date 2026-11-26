import { chromium, expect } from '@playwright/test'
import fs from 'node:fs/promises'
const browser = await chromium.launch({headless:true,channel:'msedge'})
try {
  const context = await browser.newContext()
  const base = 'http://127.0.0.1:8768/chuilei/jihe'
  const login = await context.request.post(base+'/api/auth/login',{data:{username:'report_demo',password:process.env.REPORT_DEMO_PASSWORD}})
  if (!login.ok()) throw new Error('Login failed')
  const page = await context.newPage()
  await page.goto(base+'/#generation')
  await page.getByRole('button',{name:'载入演示数据',exact:true}).click()
  if (!process.env.LIVE_GUIDANCE) {
    await page.route('**/api/report-generation/writing-rules',route=>route.fulfill({json:{rule_text:'## 测试规则原文\n\n服务范围按实际覆盖地区确定。\n\n|范围|赋值|\n|---|---|\n|省内|2|',classification_path:['测试分类'],mapping_note:''}}))
    await page.route('**/api/report-generation/writing-guidance',route=>route.fulfill({json:{classification_path:['测试分类'],mapping_note:'',source_issues:[],elements:['I','R','V'].map(element=>({element,description:'请说明实际服务对象和覆盖范围，并提供用户数量及统计口径。',items:[{label:'测试要点'+element,instruction:'填写实际服务对象',why:'判别服务影响',quote:'测试规则原句'}],note:''}))}}))
  }
  const response = page.waitForResponse(r=>r.url().endsWith('/writing-guidance'),{timeout:90000})
  await page.locator('.gen-steps button').filter({hasText:'定级依据'}).click()
  const result = await response
  const data = await result.json()
  if (!result.ok()) throw new Error('Guidance failed: '+JSON.stringify(data))
  await expect(page.locator('.gen-writing-guide')).toHaveCount(3)
  await expect(page.getByRole('button',{name:'重新生成填写说明',exact:true})).toBeEnabled()
  await expect(page.locator('.assignment-rules')).toBeVisible()
  await expect(page.getByText('判别用途：', {exact:false})).toHaveCount(0)
  await expect(page.getByText('查看规则依据',{exact:true})).toHaveCount(0)
  await expect(page.locator('.gen-writing-guide').first()).toContainText('请说明')
  const reasons = await page.locator('textarea').evaluateAll(nodes=>nodes.map(node=>node.value))
  if (!reasons.some(x=>x.includes('演示假设'))) throw new Error('Existing reasons lost')
  if (process.env.LIVE_GUIDANCE) {
    await fs.mkdir('../output/writing-guidance-qa',{recursive:true})
    await fs.writeFile('../output/writing-guidance-qa/live-result.json',JSON.stringify(data,null,2))
    await page.screenshot({path:'../output/writing-guidance-qa/page.png',fullPage:true})
  }
  console.log('PASS '+(process.env.LIVE_GUIDANCE?'live model':'mock UI')+' guidance: three reason guides, existing reasons preserved')
} finally { await browser.close() }
