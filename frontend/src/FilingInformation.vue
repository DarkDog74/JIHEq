<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
type Field = { key: string; label: string; kind: string; required: boolean; options: string[]; when: Record<string,string[]> | null }
type Group = { title: string; columns: { key: string; label: string; options?: string[] }[] }
type Draft = { fields: Record<string,string>; collections: Record<string,Record<string,string>[]>; notApplicable: string[] }
type Issue = { key: string; message: string; step: number }
const props = defineProps<{ csrfToken: string; isAdmin: boolean }>()
const emit = defineEmits<{ unauthorized: [] }>()
const prefix = import.meta.env.BASE_URL.replace(/\/$/,'') + '/api/filing-information'
const empty = (): Draft => ({ fields: { fillDate: new Date().toLocaleDateString('sv-SE') }, collections: {}, notApplicable: [] })
const draft = ref<Draft>(empty())
const sections = ref<{ title: string; fields: Field[]; groups: string[] }[]>([])
const groups = ref<Record<string,Group>>({})
const tree = ref<Record<string,{ 'A类单元': string; 'B类单元': string[] }[]>>({})
const types = ref<string[]>([])
const step = ref(0)
const draftId = ref('')
const dirty = ref(false)
const busy = ref(false)
const ready = ref(false)
const savedDrafts = ref<{id:string;name:string;updated:string}[]>([])
const error = ref('')
const notice = ref('')
const issues = ref<Issue[]>([])
const referenceSource = ref('')
const referenceNotes = ref<string[]>([])
let active = true
const controllers = new Set<AbortController>()
const current = computed(() => sections.value[step.value])
const aOptions = computed(() => tree.value[draft.value.fields.networkType || ''] || [])
const selectedA = computed(() => (draft.value.fields.unitType || '').split(' / ')[0] || '')
const selectedB = computed(() => (draft.value.fields.unitType || '').split(' / ')[1] || '')
const bOptions = computed(() => aOptions.value.find(r => r['A类单元']===selectedA.value)?.['B类单元'] || [])
const visibleFields = computed(() => (current.value?.fields || []).filter(f => !f.when || Object.entries(f.when).every(([key,options]) => options.includes(draft.value.fields[key] || ''))))
const visibleGroups = computed(() => (current.value?.groups || []).filter(key => key!=='protocols' || draft.value.fields.hasProtocols==='是'))
function changed() { dirty.value=true; issues.value=[]; notice.value='' }
function networkChanged() { draft.value.fields.unitType='';changed() }
function chooseA(event: Event) { draft.value.fields.unitType=(event.target as HTMLSelectElement).value;changed() }
function chooseB(event: Event) { draft.value.fields.unitType=selectedA.value+' / '+(event.target as HTMLSelectElement).value;changed() }
async function request(path: string, method='GET', body?: unknown) {
  const c=new AbortController();controllers.add(c)
  try {
    const response=await fetch(prefix+path,{method,signal:c.signal,credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':props.csrfToken},body:body===undefined?undefined:JSON.stringify(body)})
    if(response.status===401)emit('unauthorized')
    if(!response.ok){const payload=await response.json().catch(()=>({}));if(payload.detail?.issues)issues.value=payload.detail.issues;throw new Error(typeof payload.detail==='string'?payload.detail:payload.detail?.message || '请求失败，请重试')}
    return response
  }finally{controllers.delete(c)}
}
async function listDrafts(){ savedDrafts.value=await(await request('/drafts')).json() }
async function loadDemo(){
  if(!props.isAdmin)return
  if(dirty.value&&!window.confirm('载入参考演示会替换未保存内容，是否继续？'))return
  busy.value=true;error.value=''
  try{const data=await(await request('/demo')).json();draft.value=data.draft;draftId.value='';step.value=0;dirty.value=true;referenceSource.value=data.source.filename;referenceNotes.value=data.notes;issues.value=data.validation.issues;notice.value='已载入原件提取的演示数据，原件缺失内容未补造；可先下载草稿。'}catch(e){error.value=(e as Error).message}finally{busy.value=false}
}
async function save(){busy.value=true;error.value='';try{const snapshot=JSON.stringify(draft.value);const result=await(await request('/drafts'+(draftId.value?'/'+draftId.value:''),draftId.value?'PUT':'POST',JSON.parse(snapshot))).json();draftId.value=result.id;dirty.value=JSON.stringify(draft.value)!==snapshot;notice.value='草稿已保存到本地服务';await listDrafts()}catch(e){error.value=(e as Error).message}finally{busy.value=false}}
async function openDraft(event: Event){const target=event.target as HTMLSelectElement;const id=target.value;target.value='';if(!id || dirty.value&&!window.confirm('有未保存修改，是否放弃并打开所选草稿？'))return;busy.value=true;try{draft.value=await(await request('/drafts/'+id)).json();draftId.value=id;dirty.value=false;step.value=0;issues.value=[];referenceSource.value='';referenceNotes.value=[];notice.value='已打开草稿'}catch(e){error.value=(e as Error).message}finally{busy.value=false}}
function reset(){if(dirty.value&&!window.confirm('是否放弃未保存修改并新建？'))return;draft.value=empty();draftId.value='';dirty.value=false;step.value=0;issues.value=[];notice.value='';error.value='';referenceSource.value='';referenceNotes.value=[]}
function addRow(key:string){draft.value.notApplicable=draft.value.notApplicable.filter(k=>k!==key);(draft.value.collections[key] ||= []).push(Object.fromEntries(groups.value[key]!.columns.map(c=>[c.key,''])));changed()}
function setNone(key:string,event:Event){const selected=(event.target as HTMLInputElement).checked;if(selected){if(draft.value.collections[key]?.length&&!window.confirm('选择无将清空此分组已填明细，是否继续？')){(event.target as HTMLInputElement).checked=false;return}draft.value.collections[key]=[];draft.value.notApplicable=[...new Set([...draft.value.notApplicable,key])]}else draft.value.notApplicable=draft.value.notApplicable.filter(k=>k!==key);changed()}
async function check(){busy.value=true;error.value='';try{const result=await(await request('/validate','POST',draft.value)).json();issues.value=result.issues;notice.value=result.ready?'必填内容检查通过，可生成文件。':'请按下方提示补充内容。'}catch(e){error.value=(e as Error).message}finally{busy.value=false}}
async function download(mode:'draft'|'final'){busy.value=true;error.value='';try{const response=await request('/export?mode='+mode,'POST',draft.value);const url=URL.createObjectURL(await response.blob());const a=document.createElement('a');a.href=url;a.download=(draft.value.fields.name || '未命名单元')+'备案信息表'+(mode==='draft'?'-草稿':'')+'.docx';document.body.append(a);a.click();a.remove();window.setTimeout(()=>URL.revokeObjectURL(url),30000);notice.value='文件已生成'}catch(e){error.value=(e as Error).message}finally{busy.value=false}}
onMounted(async()=>{try{const data=await(await request('/schema')).json();if(!active)return;sections.value=data.sections;groups.value=data.groups;tree.value=data.classificationTree;types.value=data.types;await listDrafts();ready.value=true}catch(e){error.value=(e as Error).message}})
onBeforeUnmount(()=>{active=false;controllers.forEach(c=>c.abort())})
defineExpose({hasUnsavedChanges:()=>dirty.value})
</script>

<template>
  <main class="filing-page">
    <header class="filing-heading"><div><span>材料编制 / 备案信息表</span><h1>网络单元备案信息表</h1><p>填写备案信息，生成备案信息表。</p></div><div><button v-if="isAdmin" @click="loadDemo" :disabled="busy || !ready" title="仅管理员开发调试使用">载入参考演示</button> <button @click="reset" :disabled="busy">＋ 新建信息表</button></div></header>
    <div class="filing-toolbar"><strong>{{ draft.fields.name || '未命名网络单元' }} <small>{{ dirty?'有未保存修改':'本地草稿' }}</small></strong><select aria-label="打开备案信息表草稿" @change="openDraft" :disabled="busy"><option value="">打开草稿（{{ savedDrafts.length }}）</option><option v-for="item in savedDrafts" :key="item.id" :value="item.id">{{ item.name }}</option></select><button @click="save" :disabled="busy || !ready">保存草稿</button></div>
    <p v-if="error" class="filing-error" role="alert">{{ error }}</p><p v-if="notice" class="filing-notice" role="status">{{ notice }}</p>
    <details v-if="referenceSource" class="filing-reference"><summary>原件提取说明（含待核实项）</summary><p>来源：{{ referenceSource }}</p><ul><li v-for="note in referenceNotes" :key="note">{{ note }}</li></ul></details>
    <div v-if="ready" class="filing-layout">
      <aside><button v-for="(section,index) in sections" :key="section.title" :class="{active:step===index}" @click="step=index"><span>{{ String(index+1).padStart(2,'0') }}</span>{{ section.title }}</button><p>标有 * 的项目为必填。<br>无实际内容可填写“无”。<br>明细支持增删行。</p></aside>
      <section class="filing-editor"><div class="filing-section-title"><small>STEP {{ step+1 }} / {{ sections.length }}</small><h2>{{ current?.title }}</h2></div>
        <div class="filing-fields">
          <label v-for="field in visibleFields" :key="field.key" class="filing-field" :class="{wide:['textarea','unit'].includes(field.kind)}"><span>{{ field.label }} <em v-if="field.required">*</em><small v-else>选填</small></span>
            <select v-if="field.kind==='network'" v-model="draft.fields.networkType" @change="networkChanged"><option value="" disabled>选择网络或系统类型</option><option v-for="value in types" :key="value">{{ value }}</option></select>
            <template v-else-if="field.kind==='unit'"><select aria-label="备案A类单元" :value="selectedA" :disabled="!draft.fields.networkType" @change="chooseA"><option value="" disabled>{{ draft.fields.networkType?'选择A类单元':'请先选择网络或系统类型' }}</option><option v-for="row in aOptions" :key="row['A类单元']">{{ row['A类单元'] }}</option></select><select v-if="bOptions.length" aria-label="备案B类单元" :value="selectedB" @change="chooseB"><option value="" disabled>继续选择B类单元</option><option v-for="value in bOptions" :key="value">{{ value }}</option></select><small v-else-if="selectedA">此A类单元没有细分B类。</small></template>
            <select v-else-if="field.kind==='select'" v-model="draft.fields[field.key]" @change="changed"><option value="" disabled>选择{{ field.label }}</option><option v-for="value in field.options" :key="value">{{ value }}</option></select>
            <textarea v-else-if="field.kind==='textarea'" v-model="draft.fields[field.key]" rows="3" maxlength="4000" @input="changed" :placeholder="'填写'+field.label"></textarea>
            <input v-else :type="field.kind==='date'?'date':field.kind==='number'?'number':'text'" v-model="draft.fields[field.key]" maxlength="4000" @input="changed" :placeholder="'填写'+field.label">
          </label>
        </div>
        <section v-for="key in visibleGroups" :key="key" class="filing-group"><header><h3>{{ groups[key]?.title }}</h3><label v-if="!['maintainers','protocols'].includes(key)" class="filing-none"><input type="checkbox" :checked="draft.notApplicable.includes(key)" @change="setNone(key,$event)">无此类内容</label><button @click="addRow(key)">＋ 添加一行</button></header><div v-if="!draft.notApplicable.includes(key)" class="filing-table-scroll"><table><thead><tr><th v-for="col in groups[key]?.columns" :key="col.key">{{ col.label }} *</th><th>操作</th></tr></thead><tbody><tr v-for="(row,index) in draft.collections[key] || []" :key="index"><td v-for="col in groups[key]?.columns" :key="col.key"><select v-if="col.options?.length" v-model="row[col.key]" :aria-label="groups[key]?.title+'第'+(index+1)+'行'+col.label" @change="changed"><option value="" disabled>选择{{ col.label }}</option><option v-for="value in col.options" :key="value">{{ value }}</option></select><textarea v-else v-model="row[col.key]" :aria-label="groups[key]?.title+'第'+(index+1)+'行'+col.label" :placeholder="col.label" maxlength="1000" rows="2" @input="changed"></textarea></td><td><button @click="draft.collections[key]?.splice(index,1);changed()">删除</button></td></tr></tbody></table><button v-if="!draft.collections[key]?.length" class="filing-empty" @click="addRow(key)">＋ 添加第一条明细</button></div><p v-else>该分组将在报告中填写“无”。</p></section>
        <div v-if="issues.length" class="filing-issues"><h3>需要补充 {{ issues.length }} 项</h3><button v-for="(item,index) in issues" :key="index" @click="step=item.step">{{ item.message }} <span>前往填写 ›</span></button></div>
        <footer class="filing-actions"><button v-if="step>0" @click="step--">上一步</button><button v-if="step<sections.length-1" @click="step++">下一步</button><button @click="check" :disabled="busy">检查必填内容</button><button @click="download('draft')" :disabled="busy">下载草稿</button><button class="filing-primary" @click="download('final')" :disabled="busy">{{ busy?'处理中…':'生成备案信息表' }}</button></footer>
      </section>
    </div><p v-else>正在加载备案信息表…</p>
  </main>
</template>

<style scoped>
.filing-page{max-width:1300px;margin:0 auto;padding:28px 36px 60px;color:#23415e}.filing-heading{display:flex;justify-content:space-between;align-items:center;margin-bottom:24px}.filing-heading span,.filing-section-title small{font-size:11px;color:#6f8ba5}.filing-heading h1{font-size:24px;margin:12px 0}.filing-heading p{font-size:12px;color:#8293a6}.filing-page button{border:1px solid #dce5ef;border-radius:7px;background:white;padding:10px 15px;color:#426581;font-size:12px;cursor:pointer}.filing-page button:disabled{opacity:.5;cursor:wait}.filing-toolbar{display:flex;align-items:center;gap:12px;background:#fff;border:1px solid #e2e9f1;border-radius:10px;padding:16px 20px;margin-bottom:22px}.filing-toolbar strong{margin-right:auto;font-size:13px}.filing-toolbar small{color:#91a0ae;font-weight:400;margin-left:12px}.filing-toolbar select{max-width:260px}.filing-layout{display:grid;grid-template-columns:180px minmax(0,1fr);gap:24px}.filing-layout aside button{display:flex;align-items:center;gap:13px;width:100%;text-align:left;margin-bottom:8px;border:0;padding:15px 12px;background:transparent}.filing-layout aside .active{color:#1265bd;background:#eaf2fb;font-weight:600}.filing-layout aside span{font-size:10px;color:#96a8b7}.filing-layout aside p{font-size:11px;line-height:2.2;color:#91a0af;padding:14px}.filing-editor{background:#fff;border:1px solid #e1e8f0;border-radius:12px;padding:28px;min-width:0}.filing-section-title h2{font-size:19px;margin:10px 0 25px}.filing-fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:21px}.filing-field{display:flex;flex-direction:column;gap:9px;font-size:12px}.filing-field.wide{grid-column:1/-1}.filing-field em{color:#d36970;font-style:normal}.filing-field small{font-size:10px;color:#94a3b3;margin-left:7px}.filing-page input,.filing-page select,.filing-page textarea{box-sizing:border-box;border:1px solid #dce4ee;border-radius:6px;background:#fbfcfe;color:#33516d;font:inherit;padding:11px;min-width:0}.filing-page textarea{resize:vertical;line-height:1.7}.filing-page input:focus,.filing-page textarea:focus,.filing-page select:focus{outline:2px solid #c5ddf7;border-color:#82afe0}.filing-group{margin-top:30px;border-top:1px solid #e7edf3;padding-top:18px}.filing-group header{display:flex;align-items:center;gap:12px;margin-bottom:15px}.filing-group h3{font-size:14px;margin:0 auto 0 0}.filing-none{font-size:11px;display:flex;align-items:center;gap:6px}.filing-none input{width:15px;height:15px;padding:0}.filing-group p{font-size:12px;color:#7991a6}.filing-table-scroll{overflow-x:auto;border:1px solid #e2e9f1;border-radius:7px}.filing-page table{border-collapse:collapse;min-width:100%;font-size:11px}.filing-page th{background:#f4f7fb;padding:12px 8px;text-align:left;min-width:125px;font-weight:500}.filing-page td{border-top:1px solid #e7edf3;padding:8px;vertical-align:top}.filing-page td textarea{width:140px;font-size:11px;padding:8px}.filing-page td:last-child{min-width:60px}.filing-empty{width:100%;padding:22px!important;border:0!important;color:#7898b6!important}.filing-actions{display:flex;gap:9px;flex-wrap:wrap;margin-top:30px;padding-top:22px;border-top:1px solid #e7edf3}.filing-page .filing-primary{background:#176bb8;color:#fff;border-color:#176bb8;margin-left:auto}.filing-error{color:#af4c55;background:#fff3f4;border:1px solid #edd7db;border-radius:7px;padding:13px;font-size:12px}.filing-notice{color:#3d7a68;background:#f0f8f5;border-radius:7px;padding:13px;font-size:12px}.filing-issues{margin-top:25px}.filing-issues h3{font-size:13px}.filing-issues button{display:flex;justify-content:space-between;gap:12px;text-align:left;width:100%;margin:7px 0;color:#a86644;font-size:11px}.filing-issues span{white-space:nowrap;color:#6585a4}@media(max-width:850px){.filing-page{padding:20px}.filing-layout{grid-template-columns:1fr}.filing-layout aside{display:flex;flex-wrap:wrap}.filing-layout aside button{width:auto}.filing-layout aside p{display:none}.filing-fields{grid-template-columns:1fr}.filing-toolbar{flex-wrap:wrap}.filing-heading{gap:15px}.filing-editor{padding:20px}}
.filing-reference{font-size:12px;color:#8b6b35;background:#fffbf1;border:1px solid #eee3c9;border-radius:8px;padding:14px 18px;margin:16px 0;line-height:1.9}.filing-reference summary{cursor:pointer;font-weight:600}.filing-reference p{overflow-wrap:anywhere}.filing-reference ul{padding-left:20px}
</style>
