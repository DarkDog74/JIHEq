<script setup lang="ts">
import {type DocInput,type Step,describe,tools,newTools,newStep,inputModes} from './flow'
import AuditMethod from './AuditMethod.vue'
import {computed, nextTick, onMounted, ref, watch} from 'vue'
import RuleAssistant from './RuleAssistant.vue'
const props = defineProps<{builtin?:{id:string;name:string;enabled:boolean};csrfToken:string; items:{id:string;name:string;fields?:string[]}[]}>()
const emit = defineEmits<{method:[value:string];saved:[]; unauthorized:[]}>()
type Param = {label:string; type:string; default:string|number|boolean|string[]; min?:number; max?:number; options?:string[]}
type Values = Record<string,Param['default']>
type Rule = {inputs?:DocInput[];steps?:Step[];join?:string;params?:Values;id:string; name:string; source:string; field:string; op:string; value:string; enabled:boolean; actor?:string; time?:string}
type Book = Record<string,{revision:number; versions:Rule[]; draft:Rule|null}>
const book=ref<Book>({}), busy=ref(false), notice=ref(''), search=ref(''), selected=ref('')
type Metadata = {original?:string;template:string; fields:string[]; logic:string; materials:string[]; parameters:Record<string,Param>; defaults:Values; uses_model:boolean; example:object}
const meta=ref<Metadata>({template:'',fields:[],logic:'',materials:[],parameters:{},defaults:{},uses_model:false,example:{}})
function method(op:string){
  const native=['configured','template','native','minimum'].includes(op)
  return (native?meta.value.uses_model:['model','model_flow'].includes(op))?'模型稽核':'规则稽核'
}
function display(val:Param['default']){
  if(Array.isArray(val))return val.join('、')||'未选'
  if(typeof val==='boolean')return val?'是':'否'
  return String(val??'')||'无'
}
function configure(rule:Rule){
  if(!props.builtin || !meta.value.defaults)return rule
  const params=JSON.parse(JSON.stringify(meta.value.defaults))
  if(rule.op==='minimum')params.minimum=Number(rule.value)
  const value=['template','configured'].includes(rule.op)?rule.value:meta.value.template
  return {...rule,op:'configured',field:'',params:{...params,...rule.params},value}
}
function status(data:{applicable?:boolean;review_required?:boolean;passed:boolean;message:string}){
  return (data.applicable===false?'不适用':data.review_required?'需复核':data.passed?'通过':'不通过')+' · '+data.message
}
const ready=ref(false)
function changeOp(){
  const rule=form.value
  rule.params=undefined
  rule.inputs=[]
  rule.steps=rule.op==='flow'?[newStep()]:[]
  rule.join='all' 
  if(rule.op==='configured'){
    form.value=configure({...rule,op:'native'})
    return
  }
  rule.value=rule.op==='template'?meta.value.template:rule.op==='minimum'?'2':''
  rule.field=''
  if(rule.op==='native' && props.builtin)rule.name=props.builtin.name
  if(rule.op==='minimum')sample.value='{"响应级别":[1,2]}'
}
const sample=ref('{"系统名称":"示例系统"}')
function blank(): Rule {
  return {id:'USR-'+Date.now().toString(36).toUpperCase(), name:'', source:'', field:'', op:'flow', join:'all', steps:[newStep()], value:'', enabled:true}
}
const form=ref(blank())
const combined=computed(()=>['flow','model_flow'].includes(form.value.op))
const raw=ref<Record<string,string>>({})
const documents=computed(()=>Array.from(new Set((form.value.inputs||[]).map(x=>x.document).filter(Boolean))))
const typedModel=(key:string)=>['DJ-01','DJ-08','DJ-10','FX-06','FX-11','STB-00','STB-04','YLBG-05'].includes(key)
function addInput(){
  const inputs=form.value.inputs??=[]
  const name='字段'+(inputs.length+1)
  inputs.push({name,document:inputs.at(-1)?.document||'',mode:'label',query:''})
  const step=form.value.steps?.find(s=>!s.source&&!['reason','audit'].includes(s.tool))
  if(step){step.source='DOC';step.field=name}
}
function renameInput(old:string,name:string){
  for(const step of form.value.steps||[]){
    if(step.source==='DOC'&&step.field===old)step.field=name
    if(step.other==='DOC'&&step.target===old)step.target=name
  }
}
function trialData(){
  const mixed=form.value.steps?.some(s=>s.tool!=='reason' && (s.source!=='DOC'||s.other&&s.other!=='DOC'))
  return documents.value.length?{...(mixed?JSON.parse(sample.value):{}),材料:raw.value}:JSON.parse(sample.value)
}
function fieldsOf(id:string){return id==='DOC'?(form.value.inputs||[]).map(x=>x.name):props.items.find(x=>x.id===id)?.fields||[]}
const direct=computed(()=>combined.value && form.value.steps?.length===1 && form.value.steps[0].tool==='document' && !form.value.inputs?.length)
const hasMaterial=computed(()=>form.value.steps?.some(s=>s.tool==='document'))
let alternate:Pick<Rule,'steps'|'inputs'|'join'>|undefined
function changeMode(useDirect:boolean){
  if(!!direct.value===useDirect)return
  const {steps,inputs,join}=form.value
  const next=alternate??{steps:[newStep(useDirect?'document':'required')],inputs:[],join:'all'}
  alternate={steps,inputs,join}
  Object.assign(form.value,next)
}
function createFlow(){
  open()
  form.value.op='model_flow'
  form.value.join='all'
  form.value.steps=[newStep('document')]
}
const isModel=(step:Step)=>['document','semantic','vision','reason'].includes(step.tool)
const previousTools=new WeakMap<Step,Map<string,Step>>()
function chooseTool(step:Step, tool:string){
  if(step.tool===tool)return
  if(tool==='document' && form.value.steps?.length===1 && !form.value.inputs?.length){changeMode(true);return}
  const cache=previousTools.get(step)??new Map<string,Step>()
  cache.set(step.tool,{...step})
  previousTools.set(step,cache)
  const next=cache.get(tool)??newStep(tool)
  if(!['vision','document'].includes(tool) && !['vision','document'].includes(step.tool)){
    next.source=step.source
    next.field=step.field
  }
  Object.assign(step,next)
}
function buildSample(){
  const data:Record<string,Record<string,unknown>>={}
  for(const step of form.value.steps||[]){
    for(const [id,key] of [[step.source,step.field],[step.other,step.target]]){
      if(!id||!key||id==='DOC')continue
      data[id]??={}
      data[id][key]=step.tool==='set'?['示例']:step.tool==='days'?'2026-01-01':'示例'
    }
  }
  sample.value=JSON.stringify(data,null,2)
}
watch(()=>[form.value.steps?.map(s=>s.tool+s.source).join(','),form.value.inputs?.map(x=>x.mode).join(',')],()=>{
  if(combined.value)form.value.op=form.value.inputs?.some(x=>x.mode==='model')||form.value.steps?.some(s=>isModel(s)||s.tool==='audit'&&typedModel(s.source))?'model_flow':'flow'
})
const current=computed(()=>book.value[selected.value])
const activeRule=computed(()=>{
  const versions=current.value?.versions||[]
  if(!props.builtin)return null
  const v=versions[versions.length-1]||{...form.value,op:'native',params:undefined,name:props.builtin.name}
  return ['native','minimum','template','configured'].includes(v.op)?configure(v):v
})
const switchMessage=ref('')
async function switchLive(id:string,live:Rule){
  if(busy.value)return
  busy.value=true
  switchMessage.value=''
  const entry=book.value[id]
  try{
    const response=await fetch(import.meta.env.BASE_URL+'api/rules',{
      method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':props.csrfToken},
      body:JSON.stringify({action:live.enabled?'disable':'enable',rule:live,revision:entry.revision})})
    if(response.status===401)emit('unauthorized')
    const data=await response.json()
    if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'启停失败，请刷新后重试')
    book.value[id]=data[id]
    if(selected.value===id && !entry.draft)form.value.enabled=!live.enabled
    switchMessage.value=live.name+' 已'+(live.enabled?'停用':'启用')+'，对新任务生效。'+(entry.draft?'草稿保留原设置。':'')
    emit('saved')
  }catch(e){
    switchMessage.value=e instanceof Error?e.message:'启停失败，请检查服务连接'
  }finally{busy.value=false}
}
const editingCustom=ref(false)
const kind=ref(''), state=ref('')
const listTop=ref<HTMLElement>()
const editTop=ref<HTMLElement>()
let lastEdit:HTMLElement|null=null
function editCustom(id:string,event:Event){
  lastEdit=event.currentTarget as HTMLElement
  open(id)
  nextTick(()=>editTop.value?.scrollIntoView({block:'start'}))
}
async function returnToList(){
  editingCustom.value=false
  notice.value=''
  await nextTick()
  if(lastEdit?.isConnected)lastEdit.focus()
  else listTop.value?.focus()
}
const customItems=computed(()=>Object.entries(book.value).filter(([id])=>id.startsWith("USR-")).map(([id,e])=>{
  const live=e.versions[e.versions.length-1]
  return {id,live,mode:method((e.draft||live).op),name:(e.draft||live).name,draft:!!e.draft,count:e.versions.length}
}))
const rows=computed(()=>customItems.value.filter(r=>
  (r.id+r.name+(r.live?.name||'')).toLowerCase().includes(search.value.trim().toLowerCase())
  && (!kind.value||r.mode===kind.value)
  && (!state.value||state.value===(!r.live?'未发布':r.live.enabled?'启用':'停用'))))

watch(form,()=>notice.value='',{deep:true,flush:'sync'})
function applySuggestion(rule:Rule,example?:Record<string,unknown>){
  alternate=undefined
  form.value={...rule}
  if(example?.材料 && typeof example.材料==='object')raw.value=example.材料 as Record<string,string>
  if(example && Object.keys(example).length)sample.value=JSON.stringify(example,null,2)
  notice.value='已填入建议，请核对后保存或发布。'
}
const uploads=ref<File[]>([])
const uploadKey=ref(0)
const trialResult=ref('')
type Preview={name:string;text:string;count:number;tables:number;sections:{title:string;start:number;end:number;image_ids?:string[]}[];images:{id:string;section:string;line:number;thumbnail:string}[]}
const preview=ref<Preview>()
watch([uploads,()=>form.value.id,()=>form.value.steps?.[0]?.document],()=>preview.value=undefined)
const materialHints=computed(()=>Array.from(new Set([...documents.value,...(form.value.steps?.filter(s=>s.tool==='document').map(s=>[s.document,s.chapter].filter(Boolean).join(' · '))||[]),...(form.value.steps?.filter(s=>s.tool==='vision').map(s=>s.source+' · '+(s.chapter||'默认范围'))||[]),...(props.builtin?meta.value.materials??[]:[])])))
function pickFiles(event:Event){
  uploads.value=Array.from((event.target as HTMLInputElement).files||[])
  trialResult.value=''
}
watch(form,()=>trialResult.value='',{deep:true})
function open(id='', version?:Rule){
  alternate=undefined
  if(!props.builtin){
    editingCustom.value=true
    switchMessage.value=''
    if(!id)lastEdit=null
  }
  uploads.value=[]
  uploadKey.value++
  pane.value='edit'
  raw.value={}
  const e=book.value[id]
  selected.value=id
  form.value=JSON.parse(JSON.stringify(version||e?.draft||e?.versions[e.versions.length-1]||blank()))
  if(props.builtin && ['native','template','minimum','configured'].includes(form.value.op)){
    form.value=configure(form.value)
    sample.value=JSON.stringify(meta.value.example||{},null,2)
  }else if(combined.value)buildSample()
  else sample.value='{"系统名称":"示例系统"}'
  notice.value=''
}
type TrialStep={status:string;message:string;date?:string;visual?:string;evidence?:string;image?:string}
function formatTrial(data:Parameters<typeof status>[0] & {steps?:TrialStep[];baseline?:Parameters<typeof status>[0]}){
  if(!data.steps)return data.baseline?'系统默认 · '+status(data.baseline)+'\n当前编辑 · '+status(data):status(data)
  const summary=data.review_required?'需复核':data.passed?'通过':'不通过'
  const count=data.steps.filter(x=>x.image).length
  const details=data.steps.map(x=>[
    ({passed:'通过',review:'需复核',failed:'不通过'} as Record<string,string>)[x.status]+' · '+x.message,
    x.date&&'日期 · '+x.date,x.visual&&'图片所见 · '+x.visual,
    x.evidence&&'正文依据 · '+x.evidence
  ].filter(Boolean).join('\n'))
  return [summary+(count?' · 定位到 '+count+' 张图片':''),...details].join('\n\n')
}
async function uploadTrial(inspect=false){
  if(uploads.value.length>12 || uploads.value.reduce((n,f)=>n+f.size,0)>50*1024*1024){
    trialResult.value='最多选择 12 份材料，总计不超过 50 MB'
    return
  }
  const body=new FormData()
  body.append('rule',JSON.stringify(inspect?{...form.value,name:form.value.name||'材料预览'}:form.value))
  for(const file of uploads.value)body.append('files',file)
  busy.value=true
  notice.value=''
  trialResult.value=inspect?'正在生成材料预览…':'正在解析材料并执行当前稽核项，请稍候…'
  try{
    const response=await fetch(import.meta.env.BASE_URL+'api/rules/document-test'+(inspect?'?preview=true':''),{
      method:'POST',body,headers:{'X-CSRF-Token':props.csrfToken}})
    if(response.status===401)emit('unauthorized')
    const data=await response.json()
    if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'请检查稽核项与材料')
    if(inspect){preview.value=data;trialResult.value='';return}
    trialResult.value=formatTrial(data)
  }catch(e){
    trialResult.value=e instanceof Error?e.message:'测试失败，请检查服务连接'
  }finally{busy.value=false}
}
async function send(action='', version?:Rule){
  if(action==='publish'&&props.builtin&&!version&&['model','required','contains','equals'].includes(form.value.op)
    &&!confirm('此操作将替换原判定，只保留原材料提取方式。确认继续？'))return
  if(action==='publish'&&!confirm(version?'将历史配置作为新版本发布，当前草稿将被替换。继续？':'发布后对全平台新任务生效，继续？'))return
  busy.value=true
  trialResult.value=''
  notice.value=''
  try{
    const body=action?JSON.stringify({action,rule:version||form.value,revision:current.value?.revision||0,
      sample:action==='test'?trialData():{}}):undefined
    const r=await fetch(import.meta.env.BASE_URL+'api/rules',{method:action?'POST':'GET',body,
      headers:{'Content-Type':'application/json','X-CSRF-Token':props.csrfToken}})
    if(r.status===401)emit('unauthorized')
    const data=await r.json()
    if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:'请检查名称、编号及样本 JSON 对象')
    if(action==='test'){
      notice.value=formatTrial(data)
      return
    }
    book.value=data
    if(!action && props.builtin){
      const {id,name}=props.builtin
      const info=await fetch(import.meta.env.BASE_URL+'api/rules/builtin/'+id)
      if(!info.ok)throw Error('无法读取内置稽核项，请刷新后重试')
      meta.value=await info.json()
      if(data[id])open(id)
      else {
        selected.value=id
        form.value={id,name,source:id,field:'',enabled:true,op:meta.value.template?'template':id==='YJYA-03'?'minimum':'native',value:''}
        changeOp()
        if(meta.value.defaults){form.value=configure(form.value);sample.value=JSON.stringify(meta.value.example,null,2)}
      }
      ready.value=true
    }
    if(action){
      open(form.value.id)
      notice.value=action==='draft'?'草稿已保存，线上版本未变':'已发布 V'+current.value.versions.length
      if(action==='publish'){emit('method',method(form.value.op));emit('saved')}
    }
  }catch(e){notice.value=e instanceof SyntaxError?'请填写有效的 JSON 对象':String(e)}
  finally{busy.value=false}
}
const pane=ref('edit')
defineExpose({createFlow,editingCustom})
onMounted(()=>send())
</script>
<template>
<section class="center">
  <div v-if="!builtin && !editingCustom" class="custom-list">
    <div class="filters">
      <input type="search" ref="listTop" v-model="search" aria-label="搜索自定义稽核项" placeholder="搜索编号或名称">
      <select v-model="kind" aria-label="稽核类型"><option value="">全部类型</option><option v-for="k in ['模型稽核','规则稽核']" :key="k" :value="k">{{k}} · {{customItems.filter(r=>r.mode===k).length}}</option></select>
      <select v-model="state" aria-label="启停筛选"><option value="">全部状态</option><option>启用</option><option>停用</option><option>未发布</option></select>
      <button @click="search=kind=state=''">重置筛选</button>
    </div>
    <p>找到 {{rows.length}} 项 · 启停仅影响新任务。编辑稽核项可修改条件和试跑。</p>
    <div class="audit-settings-toolbar"><strong>已启用 {{customItems.filter(r=>r.live?.enabled).length}} / {{customItems.length}} 项</strong>
      <span>未发布 {{customItems.filter(r=>!r.live).length}} 项</span>
    </div>
    <p v-if="switchMessage || notice" role="status">{{switchMessage || notice}}</p>
    <fieldset v-if="rows.length" :disabled="busy">
      <legend>自定义稽核项 · {{rows.length}}</legend>
      <div v-for="row in rows" :key="row.id" class="rule-row item-row">
        <div class="identity"><b>{{row.id}}</b> <AuditMethod :mode="row.mode"/> {{row.name}}
          <small v-if="row.draft && row.live">有草稿 · 已发布版本为「{{row.live.name}}」</small>
        </div>
        <span>{{row.live?'V'+row.count+(row.live.enabled?' 启用':' 停用'):'未发布 · 草稿'}}</span>
        <button v-if="row.live" class="switch-live" :class="{stop:row.live.enabled}"
          :title="(row.live.enabled?'停用':'启用')+'已发布版本 · '+row.live.name"
          @click="switchLive(row.id,row.live)">{{row.live.enabled?'停用':'启用'}}</button>
        <button @click="editCustom(row.id,$event)">编辑稽核项</button>
      </div>
    </fieldset>
    <p v-else-if="!notice">{{busy?'正在加载…':customItems.length?'暂无匹配的稽核项':'暂无自定义稽核项，点击上方「新增稽核项」开始。'}}</p>
  </div>
  <div v-if="editingCustom && !builtin" class="custom-back" ref="editTop">
    <button :disabled="busy" @click="returnToList">← 返回列表</button>
    <strong>{{form.id}} · {{form.name||'新建稽核项'}}</strong>
  </div>
  <div v-if="builtin || editingCustom" class="layout">
    <fieldset :disabled="busy || (!!builtin && !ready)">
      <header><strong>{{selected?'编辑稽核项':'新建稽核项'}}<AuditMethod :mode="method(form.op)"/></strong>
        <button v-if="selected && !builtin" @click="selected='';form={...form,id:blank().id,name:form.name+' 副本'}">复制为新稽核项</button></header>
      <nav class="panes" aria-label="编辑流程">
        <button v-if="builtin" :aria-pressed="pane==='original'" @click="pane='original'">原始稽核项与对照</button>
        <button :aria-pressed="pane==='edit'" @click="pane='edit'">编辑条件</button>
        <button :aria-pressed="pane==='test'" @click="pane='test'">单条试跑</button>
        <button :aria-pressed="pane==='history'" @click="pane='history'">版本记录 · {{current?.versions.length||0}}</button>
      </nav>
      <section v-show="pane==='original'" v-if="builtin && meta.logic" class="logic">
        <strong>系统原始稽核项 · {{builtin.id}}<AuditMethod :mode="method('native')"/></strong>
        <h3>{{builtin.name}}</h3>
        <p>{{meta.original || meta.logic}}</p>
        <small v-if="meta.original">{{builtin.id==='YLBG-06'?'按原判定代码整理':'项目《稽核逻辑》原文'}} · 只读</small>
        <small>材料来源 · {{meta.materials.join('、') || '系统材料目录'}}</small>
        <p v-if="meta.original">{{meta.logic}}</p>
        <details v-if="meta.template"><summary>查看系统原始提示词</summary><p>{{meta.template}}</p></details>
        <template v-if="activeRule">
          <h3>配置对照 · {{current?.versions.length?'已发布 V'+current.versions.length:'尚未发布修改'}}</h3>
          <p v-if="activeRule.op!=='configured'">已发布版本使用替换判定 · {{activeRule.op}} {{activeRule.field}} {{activeRule.value}}</p>
          <table><thead><tr><th>条件</th><th>系统原版</th><th>已发布配置</th><th>当前编辑</th></tr></thead>
            <tbody><tr v-for="(item,k) in meta.parameters" :key="k">
            <td>{{item.label}}</td><td>{{display(item.default)}}</td>
            <td>{{activeRule.params?display(activeRule.params[k]):'已替换'}}</td>
            <td>{{form.params?display(form.params[k]):form.op==='native'?'恢复默认':'已替换'}}</td>
            </tr></tbody>
          </table>
          <details v-if="activeRule.value && activeRule.value!==meta.template"><summary>查看已发布提示词或比较值</summary><p>{{activeRule.value}}</p></details>
        </template>
      </section>
      <div v-show="pane==='edit'">
      <p v-if="builtin && meta.logic" class="logic">{{meta.logic}}</p>
      <p v-if="builtin">直接修改下方判定条件，或让 DSH 起草。草稿不会生效，发布后仅影响新任务。</p>
      <div v-if="!builtin && combined" class="method-choice" role="group" aria-label="配置方式">
        <button :aria-pressed="!!direct" @click="changeMode(true)">直接描述要求</button>
        <button :aria-pressed="!direct" @click="changeMode(false)">组合条件</button>
        <small>{{direct?'指定材料和检查范围，用自己的话描述通过条件和例外情况。':'组合已有稽核能力、提取新字段或设置判断条件。'}}</small>
      </div>
      <div v-if="!builtin && combined && form.steps?.length===1 && !direct" class="method-choice" role="group" aria-label="稽核方式">
        <strong>稽核方式</strong>
        <button :aria-pressed="!isModel(form.steps[0])" @click="isModel(form.steps[0]) && chooseTool(form.steps[0],'required')">规则稽核</button>
        <button :aria-pressed="isModel(form.steps[0])" @click="!isModel(form.steps[0]) && chooseTool(form.steps[0],'semantic')">模型稽核</button>
        <small>{{isModel(form.steps[0])?'选择文本判断或图文一致性，填写模型提示词。':'按字段条件直接判定。添加条件后可混合使用两种方式。'}}</small>
      </div>

      <RuleAssistant :parameters="meta.parameters" :form="form" :builtin="!!builtin" :csrf-token="csrfToken" @apply="applySuggestion" @unauthorized="emit('unauthorized')" />
      <div class="pair">
        <label>编号<input v-model.trim="form.id" :disabled="!!selected" placeholder="USR-001"></label>
        <label>稽核项名称<input v-model.trim="form.name" maxlength="100" placeholder="填写稽核项名称"></label>
      </div>
      <p v-if="builtin">当前生效配置 · {{current?.versions.length?'V'+current.versions.length:'系统默认'}} {{current?.draft?' · 正在编辑草稿':''}} {{builtin.enabled?'':' · 此项未勾选'}}<br>提取字段 · {{meta.fields.join('、') || '以任务提取结果为准'}}</p>
      <label v-else-if="!combined">字段来源 · 复用内置稽核项的提取器，独立执行
        <select v-model="form.source"><option value="">选择稽核项</option>
          <option v-for="i in items" :key="i.id" :value="i.id">{{i.id}} · {{i.name}}</option>
        </select>
      </label>
      <section v-if="form.op==='configured' && form.params" class="parameters">
        <header><strong>判定条件</strong><button @click="form=configure({...form,name:builtin?.name||form.name,op:'native',params:undefined})">恢复默认值</button></header>
        <div v-for="(item,key) in meta.parameters" :key="key" class="param">
          <div><b>{{item.label}}</b><small>默认 · {{display(item.default)}}</small>
            <small v-if="activeRule?.params && JSON.stringify(activeRule.params[key])!==JSON.stringify(form.params[key])" class="changed">修改前 · {{display(activeRule.params[key])}}</small></div>
          <div v-if="item.type==='selection'" class="choices">
            <label v-for="opt in item.options" :key="opt"><input type="checkbox" v-model="form.params[key]" :value="opt"> {{opt}}</label>
          </div>
          <label v-else-if="item.type==='boolean'"><input type="checkbox" v-model="form.params[key]" :aria-label="item.label"> {{form.params[key]?'是':'否'}}</label>
          <input v-else-if="item.type==='integer'" type="number" step="1" :aria-label="item.label" v-model.number="form.params[key]" :min="item.min" :max="item.max">
          <textarea v-else :value="String(form.params[key])" @input="form.params[key]=($event.target as HTMLTextAreaElement).value" rows="3" :aria-label="item.label"></textarea>
        </div>
        <label v-if="meta.template">原模型提示词 · 保留占位符和输出格式<textarea v-model="form.value" rows="12"></textarea></label>
      </section>
      <section v-if="combined && !direct" class="logic">
        <header><strong>提取新字段</strong><button :disabled="(form.inputs?.length||0)>=12" @click="addInput">＋ 新字段</button></header>
        <p>可直接指定本系统的材料和提取方法。已有字段可在下方直接选择。</p>
        <article v-for="(x,i) in form.inputs" :key="i" class="parameters">
          <header><strong>字段 {{i+1}}</strong><button @click="form.inputs?.splice(i,1)">删除字段</button></header>
          <div class="pair"><label>材料名称<input v-model.trim="x.document" placeholder="填写材料名称或文件名关键词"></label>
          <label>新字段名<input :value="x.name" @input="renameInput(x.name,($event.target as HTMLInputElement).value);x.name=($event.target as HTMLInputElement).value"></label></div>
          <label>提取方法<select v-model="x.mode"><option v-for="(name,key) in inputModes" :key="key" :value="key">{{name}}</option></select></label>
          <label>{{x.mode==='model'?'提取要求':x.mode==='section'?'章节标题关键词':x.mode==='column'?'列名':'原文标签（不含冒号）'}}<textarea v-model="x.query" :rows="x.mode==='model'?3:1"></textarea></label>
          <small v-if="x.mode==='model'">会将所选材料的解析文本发送到平台配置的模型，最多 24000 字符。</small>
        </article>
      </section>
      <details :open="form.op!=='configured'" class="mode"><summary>{{builtin?"高级设置 · 替换整条判定":"判断条件"}}</summary>
      <div v-if="!combined" class="pair">
        <label>判断方式<select v-model="form.op" @change="changeOp">
          <option v-if="builtin && meta.defaults" value="configured">保留原逻辑并编辑参数</option>
          <option v-if="builtin" value="native">使用系统默认判定</option>
          <option v-if="meta.template && !meta.defaults" value="template">调整原提示词</option>
          <option v-if="!meta.defaults && builtin?.id==='YJYA-03'" value="minimum">调整响应级别数量</option>
          <option v-if="!builtin" :value="form.op==='model_flow'?'model_flow':'flow'">使用条件编辑器</option><option value="required">非空</option><option value="equals">等于</option>
          <option value="contains">包含</option><option value="model">模型判断</option>
        </select></label>
        <label v-if="!combined && !['native','template','minimum','configured'].includes(form.op)">字段路径<input v-model.trim="form.field" :placeholder="form.op==='model'?'留空使用全部字段':'填写字段名，多级路径用点分隔'"></label>
      </div>
      <section v-if="combined && form.steps" class="logic">
        <p v-if="!direct">一条条件即可保存。需要同时检查多项内容时，点击「添加条件」。</p>
        <label v-if="form.steps.length>1">组合判定<select v-model="form.join"><option value="all">全部条件满足</option><option value="any">任一条件满足</option></select></label>
        <article v-for="(step,i) in form.steps" :key="i" class="parameters">
          <header v-if="!direct"><strong>条件 {{i+1}}</strong><button :disabled="form.steps.length===1" @click="form.steps.splice(i,1)">移除</button></header>
          <div v-if="form.steps.length>1" class="method-choice">
            <button :aria-pressed="!isModel(step)" @click="isModel(step) && chooseTool(step,'required')">规则稽核</button>
            <button :aria-pressed="isModel(step)" @click="!isModel(step) && chooseTool(step,'semantic')">模型稽核</button>
          </div>
          <label v-if="!direct">检查工具<select :value="step.tool" @change="chooseTool(step,($event.target as HTMLSelectElement).value)"><option v-for="(label,k) in (step.tool==='vision'?tools:newTools)" :key="k" :value="k">{{label}}</option></select></label>
          <div v-if="step.tool==='document'">
            <div class="pair">
              <label>材料名称<input v-model.trim="step.document" maxlength="160" placeholder="填写文件名或唯一关键词"></label>
              <label>检查章节（可选）<input v-model.trim="step.chapter" maxlength="100" placeholder="填正文标题，留空检查全文"></label>
            </div>
            <label><input type="checkbox" v-model="step.pictures"> 逐张核对嵌入图片与正文</label>
            <small>检查章节限定目标图片。未指定时会核对全文图片。</small>
            <label>辅助证据范围<select v-model="step.evidence_scope">
              <option value="full">参考全文文字</option><option value="target">仅重点范围文字</option><option value="chapter">另选辅助章节</option>
            </select></label>
            <template v-if="step.evidence_scope && step.evidence_scope!=='target'">
              <label><input type="checkbox" v-model="step.evidence_images"> 附带辅助章节图片（最多 6 张，仅供参考）</label>
              <label v-if="step.evidence_scope==='chapter'||step.evidence_images">辅助章节标题<input v-model.trim="step.evidence_chapter" maxlength="100"></label>
            </template>
            <label>关联关键词（可选）<input v-model.trim="step.references" maxlength="300" placeholder="从全文补充相关信息，多个关键词用逗号分隔"></label>
            <small>每个关键词都需要在正文中出现。匹配行将与检查范围一起提供给模型。</small>
            <label>稽核要求<textarea rows="6" maxlength="3000" v-model="step.value" placeholder="说明要核对的内容、判断依据、例外情况，以及哪些情形需要人工复核。"></textarea></label>
            <small>支持 DOCX、PDF 和 UTF-8 文本。所选内容最多 24000 字，逐图核对最多 30 张嵌入图片。</small>
          </div>
          <div v-else-if="step.tool==='vision'">
            <strong>原有图文核对 · {{step.source}}</strong>
            <label>检查章节标题<input v-model.trim="step.chapter" maxlength="100" placeholder="填写正文中的章节标题"></label>
            <p>{{step.chapter?'仅核对指定章节的图片，并参考日期和图片附近文字。':'未指定章节时沿用原提取器的范围。'}}</p>
            <label><input type="checkbox" v-model="step.require_date"> 必须有日期，缺失时转人工复核</label>
          </div>
          <p v-else-if="step.tool==='reason'">使用上方全部新字段，可在提示词中写明字段之间的关系、例外和判定标准。</p>
          <label v-else-if="step.tool==='audit'">内置判定工具<select v-model="step.source"><option value="">选择内置项</option><option v-for="x in items" :key="x.id" :value="x.id">{{x.id}} · {{x.name}}</option></select></label>
          <template v-else>
            <label>来源稽核项<select v-model="step.source" @change="step.field=''"><option value="">选择提取器</option><option v-if="form.inputs?.length" value="DOC">当前稽核项的新字段</option><option v-for="x in items" :key="x.id" :value="x.id">{{x.id}} · {{x.name}}</option></select></label>
            <label>来源字段<select v-model="step.field"><option value="">选择字段</option><option v-for="x in fieldsOf(step.source)" :key="x">{{x}}</option></select></label>
          </template>
          <template v-if="['equal','not_equal','days','set'].includes(step.tool)">
            <label>对照稽核项<select v-model="step.other" @change="step.target=''"><option value="">选择提取器</option><option v-if="form.inputs?.length" value="DOC">当前稽核项的新字段</option><option v-for="x in items" :key="x.id" :value="x.id">{{x.id}} · {{x.name}}</option></select></label>
            <label>对照字段<select v-model="step.target"><option value="">选择字段</option><option v-for="x in fieldsOf(step.other)" :key="x">{{x}}</option></select></label>
          </template>
          <label v-if="['min','max'].includes(step.tool)">数值阈值<input v-model="step.value" inputmode="decimal"></label>
          <label v-if="['contains','equals','days'].includes(step.tool)">{{step.tool==='days'?'对照日期减来源日期，允许 0 至以下天数':step.tool==='equals'?'指定值':'关键词'}}<input v-model="step.value"></label>
          <label v-if="['contains','equals','equal','not_equal','set'].includes(step.tool)"><input type="checkbox" v-model="step.normalize"> 忽略空白及英文大小写，统一全半角</label>
          <label v-if="['semantic','vision','reason'].includes(step.tool)">模型提示词（模型判定要求）<textarea rows="5" placeholder="说明需要检查的内容、通过条件、例外和证据要求" v-model="step.value"></textarea></label>
        </article>
        <button v-if="!form.inputs?.length && form.steps.length===1 && !form.steps[0].source" @click="form.op='required';changeOp()">高级 · 手填字段路径</button>
        <button v-if="direct" class="primary" @click="pane='test'">上传材料试跑</button>
        <button v-if="!direct" :disabled="form.steps.length>=10" @click="form.steps.push(newStep())">＋ 添加条件</button>
        <p v-if="form.op==='model_flow'">执行时会向平台配置的模型发送所选文本或图片与关联正文。</p>
      </section>
      <p v-if="builtin && !['native','template','minimum','configured'].includes(form.op)">当前选择会替换原判定，仅保留原字段提取。可通过发布“使用系统默认判定”恢复。</p>
      <p v-if="form.op==='native'">保留原程序逻辑。可切换判断方式配置新的判定条件，发布默认判定可恢复初始判定条件和名称。</p>
      <label v-else-if="form.op==='template'">原提示词 · 保留占位符及输出格式<textarea v-model="form.value" rows="12"></textarea></label>
      <label v-else-if="form.op==='minimum'">至少包含的不同响应级别数量
        <select v-model="form.value" @change="form.name='检查应急预案是否包含至少'+form.value+'个不同级别的响应描述'"><option v-for="n in 4" :key="n" :value="String(n)">{{n}}</option></select></label>
      <label v-else-if="form.op==='model'">模型提示词<textarea v-model="form.value" rows="5" placeholder="描述判断标准、例外条件和证据要求"></textarea></label>
      <label v-else-if="!combined && !['required','configured'].includes(form.op)">比较值<input v-model="form.value"></label>
      </details>
      <label v-if="!builtin"><input type="checkbox" v-model="form.enabled"> 发布后启用</label>
      </div>
      <div v-show="pane==='test'">
      <section class="logic upload-test">
        <strong>上传文档进行单项稽核</strong>
        <p v-if="materialHints.length">所需材料 · {{materialHints.join('、')}}</p>
        <p v-if="direct">文件名应包含所填材料名称。支持 DOCX、PDF、TXT 和 Markdown。图片核对请上传含嵌入图片的 DOCX 或 PDF。</p>
        <p v-else>文件名请保留材料名称。可多选 Word、WPS、Excel 或 PDF，最多 12 份，共 50 MB。仅使用新字段的稽核项也支持 UTF-8 的 TXT 和 Markdown。</p>
        <input :key="uploadKey" type="file" multiple aria-label="选择测试文档" accept=".doc,.docx,.wps,.xls,.xlsx,.pdf,.txt,.md" @change="pickFiles">
        <ul><li v-for="(file,i) in uploads" :key="i">{{file.name}} · {{Math.ceil(file.size/1024)}} KB</li></ul>
        <p>仅运行当前编辑的稽核项，不发布、不创建正式任务。涉及模型的检查会向已配置的模型发送相关内容。</p>
        <button v-if="direct" :disabled="!uploads.length || busy" @click="uploadTrial(true)">预览解析结果</button>
        <section v-if="direct && preview && form.steps?.[0]" class="preview">
          <strong>{{preview.name}} · {{preview.sections.length}} 个标题 · {{preview.tables}} 个表格块 · {{preview.count}} 张图片</strong>
          <p>预览不调用模型。可点击标题指定重点检查章节。</p>
          <button v-for="sec in preview.sections" :key="sec.start" @click="form.steps[0].chapter=sec.title">{{sec.title}}（{{sec.start}}–{{sec.end}} 行 · {{sec.image_ids?.length||0}} 张图）</button>
          <details><summary>查看完整正文与图片位置</summary><pre>{{preview.text}}</pre></details>
          <div class="thumbs"><figure v-for="pic in preview.images" :key="pic.id">
            <img v-if="pic.thumbnail" :src="'data:image/jpeg;base64,'+pic.thumbnail" :alt="pic.id">
            <span v-else>图片不可读</span>
            <figcaption>{{pic.id}} · 第 {{pic.line}} 行 · {{pic.section||'未分章'}}</figcaption>
          </figure></div>
          <small v-if="preview.count>60">仅显示前 60 张缩略图</small>
        </section>
        <button class="primary" :disabled="!uploads.length || busy" @click="uploadTrial()">开始单项稽核</button>
        <p v-if="trialResult" role="status">{{trialResult}}</p>
      </section>
      <p v-if="hasMaterial">请使用实际材料试跑。未匹配到唯一材料或指定章节时会提示复核。</p>
      <p v-else-if="form.steps?.some(s=>s.tool==='vision')">请上传原提取器所需的含嵌入图片的文档。</p>
      <p v-else-if="form.steps?.some(s=>s.tool==='audit'&&typedModel(s.source))">该检查需要上传实际材料。</p>
      <p v-else-if="meta.uses_model && ['native','template','configured'].includes(form.op)">原生判定依赖完整任务材料，不支持手填 JSON 试跑。</p>
      <details v-else open><summary>试跑输入 · {{documents.length?"粘贴材料原文":"使用提取后的字段 JSON"}}</summary>
        <p>{{form.op==='configured'?'请核对模拟输入，空值占位处需填写提取后的字段。试跑对比系统默认和当前配置，不保存结果。':'试跑不保存结果。模型判断会将选定字段发送至平台配置的模型。'}}</p>
        <button v-if="combined && (!documents.length || form.steps?.some(s=>s.tool!=='reason' && (s.source!=='DOC'||s.other&&s.other!=='DOC')))" @click="buildSample">按所选字段生成模拟输入</button>
        <label v-for="doc in documents" :key="doc">粘贴原文 · {{doc}}<textarea v-model="raw[doc]" rows="5" placeholder="粘贴待检查的材料原文"></textarea></label>
        <textarea v-if="!documents.length || form.steps?.some(s=>s.tool!=='reason' && (s.source!=='DOC'||s.other&&s.other!=='DOC'))" v-model="sample" rows="4"></textarea><button @click="send('test')">试跑当前配置</button>
      </details>
      </div>
      <header v-if="pane==='edit'||pane==='test'" class="actions"><button @click="send('draft')">保存草稿</button><button class="primary" @click="send('publish')">发布版本</button></header>
      <p v-if="notice" role="status">{{notice}}</p>
      <p v-if="pane==='history' && !current?.versions.length">尚无发布版本。保存草稿不会生成发布记录。</p>
      <details v-if="pane==='history' && current?.versions.length" open><summary>发布历史 · {{current.versions.length}} 个版本</summary>
        <div v-for="(v,i) in current.versions" :key="i">
          <small>V{{i+1}} <AuditMethod :mode="method(v.op)"/> · {{v.actor}} · {{v.time}} · {{v.enabled?'启用':'停用'}}</small>
          <p>{{v.name}} · {{v.source}} · {{v.field}} · {{v.op}} {{v.value}}</p>
          <p v-if="v.steps?.length">{{describe(v)}}</p><div v-for="(val,key) in v.params" :key="key">{{meta.parameters?.[key]?.label || key}} · {{display(val)}}</div>
          <button v-if="i+1<current.versions.length" @click="send('publish',v)">回滚到 V{{i+1}}</button>
        </div>
      </details>
    </fieldset>
  </div>
</section>
</template>
<style scoped>
.preview{background:white;padding:16px;margin:12px 0;border-radius:10px}
.preview pre{max-height:360px;overflow:auto;white-space:pre-wrap}
.thumbs{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:12px;max-height:460px;overflow:auto}
.thumbs figure{margin:0}.thumbs img{max-width:100%}.thumbs figcaption{font-size:12px}
.panes{display:flex;flex-wrap:wrap;gap:6px;margin:16px 0;padding:6px;background:#eff4fa;border-radius:10px}
.panes button{background:none;border-color:transparent;flex:1;white-space:nowrap}
.panes button[aria-pressed=true]{background:white;border-color:#cddfec;color:#12538d;font-weight:700}
.actions{position:sticky;bottom:0;background:white;border-top:1px solid #dae5ef;padding:14px 0 4px}

.method-choice{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:14px 0}.method-choice small{width:100%}
.method-choice button[aria-pressed=true]{background:#155ca6;color:white;border-color:#155ca6}
.method-choice button:last-of-type[aria-pressed=true]{background:#6238a7;border-color:#6238a7}

.logic table{width:100%;table-layout:fixed;border-collapse:collapse;background:white}
.logic td,.logic th{padding:10px;text-align:left;border:1px solid #dae5ef;white-space:pre-wrap;overflow-wrap:anywhere}
.logic th{background:#e3edf7}.logic td:last-child{color:#125b99;font-weight:600}
.logic h3{font-size:15px;margin:14px 0}

.changed{color:#975509;font-weight:600}.logic,.parameters{margin:14px 0;padding:18px;border-radius:12px;background:#f3f7fb}
.parameters{border:1px solid #d7e2ec;background:#fff}
.param{display:grid;grid-template-columns:minmax(160px,1fr) 1fr;gap:16px;align-items:center;border-top:1px solid #e4ebf1;margin-top:12px;padding-top:12px}
.choices{display:flex;flex-wrap:wrap;gap:8px}.choices label{flex:none;margin:2px;padding:8px;background:#eff7ff;border-radius:6px}
.param input[type=number]{max-width:160px}.logic p{color:#193a5b}
@media(max-width:700px){.param{grid-template-columns:1fr}}

.center{margin:18px 0 32px;color:#183955;font-size:14px;overflow-wrap:anywhere}
header{flex-wrap:wrap}header,.pair{display:flex;align-items:center;justify-content:space-between;gap:12px}
.layout{display:block;border:1px solid #d9e5ef;border-radius:14px;overflow:hidden;margin-top:14px;background:white}
.custom-list .filters{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
.custom-list .filters input,.custom-list .filters select{width:auto;max-width:100%;margin:0}
.custom-list .filters input{flex:1;min-width:190px}
.custom-list .audit-settings-toolbar{display:flex;align-items:center;gap:12px;margin:22px 0;justify-content:space-between;padding:12px;background:#edf5fc;border-radius:10px}
.custom-list fieldset{border:1px solid #d6e1ec;border-radius:10px;margin:18px 0;padding:16px}
.custom-list legend{font-weight:700;padding:0 8px}
.custom-back{scroll-margin-top:90px}
.custom-back button{margin-right:12px}
.rule-row{display:flex;align-items:center;flex-wrap:wrap;gap:12px;padding:10px;border-bottom:1px solid #e5edf4}
.rule-row:last-child{border-bottom:0}
.rule-row:hover{background:#f3f8fc}
.identity{flex:1;min-width:160px}
.rule-row .switch-live{flex:none;color:#087654;border-color:#a0d5c4;padding:7px 10px}
.rule-row .stop{color:#ae4926;border-color:#ecc4b6}
fieldset{border:none;min-width:0;padding:22px}
button,input:not([type=checkbox]),textarea,select{box-sizing:border-box;border:1px solid #ceddea;border-radius:8px;background:white;color:inherit;padding:10px;font:inherit}
input:not([type=checkbox]),select,textarea{width:100%;margin-top:6px}
button,summary{cursor:pointer;color:#16629f}
button:disabled{opacity:.55}
.active,button:hover,[role=status]{background:#e9f4ff;border-color:#68a8df}
.primary{background:#155ca6;color:white}
label,details{display:block;flex:1;min-width:0;margin:10px 0}
details{border-top:1px solid #dae6ef;padding:14px 0}
small,p{display:block;color:#546e84;margin-top:7px;line-height:1.6;white-space:pre-wrap}
[role=status]{white-space:pre-wrap;overflow-wrap:anywhere;padding:12px;border-radius:8px}
@media(max-width:760px){.layout,.pair{display:block}}
</style>
