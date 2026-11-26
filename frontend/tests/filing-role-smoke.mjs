import { chromium, expect } from '@playwright/test'
const browser=await chromium.launch({headless:true,channel:'msedge'})
try{
  const context=await browser.newContext()
  const login=await context.request.post('http://127.0.0.1:8768/chuilei/jihe/api/auth/login',{data:{username:'report_demo',password:process.env.REPORT_DEMO_PASSWORD}})
  if(!login.ok())throw new Error('Login failed')
  const page=await context.newPage()
  await page.goto('http://127.0.0.1:8768/chuilei/jihe/#filing')
  await expect(page.getByRole('button',{name:'载入参考演示',exact:true})).toBeVisible()
  console.log('PASS admin sees development demo')
  // Frontend role simulation only; real non-admin 403 is tested with TestClient.
  await page.route('**/api/auth/me',async route=>{
    const response=await route.fetch();const data=await response.json();data.user.role='user'
    await route.fulfill({response,json:data})
  })
  await page.reload()
  await expect(page.getByRole('heading',{name:'网络单元备案信息表',exact:true})).toBeVisible()
  await expect(page.getByRole('button',{name:'载入参考演示',exact:true})).toHaveCount(0)
  await expect(page.getByRole('button',{name:'生成备案信息表',exact:true})).toBeVisible()
  await expect(page.getByRole('button',{name:'保存草稿',exact:true})).toBeVisible()
  console.log('PASS non-admin hides demo and retains normal authoring')
  await context.close()
}finally{await browser.close()}
