<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import Icon from './AgentIcon.vue'

const props = defineProps<{ username: string; isAdmin: boolean }>()
const emit = defineEmits<{ exit: [] }>()
type Mode = 'generate' | 'audit'
type Message = { role: 'user' | 'assistant'; text: string; card?: 'form' | 'upload' | 'progress' | 'result' }
type Draft = { name: string; unit: string; type: string; business: string; users: string; room: string; cloud: boolean; report: boolean; filing: boolean }
type Attachment = { name: string; size: string; demo?: boolean }
type Conversation = { id: number; title: string; mode: Mode | null; messages: Message[]; draft: Draft; files: Attachment[]; page: number; state: 'idle' | 'running' | 'done' | 'cancelled'; progress: number; saved: boolean }
let sequence = 0
const create = (): Conversation => ({id:Date.now()+sequence++,title:'新的运维会话',mode:null,messages:[],draft:{name:'',unit:'',type:'',business:'',users:'',room:'',cloud:false,report:true,filing:false},files:[],page:0,state:'idle',progress:0,saved:false})
const conversations = ref<Conversation[]>([create()])
const activeId = ref(conversations.value[0]!.id)
const current = computed(() => conversations.value.find(item => item.id === activeId.value)!)
const input = ref('')
const sideOpen = ref(false)
const contextOpen = ref(false)
const notice = ref('')
const formError = ref('')
const preview = ref('')
const scrollArea = ref<HTMLElement | null>(null)
const uploadInput = ref<HTMLInputElement | null>(null)
const previewPanel = ref<HTMLElement | null>(null)
let previousFocus: HTMLElement | null = null
function setUploadInput(element: unknown) { uploadInput.value=element as HTMLInputElement | null }
watch(preview, async value => { if(value) {previousFocus=document.activeElement as HTMLElement;await nextTick();previewPanel.value?.focus()} else previousFocus?.focus() })
function previewKeys(event: KeyboardEvent) { if(event.key==='Tab') { const nodes=previewPanel.value?.querySelectorAll<HTMLElement>('button,[tabindex="0"]');if(!nodes?.length)return;const first=nodes[0],last=nodes[nodes.length-1];if(event.shiftKey && (document.activeElement===first || document.activeElement===previewPanel.value)){event.preventDefault();last?.focus()} else if(!event.shiftKey && document.activeElement===last){event.preventDefault();first?.focus()} } }
const intervals = new Map<number, ReturnType<typeof setInterval>>()
let noticeTimer: ReturnType<typeof setTimeout> | undefined
const phases = computed(() => current.value.mode === 'audit' ? ['整理材料','模拟检查','汇总结果'] : ['核对信息','模拟填充','整理文件'])
const progressIndex = computed(() => Math.min(2,Math.floor(current.value.progress / 34)))
const completed = computed(() => [current.value.draft.name,current.value.draft.unit,current.value.draft.type,current.value.draft.business,current.value.draft.users,current.value.draft.room].filter(Boolean).length)
const outputs = computed(() => current.value.mode === 'audit' ? ['材料检查摘要'] : [...(current.value.draft.report ? ['定级报告','资产清单'] : []),...(current.value.draft.filing ? ['备案信息表'] : [])])
const toolLabel = computed(() => current.value.mode === 'audit' ? '材料稽核' : '材料生成')

async function scroll() { await nextTick(); if (scrollArea.value) scrollArea.value.scrollTo({top:scrollArea.value.scrollHeight,behavior:'smooth'}) }
function toast(text: string) { notice.value=text; clearTimeout(noticeTimer); noticeTimer=setTimeout(()=>notice.value='',3500) }
function selectConversation(id: number) { activeId.value=id; formError.value=''; sideOpen.value=false; void scroll() }
function newConversation() { if(current.value.state==='running') {toast('请先等待当前演示完成，或取消执行');return}; const conversation=create();conversations.value.unshift(conversation);selectConversation(conversation.id) }
function add(text: string, card?: Message['card']) { current.value.messages.push({role:'assistant',text,card});void scroll() }
function start(mode: Mode, text?: string) {
  if(current.value.state==='running'){toast('当前任务正在演示执行');return}
  if(current.value.mode){const conversation=create();conversations.value.unshift(conversation);activeId.value=conversation.id}
  const conversation=current.value
  conversation.mode=mode;conversation.title=mode==='audit'?'定级备案材料检查':'定级材料编制'
  conversation.messages.push({role:'user',text:text || (mode==='audit'?'帮我检查一套系统的定级备案材料。':'帮我生成一套系统的定级备案材料。')})
  input.value='';sideOpen.value=false
  if(mode==='generate')add('可以。先补充系统信息，我会把需要填写的内容放在下面的表单中。已有信息可以直接修改，不需要重复描述。','form')
  else add('请添加需要检查的材料。这里先演示材料提交和检查结果的交互，文件仅在浏览器中显示名称，不会上传或解析。','upload')
}
function send() {
  const text=input.value.trim();if(!text)return
  if(current.value.state==='running'){toast('请等待当前演示完成，或点击取消');return}
  if(/稽核|审核|检查|核对/.test(text)){start('audit',text);return}
  if(/生成|编制|报告|备案/.test(text)){start('generate',text);return}
  current.value.messages.push({role:'user',text});input.value=''
  add('目前可以体验材料稽核和材料生成。你可以点击左侧能力入口，或告诉我“生成定级报告”“检查备案材料”。本页为交互演示，暂未接入对话模型。')
}
function fillSample() {
  current.value.draft={name:'浙江移动演示业务管理系统',unit:'演示业务运营部',type:'支撑网',business:'提供内部工单登记、分派、进度查询和统计功能。',users:'内部业务人员，演示注册用户100人。',room:'杭州演示园区A楼三层机房',cloud:false,report:true,filing:true}
  current.value.saved=false;formError.value='';toast('已填入虚构演示数据，可继续修改')
}
function validate(page: number) {
  const d=current.value.draft
  const values=page===0?[d.name,d.unit,d.type]:[d.business,d.users,d.room]
  if(values.some(value=>!value.trim())){formError.value='请补全本页标有 * 的信息';return false}
  formError.value='';return true
}
function nextPage() {if(validate(0)){current.value.page=1;void scroll()}}
function saveDraft() {current.value.saved=true;toast('表单已暂存于本次会话，离开页面后清空')}
function submit() {
  if(!validate(0)){current.value.page=0;return}
  if(!validate(1))return
  if(!current.value.draft.report&&!current.value.draft.filing){formError.value='请至少选择一种生成材料';return}
  current.value.title=current.value.draft.name
  current.value.messages.push({role:'user',text:`已提交 ${current.value.draft.name} 的系统信息，开始生成所选材料。`})
  run()
}
function attach(event: Event) {
  const target=event.target as HTMLInputElement
  for(const file of Array.from(target.files || [])){
    if(!/\.(docx?|xlsx?|pdf|zip)$/i.test(file.name)){toast('请选择Word、Excel、PDF或ZIP材料');continue}
    if(!current.value.files.some(item=>item.name===file.name))current.value.files.push({name:file.name,size:file.size>=1048576?(file.size/1048576).toFixed(1)+' MB':Math.max(1,Math.round(file.size/1024))+' KB'})
  }
  target.value=''
}
function sampleFiles() {current.value.files=[{name:'演示系统定级报告.docx',size:'128 KB',demo:true},{name:'演示系统备案信息表.docx',size:'86 KB',demo:true},{name:'演示系统资产清单.xlsx',size:'24 KB',demo:true}]}
function submitFiles() {if(!current.value.files.length){toast('请先添加材料');return};current.value.messages.push({role:'user',text:`已提交 ${current.value.files.length} 份材料，开始检查演示。`});run()}
function run() {
  const conversation=current.value
  conversation.state='running';conversation.progress=0
  conversation.messages=conversation.messages.filter(message=>message.card!=='progress'&&message.card!=='result')
  add(conversation.mode==='audit'?'材料已就绪，下面展示工具执行进度。':'信息已收齐，下面展示材料生成的执行过程。','progress')
  clearInterval(intervals.get(conversation.id))
  intervals.set(conversation.id,setInterval(()=>{
    conversation.progress=Math.min(100,conversation.progress+10)
    if(conversation.progress===100){
      clearInterval(intervals.get(conversation.id));intervals.delete(conversation.id);conversation.state='done'
      conversation.messages.push({role:'assistant',text:conversation.mode==='audit'?'检查演示已完成。你可以查看材料提交摘要，了解稽核结果将如何呈现。':'生成演示已完成。下方可预览填写内容，并下载演示文本。正式Word和Excel生成仍由原工作台提供。',card:'result'})
      void scroll()
    }
  },420))
}
function cancel() {clearInterval(intervals.get(current.value.id));intervals.delete(current.value.id);current.value.state='cancelled';add('已取消本次执行演示，已填写的信息和材料列表仍保留，可以重新执行。')}
function resultText(name: string) {
  const c=current.value,d=c.draft
  if(c.mode==='audit')return `材料检查摘要（交互演示）\n\n提交材料：\n${c.files.map(f=>'• '+f.name).join('\n')}\n\n本页仅展示文件名和交互流程，未读取材料正文，未执行真实稽核。\n正式接入后，此处将展示缺失材料、稽核结论、问题位置及处理建议。`
  return `${name}（交互演示）\n\n定级对象：${d.name}\n负责单位：${d.unit}\n系统类型：${d.type}\n业务应用：${d.business}\n用户情况：${d.users}\n机房位置：${d.room}\n使用云平台：${d.cloud?'是':'否'}\n\n${name==='资产清单'?'当前未录入资产明细，正式流程将在对话中补充资产表格。':'以上为用户提交信息的预览，未调用正式材料生成服务。'}\n本文件为演示文本，不作为正式备案材料。`
}
function download(name: string) {const blob=new Blob([resultText(name)],{type:'text/plain;charset=utf-8'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=name+'-演示.txt';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);toast('已下载演示文本')}
onBeforeUnmount(()=>{intervals.forEach(timer=>clearInterval(timer));clearTimeout(noticeTimer)})
</script>

<template>
  <div class="ops-demo" @keydown.esc="preview='';sideOpen=false;contextOpen=false">
    <div v-if="sideOpen" class="ops-shade" @click="sideOpen=false"></div>
    <aside class="ops-sidebar" :class="{open:sideOpen}">
      <div class="ops-brand"><div class="ops-brand-mark"><Icon name="spark" :size="22" /></div><div><b>运维智能助手</b><span>OPERATIONS COPILOT</span></div></div>
      <button class="ops-new" @click="newConversation"><Icon name="plus" :size="17" />开启新会话<span>＋</span></button>
      <div class="ops-nav-label">工作空间</div>
      <button class="ops-sidebar-link selected" @click="sideOpen=false"><Icon name="chat" :size="18" />对话助手<span class="ops-online"></span></button>
      <div class="ops-nav-label ops-cap-label">可用能力 <span>02</span></div>
      <button class="ops-capability" @click="start('audit')"><span class="ops-cap-icon"><Icon name="shield" /></span><span><b>材料稽核</b><small>检查完整性与规范性</small></span><Icon name="chevron" :size="14" /></button>
      <button class="ops-capability" @click="start('generate')"><span class="ops-cap-icon teal"><Icon name="file" /></span><span><b>材料生成</b><small>定级报告与备案材料</small></span><Icon name="chevron" :size="14" /></button>
      <div class="ops-nav-label ops-recent-label">本次会话 <span>{{ conversations.length.toString().padStart(2,'0') }}</span></div>
      <div class="ops-history"><button v-for="item in conversations" :key="item.id" :class="{active:item.id===activeId}" @click="selectConversation(item.id)"><Icon name="chat" :size="15" /><span>{{ item.title }}</span><i v-if="item.id===activeId"></i></button></div>
      <div class="ops-sidebar-bottom"><button @click="emit('exit')"><Icon name="back" :size="16" />返回定级备案工作台</button><div class="ops-person"><span>{{ props.username.slice(0,1).toUpperCase() }}</span><div><b>{{ props.username }}</b><small>{{ props.isAdmin?'管理员':'工作空间成员' }}</small></div><i>在线</i></div></div>
    </aside>

    <div class="ops-main">
      <header class="ops-topbar"><div><button class="ops-mobile-menu" aria-label="展开侧栏" @click="sideOpen=true"><Icon name="menu" /></button><span>工作空间</span><Icon name="chevron" :size="13" /><b>对话助手</b></div><div><span class="ops-demo-tag"><i></i>交互演示</span><button class="ops-context-toggle" aria-label="查看任务上下文" @click="contextOpen=!contextOpen"><Icon name="layers" :size="18" /></button></div></header>
      <div class="ops-workarea">
        <section class="ops-chat">
          <div ref="scrollArea" class="ops-scroll" :class="{welcome:!current.messages.length}">
            <div v-if="!current.messages.length" class="ops-welcome">
              <span class="ops-welcome-icon"><Icon name="spark" :size="28" /></span><p class="ops-greeting">你好，{{ props.username }} <span>✦</span></p><h1>让运维工作，<br><em>从对话开始。</em></h1><p class="ops-intro">说出你的需求，助手会连接合适的能力，<br>在对话中收集信息，陪你完成每一步。</p>
              <div class="ops-start-cards"><button @click="start('generate')"><span class="ops-start-icon teal"><Icon name="file" :size="23" /></span><b>编制定级材料</b><p>填写系统信息，体验报告、资产清单<br>和备案信息表的生成流程。</p><span class="ops-start-action">开始编制<Icon name="arrow" :size="16" /></span></button><button @click="start('audit')"><span class="ops-start-icon blue"><Icon name="shield" :size="23" /></span><b>检查已有材料</b><p>添加现有材料，体验任务进度<br>和稽核结果的呈现方式。</p><span class="ops-start-action">开始检查<Icon name="arrow" :size="16" /></span></button></div>
              <div class="ops-starter"><span>也可以这样问</span><button @click="start('generate','我想生成一份定级报告，需要准备什么？')">生成报告需要准备什么？<Icon name="arrow" :size="12" /></button><button @click="start('audit','帮我检查这套备案材料是否齐全。')">检查一套备案材料<Icon name="arrow" :size="12" /></button></div>
            </div>
            <div v-else class="ops-messages">
              <div class="ops-conversation-date">今天 · 定级备案工作空间</div>
              <article v-for="(message,index) in current.messages" :key="current.id+'-'+index" class="ops-message" :class="message.role">
                <div v-if="message.role==='assistant'" class="ops-avatar"><Icon name="spark" :size="17" /></div>
                <div class="ops-message-body"><small v-if="message.role==='assistant'" class="ops-assistant-name">运维助手 <span>协助完成每一步</span></small><p class="ops-message-text">{{ message.text }}</p>
                  <form v-if="message.card==='form'" class="ops-card ops-form" @submit.prevent="current.page===0?nextPage():submit()">
                    <header><span class="ops-card-symbol"><Icon name="file" :size="19" /></span><div><h2>补充系统信息</h2><p>填写后继续，信息始终保留在当前会话中</p></div><span class="ops-card-count">{{ completed }}/6</span></header>
                    <div class="ops-form-steps"><button type="button" :class="{active:current.page===0}" @click="current.page=0"><span>1</span>基础信息</button><i></i><button type="button" :class="{active:current.page===1}" @click="nextPage"><span>2</span>业务与部署</button></div>
                    <fieldset :disabled="current.state==='running'||current.state==='done'">
                      <div v-if="current.page===0" class="ops-form-grid"><label class="wide">系统名称 <em>*</em><input v-model="current.draft.name" placeholder="填写定级对象的完整名称" aria-label="系统名称" @input="current.saved=false" /></label><label>负责单位 <em>*</em><input v-model="current.draft.unit" placeholder="系统建设或运营负责单位" aria-label="负责单位" /></label><label>系统类型 <em>*</em><select v-model="current.draft.type" aria-label="系统类型"><option value="" disabled>选择系统类型</option><option>支撑网</option><option>IP承载网</option><option>融合网络</option><option>信息服务业务系统</option><option>其他</option></select></label><div class="ops-output-options wide"><span>需要生成的材料</span><label><input type="checkbox" v-model="current.draft.report" />定级报告 <small>含资产清单</small></label><label><input type="checkbox" v-model="current.draft.filing" />备案信息表</label></div></div>
                      <div v-else class="ops-form-grid"><label class="wide">业务应用范围 <em>*</em><textarea v-model="current.draft.business" placeholder="说明系统提供的业务和主要功能" aria-label="业务应用范围" rows="2"></textarea></label><label class="wide">用户类型 <em>*</em><input v-model="current.draft.users" placeholder="填写系统服务对象及用户情况" aria-label="用户类型" /></label><label class="wide">机房部署位置 <em>*</em><input v-model="current.draft.room" placeholder="填写机房所在园区、楼宇或位置" aria-label="机房部署位置" /></label><label class="ops-cloud wide"><input type="checkbox" v-model="current.draft.cloud" />使用云服务平台</label></div>
                    </fieldset>
                    <p v-if="formError" class="ops-form-error" role="alert">{{ formError }}</p>
                    <footer><button v-if="props.isAdmin && current.state!=='done'" type="button" class="ops-text-button" :disabled="current.state==='running'" @click="fillSample">填入演示数据</button><span v-if="current.saved" class="ops-saved"><Icon name="check" :size="13" />已暂存</span><div><button type="button" class="ops-secondary" @click="saveDraft">暂存</button><button class="ops-primary" :disabled="current.state==='running'||current.state==='done'">{{ current.page===0?'下一步':'提交并生成' }}<Icon name="arrow" :size="14" /></button></div></footer>
                  </form>

                  <div v-if="message.card==='upload'" class="ops-card ops-upload-card"><header><span class="ops-card-symbol blue"><Icon name="shield" :size="19" /></span><div><h2>添加待检查材料</h2><p>Word、Excel、PDF 或 ZIP 文件</p></div></header><input :ref="setUploadInput" type="file" accept=".doc,.docx,.xls,.xlsx,.pdf,.zip" multiple hidden @change="attach" /><button class="ops-dropzone" :disabled="current.state==='running'||current.state==='done'" @click="uploadInput?.click()"><Icon name="upload" :size="25" /><b>选择需要检查的材料</b><span>支持一次添加多个文件 · 本Demo不上传文件</span></button><div v-for="(file,fileIndex) in current.files" :key="file.name" class="ops-file-row"><span class="ops-file-icon"><Icon name="file" :size="17" /></span><div><b>{{ file.name }}</b><small>{{ file.size }}{{ file.demo?' · 演示材料':'' }}</small></div><button :disabled="current.state==='running'||current.state==='done'" :aria-label="'移除'+file.name" @click="current.files.splice(fileIndex,1)"><Icon name="close" :size="14" /></button></div><footer><button v-if="props.isAdmin" class="ops-text-button" :disabled="current.state==='running'||current.state==='done'" @click="sampleFiles">使用演示材料</button><button class="ops-primary" :disabled="!current.files.length||current.state==='running'||current.state==='done'" @click="submitFiles">开始检查演示<Icon name="arrow" :size="14" /></button></footer></div>

                  <div v-if="message.card==='progress'" class="ops-card ops-progress-card"><div class="ops-tool-line"><span :class="{'ops-spinner':current.state==='running'}"><Icon :name="current.state==='running'?'layers':current.state==='cancelled'?'close':'check'" :size="17" /></span><b>{{ toolLabel }}</b><small>{{ current.state==='running'?'模拟工具执行中':current.state==='cancelled'?'已取消':'演示执行完成' }}</small><button v-if="current.state==='running'" class="ops-text-button" @click="cancel">取消</button><button v-else-if="current.state==='cancelled'" class="ops-text-button" @click="run">重新执行</button></div><div class="ops-progress-track"><i :style="{width:current.progress+'%'}"></i></div><div class="ops-progress-phases"><span v-for="(phase,phaseIndex) in phases" :key="phase" :class="{passed:current.state==='done'||phaseIndex<progressIndex}"><Icon :name="current.state==='done'||phaseIndex<progressIndex?'check':'clock'" :size="12" />{{ phase }}</span><b>{{ current.progress }}%</b></div></div>

                  <div v-if="message.card==='result'" class="ops-results"><div class="ops-result-heading"><span><Icon name="check" :size="15" />{{ current.mode==='audit'?'材料提交摘要':'材料预览已就绪' }}</span><small>演示结果</small></div><div v-if="current.mode==='audit'" class="ops-audit-summary"><div><b>{{ current.files.length.toString().padStart(2,'0') }}</b><span>份材料已添加</span></div><p>正式接入后，这里会展示稽核结论、问题位置与修订建议。当前未执行真实稽核。</p></div><div v-for="name in outputs" :key="name" class="ops-result-file"><span class="ops-result-file-icon"><Icon name="file" :size="22" /></span><div><b>{{ name }}</b><small>基于本次填写信息 · 演示文本</small></div><button class="ops-text-button" @click="preview=resultText(name)">预览</button><button class="ops-icon-button" :aria-label="'下载'+name+'演示文本'" @click="download(name)"><Icon name="download" :size="17" /></button></div><p class="ops-result-note">演示文本用于查看交互效果。正式文件由后续接入的专业工具生成。</p></div>
                </div>
              </article>
            </div>
          </div>
          <div class="ops-composer-wrap"><div v-if="current.mode" class="ops-active-tool"><Icon :name="current.mode==='audit'?'shield':'file'" :size="13" />当前能力：{{ toolLabel }}<span>表单与对话保持同步</span></div><form class="ops-composer" @submit.prevent="send"><textarea v-model="input" aria-label="向运维助手发送消息" placeholder="描述你的运维需求，例如：帮我生成一份定级报告…" rows="2" @keydown.enter.exact="($event.isComposing ? undefined : ($event.preventDefault(),send()))"></textarea><div><span><Icon name="layers" :size="14" />定级备案工作空间</span><button :disabled="!input.trim()||current.state==='running'" aria-label="发送消息"><Icon name="send" :size="18" /></button></div></form><p class="ops-composer-note">交互演示 · 未接入对话模型和真实工具执行 · Enter 发送，Shift + Enter 换行</p></div>
        </section>

        <aside class="ops-context" :class="{open:contextOpen}"><div class="ops-context-title"><Icon name="layers" :size="16" /><b>任务上下文</b><button class="ops-context-close" aria-label="关闭任务上下文" @click="contextOpen=false"><Icon name="close" :size="15" /></button></div><div class="ops-context-section"><small>当前任务</small><div class="ops-task-icon"><Icon :name="current.mode==='audit'?'shield':'file'" :size="20" /></div><h3>{{ current.mode ? toolLabel : '等待开始新任务' }}</h3><p>{{ current.mode ? current.mode==='audit'?'材料检查与结果呈现':'在对话中完成信息收集' : '选择一个能力，或直接发送你的需求。' }}</p><span class="ops-context-status"><i></i>{{ current.state==='running'?'演示执行中':current.state==='done'?'演示已完成':current.mode?'等待提交':'就绪' }}</span></div><div v-if="current.mode==='generate'" class="ops-context-section"><small>系统信息</small><dl><dt>系统名称</dt><dd>{{ current.draft.name||'尚未填写' }}</dd><dt>负责单位</dt><dd>{{ current.draft.unit||'尚未填写' }}</dd><dt>系统类型</dt><dd>{{ current.draft.type||'尚未选择' }}</dd></dl><div class="ops-context-completion"><span>必要信息</span><b>{{ completed }}/6</b></div><div class="ops-progress-track"><i :style="{width:completed/6*100+'%'}"></i></div></div><div v-if="current.mode==='audit'" class="ops-context-section"><small>已添加材料</small><p v-if="!current.files.length">添加材料后将在这里汇总。</p><div v-for="file in current.files" :key="file.name" class="ops-context-file"><Icon name="file" :size="14" /><span>{{ file.name }}</span></div></div><div class="ops-context-section"><small>处理流程</small><ol><li :class="{done:!!current.mode}"><span>1</span><div><b>理解需求</b><p>选择适合的专业能力</p></div></li><li :class="{done:current.state==='running'||current.state==='done'}"><span>2</span><div><b>补充必要信息</b><p>在对话中填写并提交</p></div></li><li :class="{done:current.state==='done'}"><span>3</span><div><b>执行与交付</b><p>跟踪进度，查看结果</p></div></li></ol></div><div class="ops-context-hint"><Icon name="link" :size="16" /><p>两项专业能力，共用一个对话入口。后续可继续接入其他运维工具。</p></div></aside>
      </div>
    </div>
    <Transition name="ops-toast"><div v-if="notice" class="ops-notice" role="status">{{ notice }}</div></Transition>
    <div v-if="preview" class="ops-preview-shade" @click.self="preview=''"><section ref="previewPanel" class="ops-preview" tabindex="-1" @keydown="previewKeys" role="dialog" aria-modal="true" aria-label="演示材料预览"><header><b>演示材料预览</b><button aria-label="关闭预览" @click="preview=''"><Icon name="close" /></button></header><pre tabindex="0">{{ preview }}</pre></section></div>
  </div>
</template>

<style scoped src="./agent-demo.css"></style>
