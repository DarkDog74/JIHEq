<script setup lang="ts">
import AuditMethod from './AuditMethod.vue'
import { nextTick, computed, onMounted, ref } from 'vue'
import RuleCenter from './RuleCenter.vue'
const props = defineProps<{ csrfToken: string }>()
const emit = defineEmits<{ saved: []; unauthorized: [] }>()
type Item = { method?:string; id: string; name: string; group: string; enabled: boolean }
const editing = ref("")
const items = ref<Item[]>([]), revision = ref(0), busy = ref(false), error = ref(''), message = ref(''), dirty = ref(false), ready = ref(false)
const groups = computed(() => [...new Set(items.value.map(i => i.group))])
const count = computed(() => items.value.filter(i => i.enabled).length)
const base = import.meta.env.BASE_URL.replace(/\/$/, '')
async function request(method = 'GET') {
  const r = await fetch(base + '/api/audit-config', { method, credentials: 'same-origin',
    headers: method === 'PUT' ? { 'Content-Type': 'application/json', 'X-CSRF-Token': props.csrfToken } : {},
    body: method === 'PUT' ? JSON.stringify({ revision: revision.value, disabled_ids: items.value.filter(i => !i.enabled).map(i => i.id) }) : undefined })
  if (r.status === 401) emit('unauthorized')
  const data = await r.json()
  if (!r.ok) throw new Error(data.detail || '读取配置失败')
  return data
}
async function load() {
  busy.value = true; error.value = ''; message.value = ''
  try { const data = await request(); items.value = data.items; revision.value = data.revision; dirty.value = false; ready.value = true }
  catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
async function save() {
  busy.value = true; error.value = ''; message.value = ''
  try { const data = await request('PUT'); items.value = data.items; revision.value = data.revision; dirty.value = false; message.value = '配置已保存，对之后新建的稽核任务生效。'; emit('saved') }
  catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
function changed() { dirty.value = true; message.value = '' }
function setGroup(group: string, enabled: boolean) { items.value.filter(i => i.group === group).forEach(i => { i.enabled = enabled }); changed() }
function pauseRisk() { items.value.filter(i => i.id.startsWith('FX-') || i.id === 'FHX-05').forEach(i => { i.enabled = false }); changed() }
const custom=ref(false), visited=ref(false), query=ref(''), category=ref(''), kind=ref(''), state=ref('')
const creator=ref<InstanceType<typeof RuleCenter>>()
const active=computed(()=>items.value.find(x=>x.id===editing.value))
const filtered=computed(()=>items.value.filter(x=>
  (!category.value||x.group===category.value)&&(!kind.value||x.method===kind.value)&&
  (!state.value||x.enabled===(state.value==='启用'))&&
  (x.id+x.name+x.group).toLowerCase().includes(query.value.trim().toLowerCase())))
const visibleGroups=computed(()=>groups.value.filter(g=>filtered.value.some(x=>x.group===g)))
const top=ref<HTMLElement>()
let last:HTMLElement|null=null
async function editItem(id:string,event:Event){
  last=event.currentTarget as HTMLElement
  editing.value=id
  await nextTick()
  top.value?.scrollIntoView({block:'start'})
}
async function back(){
  editing.value=''
  await nextTick()
  last?.focus()
}
async function library(add=false){
  custom.value=visited.value=true
  await nextTick()
  if(add) creator.value?.createFlow()
}
function resetFilters(){query.value=category.value=kind.value=state.value=''}
onMounted(load)
</script>
<template>
  <section class="audit-settings glass-panel">
    <div class="heading" ref="top">
      <h1>稽核项中心</h1>
      <button v-if="custom ? !creator?.editingCustom : !active" class="primary" @click="library(true)">＋ 新增稽核项</button>
    </div>
    <nav class="switcher" aria-label="稽核项来源">
      <button :aria-pressed="!custom" @click="custom=false">内置稽核项 · {{items.length}} {{dirty?' •':''}}</button>
      <button :aria-pressed="custom" @click="library()">自定义稽核项</button>
    </nav>
    <RuleCenter v-if="visited" v-show="custom" ref="creator" :items="items" :csrf-token="props.csrfToken" @saved="emit('saved')" @unauthorized="emit('unauthorized')" />
    <div v-show="!custom">
    <div v-if="active" class="editor">
      <button @click="back">← 返回列表</button> <strong>{{active.id}} · {{active.name}}</strong>
      <RuleCenter :key="active.id" :builtin="active" @method="active.method=$event" :items="items" :csrf-token="props.csrfToken" @saved="emit('saved')" @unauthorized="emit('unauthorized')" />
    </div>
    <div v-show="!active">
    <div class="filters">
      <input v-model="query" type="search" placeholder="搜索编号、名称或分类" aria-label="搜索内置稽核项">
      <select v-model="category" aria-label="稽核项分类"><option value="">全部分类</option><option v-for="g in groups" :key="g">{{g}}</option></select>
      <select v-model="kind" aria-label="稽核类型"><option value="">全部类型</option><option v-for="k in ['模型稽核','规则稽核']" :key="k" :value="k">{{k}} · {{items.filter(i=>i.method===k).length}}</option></select>
      <select v-model="state" aria-label="启停筛选"><option value="">全部状态</option><option>启用</option><option>停用</option></select>
      <button @click="resetFilters">重置筛选</button>
    </div>
    <p>找到 {{filtered.length}} 项 · 勾选调整启停，保存后对新任务生效。编辑稽核项可查看原文、修改条件和试跑。</p>
    <p v-if="error" class="error-banner" role="alert">{{ error }} <button :disabled="busy" @click="load">重新读取配置</button></p>
    <p v-if="message" role="status">{{ message }}</p>
    <div class="audit-settings-toolbar"><strong>已启用 {{ count }} / {{ items.length }} 项</strong><span v-if="dirty">有未保存修改</span><button :disabled="busy || !ready" @click="pauseRisk">停用风险评估相关项</button><button :disabled="busy || !ready" @click="load">撤销未保存修改</button><button :disabled="busy || !ready || !dirty || count === 0" @click="save">{{ busy ? '处理中…' : '保存稽核项配置' }}</button></div>
    <p v-if="ready && count === 0" role="alert">至少保留一个启用的稽核项。</p>
    <fieldset v-for="group in visibleGroups" :key="group" :disabled="busy"><legend>{{ group }} · {{ items.filter(i => i.group === group && i.enabled).length }} / {{ items.filter(i => i.group === group).length }}</legend><div v-if="!query && !kind && !state" class="audit-group-tools"><button @click="setGroup(group, true)">启用本组</button><button @click="setGroup(group, false)">停用本组</button></div><div v-for="item in filtered.filter(i => i.group === group)" :key="item.id">
      <div class="item-row">
        <label><input v-model="item.enabled" type="checkbox" @change="changed"><span><b>{{ item.id }}</b><AuditMethod :mode="item.method"/> {{ item.name }}</span><small>{{ item.enabled ? '启用' : '停用' }}</small></label>
        <button @click="editItem(item.id,$event)">编辑稽核项</button>
      </div>
    </div></fieldset>
    </div></div>
  </section>
</template>
<style scoped>
.heading,.switcher,.filters{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
.heading{justify-content:space-between;scroll-margin-top:90px}.heading h1{margin:0}
.switcher{margin:18px 0;border-bottom:1px solid #cdddeb}
.switcher button{border:0;background:none;padding:14px;border-radius:0;border-bottom:3px solid transparent}
.switcher button[aria-pressed=true]{border-color:#1264ac;color:#104f93;font-weight:700}
.filters input,.filters select{border:1px solid #cbd9e6;background:white;color:#234869;padding:10px;border-radius:8px;font:inherit;max-width:100%;margin:0}
.filters input{flex:1;min-width:190px}
button.primary,.audit-settings-toolbar button:last-child:enabled{background:#145fa4;color:white}
.editor>button{margin-right:12px}.item-row:hover{background:#f3f8fc}
.audit-settings-toolbar{padding:12px;background:#edf5fc;border-radius:10px}.audit-settings-toolbar strong{margin-right:auto}

.item-row{display:flex;align-items:center;gap:12px}.item-row label{flex:1}.item-row button{flex-shrink:0}

.audit-settings{max-width:1160px;margin:28px auto;padding:28px;color:#1c3550}h1{margin-top:0;font-size:26px}p{line-height:1.7;color:#60748b}.audit-settings-toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:12px;margin:22px 0}button{padding:9px 13px;border:1px solid #cbd5e1;border-radius:8px;background:#fff;color:#23568b;cursor:pointer}button:disabled{opacity:.5;cursor:not-allowed}fieldset{margin:18px 0;padding:16px;border:1px solid #d6e1ec;border-radius:10px}legend{padding:0 8px;font-weight:600}.audit-group-tools{display:flex;gap:8px;margin:0 0 12px}label{display:flex;gap:12px;align-items:flex-start;padding:12px 0;border-top:1px solid #edf1f6}input{margin-top:4px;accent-color:#2878b9}label span{flex:1;line-height:1.6}small{flex-shrink:0;color:#71859c}b{margin-right:8px}@media(max-width:640px){.audit-settings{padding:16px}.audit-settings-toolbar strong{width:100%}}
</style>
