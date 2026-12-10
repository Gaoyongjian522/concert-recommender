<script setup>
/**
 * 首页城市选择器（单选）。
 *
 * 交互约定：
 *   · 只列「还有未来演出」的城市，避免用户选了城市却看到空页面；
 *   · 热门城市按场次排序取前 12 个，其余按省份分组浏览；
 *   · 支持搜索城市名/省份名；点「全部城市」或再次点击当前城市可回到全国模式。
 *
 * 选择结果由父组件持有（并写入 localStorage），本组件只负责展示与抛出。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps({
  modelValue: { type: String, default: '' },
  // [{ city, province, count }]，由后端 /api/concerts/cities 提供
  cities: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue'])

const open = ref(false)
const kw = ref('')
const root = ref(null)
const inputEl = ref(null)

// 热门城市：场次最多的 12 个
const hot = computed(() => props.cities.slice(0, 12))

// 按省份分组；搜索时同时匹配城市名与省份名（搜「广东」能列出广东所有城市）
const groups = computed(() => {
  const k = kw.value.trim()
  const list = k
    ? props.cities.filter(
        (c) => c.city.includes(k) || (c.province || '').includes(k),
      )
    : props.cities
  const map = new Map()
  for (const c of list) {
    const p = c.province || '港澳台及其他'
    if (!map.has(p)) map.set(p, [])
    map.get(p).push(c)
  }
  return [...map.entries()].map(([province, items]) => ({ province, items }))
})

function pick(city) {
  emit('update:modelValue', city)
  open.value = false
  kw.value = ''
}

function toggle() {
  open.value = !open.value
  if (open.value) nextTick(() => inputEl.value && inputEl.value.focus())
}

// 点击面板外部 / 按 Esc 关闭
function onDoc(e) {
  if (open.value && root.value && !root.value.contains(e.target)) open.value = false
}
function onKey(e) {
  if (e.key === 'Escape') open.value = false
}
onMounted(() => {
  document.addEventListener('click', onDoc)
  document.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => {
  document.removeEventListener('click', onDoc)
  document.removeEventListener('keydown', onKey)
})
</script>

<template>
  <div ref="root" class="city-picker">
    <button class="trigger" :class="{ on: !!modelValue }" @click="toggle">
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <path d="M8 14.2c2.6-2.8 4.4-5 4.4-7.3A4.4 4.4 0 0 0 3.6 6.9c0 2.3 1.8 4.5 4.4 7.3Z"
              fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
        <circle cx="8" cy="6.9" r="1.6" fill="none" stroke="currentColor" stroke-width="1.4" />
      </svg>
      <span class="cur">{{ modelValue || '全部城市' }}</span>
      <span class="caret">▾</span>
    </button>

    <div v-if="open" class="panel">
      <div class="search">
        <input
          ref="inputEl"
          v-model="kw"
          type="text"
          placeholder="搜索城市或省份，如 苏州 / 广东"
          maxlength="12"
        />
        <span v-if="kw" class="clear" @click="kw = ''">×</span>
      </div>

      <template v-if="!kw">
        <p class="label">热门城市</p>
        <div class="chips">
          <button
            v-for="c in hot"
            :key="c.city"
            class="chip"
            :class="{ on: c.city === modelValue }"
            @click="pick(c.city)"
          >
            {{ c.city }}<em>{{ c.count }}</em>
          </button>
        </div>
      </template>

      <p class="label">{{ kw ? '搜索结果' : '按省份浏览' }}</p>
      <div class="list">
        <div v-for="g in groups" :key="g.province" class="group">
          <p class="province">{{ g.province }}</p>
          <div class="cities">
            <button
              v-for="c in g.items"
              :key="c.city"
              class="city"
              :class="{ on: c.city === modelValue }"
              @click="pick(c.city)"
            >
              {{ c.city }}<em>{{ c.count }}</em>
            </button>
          </div>
        </div>
        <p v-if="!groups.length" class="empty">没有找到「{{ kw }}」的演出城市</p>
      </div>

      <button class="all" :class="{ on: !modelValue }" @click="pick('')">查看全部城市</button>
    </div>
  </div>
</template>

<style scoped>
.city-picker { position: relative; display: inline-block; }

.trigger {
  display: inline-flex; align-items: center; gap: 6px;
  height: 34px; padding: 0 12px;
  border: 1px solid var(--card-border); border-radius: 999px;
  background: #fff; color: var(--text); cursor: pointer;
  font-size: 13px; font-weight: 600;
  transition: border-color 0.15s, box-shadow 0.15s;
}
.trigger:hover { border-color: #c9c9d4; box-shadow: 0 2px 10px rgba(20, 20, 30, 0.06); }
.trigger.on { border-color: var(--brand); color: var(--brand); background: var(--brand-soft); }
.trigger svg { width: 14px; height: 14px; }
.trigger .caret { font-size: 10px; opacity: 0.65; margin-left: 1px; }

.panel {
  position: absolute; top: 42px; left: 0; z-index: 40;
  width: 348px; max-height: 420px;
  display: flex; flex-direction: column;
  background: #fff; border: 1px solid #e9e9f0; border-radius: 12px;
  box-shadow: 0 18px 44px rgba(20, 20, 30, 0.16);
  padding: 12px 12px 8px;
}

.search { position: relative; margin-bottom: 4px; }
.search input {
  width: 100%; height: 34px; box-sizing: border-box;
  padding: 0 28px 0 10px;
  border: 1px solid #e3e3ea; border-radius: 8px;
  background: #f7f7fa; font-size: 13px; color: var(--text);
  outline: none; transition: border-color 0.15s, background 0.15s;
}
.search input:focus { border-color: #c7c7d4; background: #fff; }
.search .clear {
  position: absolute; right: 9px; top: 50%; transform: translateY(-50%);
  color: #9c9ca8; font-size: 15px; line-height: 1; cursor: pointer;
}

.label {
  margin: 10px 0 6px; font-size: 11px; font-weight: 600;
  color: #9a9aa6; letter-spacing: 0.5px;
}

.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 4px 9px; border-radius: 999px; cursor: pointer;
  border: 1px solid #ececf2; background: #fafafc; color: #4a4a55;
  font-size: 12px; transition: 0.15s;
}
.chip em { font-style: normal; font-size: 10px; color: #a8a8b4; }
.chip:hover { border-color: #d7d7e2; color: var(--text); }
.chip.on { background: var(--brand); border-color: var(--brand); color: #fff; }
.chip.on em { color: rgba(255, 255, 255, 0.8); }

/* 省份分组列表：独立滚动区，面板本身不整体滚动，搜索框始终可见 */
/* min-height:0 是 flex 子项能真正滚动的必要条件，否则内容会把面板撑破 */
.list { overflow-y: auto; flex: 1; min-height: 0; margin-top: 2px; padding-right: 2px; }
.list::-webkit-scrollbar { width: 5px; }
.list::-webkit-scrollbar-thumb { background: #e2e2ea; border-radius: 3px; }

.group { margin-bottom: 4px; }
.province { margin: 8px 0 4px; font-size: 11px; color: #b0b0bc; }
.cities { display: flex; flex-wrap: wrap; gap: 4px 2px; }
.city {
  border: none; background: none; cursor: pointer;
  padding: 4px 7px; border-radius: 6px;
  font-size: 12.5px; color: #3d3d47;
  display: inline-flex; align-items: center; gap: 3px;
  transition: background 0.12s, color 0.12s;
}
.city em { font-style: normal; font-size: 10px; color: #b4b4bf; }
.city:hover { background: #f4f4f8; }
.city.on { background: var(--brand-soft); color: var(--brand); font-weight: 600; }
.city.on em { color: var(--brand); }

.empty { color: #a0a0ac; font-size: 12px; text-align: center; padding: 18px 0; }

.all {
  margin-top: 6px; padding: 9px 0 7px;
  border: none; border-top: 1px solid #f0f0f5; background: none;
  color: #6b6b78; font-size: 12.5px; cursor: pointer;
}
.all:hover { color: var(--brand); }
.all.on { color: var(--brand); font-weight: 600; }
</style>
