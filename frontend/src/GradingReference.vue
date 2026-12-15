<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
type Node = { id: string; name: string; code: string | null; remark: string | null; is_retired: boolean; a_units?: Node[]; b_units?: Node[] }
type Rule = { id: string; title: string; element_name: string; metric_code: string | null; doc_section: string; doc_table_no: string | null; note: string | null; source: string; scopes: { target_id: string; path_ids: string[]; path_names: string[] }[]; items: { id: string; condition_text: string | null; is_unconditional: boolean; score: number }[] }
type Data = { metadata: { system_version: string; source_extracted_on: string }; counts: Record<string, number>; network_types: Node[]; evaluation_rules: Rule[]; grade_mappings: { grade: number; k_min: number; k_max: number; k_min_inclusive: boolean; k_max_inclusive: boolean }[] }
const props = defineProps<{ page: 'units' | 'assignments' }>()
const emit = defineEmits<{ unauthorized: []; navigate: [page: 'units' | 'assignments'] }>()
const data = ref<Data | null>(null)
const error = ref('')
const unitSearch = ref('')
const networkFilter = ref('')
const ruleSearch = ref('')
const scopeFilter = ref('')
const includeAncestors = ref(false)
const expanded = ref(new Set<string>())
const networks = computed(() => (data.value?.network_types || []).filter(n => !n.is_retired))
const scopes = computed(() => networks.value.flatMap(n => [{node:n,path:[n]}, ...(n.a_units || []).filter(a => !a.is_retired).flatMap(a => [
  {node:a,path:[n,a]}, ...(a.b_units || []).filter(b => !b.is_retired).map(b => ({node:b,path:[n,a,b]}))])]))
const selectedScope = computed(() => scopes.value.find(s => s.node.id === scopeFilter.value))
const unitRows = computed(() => networks.value.flatMap(n => (n.a_units || []).filter(a => !a.is_retired).flatMap(a => {
  const children = (a.b_units || []).filter(b => !b.is_retired)
  return (children.length ? children : [null]).map(b => ({network:n,a,b,leaf:b || a}))
})).filter(row => (!networkFilter.value || row.network.id === networkFilter.value) &&
  [row.network.name,row.a.name,row.b?.name,row.leaf.code].join(' ').toLowerCase().includes(unitSearch.value.trim().toLowerCase())))
function span(index: number, level: 'network' | 'a') {
  const rows = unitRows.value
  if (index > 0 && rows[index - 1]![level].id === rows[index]![level].id) return 0
  let end = index + 1
  while (end < rows.length && rows[end]![level].id === rows[index]![level].id) end++
  return end - index
}
const rules = computed(() => (data.value?.evaluation_rules || []).filter(r => {
  const scopeMatches = !scopeFilter.value || r.scopes.some(s => s.target_id === scopeFilter.value ||
    includeAncestors.value && selectedScope.value?.path.some(n => n.id === s.target_id))
  const text = [r.title,r.doc_table_no,r.doc_section,r.element_name,r.metric_code,r.note,...r.scopes.flatMap(s => s.path_names),...r.items.map(i => i.condition_text)].join(' ').toLowerCase()
  return scopeMatches && text.includes(ruleSearch.value.trim().toLowerCase())
}))
const visibleConditions = computed(() => rules.value.reduce((count,r) => count+r.items.length,0))
function toggle(id: string) {
  const next = new Set(expanded.value)
  next.has(id) ? next.delete(id) : next.add(id)
  expanded.value = next
}
function openRules(id: string) {
  scopeFilter.value = id
  ruleSearch.value = ''
  includeAncestors.value = true
  emit('navigate','assignments')
}
function clearRules() { scopeFilter.value=''; ruleSearch.value=''; includeAncestors.value=false }
async function load() {
  error.value = ''
  try {
    const response = await fetch(import.meta.env.BASE_URL.replace(/\/$/, '') + '/api/grading-reference')
    if (response.status === 401) { emit('unauthorized'); return }
    if (!response.ok) throw new Error('定级依据加载失败，请重试')
    data.value = await response.json()
  } catch (e) { error.value = (e as Error).message }
}
onMounted(load)
</script>

<template>
  <section class="grading-reference glass-panel">
    <nav class="reference-nav" aria-label="定级依据页面">
      <button :class="{active: props.page === 'units'}" :aria-current="props.page === 'units' ? 'page' : undefined" @click="emit('navigate','units')">网络和系统单元</button>
      <button :class="{active: props.page === 'assignments'}" :aria-current="props.page === 'assignments' ? 'page' : undefined" @click="emit('navigate','assignments')">定级要素赋值</button>
    </nav>
    <div class="reference-title"><h2>{{ props.page === 'units' ? '网络和系统单元' : '定级要素赋值' }}</h2><span v-if="data" class="reference-version">{{ data.metadata.system_version }}</span></div>
    <p class="reference-description">{{ props.page === 'units' ? '按网络／系统类型、A类及B类单元展示分类和网络单元类型代码。' : '按归属查阅三要素赋值表，展开查看条件与分值，保留原标准及第1号修改单标记。' }} <template v-if="data">数据快照：{{ data.metadata.source_extracted_on }} · 只读参考</template></p>
    <p v-if="error" role="alert">{{ error }} <button @click="load">重试</button></p>
    <p v-else-if="!data" role="status">正在加载定级依据…</p>
    <template v-if="data">
      <template v-if="props.page === 'units'">
        <div class="reference-toolbar">
          <label>网络／系统类型<select v-model="networkFilter"><option value="">全部类型</option><option v-for="n in networks" :key="n.id" :value="n.id">{{ n.name }}</option></select></label>
          <label>搜索单元<input v-model="unitSearch" placeholder="搜索类型、A/B类单元或8位代码" type="search"></label>
          <button class="reference-reset" @click="networkFilter='';unitSearch=''">重置筛选</button>
        </div>
        <p class="reference-count">共 {{ data.counts.network_types }} 类 · {{ data.counts.a_units }} 个A类 · {{ data.counts.b_units }} 个B类 · {{ data.counts.leaf_units }} 个叶子单元，当前显示 {{ unitRows.length }} 行</p>
        <div class="reference-scroll"><table class="units-table"><thead><tr><th>网络／系统类型</th><th>A类网络／系统单元</th><th>B类网络／系统单元</th><th>网络单元类型代码</th><th>备注</th><th>操作</th></tr></thead><tbody>
          <tr v-for="(row,index) in unitRows" :key="row.leaf.id">
            <td v-if="span(index,'network')" :rowspan="span(index,'network')" class="reference-group"><strong>{{ row.network.name }}</strong><p v-if="row.network.remark">{{ row.network.remark }}</p></td>
            <td v-if="span(index,'a')" :rowspan="span(index,'a')">{{ row.a.name }}</td>
            <td>{{ row.b?.name || '—' }}</td><td class="reference-code">{{ row.leaf.code || '—' }}</td>
            <td class="reference-remark">{{ [row.a.remark,row.b?.remark].filter(Boolean).join('\n') || '—' }}</td>
            <td><button class="reference-link" @click="openRules(row.leaf.id)">赋值表</button></td>
          </tr>
          <tr v-if="!unitRows.length"><td colspan="6" class="reference-empty">未找到匹配单元</td></tr>
        </tbody></table></div>
      </template>
      <template v-else>
        <div class="reference-toolbar">
          <label>按归属筛选<select v-model="scopeFilter"><option value="">全部归属</option><optgroup v-for="n in networks" :key="n.id" :label="n.name"><option v-for="s in scopes.filter(s => s.path[0]!.id === n.id)" :key="s.node.id" :value="s.node.id">{{ s.path.map(n => n.name).join(' / ') }}</option></optgroup></select></label>
          <label>查找赋值表<input v-model="ruleSearch" placeholder="搜表号、标题、归属或条件" type="search"></label>
          <button class="reference-reset" @click="clearRules">重置筛选</button>
        </div>
        <label v-if="scopeFilter" class="reference-related"><input type="checkbox" v-model="includeAncestors"> 同时查看祖先范围的候选配置</label>
        <p class="reference-count">共 {{ data.counts.evaluation_rules }} 张表 / {{ data.counts.evaluation_conditions }} 条赋值，当前显示 {{ rules.length }} 张表 / {{ visibleConditions }} 条赋值</p>
        <p v-if="scopeFilter" class="reference-description">祖先配置仅供核对，须结合显式适用范围判断；无适用配置时需人工校核。</p>
        <div class="reference-scroll"><table class="rules-table"><thead><tr><th>展开</th><th>归属</th><th>表号／条款</th><th>定级要素</th><th>标题与说明</th><th>赋值条数</th></tr></thead><tbody>
          <template v-for="r in rules" :key="r.id">
            <tr>
              <td><button class="reference-expand" :aria-label="(expanded.has(r.id) ? '收起' : '展开') + r.title + ' ' + (r.doc_table_no || r.doc_section)" :aria-expanded="expanded.has(r.id)" @click="toggle(r.id)">{{ expanded.has(r.id) ? '−' : '+' }}</button></td>
              <td><p v-for="s in r.scopes" :key="s.target_id" class="reference-scope">{{ s.path_names.join(' → ') }}</p></td>
              <td><strong>{{ r.doc_table_no ? '表' + r.doc_table_no : '正文' }}</strong><small>§ {{ r.doc_section }}</small></td>
              <td><span class="reference-element">{{ r.element_name }}</span><small v-if="r.metric_code">指标 {{ r.metric_code }}</small></td>
              <td>{{ r.title }}<span class="reference-source" :class="{amendment:r.source === 'amendment'}">{{ r.source === 'amendment' ? '第1号修改单' : r.source === 'original' ? '原标准' : r.source }}</span><p v-if="r.note" class="reference-remark">{{ r.note }}</p></td>
              <td class="reference-number">{{ r.items.length }}</td>
            </tr>
            <tr v-if="expanded.has(r.id)" class="reference-expanded"><td colspan="6"><table class="conditions-table"><thead><tr><th>条件描述</th><th>赋值</th></tr></thead><tbody><tr v-for="i in r.items" :key="i.id"><td>{{ i.is_unconditional ? '无条件，取该赋值' : i.condition_text }}</td><td class="reference-number">{{ i.score }}</td></tr></tbody></table></td></tr>
          </template>
          <tr v-if="!rules.length"><td colspan="6" class="reference-empty">当前筛选下没有赋值表，请调整归属或搜索条件。</td></tr>
        </tbody></table></div>
        <details class="reference-grades"><summary>安全等级值与安全等级映射</summary><p>按报告实际权重计算k，四舍五入保留一位小数后映射等级。</p><table><thead><tr><th>安全等级</th><th>k值区间</th></tr></thead><tbody><tr v-for="r in data.grade_mappings" :key="r.grade"><td>{{ r.grade }}级</td><td>{{ r.k_min_inclusive ? '[' : '(' }}{{ r.k_min }}, {{ r.k_max }}{{ r.k_max_inclusive ? ']' : ')' }}</td></tr></tbody></table></details>
      </template>
    </template>
  </section>
</template>

<style scoped>
.grading-reference{padding:24px;color:#294764;min-width:0}.reference-nav{display:flex;gap:6px;border-bottom:1px solid #dae4ee;margin-bottom:24px}.reference-nav button{padding:12px 20px;border:0;border-bottom:3px solid transparent;background:none;color:#64748b;font-weight:600;cursor:pointer}.reference-nav button.active{color:#1767c5;border-bottom-color:#1767c5}.reference-title{display:flex;align-items:center;gap:12px}.reference-title h2{margin:0;font-size:22px}.reference-version{background:#eaf2ff;padding:4px 8px;border-radius:5px;font-size:12px;color:#1767c5}.reference-description,.reference-count{font-size:13px;line-height:1.8;color:#64748b}.reference-toolbar{display:flex;gap:16px;align-items:end;flex-wrap:wrap;margin-top:22px}.reference-toolbar label{display:flex;flex-direction:column;gap:6px;font-size:12px;min-width:240px;max-width:100%}.reference-toolbar input,.reference-toolbar select{padding:10px 12px;background:#fff;border:1px solid #cbd8e5;border-radius:6px;color:#294764;max-width:100%;width:300px}.reference-reset{padding:10px;border:1px solid #cbd8e5;border-radius:6px;background:#fff;color:#405b76;cursor:pointer}.reference-scroll{max-height:66vh;overflow:auto;border:1px solid #dae4ee;border-radius:8px}.grading-reference table{width:100%;border-collapse:collapse;font-size:13px;background:#fff}.grading-reference th,.grading-reference td{border-bottom:1px solid #e2eaf2;border-right:1px solid #e2eaf2;padding:12px;vertical-align:top;text-align:left;line-height:1.8;white-space:pre-wrap}.grading-reference th{background:#eff4fa;color:#47627c;font-weight:600}.reference-scroll>table>thead{position:sticky;top:0;z-index:1}.units-table{min-width:1000px}.rules-table{min-width:920px}.units-table th:nth-child(1){width:18%}.units-table th:nth-child(2){width:19%}.units-table th:nth-child(3){width:17%}.units-table th:nth-child(4){width:130px}.units-table th:last-child{width:76px}.rules-table>thead>tr>th:nth-child(1){width:56px}.rules-table>thead>tr>th:nth-child(2){width:25%}.rules-table>thead>tr>th:nth-child(3){width:105px}.rules-table>thead>tr>th:nth-child(4){width:170px}.rules-table>thead>tr>th:last-child{width:90px}.reference-group{background:#f7faff}.reference-group p,.reference-remark{font-size:12px;color:#64748b;margin:4px 0;line-height:1.8}.reference-code{font-family:Consolas,monospace;font-size:13px;white-space:nowrap!important}.reference-link{border:0;background:none;color:#1767c5;cursor:pointer;white-space:nowrap;padding:0}.reference-expand{border:1px solid #c4d1df;border-radius:4px;background:#fff;color:#47627c;width:26px;height:26px;cursor:pointer}.reference-scope{margin:0 0 4px;font-size:12px}.grading-reference small{display:block;font-size:12px;color:#64748b}.reference-element{display:inline-block;background:#e9f5f4;color:#20766c;border-radius:4px;padding:2px 6px;font-size:12px}.reference-source{display:inline-block;margin-left:8px;background:#edf1f7;color:#607087;border-radius:4px;padding:1px 6px;font-size:11px}.reference-source.amendment{background:#f2eafe;color:#7954ae}.reference-expanded>td{background:#f7faff;padding:16px 24px}.conditions-table{border:1px solid #dae4ee;table-layout:fixed}.conditions-table th:first-child{width:auto}.conditions-table th:last-child{width:80px}.reference-number{font-variant-numeric:tabular-nums}.reference-related{display:flex;align-items:center;gap:6px;font-size:12px;margin-top:14px}.reference-empty{text-align:center!important;padding:32px!important;color:#64748b}.reference-grades{margin-top:24px}.reference-grades summary{cursor:pointer;font-weight:600}.reference-grades table{margin-top:12px}@media(max-width:700px){.grading-reference{padding:16px}.reference-title{flex-wrap:wrap}.reference-toolbar label{min-width:0;width:100%}.reference-toolbar input,.reference-toolbar select{width:100%}.reference-nav button{padding:12px 10px}.reference-scroll{max-height:65vh}}
</style>
