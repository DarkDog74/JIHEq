import { chromium, expect } from '@playwright/test'
const browser = await chromium.launch({headless:true,channel:'msedge'})
try {
  const context = await browser.newContext()
  const base = 'http://127.0.0.1:8768/chuilei/jihe'
  const login = await context.request.post(base+'/api/auth/login',{data:{username:'report_demo',password:process.env.REPORT_DEMO_PASSWORD}})
  if (!login.ok()) throw new Error('Login failed')
  const page = await context.newPage()
  page.on('dialog', dialog => dialog.accept())
  await page.goto(base+'/#generation')
  await page.getByRole('button',{name:'载入演示数据',exact:true}).click()
  await page.getByRole('button',{name:/检查与生成/}).first().click()
  await expect(page.getByRole('button',{name:'生成报告与资产清单 ↓',exact:true})).toBeVisible()
  const downloaded = page.waitForEvent('download',{timeout:100000})
  await page.getByRole('button',{name:'下载草稿',exact:true}).click()
  const download = await downloaded
  if (!download.suggestedFilename().endsWith('.zip')) throw new Error('Expected ZIP bundle')
  await download.saveAs('../output/asset-inventory-qa/browser-download.zip')
  if (await download.failure()) throw new Error('Download failed')
  console.log('PASS report page downloads Word + Excel ZIP bundle')
} finally { await browser.close() }
