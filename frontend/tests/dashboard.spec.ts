import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.route('**/api/health', route => route.fulfill({json:{audit_item_count:34}}))
  await page.route('**/api/auth/me', route => route.fulfill({ json: {
    user: { id: 'test-user', username: 'tester', role: 'admin' }, csrf_token: 'test-csrf',
  } }))
})

function sseEvent(id: number, payload: Record<string, unknown>) {
  return `id: ${id}\ndata: ${JSON.stringify(payload)}\n\n`
}

function completedSummary(systemId: string) {
  return {
    generated_at: '2026-08-26T12:00:00+08:00',
    system: { id: systemId, name: 'AI测试系统', department: '网络安全部', source_path: '/tmp/AI测试系统' },
    parse: { exit_code: 0, file_count: 1, recognized_count: 1, category_counts: { 定级报告: 1 }, failed_file_count: 0, failed_files: [] },
    audit: { item_count: 1, counts: { passed: 1, failed: 0, not_applicable: 0 }, items: [{
      item_id: 'DJ-02', item_name: '安全等级一致性', status: 'passed', message: '固定结论为通过',
      source_documents: ['parsed/定级报告.md'], issues: [], extracted_summary: [{ field: '声明等级', value: '第2级' }],
    }] },
  }
}

async function openRunningJob(page: Page, jobId: string, sseBody: string, auditCount = 34) {
  await page.addInitScript(id => localStorage.setItem('audit-current-job:test-user', id), jobId)
  await page.route('**/api/health', route => route.fulfill({ json: { ok: true, audit_item_count: auditCount } }))
  await page.route('**/api/systems', route => route.fulfill({ json: [] }))
  await page.route(`**/api/jobs/${jobId}/events`, route => route.fulfill({
    contentType: 'text/event-stream',
    headers: { 'Cache-Control': 'no-cache' },
    body: `retry: 10000\n${sseBody}`,
  }))
  await page.route(`**/api/jobs/${jobId}`, route => route.fulfill({ json: {
    id: jobId, system_id: 'system-ai', source_path: '/tmp/AI测试系统', status: 'running',
    stage: 'auditing', progress: 0.5, message: '正在执行 DJ-02',
  }}))
  await page.goto('/')
}

test('validates one unit folder and exposes the all-audit action', async ({ page }) => {
  await page.route('**/api/systems', route => route.fulfill({ json: [] }))
  await page.route('**/api/systems/validate', route => route.fulfill({ json: {
    source_path: '/tmp/网络安全部/测试系统-2', system_name: '测试系统-2', department: '网络安全部',
    system_id: 'demo123', output_dir: '/tmp/output', recognized_count: 3,
    category_counts: { 定级报告: 1, 备案信息表: 1, 资产清单: 1 },
    expected_category_count: 10, present_category_count: 3,
    missing_categories: ['三同步报告', '符合性评测表', '符合性评测表证明材料', '风险评估报告', '应急预案', '应急演练报告', '扫描报告'],
    category_statuses: [
      { category_code: '2.1', category_name: '定级报告', count: 1, missing: false },
      { category_code: '2.2', category_name: '备案信息表', count: 1, missing: false },
      { category_code: '2.3', category_name: '资产清单', count: 1, missing: false },
      { category_code: '2.4', category_name: '三同步报告', count: 0, missing: true },
      { category_code: '2.5', category_name: '符合性评测表', count: 0, missing: true },
      { category_code: '2.6', category_name: '符合性评测表证明材料', count: 0, missing: true },
      { category_code: '2.7', category_name: '风险评估报告', count: 0, missing: true },
      { category_code: 'emergency_plan', category_name: '应急预案', count: 0, missing: true },
      { category_code: 'drill_report', category_name: '应急演练报告', count: 0, missing: true },
      { category_code: '2.8', category_name: '扫描报告', count: 0, missing: true },
    ],
    documents: [
      { name: '测试系统定级报告.docx', relative_path: '测试系统定级报告.docx', category_code: '2.1', category_name: '定级报告', size: 2048 },
      { name: '测试系统备案信息表.docx', relative_path: '测试系统备案信息表.docx', category_code: '2.2', category_name: '备案信息表', size: 1024 },
      { name: '测试系统资产清单.xlsx', relative_path: '测试系统资产清单.xlsx', category_code: '2.3', category_name: '资产清单', size: 4096 },
    ], has_previous_result: false,
  }}))
  await page.goto('/')
  await expect(page.getByText('浙江移动-定级备案工作台')).toBeVisible()
  await expect(page).toHaveTitle('浙江移动-定级备案工作台')
  await expect(page.getByText('让每一份材料')).toHaveCount(0)
  await expect(page.getByText('NEW AUDIT MISSION')).toHaveCount(0)
  await expect(page.getByText('LOCAL SECURE MODE')).toHaveCount(0)
  await page.getByPlaceholder('选择文件夹，或粘贴完整路径').fill('/tmp/网络安全部/测试系统-2')
  await page.getByRole('button', { name: '识别材料' }).click()
  await expect(page.getByText('测试系统-2')).toBeVisible()
  await expect(page.getByRole('button', { name: /开始稽核/ })).toBeVisible()
  await expect(page.getByText('已识别 3/10 类 · 共 3 份文件')).toBeVisible()
  await expect(page.getByText('缺少 7 类材料')).toBeVisible()
  await expect(page.getByText('风险评估报告', { exact: true })).toBeVisible()
  await expect(page.getByText('应急预案', { exact: true })).toBeVisible()
  await expect(page.getByText('应急演练报告', { exact: true })).toBeVisible()
  await expect(page.getByText('扫描报告', { exact: true })).toBeVisible()
  await expect(page.locator('.category-chip.missing')).toHaveCount(7)
})

test('allows one configurable model for both text and image tasks', async ({ page }) => {
  await page.route('**/api/health', route => route.fulfill({ json: { ok: true, audit_item_count: 41 } }))
  await page.route('**/api/systems', route => route.fulfill({ json: [] }))
  await page.route('**/api/model-config', async route => {
    if (route.request().method() === 'GET') {
      await route.fulfill({ json: {
        base_url: 'https://open.bigmodel.cn/api/paas/v4', api_key_set: false,
        api_key_masked: '', model: 'glm-5v-turbo', suggested_models: ['glm-5v-turbo', 'glm-5.3-flash'], timeout_seconds: 120, configured: false,
      } })
      return
    }
    const body = route.request().postDataJSON()
    expect(body.model).toBe('glm-5.3-flash')
    expect(body).not.toHaveProperty('text_model')
    expect(body).not.toHaveProperty('vision_model')
    await route.fulfill({ json: {
      base_url: body.base_url, api_key_set: true, api_key_masked: 'new••••1234',
      model: body.model, suggested_models: ['glm-5v-turbo', 'glm-5.3-flash'], timeout_seconds: body.timeout_seconds, configured: true,
    } })
  })
  await page.route('**/api/model-config/test', route => route.fulfill({ json: {
    ok: true, latency_ms: 128, model: 'glm-5.3-flash', message: 'OK',
  } }))

  await page.goto('/')
  await page.getByRole('button', { name: '模型配置' }).click()
  await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible()
  await expect(page.getByLabel('统一模型')).toHaveValue('glm-5v-turbo')
  await page.getByLabel('统一模型').fill('glm-5.3-flash')
  await expect(page.getByText('文本模型')).toHaveCount(0)
  await expect(page.getByText('视觉模型')).toHaveCount(0)
  await page.getByPlaceholder('填写已轮换的新密钥').fill('new-secret-1234')
  await page.getByRole('button', { name: '保存配置' }).click()
  await expect(page.getByText('配置已保存，后续稽核将使用这套统一模型配置')).toBeVisible()
  await expect(page.getByLabel('统一模型')).toHaveValue('glm-5.3-flash')
  await page.getByRole('button', { name: '测试连接' }).click()
  await expect(page.getByText('连接成功')).toBeVisible()
  await expect(page.getByText('OK', { exact: true })).toBeVisible()
})

test('prioritizes problems and keeps evidence in the drawer', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('audit-current-job:test-user', 'job-1'))
  await page.route('**/api/systems', route => route.fulfill({ json: [] }))
  await page.route('**/api/jobs/job-1', route => route.fulfill({ json: {
    id: 'job-1', system_id: 'system-1', source_path: '/tmp/测试系统-2', status: 'completed',
    stage: 'completed', progress: 1, message: '完成',
  }}))
  await page.route('**/api/jobs/job-1/summary', route => route.fulfill({ json: {
    generated_at: '2026-08-24T12:00:00+08:00',
    system: { id: 'system-1', name: '测试系统-2', department: '网络安全部', source_path: '/tmp/测试系统-2' },
    parse: { exit_code: 0, file_count: 1, recognized_count: 1, category_counts: { 定级报告: 1 }, failed_file_count: 0, failed_files: [] },
    audit: { item_count: 3, counts: { passed: 1, failed: 1, not_applicable: 1 }, items: [{
      item_id: 'DJ-02', item_name: '检查定级报告的安全等级计算结果是否与声明等级一致', status: 'passed', message: '计算等级与声明等级一致', source_documents: ['parsed/定级报告.md'], issues: [],
      extracted_summary: [{ field: '社会影响力赋值', value: '2' }, { field: '声明安全等级', value: '第2级' }],
      fields_file: 'audits/DJ-02/DJ-02.json', result_file: 'audits/DJ-02/稽核结果.json',
    }, {
      item_id: 'DJ-04', item_name: '检查修订历史填写完整性', status: 'failed', reason_code: 'missing_document', message: '缺少定级报告', source_documents: [], issues: ['缺少定级报告'], extracted_summary: [],
    }, {
      item_id: 'FHX-05', item_name: '检查一级系统是否提供风险评估报告', status: 'not_applicable', reason_code: 'not_applicable', message: '非一级系统，本项不适用', source_documents: [], issues: [], extracted_summary: [],
    }] },
  }}))
  await page.route('**/api/jobs/job-1/audits/DJ-02', route => route.fulfill({ json: {
    summary: {}, fields: { 社会影响力赋值: 2, 声明安全等级: 2 }, result: { passed: true },
    ai_narration: { status: 'completed', model: 'glm-5v-turbo', text: '我核对了社会影响力赋值，其值为2。因此，本项判断为通过。', cached: false },
  }}))
  await page.route('**/api/jobs/job-1/audits/FHX-05', route => route.fulfill({ json: {
    summary: {}, fields: { 声明安全等级: 2 }, result: { applicable: false },
    ai_narration: { status: 'failed', model: 'glm-5v-turbo', error_code: 'timeout', error_message: '模型响应超时' },
  }}))

  await page.goto('/')
  await expect(page.locator('.audit-row').first()).toContainText('DJ-04')
  await page.locator('.result-totals .failed').click()
  await expect(page.locator('.audit-row')).toHaveCount(1)
  await page.getByText('重置筛选').click()
  await expect(page.getByText('检查定级报告的安全等级计算结果是否与声明等级一致')).toBeVisible()
  await expect(page.locator('.audit-row', { hasText: 'DJ-02' }).locator('.audit-input')).toContainText('定级报告')
  await expect(page.locator('.audit-row', { hasText: 'DJ-04' }).locator('.audit-input')).toContainText('未取得输入材料')
  await expect(page.locator('.audit-extracted')).toHaveCount(0)
  await expect(page.getByText('不通过', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('不适用', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('需关注', { exact: true })).toHaveCount(0)
  const categoryFilter = page.locator('.filters select').first()
  await expect(categoryFilter).toContainText('定级报告')
  await expect(categoryFilter).toContainText('符合性评测表')
  await expect(categoryFilter).not.toContainText('DJ')
  await expect(categoryFilter).not.toContainText('FHX')
  await page.getByRole('button', { name: /DJ-02/ }).click()
  await expect(page.getByText('中间提取内容').last()).toBeVisible()
  await expect(page.locator('.extracted-field-list b', { hasText: '社会影响力赋值' })).toBeVisible()
  await expect(page.locator('.saved-ai-narration')).toHaveCount(0)
  await page.getByRole('button', { name: '关闭详情' }).click()
  await page.getByRole('button', { name: /FHX-05/ }).click()
  await expect(page.locator('.saved-ai-failure')).toHaveCount(0)
  await expect(page.locator('.detail-drawer .status-pill.not_applicable')).toHaveText('不适用')
})


test('counts each completed check once and ignores narration events', async ({page}) => {
  const check={type:'audit_complete',item_id:'DJ-01',item_name:'检查赋值',current:1,total:2,status:'failed'}
  await openRunningJob(page,'live',[
    sseEvent(1,check),sseEvent(2,check),
    sseEvent(3,{type:'ai_delta',item_id:'DJ-01',delta:'旧的演示说明'}),
    sseEvent(4,{type:'audit_started',item_id:'DJ-02',item_name:'等级检查',current:2,total:2}),
  ].join(''))
  await expect(page.locator('.run-board')).toContainText('1 / 2')
  await expect(page.locator('progress')).toHaveAttribute('value','50')
  await expect(page.locator('.check-log>div')).toHaveCount(2)
  await expect(page.locator('.check-log>div').first()).toContainText('执行中')
  await expect(page.locator('.check-totals .failed b')).toHaveText('1')
  await expect(page.locator('.run-board')).not.toContainText('旧的演示说明')
})

test('opens the job snapshot without SSE end and retries a failed summary',async ({page})=>{
  await openRunningJob(page,'retry','')
  await page.route('**/api/jobs/retry/summary',route=>route.fulfill({json:completedSummary('system-ai')}))
  await page.route('**/api/jobs/retry/summary',route=>route.fulfill({status:503,json:{detail:'暂时无法读取'}}),{times:1})
  await page.route('**/api/jobs/retry',route=>route.fulfill({json:{
    id:'retry',system_id:'system-ai',status:'completed',progress:1,stage:'completed',
  }}))
  await expect(page.getByText('暂时无法读取')).toBeVisible()
  await page.getByText('重新读取').click()
  await expect(page.locator('.audit-row')).toContainText('固定结论为通过')
  await expect(page.locator('.primary-link')).toHaveAttribute('href','/api/jobs/retry/report')
})
