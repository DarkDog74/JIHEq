<script setup lang="ts">
import {type DocInput,type Step,describe} from './flow'
import {computed,ref,watch} from 'vue'
type Rule = {inputs?:DocInput[];steps?:Step[];join?:string;params?:Record<string,string|number|boolean|string[]>;id:string; name:string; source:string; field:string; op:string; value:string; enabled:boolean}
type Suggestion = {reply:string; rule:Rule|null; sample?:Record<string,unknown>; trial?:{message:string;passed:boolean;review_required?:boolean}}
const props=defineProps<{parameters?:Record<string,{label:string}>; form:Rule; builtin:boolean; csrfToken:string}>()
const emit=defineEmits<{apply:[rule:Rule,sample?:Record<string,unknown>]; unauthorized:[]}>()
const input=ref(''), history=ref<string[]>([]), pending=ref(false), problem=ref(''), trial=ref(true)
const direct=computed(()=>props.form.steps?.length===1 && props.form.steps[0].tool==='document')
const suggestion=ref<Suggestion|null>(null)
const labels={name:'名称',source:'提取来源',field:'字段路径',op:'判断方式',value:'判定值或提示词'}
const operations:Record<string,string>={flow:'组合检查',model_flow:'组合检查（含模型）',configured:'保留原判定',model:'模型判断',required:'非空',equals:'等于',contains:'包含',native:'系统默认',template:'原提示词',minimum:'最低响应级别数量'}
const changes=computed(()=>{
  const next=suggestion.value?.rule
  if(!next)return []
  const display=(k:keyof typeof labels,v:string)=>k==='op'?operations[v]:v||'空'
  const edits=(Object.keys(labels) as (keyof typeof labels)[]).filter(k=>props.form[k]!==next[k])
    .map(k=>({label:labels[k],before:display(k,props.form[k]),after:display(k,next[k])}))
  const format=(x:unknown)=>Array.isArray(x)?x.join('、'):typeof x==='boolean'?(x?'是':'否'):String(x??'无')
  for(const [key,value] of Object.entries(next.params||{})){
    const old=props.form.params?.[key]
    if(JSON.stringify(value)!==JSON.stringify(old))edits.push({label:props.parameters?.[key]?.label||key,before:format(old),after:format(value)})
  }
  if(describe(next)!==describe(props.form))edits.push({label:direct.value?'材料与稽核要求':'组合条件',before:describe(props.form),after:describe(next)})
  return edits
})
let sequence=0
function clear(){
  sequence++
  input.value='';history.value=[];suggestion.value=null;problem.value='';pending.value=false
}
watch(()=>props.form.id,clear)
watch(()=>JSON.stringify(props.form),()=>{suggestion.value=null})
async function ask(){
  const message=input.value.trim()
  if(!message||pending.value)return
  const version=++sequence
  const snapshot=JSON.stringify(props.form)
  pending.value=true
  problem.value=''
  try{
    const response=await fetch(import.meta.env.BASE_URL+'api/rules/assistant',{
      method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':props.csrfToken},
      body:JSON.stringify({message,current:props.form,previous:suggestion.value?.rule,history:history.value.slice(-8),builtin:props.builtin,trial:trial.value})
    })
    if(response.status===401)emit('unauthorized')
    const data=await response.json()
    if(version!==sequence)return
    if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'请求失败，请检查输入')
    if(snapshot!==JSON.stringify(props.form))throw Error('表单已变更，请重新发送需求')
    history.value.push('我 · '+message,'DSH · '+data.reply)
    suggestion.value=data
    input.value=''
  }catch(e){if(version===sequence)problem.value=String(e)}
  finally{if(version===sequence)pending.value=false}
}
</script>
<template>
<details class="assistant">
  <summary>DSH 稽核项助手 · 对话起草与修改</summary>
  <p v-if="direct">描述要检查的材料、范围和判断标准，DSH 会生成可编辑的建议。不会发送上传的材料。</p>
  <p v-else>发送当前稽核项、对话和可选字段给 DSH。不会发送任务材料或手填样本。请勿在对话中填写敏感信息。</p>
  <p v-for="(line,index) in history" :key="index" class="bubble">{{ line }}</p>
  <textarea v-model="input" maxlength="2000" rows="3" :disabled="pending" :placeholder="direct?'想检查哪份材料？说明需要核对的内容和通过条件。':builtin?'描述要调整的阈值、判断条件或提示词':'例如，从应急演练报告提取新字段“恢复耗时”，检查是否不超过 30 分钟'" @keydown.ctrl.enter.prevent="ask"></textarea>
  <div class="bar">
    <label v-if="!direct"><input v-model="trial" type="checkbox"> 用模拟数据试跑非模型稽核项</label>
    <button :disabled="pending" @click="clear">清空对话</button>
    <button class="send" :disabled="pending||!input.trim()" @click="ask">{{pending?'DSH 正在分析…':'发送需求'}}</button>
  </div>
  <p v-if="problem" role="alert">{{problem}}</p>
  <section v-if="suggestion?.rule && !pending && !problem">
    <strong>变更预览 · {{changes.length}} 处</strong>
    <div v-for="change in changes" :key="change.label">
      <p>{{change.label}}</p>
      <div class="compare"><span>原配置<br>{{change.before}}</span><span>建议配置<br>{{change.after}}</span></div>
    </div>
    <p v-if="suggestion.trial">模拟试跑 · {{suggestion.trial.review_required?'需复核':suggestion.trial.passed?'通过':'不通过'}} · {{suggestion.trial.message}}</p>
    <p v-if="suggestion.trial">模拟输入 {{JSON.stringify(suggestion.sample)}}</p>
    <button class="send" :disabled="!changes.length" @click="emit('apply',suggestion.rule,suggestion.sample);suggestion=null">填入编辑器</button>
    <button @click="suggestion=null">放弃建议</button>
    <p>填入后可手动试跑、保存草稿或发布。助手不会自动发布。</p>
  </section>
</details>
</template>
<style scoped>
.assistant{padding:14px;background:#f0f7ff;border:1px solid #c8dfef;border-radius:10px;margin:14px 0}
summary{cursor:pointer;font-weight:600;color:#165695}
p,.compare span{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.65}
p{font-size:13px;color:#425e79}
.bubble{background:white;border-radius:8px;padding:10px}
textarea,button{font:inherit;padding:10px;border:1px solid #c1d4e6;border-radius:8px;background:white;color:#164b78}
textarea{width:100%;box-sizing:border-box;resize:vertical}
button{cursor:pointer}button:disabled{opacity:.55}.send{background:#155ca6;color:white}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:8px 0}.bar label{flex:1}
.compare{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(210px,100%),1fr));gap:8px}
.compare span{padding:10px;background:#fff;border-radius:8px;max-height:260px;overflow:auto}
.compare span+span{background:#dcf6eb}
[role=alert]{color:#a33525}section{padding-top:14px;border-top:1px solid #c8dfef}
</style>
