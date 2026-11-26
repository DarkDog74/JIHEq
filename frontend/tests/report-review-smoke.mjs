import { chromium } from '@playwright/test';
import fs from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
const base=path.resolve('../output/review_fix_20261125');
const report=path.join(base,'platform_results/中国移动浙江公司小基站网关系统/汇总报告.html');
const browser=await chromium.launch({channel:'msedge',headless:true});
try {
 const page=await browser.newPage({viewport:{width:1440,height:1000}});const errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.goto(pathToFileURL(report).href);
 if(await page.locator('.material-check').count()!==3)throw Error('material group count');
 await page.locator('#status').selectOption('needs_review');
 if(await page.locator('.item').count()!==3)throw Error('review filter count');
 if(errors.length)throw Error(errors.join(';'));
 await page.screenshot({path:path.join(base,'离线报告核验.png'),fullPage:true});
 await fs.writeFile(path.join(base,'offline_ui_verification.json'),JSON.stringify({material_groups:3,review_items:3,page_errors:errors,report},null,2));
 console.log('Offline report: 3 material groups, 3 review items, no script errors');
} finally {await browser.close()}
