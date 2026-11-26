<script setup lang="ts">
import AssignmentRules from './AssignmentRules.vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

type Field = { key: string; label: string; kind: string; required: boolean; hint: string; options: string[]; cloud: boolean }
type Step = { title: string; subtitle: string; fields: Field[] }
type Asset = { mappedIp?: string; domain?: string; ip: string; type: string; model: string; vendor: string; location: string; owner: string }
type Draft = { fields: Record<string, string>; assets: Asset[]; history: Record<string, string>[]; topology: string; demo: boolean; confirmed: boolean; preserve_reference: boolean }
type Issue = { key: string; message: string; step: number }
type Validation = { issues: Issue[]; completed: number; total: number; ready: boolean }
const props = defineProps<{ csrfToken: string; isAdmin?: boolean }>()
const emit = defineEmits<{ unauthorized: [] }>()
const base = import.meta.env.BASE_URL.replace(/\/$/, '')
const empty = (): Draft => ({ fields: { version: '1.0', date: new Date().toLocaleDateString('sv-SE'), deployment: '物理机或虚拟机', weights: '1/3,1/3,1/3' }, assets: [], history: [], topology: '', demo: false, confirmed: false, preserve_reference: true })
const draft = ref<Draft>(empty())
const steps = ref<Step[]>([])
const classificationTree = ref<Record<string, { 'A类单元': string; 'B类单元': string[] }[]>>({})
const aOptions = computed(() => classificationTree.value[draft.value.fields.networkType || ''] || [])
const selectedA = computed(() => draft.value.fields.unitType?.split(' / ')[0] || '')
const selectedB = computed(() => draft.value.fields.unitType?.split(' / ')[1] || '')
const bOptions = computed(() => aOptions.value.find(row => row['A类单元'] === selectedA.value)?.['B类单元'] || [])
function chooseA(event: Event) {
  draft.value.fields.unitType = (event.target as HTMLSelectElement).value
  changed()
}
function chooseB(event: Event) {
  const value = (event.target as HTMLSelectElement).value
  draft.value.fields.unitType = selectedA.value + (value ? ' / ' + value : '')
  changed()
}
const step = ref(0)
const validation = ref<Validation | null>(null)
const savedDrafts = ref<{ id: string; name: string; updated: string }[]>([])
const id = ref('')
const saved = ref('尚未保存')
const dirty = ref(false)
const busy = ref(false)
const error = ref('')
const toast = ref('')
type AssetImport = { assets: Asset[]; count: number; sources: {sheet:string;count:number}[]; warnings: string[]; warningCount:number }
const assetFileInput = ref<HTMLInputElement | null>(null)
const assetImport = ref<AssetImport | null>(null)
const assetImportMode = ref<'append' | 'replace'>('append')
const assetImportFilename = ref('')
const assetImportError = ref('')
type Recommendation = { elements: { element: string; value: number | null; reason: string }[]; status: string }
const recommending = ref(false)
const recommendationError = ref('')
const recommendationSeconds = ref(0)
let recommendationController: AbortController | null = null
function cancelRecommendation() { recommendationController?.abort() }
const recommendation = ref<Recommendation | null>(null)
const recommendationSnapshot = ref('')
const recommendationInput = computed(() => JSON.stringify(['networkType', 'unitType', 'iReason', 'rReason', 'vReason'].map(key => draft.value.fields[key] || '')))
const currentRecommendation = computed(() => recommendationSnapshot.value === recommendationInput.value ? recommendation.value : null)
type WritingItem = { label: string; instruction: string; why: string; quote: string }
type WritingGuidance = { elements: { element: string; description?: string; items: WritingItem[]; note: string }[]; classification_path: string[]; mapping_note: string; source_issues: { message: string }[] }
const writingGuidance = ref<WritingGuidance | null>(null)
const writingRules = ref<{rule_text: string; classification_path: string[]; mapping_note: string} | null>(null)
const guidanceBusy = ref(false)
const guidanceError = ref('')
type ModelTrace = { id: string; operation: string; started_at: string; status: string; elapsed_ms: number; request: unknown; raw_response: string; response_status: number | null; finish_reason?: string; result: unknown; error: string }
const debugOpen = ref(false)
const debugLoading = ref(false)
const debugError = ref('')
const modelTraces = ref<ModelTrace[]>([])
const debugId = ref('')
const selectedTrace = computed(() => modelTraces.value.find(item => item.id === debugId.value) || modelTraces.value[0])
const pretty = (value: unknown) => typeof value === 'string' ? value : JSON.stringify(value, null, 2)
async function refreshTraces() {
  if (!props.isAdmin || debugLoading.value) return
  debugLoading.value = true
  try {
    modelTraces.value = await (await request('/model-traces')).json()
    debugError.value = ''
  } catch (e) { debugError.value = (e as Error).message }
  finally { debugLoading.value = false }
}
function toggleDebug(event: Event) {
  debugOpen.value = (event.target as HTMLDetailsElement).open
  if (debugOpen.value) void refreshTraces()
}
let debugTimer: number | undefined

const guidanceSelection = computed(() => JSON.stringify([draft.value.fields.networkType || '', draft.value.fields.unitType || '']))
let guidanceAttempt = ''
let guidanceController: AbortController | null = null
function cancelGuidance() { guidanceController?.abort() }
function guidanceText(key: string) { const guide = guideFor(key); return guide?.description || (guide ? '请提供以下内容：' + guide.items.map(item => item.instruction).join('；') : '') }
function guideFor(key: string) { return writingGuidance.value?.elements.find(e => e.element.toLowerCase() + 'Reason' === key) }
async function generateGuidance() {
  if (!draft.value.fields.networkType || !draft.value.fields.unitType) return
  guidanceController?.abort()
  const controller = new AbortController(); guidanceController = controller
  const selection = guidanceSelection.value; guidanceAttempt = selection
  writingGuidance.value = null; guidanceError.value = ''; guidanceBusy.value = true
  try {
    const body = {fields: {networkType: draft.value.fields.networkType, unitType: draft.value.fields.unitType}}
    const rules = await (await request('/writing-rules', 'POST', body, {signal: controller.signal, timeoutMs: 10000})).json()
    if (!active || selection !== guidanceSelection.value || guidanceController !== controller) return
    writingRules.value = rules
    const data = await (await request('/writing-guidance', 'POST', {fields: {networkType: draft.value.fields.networkType, unitType: draft.value.fields.unitType}}, {signal: controller.signal, timeoutMs: 80000})).json()
    if (active && guidanceSelection.value === selection && guidanceController === controller) writingGuidance.value = data
  } catch (e) {
    if (active && guidanceController === controller && guidanceSelection.value === selection) guidanceError.value = controller.signal.aborted ? '已取消生成填写要点，可点击重新生成。' : (e as Error).message
  } finally { if (guidanceController === controller) { guidanceBusy.value = false; guidanceController = null } }
}
watch(guidanceSelection, () => {
  guidanceController?.abort(); guidanceController = null
  writingGuidance.value = null; writingRules.value = null; guidanceError.value = ''; guidanceBusy.value = false; guidanceAttempt = ''
})
watch([step, guidanceSelection], () => {
  if (step.value === 4 && draft.value.fields.networkType && draft.value.fields.unitType && guidanceAttempt !== guidanceSelection.value) void generateGuidance()
})

async function recommendScores() {
  if (recommending.value) return
  recommending.value = true; recommendationError.value = ''; recommendation.value = null
  recommendationSeconds.value = 0
  recommendationController = new AbortController()
  const tick = window.setInterval(() => recommendationSeconds.value++, 1000)
  const snapshot = recommendationInput.value
  try {
    const result = await (await request('/recommend', 'POST', {fields: Object.fromEntries(['networkType','unitType','iReason','rReason','vReason'].map(key => [key, draft.value.fields[key] || '']))}, { signal: recommendationController.signal, timeoutMs: 80000 })).json()
    if (!active) return
    if (snapshot !== recommendationInput.value) { notify('输入已变化，请重新推荐'); return }
    recommendation.value = result; recommendationSnapshot.value = snapshot
  } catch (e) { if (active) recommendationError.value = (e as Error).message }
  finally { window.clearInterval(tick); recommending.value = false; recommendationController = null }
}
function acceptScore(element: string, value: number | null) {
  if (value === null || !currentRecommendation.value) return
  draft.value.fields[element.toLowerCase()] = String(value); changed()
  notify('已采纳' + element + '建议分数，理由原文保持不变')
}
const loaded = ref(false)
let timer: number | undefined
let toastTimer: number | undefined
let requestId = 0
let active = true
const controllers = new Set<AbortController>()
const cloud = computed(() => ['云部署', '混合部署'].includes(draft.value.fields.deployment || ''))
const fields = computed(() => (steps.value[step.value]?.fields || []).filter(f => f.key !== 'method' && (!f.cloud || cloud.value) && !(draft.value.preserve_reference && ['company', 'management'].includes(f.key))))
const percent = computed(() => validation.value?.total ? Math.round(validation.value.completed / validation.value.total * 100) : 0)
const last = computed(() => step.value === steps.value.length - 1)
const assetColumns: { key: keyof Asset; label: string }[] = [
  { key: 'ip', label: '资产IP' }, { key: 'mappedIp', label: '映射IP（选填）' }, { key: 'domain', label: '域名（选填）' }, { key: 'type', label: '资产类型' }, { key: 'model', label: '资产型号' },
  { key: 'vendor', label: '设备厂商' }, { key: 'location', label: '网络位置' }, { key: 'owner', label: '责任人' },
]
function notify(text: string) {
  toast.value = text; clearTimeout(toastTimer); toastTimer = window.setTimeout(() => toast.value = '', 3500)
}
async function request(path: string, method = 'GET', body?: unknown, options?: { signal?: AbortSignal; timeoutMs?: number }): Promise<Response> {
  const controller = new AbortController(); controllers.add(controller)
  let timedOut = false
  const cancel = () => controller.abort()
  options?.signal?.addEventListener('abort', cancel, { once: true })
  const timeout = options?.timeoutMs ? window.setTimeout(() => { timedOut = true; controller.abort() }, options.timeoutMs) : undefined
  try {
    const response = await fetch(`${base}/api/report-generation${path}`, {
      method, credentials: 'same-origin', signal: controller.signal,
      headers: { 'Content-Type': body instanceof Blob ? 'application/octet-stream' : 'application/json', 'X-CSRF-Token': props.csrfToken },
      body: body === undefined ? undefined : body instanceof Blob ? body : JSON.stringify(body),
    })
    if (response.status === 401) emit('unauthorized')
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}))
      const detail = payload.detail
      throw new Error(typeof detail === 'string' ? detail : detail?.message || (Array.isArray(detail) ? detail.map((x: { msg: string }) => x.msg).join('；') : `请求失败 ${response.status}`))
    }
    return response
  } catch (e) {
    if (controller.signal.aborted) throw new Error(timedOut ? '等待超时，请重试；现有赋值未修改。' : '已取消推荐，现有赋值未修改。')
    throw e
  } finally { window.clearTimeout(timeout); options?.signal?.removeEventListener('abort', cancel); controllers.delete(controller) }
}
async function refreshValidation() {
  const version = ++requestId
  try {
    const result = await (await request('/validate', 'POST', draft.value)).json()
    if (active && version === requestId) { validation.value = result; for (const key of ['method', 'k', 'level']) { if (draft.value.fields[key] !== result.calculated[key]) draft.value.fields[key] = result.calculated[key] }; error.value = '' }
  } catch (e) { if (active && version === requestId) error.value = (e as Error).message }
}
function selectChanged(key: string) {
  if (key === 'networkType') draft.value.fields.unitType = ''
  changed()
}
function changed() {
  dirty.value = true; draft.value.confirmed = false
}
watch(draft, () => {
  if (!loaded.value) return
  dirty.value = true
  clearTimeout(timer); timer = window.setTimeout(refreshValidation, 450)
}, { deep: true })
async function listDrafts() {
  savedDrafts.value = await (await request('/drafts')).json()
}
async function saveDraft() {
  busy.value = true; error.value = ''
  try {
    const snapshot = JSON.stringify(draft.value)
    const result = await (await request('/drafts' + (id.value ? '/' + id.value : ''), id.value ? 'PUT' : 'POST', JSON.parse(snapshot))).json()
    id.value = result.id; dirty.value = JSON.stringify(draft.value) !== snapshot
    saved.value = '已保存 ' + new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    await listDrafts(); notify('草稿已保存到本地服务')
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
async function loadDraft(event: Event) {
  const select = event.target as HTMLSelectElement
  const next = select.value; select.value = ''
  if (!next || dirty.value && !window.confirm('当前有未保存修改，是否放弃并打开所选草稿？')) return
  busy.value = true
  try {
    const value = await (await request('/drafts/' + next)).json()
    loaded.value = false; assetImport.value = null; draft.value = { ...value, preserve_reference: value.preserve_reference ?? true }; id.value = next; step.value = 0
    await refreshValidation(); await Promise.resolve(); loaded.value = true; dirty.value = false; saved.value = '已载入草稿'
  } catch (e) { error.value = (e as Error).message }
  finally { loaded.value = true; busy.value = false }
}
function reset() {
  if (dirty.value && !window.confirm('新建报告会清空当前未保存内容，是否继续？')) return
  draft.value = empty(); assetImport.value = null; id.value = ''; step.value = 0; saved.value = '尚未保存'; notify('已新建空白报告')
}
function addAsset() { draft.value.assets.push({ mappedIp: '', domain: '', ip: '', type: '', model: '', vendor: '', location: '', owner: '' }); changed() }
async function downloadAssetTemplate() {
  busy.value=true; assetImportError.value=''
  try {
    const response=await request('/assets/template');const blob=await response.blob()
    if(!active)return
    const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='资产清单模板.xlsx';link.click();window.setTimeout(()=>URL.revokeObjectURL(url),2000)
  } catch(e) {assetImportError.value=(e as Error).message} finally {busy.value=false}
}
async function uploadAssets(event:Event) {
  const input=event.target as HTMLInputElement,file=input.files?.[0];input.value=''
  if(!file)return
  assetImportError.value='';assetImport.value=null
  if(!file.name.toLowerCase().endsWith('.xlsx')||file.size>5*1024*1024){assetImportError.value='请选择5MB以内的.xlsx文件；旧版.xls请另存为.xlsx后上传';return}
  busy.value=true
  try {
    const result:AssetImport=await(await request('/assets/import?filename='+encodeURIComponent(file.name),'POST',file)).json()
    if(!active)return
    assetImport.value=result;assetImportFilename.value=file.name;assetImportMode.value='append'
  } catch(e) {if(active)assetImportError.value=(e as Error).message} finally {busy.value=false}
}
function applyAssetImport() {
  if(!assetImport.value)return
  const result=assetImport.value, next=assetImportMode.value==='replace'?result.assets:[...draft.value.assets,...result.assets]
  if(next.length>1000){assetImportError.value='导入后资产数量超过1000条，请选择替换或减少记录';return}
  draft.value.assets=next;assetImport.value=null;assetImportError.value='';changed();notify(`已导入${result.count}条资产，可在下方修改并保存草稿`)
}
async function upload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]; input.value = ''
  if (!file) return
  if (!['image/png', 'image/jpeg'].includes(file.type) || file.size > 5 * 1024 * 1024) { error.value = '请选择5MB以内的PNG或JPEG图片'; return }
  try {
    const value = await new Promise<string>((resolve, reject) => {
      const r = new FileReader(); r.onload = () => resolve(String(r.result)); r.onerror = () => reject(new Error('图片读取失败')); r.readAsDataURL(file)
    })
    if (active) { draft.value.topology = value; changed() }
  } catch (e) { error.value = (e as Error).message }
}
async function exportReport(mode: 'draft' | 'final') {
  busy.value = true; error.value = ''
  try {
    const response = await request('/export-bundle?mode=' + mode, 'POST', draft.value)
    const blob = await response.blob(); const url = URL.createObjectURL(blob)
    const a = document.createElement('a'); a.href = url
    a.download = (draft.value.fields.name || '未命名系统') + '报告及资产清单' + (mode === 'draft' ? draft.value.demo ? '-演示草稿' : '-草稿' : '') + '.zip'
    a.click(); window.setTimeout(() => URL.revokeObjectURL(url), 2000)
    notify('报告和Excel资产清单已打包，请查看浏览器下载')
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
function sample() {
  if (dirty.value && !window.confirm('载入示例会替换当前未保存内容，是否继续？')) return
  const f: Record<string, string> = {
    name: '中国移动浙江公司演示业务管理系统', responsibleUnit: '中国移动浙江公司业务运营部（演示）',
    version: '1.0', date: new Date().toLocaleDateString('sv-SE'), author: '编制人', reviewer: '审阅人',
    change: '首次编制', category: '网络安全', subcategory: '定级报告',
    overview: '本系统为内部业务管理演示平台，由演示业务部门负责运营，提供业务工单、处理进度查询和统计分析功能。',
    business: '面向内部人员开展业务工单登记、分派、进度跟踪和统计查询。', area: '浙江省内演示业务部门',
    users: '内部业务人员（虚构演示）；演示用户数为100人，统计口径为注册账户；日期为报告日期。数据仅用于演示。',
    networkType: '信息服务业务系统', unitType: '其他信息服务业务系统',
    company: '演示单位承担内部业务运营管理，本段为虚构介绍，实际使用时应替换为已确认的单位资料。',
    management: '主管部门负责系统业务与安全管理；运维岗位负责设备维护、账户管理、备份及异常处置。以上为演示职责。',
    deployment: '物理机或虚拟机',
    roomLocation: '演示园区演示机房（虚构）',
    hardware: '演示服务器和存储设备部署在内部业务网络，本段仅为演示描述。',
    boundary: '系统位于内部业务区，通过边界访问控制限制来源和服务端口，无其他业务系统对接。本段仅为演示描述。',
    topologyText: '应用服务器192.0.2.10连接数据库服务器192.0.2.11，整体位于演示系统边界内。',
     i: '1', r: '1', v: '1',
    iReason: '演示假设服务于内部人员，影响限于演示部门；实际赋值应按所选单元指标确认。',
    rReason: '演示假设注册用户100人、服务范围为内部部门；此处仅演示赋值理由填写。',
    vReason: '演示假设用于内部工单管理，业务中断影响部门处理效率；此处不构成真实定级依据。',
    weights: '1/3,1/3,1/3', method: '采用模板三要素定级方法；本例使用等权重，仅展示填报及导出流程。正式计算规则、工具版本与舍入方式待业务确认。',
    k: '1', level: '1',
  }
  const canvas = document.createElement('canvas'); canvas.width = 1000; canvas.height = 340
  const c = canvas.getContext('2d')!
  c.fillStyle = '#ffffff'; c.fillRect(0, 0, 1000, 340)
  c.strokeStyle = '#2158a0'; c.lineWidth = 2; c.strokeRect(35, 35, 930, 265)
  c.font = '23px sans-serif'; c.fillStyle = '#19304e'; c.fillText('演示系统边界  /  虚构拓扑', 60, 76)
  for (const [x, name, ip] of [[100, '应用服务器', '192.0.2.10'], [600, '数据库服务器', '192.0.2.11']] as const) {
    c.fillStyle = '#edf3fc'; c.fillRect(x, 130, 300, 110); c.fillStyle = '#19304e'; c.fillText(name, x + 30, 173); c.fillText(ip, x + 30, 211)
  }
  c.beginPath(); c.moveTo(400, 185); c.lineTo(600, 185); c.stroke()
  draft.value = { fields: f, assets: [
    { ip: '192.0.2.10', type: '服务器', model: '虚拟机（演示）', vendor: '演示厂商', location: '内网', owner: '演示责任人' },
    { ip: '192.0.2.11', type: '服务器', model: '虚拟机（演示）', vendor: '演示厂商', location: '内网', owner: '演示责任人' },
  ], topology: canvas.toDataURL('image/png'), demo: true, confirmed: false, history: [], preserve_reference: true }
  id.value = ''; saved.value = '演示数据 · 未保存'; step.value = 0; notify('已载入演示数据，可检查并下载草稿')
}
function stepStatus(index: number) {
  if (index === 5) return validation.value?.ready ? '完成' : '待确认'
  const fs = steps.value[index]?.fields.filter(f => f.required && (!f.cloud || cloud.value) && !(draft.value.preserve_reference && ['company','management'].includes(f.key))) || []
  return fs.every(f => draft.value.fields[f.key]) && (index !== 3 || draft.value.assets.length && draft.value.topology) ? '已填写' : '待填写'
}
onMounted(async () => {
  try {
    const schema = await (await request('/schema')).json(); steps.value = schema.steps; classificationTree.value = schema.classificationTree
    await Promise.all([listDrafts(), refreshValidation()]); loaded.value = true
  } catch (e) { error.value = (e as Error).message }
})
function beforeUnload(e: BeforeUnloadEvent) { if (dirty.value) { e.preventDefault(); e.returnValue = '' } }
onMounted(() => { window.addEventListener('beforeunload', beforeUnload); debugTimer = window.setInterval(() => { if (props.isAdmin && debugOpen.value) void refreshTraces() }, 2500) })
onBeforeUnmount(() => { active = false; window.clearInterval(debugTimer); clearTimeout(timer); clearTimeout(toastTimer); controllers.forEach(c => c.abort()); window.removeEventListener('beforeunload', beforeUnload) })
defineExpose({ hasUnsavedChanges: () => dirty.value })
</script>

<template>
  <section class="gen-workspace">
    <div class="gen-heading"><div><div class="gen-eyebrow">材料编制 / 定级报告</div><h1>定级报告编制</h1><p>填写系统信息和资产明细，生成定级报告及资产清单。</p></div><div class="gen-heading-actions"><button @click="sample" :disabled="busy">载入演示数据</button><button @click="reset" :disabled="busy">＋ 新建报告</button></div></div>
    <div class="gen-toolbar"><div class="gen-file"><span class="gen-file-icon">▤</span><div><b>{{ draft.fields.name || '未命名定级报告' }}</b><small><i :class="{ dirty }"></i>{{ dirty ? '有未保存修改' : saved }}</small></div></div><div class="gen-toolbar-actions"><select aria-label="打开已保存草稿" @change="loadDraft" :disabled="busy"><option value="">打开草稿（{{ savedDrafts.length }}）</option><option v-for="item in savedDrafts" :key="item.id" :value="item.id">{{ item.name }}</option></select><button @click="saveDraft" :disabled="busy || !loaded">保存草稿</button><button class="gen-primary" @click="step = 5">检查与生成 <span>↗</span></button></div></div>
    <p v-if="error" class="gen-error" role="alert">{{ error }}</p>
    <p v-if="draft.demo" class="gen-demo">当前为虚构演示数据，仅供功能体验；演示标记体现在下载文件名中。<button @click="draft.demo = false; changed()">我已替换全部演示内容</button></p>
    <div v-if="!loaded" class="gen-loading">正在准备报告编制工作台…</div>
    <div v-else class="gen-layout">
      <aside class="gen-steps"><div class="gen-steps-title">编制流程 <span>6 个步骤</span></div><button v-for="(item, index) in steps" :key="item.title" @click="step = index" :class="{ active: step === index, done: stepStatus(index) === '已填写' }"><span class="gen-step-number">{{ stepStatus(index) === '已填写' ? '✓' : String(index + 1).padStart(2, '0') }}</span><span><b>{{ item.title }}</b><small>{{ stepStatus(index) }}</small></span><i>›</i></button><div class="gen-completion"><div><span>必要字段填写进度</span><b>{{ percent }}%</b></div><div class="gen-progress"><i :style="{ width: percent + '%' }"></i></div><small>{{ validation?.completed || 0 }} / {{ validation?.total || 0 }} 项 · 不含事实审核</small></div></aside>
      <div class="gen-editor">
        <div class="gen-section-heading"><div><span>STEP {{ String(step + 1).padStart(2, '0') }}</span><h2>{{ steps[step]?.title }}</h2><p>{{ steps[step]?.subtitle }}</p></div></div>
        <label v-if="step === 2" class="gen-reference"><input type="checkbox" v-model="draft.preserve_reference" @change="changed"><span><b>保留模板中的单位介绍和安全管理参考文字</b><small>介绍沿用原文，末尾系统名称和负责单位按基础信息自动更新。需要全文改写时取消勾选。</small></span></label><details v-if="step === 4 && props.isAdmin" class="gen-model-debug" @toggle="toggleDebug"><summary>模型输入输出（管理员）</summary>
          <p>显示本人最近10次调用，服务重启后清空；密钥及鉴权信息已脱敏。等待期间可查看已发送的请求。</p>
          <button class="gen-text" :disabled="debugLoading" @click="refreshTraces">刷新记录</button>
          <p v-if="debugError" role="alert">{{ debugError }}</p>
          <select v-if="modelTraces.length" v-model="debugId" aria-label="选择模型调用记录"><option value="">最新调用</option><option v-for="item in modelTraces" :key="item.id" :value="item.id">{{ new Date(item.started_at).toLocaleString() }} · {{ item.operation }} · {{ item.status === 'running' ? '调用中' : item.status === 'complete' ? '完成' : '失败' }}</option></select>
          <p v-else>暂无记录。生成填写说明或推荐分数后可在此查看。</p>
          <template v-if="selectedTrace"><p>耗时 {{ (selectedTrace.elapsed_ms / 1000).toFixed(1) }} 秒 · HTTP {{ selectedTrace.response_status ?? '等待返回' }} · 结束原因 {{ selectedTrace.finish_reason || '—' }}</p>
            <p v-if="selectedTrace.error" role="alert" class="gen-error">{{ selectedTrace.error }}</p>
            <h4>完整模型输入（实际请求）</h4><pre>{{ pretty(selectedTrace.request) }}</pre>
            <h4>完整模型原始输出</h4><pre>{{ selectedTrace.raw_response || '尚未收到响应正文；超时不一定有返回内容。' }}</pre>
            <h4>程序校验与处理后的结果</h4><pre>{{ pretty(selectedTrace.result) }}</pre>
          </template>
        </details><section v-if="step === 4" class="gen-writing-status">
          <div class="gen-subhead"><h3>定级依据原文</h3><button class="gen-text" :disabled="guidanceBusy || !draft.fields.networkType || !draft.fields.unitType" @click="generateGuidance">{{ writingGuidance ? '重新生成填写说明' : '生成填写说明' }}</button></div>
          <p v-if="guidanceBusy" role="status">正在根据所选系统的赋值规则生成填写说明，最多等待80秒。<button class="gen-text" @click="cancelGuidance">取消等待</button></p>
          <p v-else-if="guidanceError" class="gen-error" role="alert">{{ guidanceError }}</p>
          <p v-else-if="!draft.fields.unitType">请先在业务信息中选择网络或系统类型及A/B类单元。</p>
          <template v-if="writingRules"><p>适用分类：{{ writingRules.classification_path.join(' / ') }}</p><AssignmentRules :text="writingRules.rule_text" /></template>
        </section><div v-if="!last" class="gen-fields">
          <label v-for="f in fields" :key="f.key" class="gen-field" :class="{ 'gen-result-field': ['k', 'level'].includes(f.key), wide: f.kind === 'textarea' || ['name', 'unitType', 'networkType', 'weights'].includes(f.key) }"><span>{{ f.label }} <em v-if="f.required && !['k', 'level'].includes(f.key)">*</em><small v-else-if="!['k', 'level'].includes(f.key)">选填</small></span><div v-if="f.kind === 'readonly'" class="gen-result-card" :class="{ 'gen-result-empty': !draft.fields[f.key], 'gen-result-level': f.key === 'level' }" role="status" aria-live="polite"><span class="gen-result-tag">自动计算</span><strong v-if="draft.fields[f.key]">{{ f.key === 'k' ? Number(draft.fields.k).toFixed(1) : ['', '一级', '二级', '三级', '四级', '五级'][Number(draft.fields.level)] }}</strong><strong v-else class="gen-result-placeholder">待计算</strong><span class="gen-result-note">{{ !draft.fields[f.key] ? '请完成 I、R、V 赋值并填写有效权重' : f.key === 'k' ? '保留一位小数' : '依据 k 值映射确定' }}</span></div><input v-else-if="f.kind === 'checkbox'" type="checkbox" :checked="cloud" @change="draft.fields.deployment = ($event.target as HTMLInputElement).checked ? '云部署' : '物理机或虚拟机'; changed()"><template v-else-if="f.key === 'unitType'"><span>A类单元</span><select :value="selectedA" :disabled="!draft.fields.networkType" @change="chooseA"><option value="" disabled hidden>{{ draft.fields.networkType ? '请先选择A类单元' : '请先选择网络或系统类型' }}</option><option v-for="row in aOptions" :key="row['A类单元']" :value="row['A类单元']">{{ row['A类单元'] }}</option></select><template v-if="bOptions.length"><span>B类单元</span><select :value="selectedB" @change="chooseB"><option value="" disabled hidden>请继续选择B类单元</option><option v-for="value in bOptions" :key="value">{{ value }}</option></select></template><small v-else-if="selectedA">此A类单元未细分B类，已完成选择。</small></template><template v-else-if="f.kind === 'textarea'"><div v-if="guideFor(f.key)" class="gen-writing-guide"><p>{{ guidanceText(f.key) }}</p></div><textarea v-model="draft.fields[f.key]" @input="changed" rows="3" :maxlength="10000" :placeholder="f.hint || '请输入实际情况'"></textarea></template><select v-else-if="f.kind === 'select'" v-model="draft.fields[f.key]" :disabled="f.key === 'unitType' && !draft.fields.networkType" @change="selectChanged(f.key)"><option value="" disabled hidden>{{ '请选择' + f.label }}</option><option v-for="value in f.options" :key="value">{{ value }}</option></select><input v-else :type="f.kind === 'number' ? 'number' : f.kind === 'date' ? 'date' : 'text'" :step="f.kind === 'number' ? 'any' : undefined" v-model="draft.fields[f.key]" @input="changed" :maxlength="10000" :placeholder="f.kind === 'date' ? '' : '请输入' + f.label"><small v-if="f.hint && !['textarea', 'readonly'].includes(f.kind)">{{ f.hint }}</small></label>
        </div>
        <section v-if="step === 4" class="gen-recommend">
          <p v-if="recommending" role="status">正在等待模型推荐 · 已用时 {{ recommendationSeconds }} 秒。通常需要几十秒，超过80秒会自动结束等待。<button class="gen-text" @click="cancelRecommendation">取消等待</button></p>
          <p v-if="recommendationError" role="alert" class="gen-error">{{ recommendationError }}</p>
          <div class="gen-subhead"><h3>根据理由推荐赋值</h3><button class="gen-text" :disabled="recommending || !draft.fields.networkType || !draft.fields.unitType || ![draft.fields.iReason,draft.fields.rReason,draft.fields.vReason].some(Boolean)" @click="recommendScores">{{ recommending ? '正在检索语料并推荐…' : '推荐 I / R / V 分数' }}</button></div>
          <p>仅根据对应赋值规则和三项赋值理由推荐分数，请核对后逐项采纳。信息不足时会在说明中提示。</p>
          <template v-if="currentRecommendation">
            <article v-for="item in currentRecommendation.elements" :key="item.element" class="gen-recommend-item">
              <div class="gen-subhead"><h3>{{ item.element }} · {{ item.value === null ? '需补充信息' : '建议赋值 ' + item.value }}</h3><button v-if="item.value !== null" class="gen-text" @click="acceptScore(item.element,item.value)">采纳此分数</button></div>
              <p>{{ item.reason }}</p>

            </article>
          </template>
          <p v-else-if="recommendation && !recommending">赋值理由或分类已变化，请重新推荐。</p>
        </section>
        <details v-if="step === 0" class="gen-history"><summary>历史修订记录 <span>更新报告时补充 · {{ draft.history.length }} 条</span></summary><div v-for="(row, index) in draft.history" :key="index" class="gen-history-row"><input v-for="key in ['version','date','author','reviewer','change']" :key="key" v-model="row[key]" :aria-label="'历史' + key" :placeholder="({version:'版本号',date:'日期',author:'作者',reviewer:'审阅人',change:'修改摘要'} as Record<string,string>)[key]" @input="changed"><button @click="draft.history.splice(index, 1); changed()">删除</button></div><button class="gen-text" @click="draft.history.push({version:'',date:'',author:'',reviewer:'',change:''}); changed()">＋ 添加历史版本</button></details>
        <template v-if="step === 3">
          <div class="gen-subhead"><h3>资产清单 <small>{{ draft.assets.length }} 条</small></h3><div class="gen-asset-tools"><button class="gen-text" :disabled="busy" @click="downloadAssetTemplate">下载资产清单模板</button><button class="gen-text" :disabled="busy" @click="assetFileInput?.click()">上传Excel解析</button><button class="gen-text" :disabled="busy" @click="addAsset">＋ 添加资产</button><input ref="assetFileInput" class="gen-asset-file" aria-label="上传Excel资产清单" type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" @change="uploadAssets"></div></div>
          <p class="gen-asset-help">按模板填写后上传.xlsx文件（最大5MB、1000条）。映射IP、域名选填，定级对象名称沿用基础信息；解析后确认追加或替换。</p>
          <p v-if="assetImportError" role="alert" class="gen-error">{{assetImportError}}</p>
          <section v-if="assetImport" class="gen-asset-import" aria-label="资产导入预览"><header><h4>解析结果：{{assetImport.count}}条资产</h4><button class="gen-text" @click="assetImport=null">取消导入</button></header><p>{{assetImportFilename}} · {{assetImport.sources.map(s=>`${s.sheet} ${s.count}条`).join('；')}}</p><div class="gen-asset-table"><table><thead><tr><th v-for="col in assetColumns" :key="col.key">{{col.label}}</th></tr></thead><tbody><tr v-for="(asset,index) in assetImport.assets.slice(0,5)" :key="index"><td v-for="col in assetColumns" :key="col.key">{{asset[col.key]||'—'}}</td></tr></tbody></table></div><p v-if="assetImport.count>5">展示前5条，确认后将导入全部{{assetImport.count}}条。</p><details v-if="assetImport.warningCount" open><summary>有{{assetImport.warningCount}}处需要核对，可导入后在资产表中补充修改</summary><ul><li v-for="(warning,index) in assetImport.warnings" :key="index">{{warning}}</li></ul><small v-if="assetImport.warningCount>assetImport.warnings.length">仅展示前100条提示</small></details><div class="gen-asset-import-actions"><template v-if="draft.assets.length"><label><input v-model="assetImportMode" type="radio" value="append">追加到当前{{draft.assets.length}}条资产</label><label><input v-model="assetImportMode" type="radio" value="replace">替换当前资产清单</label></template><button class="gen-primary" :disabled="busy" @click="applyAssetImport">确认导入{{assetImport.count}}条资产</button></div></section>
          <div class="gen-asset-table"><table><thead><tr><th v-for="col in assetColumns" :key="col.key">{{ col.label }}</th><th></th></tr></thead><tbody><tr v-for="(asset, index) in draft.assets" :key="index"><td v-for="col in assetColumns" :key="col.key"><input v-model="asset[col.key]" :aria-label="`第${index+1}条${col.label}`" :placeholder="col.label" maxlength="300" @input="changed"></td><td><button class="gen-remove" :aria-label="'删除第'+(index+1)+'条资产'" @click="draft.assets.splice(index,1); changed()">×</button></td></tr></tbody></table><button v-if="!draft.assets.length" class="gen-empty-assets" @click="addAsset">＋ 添加第一条资产记录</button></div>
          <div class="gen-subhead"><h3>网络拓扑图 <em>*</em></h3><button v-if="draft.topology" class="gen-text" @click="draft.topology = ''; changed()">移除图片</button></div><label class="gen-upload"><input type="file" accept="image/png,image/jpeg" @change="upload"><template v-if="!draft.topology"><span>↥</span><b>点击上传网络拓扑图</b><small>PNG / JPEG · 最大5MB · 图片会写入报告</small></template><template v-else><img :src="draft.topology" alt="已上传网络拓扑图"><small>点击替换图片</small></template></label>
        </template>
        <p v-if="step === 4" class="gen-rule-note">根据实际情况填写理由并确认赋值，k值和安全等级自动计算。</p>
        <template v-if="last">
          <div class="gen-review-summary"><span class="gen-review-icon">{{ validation?.issues.length ? '!' : '✓' }}</span><div><h3>{{ validation?.issues.length ? `还有 ${validation.issues.length} 项需要补充或核对` : '必要信息已填写完整' }}</h3><p>自动检查覆盖字段、资产IP、拓扑IP及等级区间，事实真实性仍需人工核对。</p></div></div>
          <div class="gen-issues" v-if="validation?.issues.length"><button v-for="(issue,index) in validation.issues" :key="index" @click="step = issue.step"><span>{{ steps[issue.step]?.title }}</span><b>{{ issue.message }}</b><i>去补充 →</i></button></div><div v-else class="gen-passed"><b>✓ 完整性与一致性检查通过</b><p>导出将直接填充原DOCX模板，下载后请在Word中核对最终内容与分页。</p></div>
          <label class="gen-confirm"><input type="checkbox" v-model="draft.confirmed"><span>我已核对业务事实、拓扑、资产和定级结果，确认报告内容可用于后续人工审核。</span></label>
          <div class="gen-export"><div><h3>生成报告文件</h3><p>Word报告 + Excel资产清单 · ZIP打包下载<br>资产信息自动同步</p></div><button @click="exportReport('draft')" :disabled="busy">下载草稿</button><button class="gen-primary" @click="exportReport('final')" :disabled="busy || !validation?.ready">生成报告与资产清单 ↓</button></div>
          <p class="gen-footnote">缺项可先下载草稿，演示数据仅支持草稿。生成后请核对内容，并在Word中更新目录和页码（Ctrl+A，F9）。</p>
        </template>
        <div class="gen-pagination"><button @click="step--" :disabled="step === 0">← 上一步</button><span>{{ step + 1 }} / 6</span><button v-if="!last" class="gen-primary" @click="step++">{{ step === 4 ? '检查与生成' : '下一步' }} →</button><button v-else @click="saveDraft" :disabled="busy">保存草稿</button></div>
      </div>

    </div><Transition name="gen-toast"><div v-if="toast" class="gen-toast" role="status">✓ {{ toast }}</div></Transition>
  </section>
</template>

<style scoped>
.gen-workspace{padding:32px 0 40px;color:#18304c;--gb:#1265bd;--gl:#dce4ed;font-family:Inter,'Microsoft YaHei',sans-serif}.gen-workspace *{box-sizing:border-box}.gen-workspace button,.gen-workspace input,.gen-workspace select,.gen-workspace textarea{font:inherit}.gen-workspace button{cursor:pointer;transition:background .15s}.gen-workspace button:disabled{opacity:.45;cursor:not-allowed}.gen-workspace button:focus-visible,.gen-workspace input:focus-visible,.gen-workspace select:focus-visible,.gen-workspace textarea:focus-visible{outline:2px solid #3d88dc;outline-offset:3px}.gen-heading{display:flex;align-items:center;justify-content:space-between;gap:20px;margin-bottom:25px}.gen-eyebrow{font-size:11px;color:#708298;letter-spacing:.06em;margin-bottom:12px}.gen-eyebrow span{margin-left:12px;font-size:9px;border:1px solid #cbd8e7;padding:3px 6px;border-radius:4px;color:#4676ac}.gen-heading h1{font-size:28px;letter-spacing:-.04em;margin:0 0 10px;font-weight:700}.gen-heading p{font-size:12px;margin:0;color:#7b8b9d}.gen-heading-actions,.gen-toolbar-actions{display:flex;gap:9px;align-items:center}.gen-heading-actions button,.gen-toolbar-actions>button,.gen-pagination>button,.gen-export button{border:1px solid #d3deea;border-radius:8px;background:#fff;padding:10px 15px;font-size:12px;color:#35506f}.gen-primary{background:#1265bd!important;color:#fff!important;border:1px solid #1265bd!important;box-shadow:0 3px 6px #075fbe14}.gen-toolbar{display:flex;justify-content:space-between;align-items:center;gap:15px;padding:16px 20px;background:#fff;border:1px solid var(--gl);border-radius:12px;margin-bottom:20px}.gen-file{display:flex;align-items:center;gap:12px;min-width:0}.gen-file-icon{background:#eaf3ff;padding:9px 12px;border-radius:8px;font-size:21px;color:var(--gb)}.gen-file b{display:block;font-size:13px;max-width:440px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.gen-file small{display:block;font-size:10px;color:#8493a4;margin-top:5px}.gen-file small i{display:inline-block;width:5px;height:5px;background:#20a383;border-radius:50%;margin-right:5px}.gen-file small i.dirty{background:#d79b3f}.gen-toolbar-actions select{background:#fff;border:1px solid var(--gl);border-radius:7px;font-size:11px;color:#5a6b80;max-width:180px;padding:9px}.gen-layout{display:grid;grid-template-columns:174px minmax(360px,1fr);gap:18px;align-items:start}.gen-layout.gen-no-preview{grid-template-columns:174px 1fr}.gen-steps{padding:7px 0;position:sticky;top:100px}.gen-steps-title{font-size:10px;color:#8090a3;margin:4px 0 18px}.gen-steps-title span{font-size:9px;margin-left:10px}.gen-steps>button{display:flex;width:100%;text-align:left;align-items:center;gap:11px;background:none;border:0;border-radius:9px;color:#76879c;padding:13px 10px;margin-bottom:6px}.gen-steps>button.active{background:#e2eefc;color:#0d60b9}.gen-step-number{width:25px;height:25px;border:1px solid #d5dfeb;border-radius:7px;display:grid;place-items:center;font-size:10px;background:#f7f9fc;flex-shrink:0}.active .gen-step-number{background:#1265bd;color:#fff;border-color:#1265bd}.done:not(.active) .gen-step-number{background:#e5f5ef;color:#188465;border-color:#cee8de}.gen-steps b{font-size:11px;display:block;font-weight:600}.gen-steps small{font-size:9px;display:block;margin-top:4px;opacity:.8}.gen-steps i{margin-left:auto;font-style:normal}.gen-completion{margin:24px 10px 0;border-top:1px solid var(--gl);padding-top:20px}.gen-completion>div:first-child{display:flex;justify-content:space-between;font-size:9px;color:#6b7c90}.gen-completion b{font-size:11px;color:#2463a3}.gen-progress{height:4px;background:#dbe4ef;border-radius:3px;overflow:hidden;margin:12px 0}.gen-progress i{display:block;height:100%;background:#2379cd;border-radius:3px;transition:width .3s}.gen-completion>small{font-size:9px;color:#8a98aa}.gen-local-note{font-size:10px;line-height:1.9;color:#8b99aa;padding:12px 10px}.gen-editor{border:1px solid var(--gl);border-radius:12px;background:#fff;padding:25px;min-width:0}.gen-section-heading{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;border-bottom:1px solid #edf1f6;padding-bottom:21px;margin-bottom:23px}.gen-section-heading>div>span{font-size:9px;letter-spacing:.12em;color:#327cbd}.gen-section-heading h2{font-size:20px;letter-spacing:-.02em;margin:9px 0}.gen-section-heading p{font-size:11px;margin:0;color:#8695a6}.gen-text{border:0;background:none;color:#1b69b5;font-size:11px!important;padding:3px;white-space:nowrap}.gen-fields{display:grid;grid-template-columns:1fr 1fr;gap:20px 17px}.gen-field{min-width:0}.gen-field.wide{grid-column:1/-1}.gen-field>span{display:block;font-size:11px;font-weight:600;margin-bottom:9px;color:#425b77}.gen-field em,.gen-subhead em{font-style:normal;color:#d47b69;font-size:12px}.gen-field>span>small{font-weight:400;color:#9aabba;font-size:9px;margin-left:7px}.gen-field input,.gen-field select,.gen-field textarea,.gen-history-row input{border:1px solid #dbe4ed;border-radius:6px;background:#fcfdff;width:100%;color:#253e5c;font-size:12px;padding:10px 11px;outline:0;transition:border-color .15s}.gen-field textarea{resize:vertical;min-height:85px;line-height:1.75}.gen-field input:focus,.gen-field select:focus,.gen-field textarea:focus{border-color:#76a6d9;background:#fff}.gen-field input::placeholder,.gen-field textarea::placeholder{color:#aab5c2;font-size:11px}.gen-field>small{display:block;font-size:9px;line-height:1.7;color:#9aa7b5;margin:6px 0 0}.gen-pagination{border-top:1px solid #edf1f6;margin-top:28px;padding-top:20px;display:flex;align-items:center;justify-content:space-between}.gen-pagination>span{font-size:10px;color:#94a2b3}.gen-preview{border:1px solid var(--gl);border-radius:12px;background:#e6ecf3;overflow:hidden;position:sticky;top:100px;min-width:0}.gen-preview-heading{display:flex;justify-content:space-between;align-items:center;padding:15px 17px;background:#f7f9fc;border-bottom:1px solid var(--gl)}.gen-preview-heading>span{font-size:11px;font-weight:600}.gen-preview-heading small{font-size:9px;color:#94a2b2}.gen-preview-heading i{display:inline-block;height:5px;width:5px;background:#30a18b;border-radius:50%;margin-left:4px}.gen-preview-scroll{padding:17px 14px;max-height:calc(100vh - 190px);overflow:auto;scrollbar-width:thin}.gen-paper{min-height:680px;background:#fff;box-shadow:0 2px 10px #2545670b;padding:30px 22px;color:#303b49;overflow-wrap:anywhere}.gen-paper-label{text-align:center;font-size:8px;color:#939cab;letter-spacing:.15em;margin-bottom:14px}.gen-paper h2{font-family:'SimSun',serif;font-size:17px;line-height:1.9;text-align:center;margin:0;font-weight:700}.gen-paper-meta{text-align:center;color:#6c7686;font-size:9px;line-height:2.4;margin:16px 0 35px}.gen-paper h3{font-family:'SimSun',serif;font-size:11px;margin:20px 0 10px;color:#24364c}.gen-paper p{font-family:'SimSun',serif;font-size:9px;line-height:2;margin:7px 0;white-space:pre-wrap}.gen-paper p.missing{color:#ba9a67}.gen-paper table{width:100%;border-collapse:collapse;font-size:8px;margin:10px 0}.gen-paper td,.gen-paper th{padding:5px;border:1px solid #d6dee7;line-height:1.6;text-align:left;white-space:pre-wrap}.gen-paper th{background:#f1f4f8;font-weight:500}.gen-paper img{max-width:100%;height:auto}.gen-paper-end{text-align:center;font-size:8px;color:#b4bdc8;margin:30px 0}.gen-history{border-top:1px solid #edf1f6;margin-top:25px;padding-top:18px;font-size:11px;color:#62798e}.gen-history summary{cursor:pointer}.gen-history summary span{font-size:9px;color:#9aa6b5;margin-left:6px}.gen-history-row{display:flex;gap:5px;margin:12px 0;flex-wrap:wrap}.gen-history-row input{width:30%;font-size:10px}.gen-history-row button{border:0;background:none;color:#ba6b6b;font-size:10px}.gen-subhead{display:flex;justify-content:space-between;margin:26px 0 13px;align-items:center}.gen-subhead h3{font-size:12px;margin:0}.gen-subhead small{font-size:10px;font-weight:400;color:#94a0b1;margin-left:8px}.gen-asset-table{overflow-x:auto;border:1px solid #e1e7ef;border-radius:7px}.gen-asset-table table{width:100%;min-width:580px;border-collapse:collapse}.gen-asset-table th{font-size:10px;font-weight:500;color:#72859b;text-align:left;background:#f5f8fc;padding:10px}.gen-asset-table td{padding:4px;border-top:1px solid #e5ebf2}.gen-asset-table input{width:100%;min-width:60px;border:0;background:transparent;font-size:10px;color:#294465;padding:8px 5px}.gen-remove{background:none;border:0;color:#b48c8c;font-size:16px!important}.gen-empty-assets{width:100%;padding:25px!important;border:0;background:#fff;color:#7c92a9;font-size:11px!important}.gen-upload{display:flex;flex-direction:column;align-items:center;gap:10px;border:1px dashed #bbcfe4;border-radius:8px;padding:25px;background:#f8fbff;cursor:pointer;text-align:center}.gen-upload input{display:none}.gen-upload>span{font-size:24px;color:#528fc9}.gen-upload b{font-size:11px;font-weight:500;color:#58789a}.gen-upload small{font-size:9px;color:#95a4b4}.gen-upload img{max-width:100%;max-height:260px;object-fit:contain}.gen-rule-note,.gen-footnote{font-size:10px;color:#8797a9;line-height:1.9;margin:20px 0 0}.gen-review-summary{display:flex;align-items:center;gap:14px;margin:7px 0 22px}.gen-review-icon{background:#edf3fb;border-radius:9px;font-size:20px;display:grid;place-items:center;width:42px;height:42px;color:#3d79b7;flex-shrink:0}.gen-review-summary h3{font-size:14px;margin:0 0 7px}.gen-review-summary p{font-size:10px;color:#8998ab;line-height:1.8;margin:0}.gen-issues{border:1px solid #e5eaf1;border-radius:8px;max-height:390px;overflow:auto}.gen-issues button{display:flex;align-items:center;gap:10px;padding:12px;width:100%;text-align:left;border:0;border-bottom:1px solid #eef1f5;background:white}.gen-issues button:hover{background:#f5f9ff}.gen-issues button>span{background:#f2f5f9;border-radius:4px;padding:4px;white-space:nowrap;color:#8092a5;font-size:9px}.gen-issues b{font-size:10px;font-weight:400;color:#566f89}.gen-issues i{margin-left:auto;font-size:9px;font-style:normal;color:#4b86bf;white-space:nowrap}.gen-confirm{display:flex;gap:10px;align-items:flex-start;margin-top:24px;font-size:11px;line-height:1.9;color:#61778e}.gen-confirm input{accent-color:#1265bd;margin:4px 0 0;width:15px;height:15px;flex-shrink:0}.gen-export{margin-top:24px;padding-top:20px;border-top:1px solid #edf1f6;display:flex;gap:9px;align-items:center;flex-wrap:wrap}.gen-export>div{margin-right:auto}.gen-export h3{font-size:12px;margin:0 0 6px}.gen-export p{font-size:9px;color:#95a3b3;line-height:1.8;margin:0}.gen-export button{font-size:11px;padding:11px}.gen-passed{padding:20px;border:1px solid #d7e9e1;border-radius:8px;background:#f7fcfa;color:#2c886b;font-size:12px}.gen-passed p{font-size:10px;color:#7c9c8f;margin-bottom:0;line-height:1.8}.gen-error{background:#fff4f4;border:1px solid #f0d5d5;padding:13px;color:#b34e58;border-radius:8px;font-size:12px}.gen-demo{background:#fff9ed;border:1px solid #eee1c6;border-radius:8px;color:#a2824c;font-size:10px;padding:12px 15px;line-height:1.7;margin-bottom:20px}.gen-demo button{float:right;background:none;border:0;font-size:10px;color:#876430;text-decoration:underline}.gen-toast{position:fixed;bottom:30px;left:50%;transform:translateX(-50%);background:#193751;color:#fff;border-radius:10px;padding:14px 24px;font-size:12px;box-shadow:0 6px 20px #0a284024;z-index:1000}.gen-loading{text-align:center;padding:80px;color:#8b9bb0;font-size:13px}.gen-toast-enter-active,.gen-toast-leave-active{transition:opacity .2s}.gen-toast-enter-from,.gen-toast-leave-to{opacity:0}.gen-final{grid-template-columns:174px minmax(360px,1fr)}
@media(min-width:1500px){.gen-workspace{max-width:1200px;margin:auto}.gen-layout{grid-template-columns:190px minmax(450px,1fr)}.gen-final{grid-template-columns:190px minmax(440px,1fr)}}
@media(max-width:1150px){.gen-layout,.gen-final{grid-template-columns:160px minmax(330px,1fr)}.gen-preview{grid-column:2;position:static}.gen-preview-scroll{max-height:650px}.gen-heading h1{font-size:24px}.gen-heading-actions{flex-direction:column}.gen-toolbar{flex-wrap:wrap}.gen-steps{grid-row:1/3}.gen-workspace{padding-top:20px}}
@media(max-width:700px){.gen-heading{align-items:flex-start}.gen-heading h1{font-size:20px}.gen-heading p{line-height:1.8}.gen-heading-actions button{padding:8px;font-size:10px}.gen-toolbar-actions{flex-wrap:wrap}.gen-file b{max-width:250px}.gen-layout,.gen-layout.gen-no-preview,.gen-final{display:flex;flex-direction:column}.gen-steps{position:static;display:flex;flex-wrap:wrap;gap:3px;width:100%;padding:0}.gen-steps-title,.gen-completion,.gen-local-note,.gen-steps>button small,.gen-steps>button i{display:none}.gen-steps>button{width:auto;flex:1;min-width:90px;padding:8px 5px;gap:5px;margin:0}.gen-steps b{font-size:10px}.gen-step-number{width:21px;height:21px;font-size:9px}.gen-editor,.gen-preview{width:100%;padding:18px}.gen-preview{padding:0}.gen-fields{grid-template-columns:1fr}.gen-field{grid-column:1}.gen-demo button{float:none;display:block;margin-top:5px}}
.gen-reference{display:flex;gap:10px;align-items:flex-start;border:1px solid #dce6f1;background:#f6f9fe;border-radius:8px;padding:14px;margin-bottom:22px}.gen-reference input{margin:3px 0 0;accent-color:#1265bd}.gen-reference b{font-size:11px;font-weight:500}.gen-reference small{display:block;font-size:10px;color:#8b9bad;line-height:1.8;margin-top:5px}
.gen-result-field{gap:10px}.gen-result-card{position:relative;display:flex;flex-direction:column;gap:9px;min-height:118px;box-sizing:border-box;padding:20px 22px;border:1px solid #d9e5f2;border-radius:12px;background:linear-gradient(135deg,#f5f9ff,#edf4fc)}.gen-result-card strong{font-size:32px;line-height:1.2;font-weight:650;color:#215b96;font-variant-numeric:tabular-nums}.gen-result-tag{position:absolute;right:14px;top:14px;font-size:10px;color:#5e7f9f;background:#ffffff99;padding:4px 8px;border-radius:20px}.gen-result-note{font-size:11px;color:#6c8399}.gen-result-level{background:linear-gradient(135deg,#f2faf7,#eaf5f0);border-color:#d5e8df}.gen-result-level strong{color:#28765b}.gen-result-empty{background:#f7f9fb;border-color:#e2e8ee}.gen-result-card .gen-result-placeholder{font-size:22px;color:#8b9aaa}
.gen-recommend{margin-top:24px;border:1px solid #dce6f1;border-radius:12px;padding:18px;background:#f9fbfe}.gen-recommend p{font-size:12px;line-height:1.8;color:#61778e}.gen-recommend-item{margin-top:14px;padding:14px;background:white;border:1px solid #e2e9f0;border-radius:8px}.gen-recommend details{font-size:12px;color:#536f88}.gen-recommend blockquote{white-space:pre-wrap;margin:10px 0;padding:10px 14px;border-left:3px solid #bdd2e8;background:#f4f8fc}.gen-recommend pre{white-space:pre-wrap;overflow-wrap:anywhere}.gen-recommend button:disabled{opacity:.5;cursor:wait}

.gen-asset-tools{display:flex;gap:15px;align-items:center;flex-wrap:wrap}.gen-asset-file{display:none}.gen-asset-help{font-size:11px;color:#7c90a6;line-height:1.8;margin:0 0 15px}.gen-asset-import{border:1px solid #c9def1;border-radius:8px;background:#f5f9fd;padding:18px;margin:16px 0}.gen-asset-import header{display:flex;justify-content:space-between;gap:15px;align-items:center}.gen-asset-import h4{font-size:13px;margin:0}.gen-asset-import p{font-size:11px;color:#69829a;overflow-wrap:anywhere;line-height:1.8}.gen-asset-import td{padding:10px;font-size:11px;min-width:90px;white-space:pre-wrap;overflow-wrap:anywhere}.gen-asset-import details{font-size:11px;color:#9a6539;margin:15px 0;line-height:1.8}.gen-asset-import details ul{max-height:180px;overflow:auto;padding-left:20px}.gen-asset-import-actions{display:flex;gap:14px;align-items:center;justify-content:flex-end;flex-wrap:wrap;margin-top:18px;font-size:11px}.gen-asset-import-actions label{display:flex;gap:5px;align-items:center}.gen-asset-import-actions button{padding:10px 15px;border-radius:6px;font-size:11px}
</style>









<style scoped>
.gen-writing-status{padding:14px 16px;margin:0 0 20px;border:1px solid #dce6f1;border-radius:10px;background:#f9fbfe}.gen-writing-status p,.gen-writing-guide{font-size:12px;line-height:1.8;color:#61778e}.gen-writing-guide{padding:12px 14px;border-radius:8px;background:#f4f8fc;margin-top:8px}.gen-writing-guide p{margin:0}.gen-writing-guide ul{padding-left:18px;margin:6px 0}.gen-writing-guide li{margin-bottom:10px}.gen-writing-guide small{display:block}.gen-writing-guide details{margin-top:3px}.gen-writing-guide blockquote{margin:6px 0;white-space:pre-wrap}.gen-writing-guide summary{cursor:pointer;color:#1368ba}

.gen-asset-tools{display:flex;gap:15px;align-items:center;flex-wrap:wrap}.gen-asset-file{display:none}.gen-asset-help{font-size:11px;color:#7c90a6;line-height:1.8;margin:0 0 15px}.gen-asset-import{border:1px solid #c9def1;border-radius:8px;background:#f5f9fd;padding:18px;margin:16px 0}.gen-asset-import header{display:flex;justify-content:space-between;gap:15px;align-items:center}.gen-asset-import h4{font-size:13px;margin:0}.gen-asset-import p{font-size:11px;color:#69829a;overflow-wrap:anywhere;line-height:1.8}.gen-asset-import td{padding:10px;font-size:11px;min-width:90px;white-space:pre-wrap;overflow-wrap:anywhere}.gen-asset-import details{font-size:11px;color:#9a6539;margin:15px 0;line-height:1.8}.gen-asset-import details ul{max-height:180px;overflow:auto;padding-left:20px}.gen-asset-import-actions{display:flex;gap:14px;align-items:center;justify-content:flex-end;flex-wrap:wrap;margin-top:18px;font-size:11px}.gen-asset-import-actions label{display:flex;gap:5px;align-items:center}.gen-asset-import-actions button{padding:10px 15px;border-radius:6px;font-size:11px}
</style>

<style scoped>
.gen-model-debug{margin-bottom:20px;padding:15px;border:1px solid #dce6f1;border-radius:10px;background:#f8fafc;color:#40556c;font-size:12px;line-height:1.8}.gen-model-debug summary{font-weight:600;cursor:pointer}.gen-model-debug pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:450px;overflow:auto;padding:12px;background:#fff;border:1px solid #dce6f1;border-radius:6px;font-family:Consolas,monospace;font-size:11px;user-select:text}.gen-model-debug select{display:block;width:100%;margin:10px 0;padding:8px;border:1px solid #dce6f1;border-radius:6px}.gen-model-debug h4{margin:16px 0 5px}

.gen-asset-tools{display:flex;gap:15px;align-items:center;flex-wrap:wrap}.gen-asset-file{display:none}.gen-asset-help{font-size:11px;color:#7c90a6;line-height:1.8;margin:0 0 15px}.gen-asset-import{border:1px solid #c9def1;border-radius:8px;background:#f5f9fd;padding:18px;margin:16px 0}.gen-asset-import header{display:flex;justify-content:space-between;gap:15px;align-items:center}.gen-asset-import h4{font-size:13px;margin:0}.gen-asset-import p{font-size:11px;color:#69829a;overflow-wrap:anywhere;line-height:1.8}.gen-asset-import td{padding:10px;font-size:11px;min-width:90px;white-space:pre-wrap;overflow-wrap:anywhere}.gen-asset-import details{font-size:11px;color:#9a6539;margin:15px 0;line-height:1.8}.gen-asset-import details ul{max-height:180px;overflow:auto;padding-left:20px}.gen-asset-import-actions{display:flex;gap:14px;align-items:center;justify-content:flex-end;flex-wrap:wrap;margin-top:18px;font-size:11px}.gen-asset-import-actions label{display:flex;gap:5px;align-items:center}.gen-asset-import-actions button{padding:10px 15px;border-radius:6px;font-size:11px}
</style>
