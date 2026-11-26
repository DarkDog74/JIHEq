import { chromium } from '@playwright/test'
import { pathToFileURL } from 'node:url'
import path from 'node:path'
import fs from 'node:fs'

const root = path.resolve('..', 'output/phase1_20261125')
const browser = await chromium.launch({ channel: 'msedge', headless: true })
try {
  const page = await browser.newPage()
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto(pathToFileURL(path.join(root, 'offline_validation/汇总报告.html')).href)
  await page.locator('.item[data-id="DCZ-01"]').click()
  await page.locator('dialog[open]').waitFor()
  const text = await page.locator('dialog[open]').innerText()
  if (!text.includes('材料存在性检查') || !text.includes('不评价内容完整性或合规性')) throw new Error('Offline report scope missing')
  if (errors.length) throw new Error(errors.join('\n'))
  await page.screenshot({ path: path.join(root, '离线检查范围页面.png'), fullPage: true })
  fs.writeFileSync(path.join(root, 'offline_ui_verification.json'), JSON.stringify({ scope_visible: true, js_errors: errors }, null, 2))
  console.log('Offline scope visible; no JavaScript errors')
} finally {
  await browser.close()
}
