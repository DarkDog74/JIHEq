<script setup lang="ts">
defineProps<{mode?:string}>()
</script>
<template><span v-if="mode" class="method-tag" :class="{model:mode==='模型稽核'}">{{mode}}</span></template>
<style scoped>
.method-tag{display:inline-block;vertical-align:middle;margin:2px 6px;padding:2px 7px;border-radius:6px;background:#e3f3ef;color:#116550;font:600 12px/1.5 system-ui;white-space:nowrap;letter-spacing:0}
.method-tag.model{background:#ede7ff;color:#6238a7}
</style>
