<script setup>
/**
 * 页面头：一行标题，仅此而已。
 *
 * 早期版本是渐变横幅 + 大 emoji + 主标题 + 副标题，等于三句同义话叠在一起。
 * 现在只保留页面名；需要补充信息（结果数、更新时间）时走右侧 meta 插槽，
 * 用位置和对齐承担原本靠文字解释的职责。
 */
defineProps({
  title: { type: String, required: true },
  meta: { type: String, default: '' },
})
</script>

<template>
  <header class="page-head">
    <h1>{{ title }}</h1>
    <slot name="meta">
      <span v-if="meta" class="meta">{{ meta }}</span>
    </slot>
  </header>
</template>

<style scoped>
.page-head {
  display: flex; align-items: baseline; gap: 12px;
  margin: 0 0 18px;
}
h1 {
  margin: 0; font-size: 22px; font-weight: 650;
  letter-spacing: -0.2px; color: var(--text);
}
.meta { margin-left: auto; font-size: 12.5px; color: var(--muted); }
</style>
