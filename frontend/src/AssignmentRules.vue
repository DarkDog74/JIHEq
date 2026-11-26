<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ text: string }>()
type Block = { kind: 'text' | 'heading' | 'table'; text?: string; rows?: string[][] }
const clean = (text: string) => text.replace(/\*\*/g, '')
const blocks = computed(() => {
  const result: Block[] = []
  const lines = props.text.split(/\r?\n/)
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index]!.trim()
    if (!line) continue
    if (line.startsWith('|')) {
      const rows: string[][] = []
      while (index < lines.length && lines[index]!.trim().startsWith('|')) {
        const cells = lines[index]!.trim().replace(/^\||\|$/g, '').split('|').map(cell => clean(cell.trim()))
        if (!cells.every(cell => /^:?-+:?$/.test(cell))) rows.push(cells)
        index++
      }
      index--
      result.push({kind:'table',rows})
    } else {
      result.push({kind: /^#+\s/.test(line) ? 'heading' : 'text',text:clean(line.replace(/^#+\s/, ''))})
    }
  }
  return result
})
</script>

<template>
  <div class="assignment-rules">
    <template v-for="(block,index) in blocks" :key="index">
      <h4 v-if="block.kind === 'heading'">{{ block.text }}</h4>
      <div v-else-if="block.kind === 'table'" class="assignment-table"><table><tbody><tr v-for="(row,rowIndex) in block.rows" :key="rowIndex"><component :is="rowIndex === 0 ? 'th' : 'td'" v-for="(cell,cellIndex) in row" :key="cellIndex">{{ cell }}</component></tr></tbody></table></div>
      <p v-else>{{ block.text }}</p>
    </template>
  </div>
</template>

<style scoped>
.assignment-rules{padding:16px 20px;background:#fff;border:1px solid #dce6f1;border-radius:8px;color:#40556c;font-size:12px;line-height:1.9}.assignment-rules h4{margin:0 0 12px;font-size:14px;color:#294764}.assignment-rules p{margin:10px 0;white-space:pre-wrap}.assignment-table{overflow-x:auto;margin:12px 0}.assignment-table table{border-collapse:collapse;width:100%;font-size:12px}.assignment-table th,.assignment-table td{border:1px solid #dce6f1;padding:8px 12px;text-align:left;white-space:pre-wrap}.assignment-table th{background:#f3f7fb;font-weight:600}
</style>
