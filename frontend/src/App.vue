<script setup lang="ts">
import AuditMethod from './AuditMethod.vue'
import { animate, stagger } from 'motion'
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import ReportGeneration from './ReportGeneration.vue'
import FilingInformation from './FilingInformation.vue'
import ComplianceAssessment from './ComplianceAssessment.vue'
import ThreeSyncReport from './ThreeSyncReport.vue'
import AuditItemSettings from './AuditItemSettings.vue'
import GradingReference from './GradingReference.vue'
import './audit-history.css'
import './material-checks.css'
import type {
  AuditDetail,
  AuditItem,
  AuditProgressEvent,
  AuditSummary,
  AuthPreset,
  Job,
  ModelConfig,
  ModelConfigForm,
  ModelTestResult,
  SourcePreview,
} from './types'

const props = defineProps<{ user: { id: string; username: string; role: string }; csrfToken: string }>()
const emit = defineEmits<{ logout: []; unauthorized: [] }>()
const lifecycle = new AbortController()
const jobStorageKey = `audit-current-job:${props.user.id}`

type View = 'home' | 'history' | 'grading-reference' | 'grading-assignment' | 'audit-config' | 'running' | 'results' | 'settings' | 'generation' | 'filing' | 'compliance' | 'three-sync'
const statusLabels: Record<string, string> = {
  passed: '通过', failed: '不通过', not_applicable: '不适用', skipped: '未执行', needs_review: '需人工校核',
}
const auditGroupLabels: Record<string, string> = {
  BEAN: '备案信息表',
  DJ: '定级报告',
  FHX: '符合性评测表',
  FX: '风险评估报告',
  STB: '三同步报告',
  ZIC: '资产清单',
  ZM: '证明材料',
}
const view = ref<View>(window.location.hash === '#history' ? 'history' : window.location.hash === '#three-sync' ? 'three-sync' : window.location.hash === '#compliance' ? 'compliance' : window.location.hash === '#filing' ? 'filing' : window.location.hash === '#generation' ? 'generation' : 'home')
const lastGenerationView = ref<'generation' | 'filing' | 'compliance' | 'three-sync'>(view.value === 'three-sync' ? 'three-sync' : view.value === 'compliance' ? 'compliance' : view.value === 'filing' ? 'filing' : 'generation')
const generationEditor = ref<InstanceType<typeof ReportGeneration> | null>(null)
const filingEditor = ref<InstanceType<typeof FilingInformation> | null>(null)
const complianceEditor = ref<InstanceType<typeof ComplianceAssessment> | null>(null)
const threeSyncEditor = ref<InstanceType<typeof ThreeSyncReport> | null>(null)
function switchFeature(target: 'home' | 'history' | 'grading-reference' | 'grading-assignment' | 'audit-config' | 'generation' | 'filing' | 'compliance' | 'three-sync') {
  if (view.value === target) return
  if (view.value === 'generation' && generationEditor.value?.hasUnsavedChanges()
      && !window.confirm('报告有未保存修改，是否离开？')) return
  if (view.value === 'filing' && filingEditor.value?.hasUnsavedChanges()
      && !window.confirm('备案信息表有未保存修改，是否离开？')) return
  if (view.value === 'compliance' && complianceEditor.value?.hasUnsavedChanges()
      && !window.confirm('符合性评测表有未保存修改，是否离开？')) return
  if (view.value === 'three-sync' && threeSyncEditor.value?.hasUnsavedChanges()
      && !window.confirm('三同步报告有未保存修改，是否离开？')) return
  view.value = target
  window.scrollTo(0,0)
  if (target === 'grading-reference') { window.history.replaceState(null, '', '#system-units'); return }
  if (target === 'grading-assignment') { window.history.replaceState(null, '', '#evaluation-tables'); return }
  if (target === 'audit-config') { window.history.replaceState(null, '', '#audit-config'); return }
  if (target === 'generation' || target === 'filing' || target === 'compliance' || target === 'three-sync') lastGenerationView.value = target
  window.history.replaceState(null, '', target === 'history' ? '#history' : target === 'three-sync' ? '#three-sync' : target === 'compliance' ? '#compliance' : target === 'generation' ? '#generation' : target === 'filing' ? '#filing' : window.location.pathname)
}
const fromHistory = ref(false)
function displayTime(value: string) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
}
function department(value?:string) {
  return value && !/^[a-f0-9]{32}$/i.test(value) ? value : ''
}
function systemName(value:string) {
  return value?.replace(/-batch-[a-f0-9]{12,}$/i, '') || value
}
const sourcePath = ref('')
const preview = ref<SourcePreview | null>(null)
const recentSystems = ref<Record<string, string>[]>([])
type HistoryRecord = Job & { display_name: string; created_at: string; result_available: boolean; result_message: string }
const historyItems = ref<HistoryRecord[]>([])
const historyTotal = ref(0)
const historyOffset = ref(0)
const historyLimit = 20
const historySearch = ref('')
const historyQuery = ref('')
const historyLoading = ref(false)
const historyError = ref('')
const historyOpening = ref('')
const resultJobId = ref('')
let historyRequest = 0
const jobStatusLabels: Record<string, string> = { queued: '等待中', running: '处理中', cancelling: '取消中', completed: '已完成', completed_with_errors: '已完成，需核对', failed: '执行失败', cancelled: '已取消' }
const validating = ref(false)
// 从用户自己的电脑上传文件夹。
// 浏览器把选中目录下的每个文件连同 webkitRelativePath 逐个传上来，
// 服务器按原目录结构还原，再交给原有的校验/稽核流程。
const folderInput = ref<HTMLInputElement | null>(null)
const uploading = ref(false)
const uploadDone = ref(0)
const uploadTotal = ref(0)
const UPLOAD_CONCURRENCY = 3
const starting = ref(false)
const error = ref('')
const job = ref<Job | null>(null)
const summary = ref<AuditSummary | null>(null)
const search = ref('')
const statusFilter = ref('')
const reasonFilter = ref('')
const reviewCounts = computed(() => {
  const counts: Record<string,number> = {}
  for (const item of summary.value?.audit.items || []) {
    const kind = item.analysis?.kind
    if (kind) counts[kind] = (counts[kind] || 0) + 1
  }
  return counts
})
type ReportReview = {model:string; groups:{ids:string[];summary:string;action:string}[]}
const reportReview = ref<ReportReview>()
const reportBusy = ref(false)
const reportError = ref('')
async function analyzeReport(){
  const record = summary.value
  if (!record || reportBusy.value) return
  reportBusy.value=true
  reportError.value=''
  try {
    const source=resultJobId.value ? '/api/jobs/'+resultJobId.value : '/api/systems/'+record.system.id
    const result=await api<ReportReview>(source+'/analysis?generated_at='+encodeURIComponent(record.generated_at),{method:'POST'})
    if(summary.value===record) reportReview.value=result
  } catch(e) {
    if(summary.value===record) reportError.value=e instanceof Error?e.message:String(e)
  } finally {
    if(summary.value===record) reportBusy.value=false
  }
}
function openEvidence(id:string){
  const item=summary.value?.audit.items.find(i=>i.item_id===id)
  if(item) void openDetail(item)
}
type Advice = {summary:string; action:string; model:string}
type Review = {loading?:boolean; error?:string; advice?:Advice}
const reviews = ref<Record<string,Review>>({})
const review = computed(()=>reviews.value[selectedItem.value?.item_id || ''])
async function analyze(item:AuditItem) {
  if (!summary.value) return
  const cache=reviews.value
  const id=item.item_id
  if(cache[id]?.loading) return
  cache[id]={loading:true}
  const source=resultJobId.value ? '/api/jobs/'+resultJobId.value : '/api/systems/'+summary.value.system.id
  const version=encodeURIComponent(summary.value.generated_at)
  try {
    const advice=await api<Advice>(source+'/audits/'+id+'/analysis?generated_at='+version,{method:'POST'})
    cache[id]={advice}
  } catch(e) { cache[id]={error:e instanceof Error?e.message:String(e)} }
}
const groupFilter = ref('')
const selectedItem = ref<AuditItem | null>(null)
const selectedDetail = ref<AuditDetail | null>(null)
const detailLoading = ref(false)
const auditItemCount = ref(0)
const modelForm = ref<ModelConfigForm>({
  base_url: 'https://open.bigmodel.cn/api/paas/v4',
  api_key: '',
  model: 'glm-5v-turbo',
  timeout_seconds: 120,
  // 请求形态：默认值等于平台一直以来的行为，改这些是为了适配非标准网关
  auth_header: 'Authorization',
  auth_scheme: 'Bearer',
  chat_path: '/chat/completions',
  stream: false,
  max_tokens: 1024,
  extra_body: '',
  extra_headers: '',
})
// 各厂商思考参数的写法差别很大，给几个现成的直接填，
// 用户不用去翻文档，也不用为换模型改代码
const extraBodyExamples = [
  { key: 'qwen', label: 'Qwen / 阿里云百炼', value: '{\n  "enable_thinking": true,\n  "thinking_budget": 4000\n}' },
  { key: 'glm', label: '智谱 GLM-5.3（不支持关闭思考）', value: '{\n  "thinking": {"type": "enabled"},\n  "reasoning_effort": "low"\n}' },
  { key: 'deepseek', label: 'DeepSeek', value: '{\n  "thinking": {"type": "enabled"},\n  "reasoning_effort": "high"\n}' },
  { key: 'off', label: '清空（不附加任何参数）', value: '' },
]
const modelPresets = ref<AuthPreset[]>([])
const modelPresetKey = ref('')
// 后端按配置拼出的地址也返回了，但这里按输入实时算，改一个字就能看到结果
const endpointPreview = computed(() => {
  const base = (modelForm.value.base_url || '').trim().replace(/\/+$/, '')
  const path = (modelForm.value.chat_path || '').trim()
  if (!base) return ''
  if (!path) return base
  return base + (path.startsWith('/') ? path : '/' + path)
})
const isDefaultRequestShape = computed(() =>
  modelForm.value.auth_header === 'Authorization'
  && modelForm.value.auth_scheme === 'Bearer'
  && modelForm.value.chat_path === '/chat/completions'
  && !modelForm.value.stream
)

function applyPreset(key: string) {
  modelPresetKey.value = key
  const preset = modelPresets.value.find(item => item.key === key)
  if (!preset) return
  modelForm.value.auth_header = preset.auth_header
  modelForm.value.auth_scheme = preset.auth_scheme
  modelForm.value.chat_path = preset.chat_path
  modelForm.value.stream = preset.stream
}

function onPresetChange(event: Event) {
  applyPreset((event.target as HTMLSelectElement).value)
}

function onExtraExampleChange(event: Event) {
  const select = event.target as HTMLSelectElement
  const example = extraBodyExamples.find(item => item.key === select.value)
  if (example) modelForm.value.extra_body = example.value
  select.value = ''
}
const modelSuggestions = ref(['zhanlu/deepseek-v4.1-flash', 'glm-5v-turbo', 'glm-5.3-flash'])
const modelApiKeySet = ref(false)
const modelApiKeyMasked = ref('')
const showKey = ref(false)
const savingModel = ref(false)
const testingModel = ref(false)
const settingsError = ref('')
const settingsSaved = ref(false)
const modelTest = ref<ModelTestResult | null>(null)
const live = ref<Record<string, AuditProgressEvent>>({})
const recentChecks = computed(() => Object.values(live.value).sort((a,b)=>(b.current||0)-(a.current||0)))
const finished = computed(() => recentChecks.value.filter(item=>item.type==='audit_complete'))
const currentCheck = computed(() => recentChecks.value.find(item=>item.type==='audit_started'))
const statusOrder = ['failed','needs_review','skipped','passed','not_applicable']
const liveTotal = computed(()=>recentChecks.value[0]?.total || auditItemCount.value)
const streamOffline = ref(false)
const resultError = ref('')
const openingResult = ref(false)
let events: EventSource | null = null
let pollTimer: number | null = null
const terminalStatuses = new Set(['completed', 'completed_with_errors', 'failed', 'cancelled'])
const completedJobStatuses = new Set(['completed', 'completed_with_errors'])
const progressPercent = computed(()=>Math.round(100*(job.value?.progress || 0)))
const stageIndex = computed(()=>completedJobStatuses.has(job.value?.status || '') ? 3 :
  job.value?.stage==='reporting' ? 2 : job.value?.stage==='auditing' ? 1 : 0)
const runningSystemName = computed(() => {
  if (preview.value?.system_name) return preview.value.system_name
  const source = job.value?.source_path?.replace(/\\/g, '/').replace(/\/$/, '')
  return source?.split('/').pop() || '单系统安全稽核'
})
const groupedPreview = computed(() => {
  if (preview.value?.category_statuses?.length) return preview.value.category_statuses
  return Object.entries(preview.value?.category_counts || {}).map(([category_name, amount]) => ({
    category_code: '', category_name, count: amount, missing: false,
  }))
})
const groups = computed(() => [...new Set((summary.value?.audit.items || []).map(item => item.item_id.split('-')[0]))]
  .sort()
  .map(code => ({ code, label: auditGroupLabels[code] || code })))
const filteredItems = computed(() => {
  const query = search.value.trim().toLowerCase()
  return (summary.value?.audit.items || []).filter(item =>
    (!reasonFilter.value || item.analysis?.kind === reasonFilter.value) &&
    (!statusFilter.value || item.status === statusFilter.value) &&
    (!groupFilter.value || item.item_id.startsWith(`${groupFilter.value}-`)) &&
    (!query || [item.item_id,item.item_name,item.message,...(item.issues||[]),...(item.source_documents||[]),extractedPreview(item)].join(' ').toLowerCase().includes(query)),
  ).sort((a,b)=>statusOrder.indexOf(a.status)-statusOrder.indexOf(b.status))
})
const count = (status: string) => summary.value?.audit.counts[status] || 0
// 部署在反向代理的子路径下时所有请求都要带前缀，前缀来自 vite.config.ts 的
// base（打包时写死进产物）。去掉尾部斜杠方便拼接。
const API_BASE = import.meta.env.BASE_URL.replace(/\/$/, '')

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  // 上传文件时 body 是 File/Blob，必须让浏览器自己决定 Content-Type，
  // 硬设成 application/json 会把二进制内容发坏。
  const isBinary = init?.body instanceof FormData || init?.body instanceof Blob
  const headers = new Headers(init?.headers)
  if (!isBinary) headers.set('Content-Type', 'application/json')
  if (init?.method && !['GET', 'HEAD'].includes(init.method.toUpperCase())) headers.set('X-CSRF-Token', props.csrfToken)
  const response = await fetch(`${API_BASE}${path}`, { ...init, headers, credentials: 'same-origin', signal: lifecycle.signal })
  if (response.status === 401) emit('unauthorized')
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: `请求失败：${response.status}` }))
    throw new Error(payload.detail || '请求失败')
  }
  const payload = await response.json()
  if (lifecycle.signal.aborted) throw new Error('页面已关闭')
  return payload
}

async function loadRecent() {
  recentSystems.value = await api<Record<string, string>[]>('/api/systems').catch(() => [])
}

async function loadHistory(offset = 0) {
  const request = ++historyRequest
  historyLoading.value = true
  historyError.value = ''
  try {
    const query = new URLSearchParams({ limit: String(historyLimit), offset: String(offset), search: historyQuery.value })
    const page = await api<{ items: HistoryRecord[]; total: number }>(`/api/history?${query}`)
    if (request !== historyRequest) return
    historyItems.value = page.items; historyTotal.value = page.total; historyOffset.value = offset
  } catch (e) {
    if (request === historyRequest) historyError.value = (e as Error).message
  } finally { if (request === historyRequest) historyLoading.value = false }
}

function enterHistory() {
  switchFeature('history')
  if (view.value === 'history') void loadHistory(historyOffset.value)
}

function searchHistory() {
  historyQuery.value = historySearch.value.trim()
  void loadHistory(0)
}

async function openHistory(record: HistoryRecord) {
  historyOpening.value = record.id; historyError.value = ''
  try { await loadSummary(record.system_id, record.id) }
  catch (e) { historyError.value = (e as Error).message }
  finally { historyOpening.value = '' }
}

async function openRecentResult(system: Record<string, string>) {
  error.value = ''
  try { await loadSummary(system.id) }
  catch (e) { error.value = (e as Error).message }
}

async function loadHealth() {
  const health = await api<{ audit_item_count: number }>('/api/health').catch(() => null)
  auditItemCount.value = health?.audit_item_count || 0
}

async function enterSettings() {
  if (props.user.role !== 'admin') return
  settingsError.value = ''
  settingsSaved.value = false
  modelTest.value = null
  try {
    const config = await api<ModelConfig>('/api/model-config')
    modelForm.value = {
      base_url: config.base_url,
      api_key: '',
      model: config.model,
      timeout_seconds: config.timeout_seconds,
      auth_header: config.auth_header ?? 'Authorization',
      auth_scheme: config.auth_scheme ?? 'Bearer',
      chat_path: config.chat_path ?? '/chat/completions',
      stream: config.stream ?? false,
      max_tokens: config.max_tokens ?? 1024,
      extra_body: config.extra_body ?? '',
      extra_headers: config.extra_headers ?? '',
    }
    modelPresets.value = config.auth_presets?.length ? config.auth_presets : []
    modelPresetKey.value = ''
    modelSuggestions.value = config.suggested_models?.length
      ? config.suggested_models
      : modelSuggestions.value
    modelApiKeySet.value = config.api_key_set
    modelApiKeyMasked.value = config.api_key_masked
    modelForm.value.model = config.model
    modelSuggestions.value = config.suggested_models?.length
      ? config.suggested_models
      : modelSuggestions.value
  } catch (caught) {
    settingsError.value = caught instanceof Error ? caught.message : String(caught)
  } finally {
    // Do not expose editable fields until the saved configuration has loaded;
    // otherwise a late GET response can overwrite text the user just entered.
    view.value = 'settings'
  }
}

async function saveModelConfig() {
  savingModel.value = true
  settingsError.value = ''
  settingsSaved.value = false
  try {
    const config = await api<ModelConfig>('/api/model-config', {
      method: 'PUT', body: JSON.stringify(modelForm.value),
    })
    modelApiKeySet.value = config.api_key_set
    modelApiKeyMasked.value = config.api_key_masked
    modelForm.value.api_key = ''
    settingsSaved.value = true
    await loadHealth()
  } catch (caught) {
    settingsError.value = caught instanceof Error ? caught.message : String(caught)
  } finally {
    savingModel.value = false
  }
}

async function runModelTest() {
  if (testingModel.value) return
  testingModel.value = true
  settingsError.value = ''
  modelTest.value = null
  try {
    modelTest.value = await api<ModelTestResult>('/api/model-config/test', {
      method: 'POST', body: JSON.stringify(modelForm.value),
    })
  } catch (caught) {
    settingsError.value = caught instanceof Error ? caught.message : String(caught)
  } finally {
    testingModel.value = false
  }
}

function receiveEvent(event: MessageEvent) {
  try {
    const item: AuditProgressEvent = JSON.parse(event.data)
    if (!item.item_id || !['audit_started','audit_complete'].includes(item.type)) return
    if (live.value[item.item_id]?.type !== 'audit_complete') live.value[item.item_id] = item
  } catch { /* Ignore heartbeats. */ }
}

async function showJobResult(record: Job) {
  if (openingResult.value) return
  openingResult.value = true
  resultError.value = ''
  try {
    await loadSummary(record.system_id, record.id)
    localStorage.removeItem(jobStorageKey)
  } catch (e) {
    resultError.value = e instanceof Error ? e.message : String(e)
  } finally { openingResult.value = false }
}

async function validateSource() {
  error.value = ''
  preview.value = null
  if (!sourcePath.value.trim()) { error.value = '请输入一个业务系统文件夹的绝对路径'; return }
  validating.value = true
  try {
    preview.value = await api<SourcePreview>('/api/systems/validate', {
      method: 'POST', body: JSON.stringify({ source_path: sourcePath.value.trim() }),
    })
    sourcePath.value = preview.value.source_path
    await nextTick()
    animate('.preview-enter', { opacity: [0, 1], y: [16, 0] }, { duration: .45, delay: stagger(.035) })
  } catch (caught) { error.value = caught instanceof Error ? caught.message : String(caught) }
  finally { validating.value = false }
}

function pickLocalFolder() {
  error.value = ''
  folderInput.value?.click()
}

async function onFolderPicked(event: Event) {
  const input = event.target as HTMLInputElement
  const picked = Array.from(input.files || [])
  // 清空 value，否则再次选同一个文件夹不会触发 change
  input.value = ''
  if (!picked.length) return

  type PickedFile = File & { webkitRelativePath?: string }
  const files = picked as PickedFile[]
  // webkitRelativePath 形如 "某系统/材料/文件.pdf"，第一段就是用户选中的文件夹名
  const rootName = (files[0].webkitRelativePath || files[0].name).split('/')[0]

  preview.value = null
  uploading.value = true
  uploadDone.value = 0
  uploadTotal.value = files.length
  error.value = ''
  try {
    // 并发上传，队列取空即止；顺序无所谓，服务端按相对路径各自落盘。
    // 文件走原始请求体（不走 multipart），目录名和相对路径放查询参数。
    const queue = [...files]
    const worker = async () => {
      while (queue.length) {
        const file = queue.shift()!
        const query = new URLSearchParams({
          folder: rootName,
          relative_path: file.webkitRelativePath || file.name,
        })
        await api<{ ok: boolean }>(`/api/systems/upload?${query}`, { method: 'POST', body: file })
        uploadDone.value += 1
      }
    }
    await Promise.all(Array.from({ length: UPLOAD_CONCURRENCY }, worker))

    const done = await api<{ source_path: string }>('/api/systems/upload/finish', {
      method: 'POST', body: JSON.stringify({ folder: rootName }),
    })
    sourcePath.value = done.source_path
    await validateSource()
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : String(caught)
  } finally { uploading.value = false }
}

async function startJob() {
  if (!preview.value) return
  starting.value = true; error.value = ''
  try {
    job.value = await api<Job>('/api/jobs', {
      method: 'POST', body: JSON.stringify({ source_path: preview.value.source_path }),
    })
    localStorage.setItem(jobStorageKey, job.value.id)
    view.value = 'running'
    connectEvents(job.value.id)
    startPolling(job.value.id)
  } catch (caught) { error.value = caught instanceof Error ? caught.message : String(caught) }
  finally { starting.value = false }
}

function connectEvents(jobId: string) {
  events?.close()
  live.value = {}
  resultError.value = ''
  streamOffline.value = false
  events = new EventSource(`${API_BASE}/api/jobs/${jobId}/events`)
  events.onmessage = event => receiveEvent(event)
  events.onopen = () => { streamOffline.value = false }
  events.onerror = () => { streamOffline.value = true }
  events.addEventListener('end', () => events?.close())
  events.addEventListener('auth_expired', () => { events?.close(); emit('unauthorized') })
}

function startPolling(jobId: string) {
  if (pollTimer) window.clearInterval(pollTimer)
  let polling = false
  const poll = async () => {
    if (polling || pollTimer === null) return
    polling = true
    try {
      const latest = await api<Job>(`/api/jobs/${jobId}`)
      if (pollTimer === null || job.value?.id !== jobId) return
      job.value = latest
      if (terminalStatuses.has(job.value.status)) {
        if (pollTimer) window.clearInterval(pollTimer)
        pollTimer = null
        events?.close()
        if (completedJobStatuses.has(job.value.status)) await showJobResult(job.value)
        else {
          events?.close()
          localStorage.removeItem(jobStorageKey)
        }
      }
    } catch { /* transient polling failure */ } finally { polling = false }
  }
  pollTimer = window.setInterval(poll, 850)
  void poll()
}

async function resumeJob(jobId: string) {
  try {
    const existing = await api<Job>(`/api/jobs/${jobId}`)
    job.value = existing
    if (terminalStatuses.has(existing.status)) {
      if (completedJobStatuses.has(existing.status)) { view.value='running'; await showJobResult(existing) }
      else localStorage.removeItem(jobStorageKey)
      return
    }
    view.value = 'running'; connectEvents(jobId); startPolling(jobId)
  } catch { localStorage.removeItem(jobStorageKey) }
}

async function cancelJob() {
  if (!job.value) return
  job.value = await api<Job>(`/api/jobs/${job.value.id}/cancel`, { method: 'POST' })
  // Keep polling until cancellation or completion is confirmed.
}

async function loadSummary(systemId: string, historicalJobId = '') {
  const data = await api<AuditSummary>(historicalJobId ? `/api/jobs/${historicalJobId}/summary` : `/api/systems/${systemId}/summary`)
  fromHistory.value = view.value === 'history'
  resultJobId.value = historicalJobId
  selectedItem.value = null; selectedDetail.value = null
  search.value = ''; statusFilter.value = ''; groupFilter.value = ''
  reasonFilter.value = ''
  reviews.value = {}
  reportReview.value=undefined
  reportBusy.value=false
  reportError.value=''
  summary.value = data
  view.value = 'results'
  await nextTick()
  window.scrollTo(0,0)
}

async function openDetail(item: AuditItem) {
  selectedItem.value = item; selectedDetail.value = null; detailLoading.value = true
  try { const value = await api<AuditDetail>(resultJobId.value ? `/api/jobs/${resultJobId.value}/audits/${item.item_id}` : `/api/systems/${summary.value!.system.id}/audits/${item.item_id}`)
    if (selectedItem.value === item) selectedDetail.value = value
  }
  catch (caught) { if (selectedItem.value === item) selectedDetail.value = { error: caught instanceof Error ? caught.message : String(caught) } }
  finally { if (selectedItem.value === item) detailLoading.value = false }
}

function resetHome() {
  window.scrollTo(0,0)
  view.value = 'home'; preview.value = null; summary.value = null; job.value = null; error.value = ''
  live.value = {}
  resultError.value = ''
  window.history.replaceState(null, '', window.location.pathname)
  void loadRecent()
}

function reportUrl() { return summary.value ? `${API_BASE}${resultJobId.value ? `/api/jobs/${resultJobId.value}/report` : `/api/systems/${summary.value.system.id}/report`}` : '#' }
function extractedPreview(item: AuditItem) {
  if (!item.extracted_summary?.length) return '未生成提取字段'
  return item.extracted_summary.map(entry => `${entry.field}：${entry.value}`).join(' ｜ ')
}
function inputMaterials(item: AuditItem) {
  const materials = (item.source_documents || []).map(source => {
    const fileName = source.replace(/\\/g, '/').split('/').pop() || source
    return fileName.replace(/\.(?:md|json|docx?|xlsx?|pdf|png|jpe?g)$/i, '')
  }).filter(Boolean)
  return [...new Set(materials)]
}
function inputMaterialLabel(item: AuditItem) {
  const materials = inputMaterials(item)
  return materials.length ? materials.join('、') : '未取得输入材料'
}
function detailFields() {
  const fields = selectedDetail.value?.fields
  return fields && typeof fields === 'object' && !Array.isArray(fields) ? Object.entries(fields as Record<string, unknown>) : []
}
function formatFieldValue(value: unknown) {
  if (value === null || value === undefined || value === '') return '未提取'
  if (typeof value === 'object') return JSON.stringify(value, null, 2)
  if (typeof value === 'boolean') return value ? '是' : '否'
  return String(value)
}
function formatSize(bytes: number) { if (bytes < 1024) return `${bytes} B`; if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`; return `${(bytes / 1048576).toFixed(1)} MB` }
onMounted(async () => {
  if (['#grading-reference','#system-units'].includes(window.location.hash)) view.value = 'grading-reference'
  if (window.location.hash === '#evaluation-tables') view.value = 'grading-assignment'
  if (window.location.hash === '#audit-config' && props.user.role === 'admin') view.value = 'audit-config'
  await Promise.all([loadRecent(), loadHealth()])
  if (view.value === 'history') await loadHistory()
  if (document.querySelector('.brand-lockup')) animate('.brand-lockup', { opacity: [0, 1], x: [-18, 0] }, { duration: .7 })
  const current = localStorage.getItem(jobStorageKey); if (current && view.value === 'home') await resumeJob(current)
})
onBeforeUnmount(() => {
  lifecycle.abort()
  events?.close()
  if (pollTimer) window.clearInterval(pollTimer)
})
</script>

<template>
  <div class="app-shell" @keydown.esc="selectedItem=null">
    <header class="app-header">
      <button class="brand-lockup" :disabled="view==='running'" @click="['generation','filing','compliance','three-sync'].includes(view) ? switchFeature('home') : resetHome()" aria-label="返回首页">
        <svg class="audit-logo" width="34" height="34" viewBox="0 0 36 36" aria-hidden="true">
          <rect width="36" height="36" rx="10" fill="#2164df"/>
          <path d="M18 6L28 10V17Q28 25 18 30Q8 25 8 17V10Z" stroke="white" stroke-width="2" fill="none"/>
          <path d="M13 17L17 21L23 14" stroke="white" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
        <span><strong>浙江移动-定级备案工作台</strong></span>
      </button>
      <span class="account-name"><i>{{user.username.slice(0,1).toUpperCase()}}</i>{{ user.username }}</span><button class="header-link-btn" @click="emit('logout')">退出登录</button>
      <div v-if="!['generation','filing','compliance','three-sync'].includes(view)" class="header-status"><span class="rule-dot"></span><b>{{ auditItemCount || '—' }}</b><small>个稽核项</small></div>
    </header>

    <nav v-if="view !== 'running'" id="main-menu" class="audit-side" aria-label="功能导航">
      <strong>稽核工作台</strong>
      <button :class="{selected:view==='home'||(view==='results' && !fromHistory)}" @click="switchFeature('home')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h14v17H5z M9 2h6v5H9z M8 14l3 3 5-6"/></svg>单系统稽核</button>
      <button :class="{selected:view==='history'||(view==='results' && fromHistory)}" @click="enterHistory"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-7L3 8 M3 3v5h5 M12 7v5l3 2"/></svg>历史记录</button>
      <button :class="{selected:['generation','filing','compliance','three-sync'].includes(view)}" @click="switchFeature(lastGenerationView)"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3H5v18h14V8z M14 3v6h5 M8 13h8 M8 17h5"/></svg>材料生成</button>
      <strong>定级依据</strong>
      <button :class="{selected:view==='grading-reference'}" @click="switchFeature('grading-reference')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3h6v5H9z M12 8v5 M5 16v-3h14v3 M2 16h6v5H2z M16 16h6v5h-6z"/></svg>系统划分</button>
      <button :class="{selected:view==='grading-assignment'}" @click="switchFeature('grading-assignment')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h16v16H4z M4 10h16 M10 4v16 M4 15h16"/></svg>赋值参考</button>
      <template v-if="user.role==='admin'">
        <strong>系统工具</strong>
        <button :class="{selected:view==='audit-config'}" @click="switchFeature('audit-config')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h3l2-3 M11 5h10 M3 13h3l2-3 M11 12h10 M3 20h3l2-3 M11 19h10"/></svg>稽核项中心</button>
        <button v-if="!['generation','filing','compliance','three-sync'].includes(view)" :class="{selected:view==='settings'}" @click="enterSettings"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7h6 M13 7h8 M3 17h10 M17 17h4 M9 5h4v4H9z M13 15h4v4h-4z"/></svg>模型配置</button>
      </template>
    </nav>
    <main>
      <nav v-if="['generation','filing','compliance','three-sync'].includes(view)" class="generation-subnav" aria-label="材料生成类型">
        <button :class="{ active: view === 'generation' }" :aria-current="view === 'generation' ? 'page' : undefined" @click="switchFeature('generation')">定级报告</button>
        <button :class="{ active: view === 'filing' }" :aria-current="view === 'filing' ? 'page' : undefined" @click="switchFeature('filing')">备案信息表</button>
        <button :class="{ active: view === 'compliance' }" :aria-current="view === 'compliance' ? 'page' : undefined" @click="switchFeature('compliance')">符合性评测表</button>
        <button :class="{ active: view === 'three-sync' }" :aria-current="view === 'three-sync' ? 'page' : undefined" @click="switchFeature('three-sync')">三同步报告</button>
      </nav>
      <GradingReference v-if="view === 'grading-reference' || view === 'grading-assignment'" :page="view === 'grading-reference' ? 'units' : 'assignments'" @navigate="switchFeature($event === 'units' ? 'grading-reference' : 'grading-assignment')" @unauthorized="emit('unauthorized')" />
      <AuditItemSettings v-else-if="view === 'audit-config' && user.role === 'admin'" :csrf-token="csrfToken" @saved="loadHealth" @unauthorized="emit('unauthorized')" />
      <ReportGeneration v-else-if="view === 'generation'" ref="generationEditor" :csrf-token="csrfToken" :is-admin="user.role === 'admin'" @unauthorized="emit('unauthorized')" />
      <FilingInformation v-else-if="view === 'filing'" ref="filingEditor" :csrf-token="csrfToken" :is-admin="user.role === 'admin'" @unauthorized="emit('unauthorized')" />
      <ComplianceAssessment v-else-if="view === 'compliance'" ref="complianceEditor" :csrf-token="csrfToken" @unauthorized="emit('unauthorized')" />
      <ThreeSyncReport v-else-if="view === 'three-sync'" ref="threeSyncEditor" :csrf-token="csrfToken" @unauthorized="emit('unauthorized')" />
      <section v-else-if="view === 'home'" class="home-view">
        <div class="launch-console glass-panel">
          <div class="start-title">
            <h2>单系统稽核</h2>
            <p>选择一个业务系统的材料文件夹，核对识别结果后开始稽核。</p>
          </div>
          <div class="folder-zone">
            <svg viewBox="0 0 48 48" width="52" height="52" fill="none" stroke="#2267cb" stroke-width="2" stroke-linejoin="round" aria-hidden="true">
              <path d="M5 37V10Q5 7 8 7H19L24 12H39Q42 12 42 15V37Z" fill="#c8dfff"/>
              <rect x="5" y="16" width="38" height="25" rx="4" fill="#fff"/>
              <path d="M24 35V22M18 28L24 22L30 28"/>
            </svg>
            <div><strong>{{uploading?'正在上传材料':validating?'正在识别材料':'本机文件夹'}}</strong>
              <p>{{uploading?uploadDone+' / '+uploadTotal+' 个文件':'包含子文件夹，上传后自动识别材料类型'}}</p>
              <progress v-if="uploading" :value="uploadDone" :max="uploadTotal" aria-label="上传进度"></progress>
            </div>
            <input ref="folderInput" type="file" webkitdirectory multiple hidden @change="onFolderPicked">
            <button class="choose-directory" @click="pickLocalFolder" :disabled="uploading || validating || starting">选择文件夹</button>
          </div>
          <form class="existing-path" @submit.prevent="validateSource">
            <label for="audit-path">已有材料路径</label>
            <input id="audit-path" v-model="sourcePath" :disabled="uploading || validating || starting" @input="preview=null" placeholder="选择文件夹，或粘贴完整路径" autocomplete="off">
            <button :disabled="validating || uploading || starting || !sourcePath.trim()">{{ validating ? '识别中' : '识别材料' }}</button>
          </form>
          <p v-if="error" role="alert" class="error-banner">{{ error }}</p>
          <div v-if="!preview && !uploading && recentSystems.length" class="recent-files">
            <div><h3>最近稽核</h3><button @click="enterHistory">全部历史记录 →</button></div>
            <button v-for="system in recentSystems.slice(0, 5)" :key="system.id" class="file-link" :title="system.display_name" @click="openRecentResult(system)">
              <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M5 3h9l5 5v13H5z M14 3v6h5 M8 13h8 M8 17h6"/></svg>
              <b>{{systemName(system.display_name)}}</b>
              <time>{{displayTime(system.updated_at)}}</time><span>查看结果 ›</span>
            </button>
          </div>
          <div v-if="preview" class="preview-block">
            <div class="preview-head preview-enter"><div class="system-orb"><span></span></div><div><small>{{ department(preview.department) }}</small><h3>{{ systemName(preview.system_name) }}</h3><p>已识别 {{ preview.present_category_count ?? groupedPreview.length }}/{{ preview.expected_category_count ?? groupedPreview.length }} 类 · 共 {{ preview.recognized_count }} 份文件</p></div><span v-if="preview.has_previous_result" class="overwrite-tag">将覆盖上次结果</span></div>
            <div v-if="preview.missing_categories?.length" class="missing-materials-alert preview-enter"><span class="missing-alert-icon">!</span><div><b>缺少 {{ preview.missing_categories.length }} 类材料</b><p>{{ preview.missing_categories.join('、') }}</p></div></div>
            <div class="category-grid"><div v-for="category in groupedPreview" :key="category.category_code || category.category_name" class="category-chip preview-enter" :class="{ missing: category.missing }"><span>{{ category.category_name }}</span><span class="category-state"><small v-if="category.missing">缺失</small><b v-else>{{ category.count }}</b></span></div></div>
            <details class="document-details preview-enter"><summary>查看识别材料 <span>{{ preview.documents.length }}</span></summary><div class="document-list"><div v-for="doc in preview.documents" :key="doc.relative_path"><span><b>{{ doc.name }}</b><small>{{ doc.category_name }}</small></span><i>{{ formatSize(doc.size) }}</i></div></div></details>
            <button class="primary-action preview-enter" @click="startJob" :disabled="starting"><span>{{ starting ? '正在创建任务…' : '开始稽核' }}</span><i>→</i></button>
          </div>
        </div>
      </section>

      <section v-else-if="view === 'history'" class="audit-history-view glass-panel">
        <div class="panel-top"><div><h1>历史稽核记录</h1><p>按任务查看已保存的结果、提取字段和问题证据</p></div><button class="secondary-action" :disabled="historyLoading" @click="loadHistory(historyOffset)">刷新</button></div>
        <form class="history-search" @submit.prevent="searchHistory"><input v-model="historySearch" maxlength="200" type="search" placeholder="搜索系统名称或任务编号" aria-label="搜索历史记录"><button class="secondary-action" :disabled="historyLoading">搜索</button><button v-if="historyQuery" type="button" class="secondary-action" @click="historySearch='';searchHistory()">清除</button></form>
        <p v-if="historyError" class="error-banner" role="alert">{{ historyError }}</p>
        <p v-if="historyLoading" role="status">正在读取历史记录…</p>
        <div v-else class="history-list"><article v-for="record in historyItems" :key="record.id" class="history-record"><div><h2 :title="record.display_name">{{ systemName(record.display_name) }}</h2><p><time>{{displayTime(record.created_at)}}</time> <span class="task-state" :class="record.status">{{ jobStatusLabels[record.status] || record.status }}</span></p><small>任务编号 {{ record.id }}</small><p v-if="!record.result_available">{{ record.result_message }}</p></div><button class="secondary-action" :disabled="!record.result_available || !!historyOpening" @click="openHistory(record)">{{ historyOpening === record.id ? '读取中…' : '查看结果' }}</button></article><p v-if="!historyItems.length && !historyError">暂无匹配的历史记录</p></div>
        <div class="history-pagination"><span>共 {{ historyTotal }} 条 · 第 {{ Math.floor(historyOffset / historyLimit) + 1 }} 页</span><button class="secondary-action" :disabled="historyLoading || !!historyOpening || historyOffset === 0" @click="loadHistory(historyOffset - historyLimit)">上一页</button><button class="secondary-action" :disabled="historyLoading || !!historyOpening || historyOffset + historyLimit >= historyTotal" @click="loadHistory(historyOffset + historyLimit)">下一页</button></div>
      </section>

      <section v-else-if="view === 'running'" class="running-view">
        <div class="running-heading">
          <div><div class="kicker"><span></span>{{ job ? jobStatusLabels[job.status] || job.status : '准备中' }}</div><h1>{{ systemName(runningSystemName) }}</h1></div>
          <button v-if="job && !terminalStatuses.has(job.status)" class="ghost-danger" @click="cancelJob">取消任务</button>
        </div>
        <div v-if="resultError && job" class="terminal-state glass-panel" role="alert">
          <h3>稽核已完成，结果读取失败</h3><p>{{resultError}}</p>
          <button class="secondary-action" @click="showJobResult(job)">重新读取</button>
          <button class="secondary-action" @click="enterHistory">历史记录</button>
        </div>
        <section v-else class="run-board glass-panel">
          <div class="run-steps">
            <span v-for="(name,index) in ['材料解析','逐项稽核','生成报告']" :key="name" :class="{reached:index<=stageIndex}">
              <i>{{index<stageIndex?'✓':index+1}}</i>{{name}}
            </span>
          </div>
          <div class="run-info"><b>{{ openingResult ? '正在打开报告' : job?.message }}</b><strong>{{progressPercent}}%</strong></div>
          <progress :value="progressPercent" max="100" aria-label="任务整体进度"></progress>
          <div class="run-info"><h2>稽核进度 · {{finished.length}} / {{liveTotal || '—'}}</h2>
            <span v-if="streamOffline" role="status">明细连接中断，正在重连</span>
            <span v-else-if="currentCheck && stageIndex===1">{{currentCheck.item_id}}　{{currentCheck.item_name}}</span>
          </div>
          <div class="check-totals">
            <div v-for="key in statusOrder" :key="key" :class="key">{{statusLabels[key]}} <b>{{finished.filter(row=>row.status===key).length}}</b></div>
          </div>
          <div class="check-log">
            <p v-if="!recentChecks.length">{{stageIndex===0?'解析完成后将列出各项稽核状态':'等待稽核明细'}}</p>
            <div v-for="item in recentChecks" :key="item.item_id">
              <code>{{item.item_id}}</code><span>{{item.item_name}}</span>
              <span class="status-pill" :class="item.status">{{item.status ? statusLabels[item.status] || item.status : (job && terminalStatuses.has(job.status) ? '已停止' : '执行中')}}</span>
            </div>
          </div>
        </section>
        <div v-if="job?.status === 'cancelled' || job?.status === 'failed'" class="terminal-state glass-panel"><h3>{{ job.status === 'cancelled' ? '任务已取消' : '任务执行失败' }}</h3><p>{{ job.error || job.message }}</p><button class="secondary-action" @click="resetHome">返回首页</button></div>
      </section>

      <section v-else-if="view === 'settings'" class="settings-view">
        <div class="settings-heading">
          <div><h1>模型配置</h1><p>全系统统一使用同一个模型，可按服务端支持情况调整模型编码</p></div>
          <button class="secondary-action" @click="resetHome">返回首页</button>
        </div>
        <div class="settings-layout">
          <form class="config-panel glass-panel" @submit.prevent="saveModelConfig">
            <div class="panel-title"><span>接入参数</span><small>密钥仅保存在本机服务端</small></div>
            <label class="config-field"><span>接入地址</span><input v-model.trim="modelForm.base_url" autocomplete="off" spellcheck="false"></label>
            <label class="config-field"><span>API Key</span><div class="key-row"><input :type="showKey ? 'text' : 'password'" v-model.trim="modelForm.api_key" :placeholder="modelApiKeySet ? `已保存 ${modelApiKeyMasked}，留空保持不变` : '填写已轮换的新密钥'" autocomplete="new-password"><button type="button" @click="showKey = !showKey">{{ showKey ? '隐藏' : '显示' }}</button></div></label>
            <label class="config-field"><span>统一模型</span><input v-model.trim="modelForm.model" list="model-code-options" aria-label="统一模型" autocomplete="off" spellcheck="false"><datalist id="model-code-options"><option v-for="model in modelSuggestions" :key="model" :value="model"></option></datalist><small>赋值推荐与稽核共用此配置。可选择 zhanlu/deepseek-v4.1-flash 或输入其他模型编码；图片稽核需模型支持视觉输入。</small></label>
            <label class="config-field"><span>请求超时（秒）</span><input type="number" v-model.number="modelForm.timeout_seconds" min="3" max="300" step="1"></label>
            <div class="config-group" :class="{ custom: !isDefaultRequestShape }">
              <div class="config-group-title">请求形态<small>默认适配 OpenAI 兼容服务；自建网关按需修改，改错了「测试连接」会报出实际请求的地址</small></div>
              <label class="config-field"><span>认证方式</span><select :value="modelPresetKey" @change="onPresetChange"><option value="">自定义</option><option v-for="preset in modelPresets" :key="preset.key" :value="preset.key">{{ preset.label }}</option></select></label>
              <label class="config-field"><span>认证头名称</span><input v-model.trim="modelForm.auth_header" autocomplete="off" spellcheck="false"><small>OpenAI 兼容服务填 Authorization；自定义网关可能是 Authorization-Gateway</small></label>
              <label class="config-field"><span>认证值前缀</span><input v-model.trim="modelForm.auth_scheme" placeholder="留空表示这个头里只放密钥本身" autocomplete="off" spellcheck="false"><small>标准为 Bearer，即 Authorization: Bearer &lt;key&gt;；留空则只发 &lt;key&gt;</small></label>
              <label class="config-field"><span>对话路径</span><input v-model.trim="modelForm.chat_path" placeholder="留空表示接入地址本身就是完整端点" autocomplete="off" spellcheck="false"><small>OpenAI 兼容服务填 /chat/completions；自建网关通常留空</small></label>
              <label class="config-checkbox"><input type="checkbox" v-model="modelForm.stream"><span>使用流式响应（SSE）</span><small>部分网关只接受 stream=true</small></label>
              <label class="config-field"><span>最大输出 token</span><input type="number" v-model.number="modelForm.max_tokens" min="128" max="32768" step="128"><small>思考内容也算在这个额度里。推理模型建议 4096 以上，1024 很容易被思考吃光</small></label>
              <label class="config-field"><span>附加请求参数（JSON）</span><textarea v-model="modelForm.extra_body" rows="4" spellcheck="false" autocomplete="off" placeholder='{"enable_thinking": true}'></textarea><small>厂商特有的参数写这里，原样合并进请求体。<b>填了就完全以它为准</b>，平台不再自动添加思考类参数。思考的开关和强度也在这里控制——各家的参数名并不统一（Qwen 用 enable_thinking + thinking_budget，智谱和 DeepSeek 用 thinking.type + reasoning_effort），写在这里就不用为换模型改代码</small></label>
              <label class="config-field"><span>快速填入</span><select :value="''" @change="onExtraExampleChange"><option value="">— 选一个厂商自动填入上面 —</option><option v-for="example in extraBodyExamples" :key="example.key" :value="example.key">{{ example.label }}</option></select></label>
              <label class="config-field"><span>附加请求头（JSON）</span><textarea v-model="modelForm.extra_headers" rows="2" spellcheck="false" autocomplete="off" placeholder='{"X-Custom-Header": "value"}'></textarea><small>需要额外请求头的网关用；认证头一般用上面的「认证方式」配置即可</small></label>
              <p v-if="modelForm.extra_body.trim()" class="config-endpoint">已启用附加参数，平台不会自动添加 thinking / reasoning_effort，请求体以你写的为准</p>
              <p class="config-endpoint">实际请求：<code>{{ endpointPreview || '（未填写接入地址）' }}</code></p>
            </div>
            <div class="config-actions"><button type="submit" class="primary-action" :disabled="savingModel"><span>{{ savingModel ? '正在保存…' : '保存配置' }}</span></button><button type="button" class="secondary-action" :disabled="testingModel" @click="runModelTest">{{ testingModel ? '测试中…' : '测试连接' }}</button></div>
            <p v-if="settingsError" class="error-banner">{{ settingsError }}</p><p v-else-if="settingsSaved" class="saved-banner">配置已保存，后续稽核将使用这套统一模型配置</p>
          </form>
          <aside class="model-status-panel glass-panel">
            <div class="panel-title"><span>连接状态</span><small>{{ modelForm.model || '未填写模型' }}</small></div>
            <div class="model-status-main" :class="modelTest?.ok ? 'ok' : modelTest ? 'failed' : ''"><i></i><b>{{ modelTest ? (modelTest.ok ? '连接成功' : '连接失败') : (modelApiKeySet ? '密钥已配置' : '等待配置') }}</b></div>
            <p>{{ modelTest?.message || '保存配置后可以发送一次最小请求，确认地址、密钥和模型是否可用。' }}</p>
            <dl><div><dt>模型</dt><dd>{{ modelForm.model || '未填写' }}</dd></div><div><dt>超时</dt><dd>{{ modelForm.timeout_seconds }} 秒</dd></div><div><dt>密钥</dt><dd>{{ modelApiKeySet ? modelApiKeyMasked : '未配置' }}</dd></div></dl>
          </aside>
        </div>
      </section>

      <section v-else-if="summary" class="results-view">
        <div class="result-heading"><div><div class="kicker"><span></span>稽核已完成</div><h1 :title="summary.system.name">{{ systemName(summary.system.name) }}</h1><p><span v-if="department(summary.system.department)">{{department(summary.system.department)}} · </span>{{displayTime(summary.generated_at)}}</p></div><div class="result-actions"><button v-if="fromHistory" class="secondary-action" @click="enterHistory">返回历史</button><button v-else class="secondary-action" @click="resetHome">稽核其他系统</button><a class="primary-link" :href="reportUrl()">下载报告 <i>↓</i></a></div></div>
        <nav class="check-totals result-totals" aria-label="按结果筛选">
          <button v-for="key in ['',...statusOrder]" :key="key" :aria-pressed="statusFilter===key" :class="key" @click="statusFilter=key;reasonFilter=''">
            {{statusLabels[key] || '全部稽核项'}}<b>{{key ? count(key) : summary.audit.item_count}}</b>
          </button>
        </nav>
        <div class="review-kinds" v-if="Object.keys(reviewCounts).length">
          <strong>复核方向</strong>
          <button v-for="(n,k) in reviewCounts" :key="k" :aria-pressed="reasonFilter===k"
            @click="reasonFilter=reasonFilter===k?'':String(k);statusFilter=''">{{k}} · {{n}}</button>
        </div>
        <section v-if="Object.keys(reviewCounts).length" class="briefing">
          <div>
            <button v-if="!reportReview" :disabled="reportBusy" @click="analyzeReport">{{reportBusy?'正在汇总…':reportError?'重新分析':'模型汇总待处理项'}}</button>
            <strong v-else>优先核对建议 · {{reportReview.model}}</strong>
            <span role="status">{{reportError || (reportReview?'点击编号核对首轮证据，建议仅供参考。':'按需发送本次全部待处理项的摘要，归纳共性问题与处理顺序。')}}</span>
          </div>
          <article v-for="(entry,index) in reportReview?.groups" :key="index">
            <b>{{index+1}}. {{entry.summary}}</b>
            <p>{{entry.action}}</p>
            <button v-for="id in entry.ids" :key="id" @click="openEvidence(id)">{{id}}</button>
          </article>
        </section>
        <details v-if="summary.audit.material_checks?.length" class="material-checks glass-panel" aria-label="文件核验">
          <summary>文件核验 · 解析 {{summary.parse.file_count}} 份，失败 {{summary.parse.failed_file_count}} 份　/　{{summary.audit.material_checks.filter(c=>c.status!=='available').length}} 类材料需关注</summary>
          <div class="material-check-grid"><details v-for="check in summary.audit.material_checks" :key="check.material" :open="check.status !== 'available'" class="material-check" :class="check.status">
            <summary><b>{{ check.material }}</b><span>{{ check.message }}</span></summary>
            <p v-if="check.files.length">{{ check.files.join('、') }}</p>
            <p>关联稽核项：{{ check.affected_items.join('、') }}</p>
            <p v-if="check.blocked_items.length">未执行或待确认：{{ check.blocked_items.join('、') }}</p>
          </details></div>
        </details>
        <div class="review-layout">
          <section class="audit-panel glass-panel"><div class="audit-toolbar"><div><div class="panel-title"><span>稽核结果明细</span><small>当前 {{ filteredItems.length }} 项</small></div><p>优先显示待处理项，点击查看问题、来源及提取字段</p></div><div class="filters"><label><i></i><input v-model="search" placeholder="搜索编号、问题或文件"></label><select v-model="groupFilter"><option value="">全部分类</option><option v-for="group in groups" :key="group.code" :value="group.code">{{ group.label }}</option></select><button v-if="search || groupFilter || statusFilter || reasonFilter" class="clear-filters" @click="search='';groupFilter='';statusFilter='';reasonFilter=''">重置筛选</button></div></div>
            <div class="audit-table-head"><span>稽核项</span><span>状态</span><span>稽核结论</span><span></span></div>
            <div class="audit-list"><button v-for="item in filteredItems" :key="item.item_id" class="audit-row" @click="openDetail(item)"><span class="audit-identity"><b class="audit-name">{{ item.item_name }}<AuditMethod :mode="item.audit_method"/></b><small class="audit-input" :title="item.source_documents?.join('\n')"><i>输入</i>{{ inputMaterialLabel(item) }}</small><small v-if="item.check_scope" class="audit-input" :title="item.check_scope.description">{{ item.check_scope.label }}</small><small class="audit-id">{{ item.item_id }}</small></span><span class="status-pill" :class="item.status"><i></i>{{ statusLabels[item.status] || item.status }}</span><span class="audit-message"><b v-if="item.analysis?.kind" class="reason-tag">{{item.analysis.kind}}</b>{{ item.analysis?.title || item.message }} <small v-if="item.issues?.length && !item.analysis?.sections.length">{{ item.issues.length }} 条问题</small></span><i class="row-arrow">→</i></button><div v-if="!filteredItems.length" class="empty-result">没有符合当前筛选条件的结果</div></div>
          </section>
        </div>
      </section>
    </main>

    <Transition name="drawer"><div v-if="selectedItem" class="drawer-backdrop" @click.self="selectedItem = null"><aside class="detail-drawer" :key="selectedItem.item_id"><header><div class="drawer-audit-title"><span><b class="audit-name">{{ selectedItem.item_name }}<AuditMethod :mode="selectedItem.audit_method"/></b><small class="audit-id">{{ selectedItem.item_id }}</small></span><span class="status-pill" :class="selectedItem.status"><i></i>{{ statusLabels[selectedItem.status] }}</span></div><button @click="selectedItem = null" aria-label="关闭详情">×</button></header><div class="drawer-body"><div class="detail-hero concise-result">
          <small>首轮稽核结论 <b v-if="selectedItem.analysis?.kind"> · {{selectedItem.analysis.kind}}</b></small>
          <h2>{{ selectedItem.analysis?.title || selectedItem.message }}</h2>
          <ul v-if="selectedItem.analysis?.facts.length" class="analysis-facts">
            <li v-for="(fact,n) in selectedItem.analysis.facts" :key="n">{{fact}}</li>
          </ul>
          <p v-if="selectedItem.analysis?.action">{{selectedItem.analysis.action}}</p><p v-if="selectedItem.check_scope" class="check-scope"><b>{{ selectedItem.check_scope.label }}</b>：{{ selectedItem.check_scope.description }}</p></div>
        <div v-if="selectedItem.analysis?.sections.length" class="issue-groups">
          <details v-for="section in selectedItem.analysis.sections" :key="section.name">
            <summary>{{section.name}} <b>{{section.count}} {{section.unit || '项'}}</b></summary>
            <div v-for="row in section.rows" :key="row.label">
              <strong>{{row.label}}<template v-if="!section.unit"> · {{row.fields.length}} 项</template></strong>
              <p>{{row.fields.join('、')}}</p>
            </div>
          </details>
        </div>
        <div v-if="selectedItem.analysis?.kind" class="advice-panel">
          <template v-if="review?.advice">
            <strong>模型建议 · {{review.advice.model}}</strong>
            <p>{{review.advice.summary}}</p><p>{{review.advice.action}}</p>
            <small>依据本次稽核记录归纳，未经原件复核，不改变首轮判定。</small>
          </template>
          <template v-else>
            <button :disabled="review?.loading" @click="analyze(selectedItem)">{{review?.loading?'正在分析…':review?.error?'重试分析':'模型分析'}}</button>
            <small role="status">{{review?.error || '将本项摘要及问题样例发送给已配置模型，获取核对建议。'}}</small>
          </template>
        </div>
        <section v-if="selectedItem.checks?.length" class="raw-evidence">
          <h3>组合检查明细</h3>
          <article v-for="(check,i) in selectedItem.checks" :key="i">
            <b>{{check.status==='passed'?'通过':check.status==='failed'?'不通过':'需复核'}} · {{check.image||'条件 '+check.step}}</b>
            <p>{{check.message}}</p><p v-if="check.evidence">正文证据 · {{check.evidence}}</p>
            <p v-if="check.visual">图片识别 · {{check.visual}}</p>
          </article>
        </section>
        <details v-if="selectedItem.analysis && selectedItem.analysis.title!==selectedItem.message" class="raw-evidence">
          <summary>原始结论</summary><p>{{selectedItem.message}}</p>
        </details>
        <div v-if="detailLoading" class="detail-loading"><i></i><span>正在读取字段与稽核证据…</span></div><template v-else><p v-if="selectedDetail?.error" class="error-banner">{{selectedDetail.error}}</p><details class="raw-evidence" :open="!selectedItem.analysis?.sections.length && (selectedItem.issues?.length||0)<=3"><summary>问题与证据 · {{selectedItem.issues?.length||0}}</summary><div v-if="selectedItem.issues?.length" class="issue-stack"><div v-for="issue in selectedItem.issues" :key="issue">{{ issue }}</div></div><p v-else class="no-issue">该稽核项未记录问题。</p></details><section><div class="section-label">来源材料</div><div class="source-stack"><div v-for="source in selectedItem.source_documents" :key="source">{{ source }}</div><p v-if="!selectedItem.source_documents.length">未关联来源文件</p></div></section><details class="raw-evidence" :open="!selectedItem.analysis?.sections.length && detailFields().length<=6"><summary>中间提取内容</summary><div v-if="detailFields().length" class="extracted-field-list"><div v-for="([field, value]) in detailFields()" :key="field"><b>{{ field }}</b><pre>{{ formatFieldValue(value) }}</pre></div></div><p v-else class="no-issue">该稽核项没有生成提取字段。</p></details><details class="technical-details"><summary>查看完整技术 JSON</summary><pre>{{ JSON.stringify(selectedDetail, null, 2) }}</pre></details></template></div></aside></div></Transition>
  </div>
</template>
