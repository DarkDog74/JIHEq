<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

type Attachment = { name:string; data:string }
type Answer = { answer:''|'是'|'不适用'; explanation:string; evidence:string; files:Attachment[]; scopeLevel:number|null }
type Draft = { name:string; networkType:string; unitType:string; level:number; templateKey:string; templateSha:string; answers:Record<string,Answer> }
type Item = { key:string; code:string; originalCode:string; supplemented:boolean; scope:string; scopeMissing:boolean; minLevel:number|null; group:string; category:string; requirement:string; networkScope:string; question:string; remark:string }
type Template = { name:string; sha:string; filename:string; fallback:boolean; supplementCount:number; items:Item[] }
type Issue = { key:string; message:string }
const props=defineProps<{csrfToken:string}>()
const emit=defineEmits<{unauthorized:[]}>()
const prefix=import.meta.env.BASE_URL.replace(/\/$/,'')+'/api/compliance-assessment'
const empty=():Draft=>({name:'',networkType:'',unitType:'',level:3,templateKey:'',templateSha:'',answers:{}})
const blank=():Answer=>({answer:'',explanation:'',evidence:'',files:[],scopeLevel:null})
const draft=ref<Draft>(empty()), template=ref<Template|null>(null)
const types=ref<string[]>([]),tree=ref<Record<string,{'A类单元':string;'B类单元':string[]}[]>>({})
const saved=ref<{id:string;name:string}[]>([]), draftId=ref(''), dirty=ref(false), busy=ref(false)
const error=ref(''), notice=ref(''), issues=ref<Issue[]>([]), query=ref(''), filter=ref('pending'), selected=ref('')
const controllers=new Set<AbortController>(); let active=true
const aOptions=computed(()=>tree.value[draft.value.networkType]||[])
const a=computed(()=>draft.value.unitType.split(' / ')[0]||'')
const b=computed(()=>draft.value.unitType.split(' / ')[1]||'')
const bOptions=computed(()=>aOptions.value.find(r=>r['A类单元']===a.value)?.['B类单元']||[])
const answer=(item:Item):Answer=>draft.value.answers[item.key] || blank()
const isApplicable=(i:Item)=>{const min=i.minLevel||answer(i).scopeLevel;return !min||draft.value.level>=min}
const proofRequired=(i:Item)=>[2,3].includes(draft.value.level)&&isApplicable(i)
const needsWork=(i:Item)=>i.scopeMissing&&!answer(i).scopeLevel||isApplicable(i)&&(!answer(i).answer||answer(i).answer==='不适用'&&!answer(i).explanation||proofRequired(i)&&!answer(i).evidence&&!answer(i).files.length)
const items=computed(()=>template.value?.items||[])
const remaining=computed(()=>items.value.filter(needsWork).length)
const applicableCount=computed(()=>items.value.filter(isApplicable).length)
const proofCount=computed(()=>items.value.filter(proofRequired).length)
const visible=computed(()=>items.value.filter(i=>(filter.value!=='pending'||needsWork(i))&&(filter.value!=='applicable'||isApplicable(i))&&(!query.value||[i.code,i.question,i.requirement,i.category].join(' ').includes(query.value))))
const current=computed(()=>items.value.find(i=>i.key===selected.value))
function changed(){dirty.value=true;issues.value=[];notice.value=''}
function edit(item:Item){if(!draft.value.answers[item.key])draft.value.answers[item.key]=blank();return draft.value.answers[item.key]!}
function selectionChanged(){template.value=null;draft.value.answers={};draft.value.templateKey='';draft.value.templateSha='';selected.value='';changed()}
function networkChanged(){draft.value.unitType='';selectionChanged()}
function chooseA(event:Event){draft.value.unitType=(event.target as HTMLSelectElement).value;selectionChanged()}
function chooseB(event:Event){const value=(event.target as HTMLSelectElement).value;draft.value.unitType=a.value+(value?' / '+value:'');selectionChanged()}
async function request(path:string,method='GET',body?:unknown){
 const c=new AbortController();controllers.add(c)
 try{const response=await fetch(prefix+path,{method,signal:c.signal,credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':props.csrfToken},body:body===undefined?undefined:JSON.stringify(body)})
 if(response.status===401)emit('unauthorized')
 if(!response.ok){const p=await response.json().catch(()=>({}));if(p.detail?.issues)issues.value=p.detail.issues;throw new Error(typeof p.detail==='string'?p.detail:p.detail?.message||'请求失败，请检查填写内容及附件格式')}
 return response}finally{controllers.delete(c)}
}
async function loadTemplate(){busy.value=true;error.value='';try{
 const {name,networkType,unitType,level}=draft.value
 const data:Template=await(await request('/template','POST',{name,networkType,unitType,level})).json()
 if(draft.value.answers&&Object.keys(draft.value.answers).length&&(draft.value.templateKey!==data.name||draft.value.templateSha!==data.sha)){
  if(!window.confirm('对应模板已变更，继续将清空原答案和证明材料，是否继续？'))return
  draft.value.answers={}
 }
 template.value=data;draft.value.templateKey=data.name;draft.value.templateSha=data.sha
 for(const item of data.items){if(!draft.value.answers[item.key])draft.value.answers[item.key]=blank()}
 selected.value=data.items.find(needsWork)?.key||data.items[0]?.key||'';changed();notice.value='已载入对应模板，超出备案等级的检查项自动设为不适用'
 }catch(e){error.value=(e as Error).message}finally{busy.value=false}}
async function listDrafts(){saved.value=await(await request('/drafts')).json()}
async function save(){busy.value=true;error.value='';try{const snapshot=JSON.stringify(draft.value);const data=await(await request('/drafts'+(draftId.value?'/'+draftId.value:''),draftId.value?'PUT':'POST',JSON.parse(snapshot))).json();draftId.value=data.id;dirty.value=JSON.stringify(draft.value)!==snapshot;await listDrafts();notice.value='草稿已保存'}catch(e){error.value=(e as Error).message}finally{busy.value=false}}
async function openDraft(event:Event){const select=event.target as HTMLSelectElement;const id=select.value;select.value='';if(!id||dirty.value&&!window.confirm('有未保存修改，是否放弃并打开草稿？'))return
 busy.value=true;error.value='';try{draft.value=await(await request('/drafts/'+id)).json();draftId.value=id;template.value=null;selected.value='';issues.value=[]
 if(draft.value.networkType&&draft.value.unitType){await loadTemplate()}
 dirty.value=false;notice.value='已打开草稿'}catch(e){error.value=(e as Error).message}finally{busy.value=false}}
function reset(){if(dirty.value&&!window.confirm('是否放弃未保存修改并新建？'))return;draft.value=empty();template.value=null;draftId.value='';dirty.value=false;selected.value='';issues.value=[];notice.value='';error.value=''}
async function verify(){busy.value=true;error.value='';try{const data=await(await request('/validate','POST',draft.value)).json();issues.value=data.issues;notice.value=data.ready?'校验通过，可正式导出':'还有'+data.issues.length+'项需要补充';if(data.issues[0]?.key)selected.value=data.issues[0].key}catch(e){error.value=(e as Error).message}finally{busy.value=false}}
async function download(mode:'draft'|'final',kind:'table'|'bundle'){
 busy.value=true;error.value='';try{const response=await request('/export?mode='+mode+'&kind='+kind,'POST',draft.value);const blob=await response.blob();if(!active)return
 const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;const disposition=response.headers.get('Content-Disposition')||'';link.download=decodeURIComponent(disposition.split("filename*=UTF-8''")[1]||'符合性评测表.zip');link.click();setTimeout(()=>URL.revokeObjectURL(url),10000);notice.value=mode==='draft'?'已下载草稿，请补全后正式导出':'已生成评测表及对应证明材料'
 }catch(e){error.value=(e as Error).message}finally{busy.value=false}}
async function upload(item:Item,event:Event){const input=event.target as HTMLInputElement;const files=Array.from(input.files||[]);input.value='';error.value=''
 try{if(answer(item).files.length+files.length>10)throw new Error('每项最多10个附件');if(files.some(f=>f.size>5*1024*1024))throw new Error('单个附件不能超过5MB')
 const uploaded:Attachment[]=[];for(const file of files){const data=await new Promise<string>((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]||'');reader.onerror=()=>reject(new Error('附件读取失败'));reader.readAsDataURL(file)});uploaded.push({name:file.name,data})}
 const size=Object.values(draft.value.answers).reduce((sum,a)=>sum+a.files.reduce((n,f)=>n+f.data.length*0.75,0),0)+files.reduce((n,f)=>n+f.size,0)
 if(size>30*1024*1024)throw new Error('附件总量不能超过30MB');if(!active)return;edit(item).files.push(...uploaded);changed()
 }catch(e){error.value=(e as Error).message}}
function unload(event:BeforeUnloadEvent){if(dirty.value){event.preventDefault();event.returnValue=''}}
onMounted(async()=>{window.addEventListener('beforeunload',unload);busy.value=true;try{const schema=await(await request('/schema')).json();types.value=schema.types;tree.value=schema.classificationTree;await listDrafts()}catch(e){error.value=(e as Error).message}finally{busy.value=false}})
onBeforeUnmount(()=>{active=false;window.removeEventListener('beforeunload',unload);controllers.forEach(c=>c.abort())})
defineExpose({hasUnsavedChanges:()=>dirty.value})
</script>

<template>
 <section class="compliance-page">
  <header class="compliance-heading"><div><h1>符合性评测表</h1><p>选择系统单元及备案等级，填写检查项并生成评测表与证明材料。</p></div><div class="compliance-toolbar"><select aria-label="打开评测草稿" :disabled="busy" @change="openDraft"><option value="">打开草稿</option><option v-for="s in saved" :key="s.id" :value="s.id">{{s.name}}</option></select><button :disabled="busy" @click="reset">新建</button><button :disabled="busy" @click="save">{{busy?'处理中…':'保存草稿'}}{{dirty?' *':''}}</button></div></header>
  <p v-if="error" role="alert" class="compliance-error">{{error}}</p><p v-if="notice" role="status" class="compliance-notice">{{notice}}</p>
  <fieldset :disabled="busy" class="compliance-selection"><label>被定级系统名称<input v-model="draft.name" @input="changed" placeholder="输入系统名称"></label><label>备案安全等级<select aria-label="备案安全等级" v-model.number="draft.level" @change="changed"><option v-for="n in 5" :key="n" :value="n">第{{n}}级</option></select></label><label>网络或系统类型<select aria-label="网络或系统类型" v-model="draft.networkType" @change="networkChanged"><option value="" disabled>选择系统类型</option><option v-for="t in types" :key="t">{{t}}</option></select></label><label>A类单元<select aria-label="A类单元" :value="a" @change="chooseA"><option value="" disabled>选择A类单元</option><option v-for="r in aOptions" :key="r['A类单元']">{{r['A类单元']}}</option></select></label><label v-if="bOptions.length">B类单元<select aria-label="B类单元" :value="b" @change="chooseB"><option value="" disabled>选择B类单元</option><option v-for="option in bOptions" :key="option">{{option}}</option></select></label><button class="compliance-primary" :disabled="!draft.unitType||(bOptions.length>0&&!b)" @click="loadTemplate">{{template?'刷新对应模板':'载入对应模板'}}</button></fieldset>
  <template v-if="template">
   <div class="compliance-source"><strong>当前模板：{{template.name}}</strong><span>共{{items.length}}项 · 本等级范围内{{applicableCount}}项 · 需证明{{proofCount}}项 · 待完善{{remaining}}项</span><p v-if="template.fallback">按映射关系采用所属类别模板。请结合各项“适用网络属性”核实；确不适用时选择“不适用”并说明。</p><p v-if="template.supplementCount">原表缺失或重复编号的{{template.supplementCount}}项已生成补充编号，Excel和Word使用同一编号。</p><p>第3.1级、第3.2级均按第三级判断。二、三级系统在等级范围内的检查项均须提供证明；选择“不适用”也须说明并提供相应证明。</p></div>
   <div class="compliance-layout">
    <aside><div class="compliance-search"><input v-model="query" aria-label="搜索检查项" placeholder="搜索编号或检查内容"><select v-model="filter" aria-label="筛选检查项"><option value="pending">待完善</option><option value="applicable">本等级范围内</option><option value="all">全部检查项</option></select></div><div class="compliance-list"><button v-for="item in visible" :key="item.key" :class="{active:selected===item.key, muted:!isApplicable(item)}" @click="selected=item.key"><b>{{item.code}}</b><span>{{item.question}}</span><small>{{!isApplicable(item)?'等级范围外 · 不适用':needsWork(item)?'待完善':'已填写'}}</small></button><p v-if="!visible.length">没有符合筛选条件的检查项</p></div></aside>
    <article v-if="current" class="compliance-editor"><header><h2>{{current.code}}</h2><span>{{current.scope||'原表适用范围缺失'}}</span></header><p v-if="current.supplemented" class="compliance-warning">补充编号，原编号：{{current.originalCode||'原表缺失'}}</p><dl><dt>检查类型</dt><dd>{{current.category||current.group||'—'}}</dd><dt>检查内容（原文）</dt><dd>{{current.requirement||'原表未填写，请参照下方检查点'}}</dd><dt>适用网络属性（原文）</dt><dd>{{current.networkScope||'原表未填写'}}</dd><dt>检查点（原文）</dt><dd>{{current.question}}</dd><template v-if="current.remark"><dt>备注（原文）</dt><dd>{{current.remark}}</dd></template></dl>
     <fieldset :disabled="busy"><label v-if="current.scopeMissing" class="compliance-warning">原表适用范围为空，请核实并确认<select aria-label="确认最低适用等级" :value="answer(current).scopeLevel||''" @change="edit(current).scopeLevel=Number(($event.target as HTMLSelectElement).value);changed()"><option value="" disabled>确认最低适用等级</option><option v-for="n in 5" :key="n" :value="n">第{{n}}级及以上</option></select></label>
      <p v-if="!isApplicable(current)" class="compliance-notice">超出本系统第{{draft.level}}级备案等级的适用范围，答案自动为“不适用”，无需提供证明。</p>
      <template v-else><label>答案<select aria-label="答案" :value="answer(current).answer" @change="edit(current).answer=($event.target as HTMLSelectElement).value as Answer['answer'];changed()"><option value="" disabled>选择答案</option><option>是</option><option>不适用</option></select></label><label>答案说明{{answer(current).answer==='不适用'?'（必填）':'（选填）'}}<textarea :value="answer(current).explanation" rows="3" @input="edit(current).explanation=($event.target as HTMLTextAreaElement).value;changed()" placeholder="选择不适用时，说明本系统不涉及该检查项的原因。"></textarea></label><label>符合性证明{{proofRequired(current)?'（证明内容或附件至少提供一种）':'（选填）'}}<textarea :value="answer(current).evidence" rows="6" @input="edit(current).evidence=($event.target as HTMLTextAreaElement).value;changed()" placeholder="围绕本检查点填写实际落实情况、配置或制度中的对应内容；可附截图或文件。"></textarea></label><label class="compliance-upload">上传证明附件<input aria-label="上传证明附件" type="file" multiple accept=".png,.jpg,.jpeg,.pdf,.docx,.xlsx,.xls,.txt" @change="upload(current,$event)"><small>每项最多10个文件，单个不超过5MB，总计不超过30MB。图片写入Word，其他文件随压缩包一并导出。</small></label><ul class="compliance-files"><li v-for="(file,index) in answer(current).files" :key="index"><span>{{file.name}}</span><button @click="edit(current).files.splice(index,1);changed()">移除</button></li></ul></template>
     </fieldset>
    </article><article v-else class="compliance-editor"><p>从左侧选择检查项</p></article>
   </div>
   <div class="compliance-actions"><button :disabled="busy" @click="verify">检查完整性</button><button :disabled="busy" @click="download('draft','table')">下载Excel草稿</button><button :disabled="busy" @click="download('draft','bundle')">下载材料草稿</button><button class="compliance-primary" :disabled="busy" @click="download('final','bundle')">生成Excel和证明材料</button></div>
   <details v-if="issues.length" open class="compliance-issues"><summary>需补充{{issues.length}}项</summary><button v-for="(issue,index) in issues" :key="index" @click="selected=issue.key">{{issue.message}}</button></details>
  </template>
  <div v-else class="compliance-empty">选择系统类型、单元和备案等级后载入对应的填表模板。</div>
 </section>
</template>

<style scoped>
.compliance-page{padding:30px 4%;color:#294660;max-width:1600px;margin:auto}.compliance-heading{display:flex;justify-content:space-between;gap:20px;align-items:center;margin-bottom:25px}.compliance-heading h1{font-size:23px;margin:0 0 12px}.compliance-heading p{font-size:13px;color:#71879c}.compliance-toolbar{display:flex;gap:8px;align-items:center}.compliance-page button,.compliance-page input,.compliance-page select,.compliance-page textarea{font:inherit;color:inherit;border:1px solid #dbe4ef;background:#fff;border-radius:7px;padding:10px 13px;box-sizing:border-box;min-width:0}.compliance-page button{cursor:pointer;font-size:12px}.compliance-page button:disabled{opacity:.55;cursor:wait}.compliance-page label{display:flex;flex-direction:column;gap:9px;font-size:12px}.compliance-page input,.compliance-page select,.compliance-page textarea{font-size:13px;background:#fbfcfe}.compliance-page textarea{resize:vertical;line-height:1.8}.compliance-page input:focus,.compliance-page select:focus,.compliance-page textarea:focus{outline:2px solid #c9e0f7}.compliance-page fieldset{border:0;padding:0;margin:0;min-width:0}.compliance-selection{display:grid;grid-template-columns:2fr 1fr;gap:20px;background:#fff;border:1px solid #e1e8f0!important;border-radius:12px;padding:24px!important}.compliance-selection button{align-self:end;justify-self:end}.compliance-page .compliance-primary{background:#176bb8;color:#fff;border-color:#176bb8}.compliance-source{margin:20px 0;background:#edf4fb;border:1px solid #dce8f5;padding:18px 22px;border-radius:9px;font-size:12px;line-height:1.8}.compliance-source strong{font-size:14px}.compliance-source span{float:right}.compliance-source p{margin:8px 0 0;color:#607c97}.compliance-layout{display:grid;grid-template-columns:300px minmax(0,1fr);gap:20px;align-items:start}.compliance-layout aside{background:#fff;border:1px solid #e1e8f0;border-radius:10px;position:sticky;top:12px;overflow:hidden}.compliance-search{display:grid;gap:9px;padding:14px;border-bottom:1px solid #e1e8f0}.compliance-list{max-height:660px;overflow-y:auto;padding:8px}.compliance-list button{display:flex;flex-direction:column;gap:8px;text-align:left;width:100%;border:0;border-radius:5px;margin-bottom:5px;padding:12px}.compliance-list button.active{background:#eaf3fc;box-shadow:inset 3px 0 #2479c2}.compliance-list button.muted{opacity:.65}.compliance-list b{font-size:11px}.compliance-list span{font-size:12px;line-height:1.6;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.compliance-list small{font-size:10px;color:#8599ab}.compliance-editor{background:#fff;border:1px solid #e1e8f0;border-radius:10px;padding:26px;min-width:0}.compliance-editor header{display:flex;justify-content:space-between;gap:15px;align-items:center}.compliance-editor h2{font-size:17px;margin:0}.compliance-editor header span{font-size:12px;background:#edf4fa;padding:7px 10px;border-radius:6px}.compliance-editor dl{font-size:13px;line-height:1.9;background:#f7f9fc;padding:18px 20px;border-radius:7px;margin:22px 0}.compliance-editor dt{font-size:11px;color:#8398ab;margin-top:10px}.compliance-editor dt:first-child{margin:0}.compliance-editor dd{margin:3px 0 0;white-space:pre-wrap;overflow-wrap:anywhere}.compliance-editor fieldset{display:grid;gap:22px}.compliance-upload small{color:#8194a6;line-height:1.6}.compliance-files{list-style:none;padding:0;margin:0}.compliance-files li{display:flex;justify-content:space-between;gap:15px;padding:8px 0;font-size:12px;overflow-wrap:anywhere}.compliance-actions{display:flex;gap:10px;flex-wrap:wrap;justify-content:flex-end;margin-top:22px}.compliance-error,.compliance-warning{background:#fff5ed;border:1px solid #f0d9c5;color:#9c6237;padding:14px;border-radius:7px;font-size:12px;line-height:1.8}.compliance-notice{background:#eef8f3;color:#39765c;padding:14px;border-radius:7px;font-size:12px;line-height:1.8}.compliance-issues{margin-top:20px;font-size:12px}.compliance-issues button{display:block;text-align:left;margin-top:8px;color:#a36b46;width:100%}.compliance-empty{text-align:center;color:#8a9eaf;font-size:14px;padding:70px 20px}@media(max-width:900px){.compliance-heading{align-items:flex-start;flex-direction:column}.compliance-layout{grid-template-columns:1fr}.compliance-layout aside{position:static}.compliance-list{max-height:220px}.compliance-source span{float:none;display:block}.compliance-selection{grid-template-columns:1fr}.compliance-page{padding:24px 18px}.compliance-toolbar{flex-wrap:wrap}}
</style>
