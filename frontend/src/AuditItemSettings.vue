<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
const props = defineProps<{ csrfToken: string }>()
const emit = defineEmits<{ saved: []; unauthorized: [] }>()
type Item = { id: string; name: string; group: string; enabled: boolean }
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
onMounted(load)
</script>
<template>
  <section class="audit-settings glass-panel">
    <h1>稽核项配置</h1>
    <p>全系统统一配置，仅管理员可修改。新任务按创建时的配置执行，正在运行的任务与历史结果不受影响。</p>
    <p>风险评估报告相关项包括 FX-01～FX-19，以及 FHX-05“检查一级系统是否提供风险评估报告”。</p>
    <p v-if="error" class="error-banner" role="alert">{{ error }} <button :disabled="busy" @click="load">重新读取配置</button></p>
    <p v-if="message" role="status">{{ message }}</p>
    <div class="audit-settings-toolbar"><strong>已启用 {{ count }} / {{ items.length }} 项</strong><span v-if="dirty">有未保存修改</span><button :disabled="busy || !ready" @click="pauseRisk">停用风险评估相关项</button><button :disabled="busy || !ready" @click="load">撤销未保存修改</button><button :disabled="busy || !ready || !dirty || count === 0" @click="save">{{ busy ? '处理中…' : '保存稽核项配置' }}</button></div>
    <p v-if="ready && count === 0" role="alert">至少保留一个启用的稽核项。</p>
    <fieldset v-for="group in groups" :key="group" :disabled="busy"><legend>{{ group }} · {{ items.filter(i => i.group === group && i.enabled).length }} / {{ items.filter(i => i.group === group).length }}</legend><div class="audit-group-tools"><button @click="setGroup(group, true)">启用本组</button><button @click="setGroup(group, false)">停用本组</button></div><label v-for="item in items.filter(i => i.group === group)" :key="item.id"><input v-model="item.enabled" type="checkbox" @change="changed"><span><b>{{ item.id }}</b> {{ item.name }}</span><small>{{ item.enabled ? '启用' : '停用' }}</small></label></fieldset>
  </section>
</template>
<style scoped>
.audit-settings{max-width:1160px;margin:28px auto;padding:28px;color:#1c3550}h1{margin-top:0;font-size:26px}p{line-height:1.7;color:#60748b}.audit-settings-toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:12px;margin:22px 0}button{padding:9px 13px;border:1px solid #cbd5e1;border-radius:8px;background:#fff;color:#23568b;cursor:pointer}button:disabled{opacity:.5;cursor:not-allowed}fieldset{margin:18px 0;padding:16px;border:1px solid #d6e1ec;border-radius:10px}legend{padding:0 8px;font-weight:600}.audit-group-tools{display:flex;gap:8px;margin:0 0 12px}label{display:flex;gap:12px;align-items:flex-start;padding:12px 0;border-top:1px solid #edf1f6}input{margin-top:4px;accent-color:#2878b9}label span{flex:1;line-height:1.6}small{flex-shrink:0;color:#71859c}b{margin-right:8px}@media(max-width:640px){.audit-settings{padding:16px}.audit-settings-toolbar strong{width:100%}}
</style>
