import { chromium, expect } from '@playwright/test'
const base=process.env.JIHE_BASE || 'http://127.0.0.1:8769/chuilei/jihe'
const browser=await chromium.launch({channel:'msedge'})
try {
  const page=await browser.newPage({viewport:{width:1440,height:900}})
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  const login=await page.request.post(base+'/api/auth/login',{data:{username:'report_demo',password:process.env.JIHE_TEST_PASSWORD}})
  expect(login.status()).toBe(200)
  const {user}=await login.json()
  const {items}=await (await page.request.get(base+'/api/history?limit=50')).json()
  const record=items.find(i=>i.result_available)
  if(!record)throw Error('测试需要一条可用的历史记录')
  let done=false
  await page.route(base+'/api/jobs/'+record.id,route=>route.fulfill({json:done?record:{...record,status:'running',stage:'auditing',progress:0.55,message:'正在执行 DJ-02'}}))
  const events=[
    {type:'audit_complete',item_id:'DJ-01',item_name:'定级依据',status:'passed',current:1,total:3},
    {type:'audit_started',item_id:'DJ-02',item_name:'定级检查',current:2,total:3},
  ]
  await page.route(base+'/api/jobs/'+record.id+'/events',route=>route.fulfill({contentType:'text/event-stream',body:events.map(e=>'data: '+JSON.stringify(e)+'\n\n').join('')+'event: end\ndata: {}\n\n'}))
  await page.addInitScript(({user,id})=>localStorage.setItem('audit-current-job:'+user.id,id),{user,id:record.id})
  await page.goto(base+'/')
  await expect(page.locator('.run-board')).toContainText('1 / 3')
  await expect(page.locator('.check-log>div')).toHaveCount(2)
  done=true
  await expect(page.locator('.result-totals')).toBeVisible({timeout:6000})
  await expect(page.locator('.audit-row').first()).toBeVisible()
  const key=await page.locator('.audit-row .status-pill').first().textContent()
  await page.locator('.result-totals button').filter({hasText:key.trim()}).first().click()
  await page.locator('.audit-row').first().click()
  await expect(page.locator('.drawer-body')).toContainText('问题与证据')
  await expect(page.locator('.detail-ai-section')).toHaveCount(0)
  await page.getByLabel('关闭详情').click()
  await page.getByText('重置筛选').click()
  for(const width of [1440,390]){
    await page.setViewportSize({width,height:900})
    console.log(width,await page.locator('.audit-row').first().evaluate(e=>[e.clientWidth,e.scrollWidth,getComputedStyle(e).gridTemplateColumns]))
  }
  expect(errors).toEqual([])
  console.log('OK')
}finally{await browser.close()}
