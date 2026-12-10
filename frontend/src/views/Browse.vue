<script setup>
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { store, showToast } from '../store'
import { getConcerts, getRegions, semanticSearch } from '../api/client'
import ConcertCard from '../components/ConcertCard.vue'
import SectionBanner from '../components/SectionBanner.vue'
import { cityLabel, provinceLabel } from '../theme'

const router = useRouter()
const route = useRoute()

// 分类与数据库实际品类一致（首页「查看全部」也会带 category 参数跳到这里）
const CATEGORIES = ['全部', '演唱会', 'Livehouse', '音乐节', '话剧', '音乐剧', '相声', '脱口秀', '戏曲']
const regions = ref([])

const activeCat = ref('全部')
const activeProvince = ref('全部')
const activeCity = ref('全部')
const openMenu = ref(null) // 当前展开的下拉：'province' | 'city' | null

const cityOptions = computed(() => {
  if (activeProvince.value === '全部') return []
  const hit = regions.value.find((r) => r.province === activeProvince.value)
  return hit ? hit.cities : []
})
const cityLocked = computed(() => activeProvince.value === '全部')
const keyword = ref('')
const items = ref([])
const page = ref(1)
const loading = ref(false)
const done = ref(false)
const error = ref('')

// 请求序号：丢弃过期响应，防止慢请求覆盖新结果
let reqSeq = 0

async function load(reset = false) {
  if (reset) { page.value = 1; items.value = []; done.value = false }
  if (done.value) return
  if (loading.value && !reset) return
  const seq = ++reqSeq
  loading.value = true
  error.value = ''
  try {
    const kw = keyword.value.trim()
    if (kw) {
      // 有关键词 → 精确匹配优先（艺人/城市/标题），无字面命中时后端自动回退语义检索
      const rows = await semanticSearch(kw, 60)
      if (seq !== reqSeq) return
      items.value = rows
      done.value = true
      if (rows.length) pushHistory(kw)   // 只记录真正搜出结果的词
      return
    }
    const p = { page: page.value, size: 30 }
    if (activeCat.value !== '全部') p.category = activeCat.value
    if (activeProvince.value !== '全部') p.province = activeProvince.value
    if (activeCity.value !== '全部') p.city = activeCity.value
    const rows = await getConcerts(p)
    if (seq !== reqSeq) return
    if (rows.length < 30) done.value = true
    items.value.push(...rows)
    page.value += 1
  } catch (e) {
    if (seq !== reqSeq) return
    error.value = e.message
  } finally {
    if (seq === reqSeq) loading.value = false
  }
}

function setCat(c) { activeCat.value = c; load(true) }

// ── 搜索历史（本地保存，最多 8 条）────────────────────────────
const HISTORY_KEY = 'concert_search_history'
const history = ref([])
const showHistory = ref(false)

function loadHistory() {
  try {
    const arr = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]')
    history.value = Array.isArray(arr)
      ? arr.filter((x) => typeof x === 'string' && x).slice(0, 8)
      : []
  } catch { history.value = [] }
}

function saveHistory(list) {
  history.value = list.slice(0, 8)
  try { localStorage.setItem(HISTORY_KEY, JSON.stringify(history.value)) } catch { /* 隐私模式下忽略 */ }
}

function pushHistory(raw) {
  const q = (raw || '').trim()
  if (q.length < 2) return   // 单字太泛，不进历史
  // 输入过程中的中间态（先「陈」后「陈粒」）只保留最终词，避免历史被前缀刷满
  const rest = history.value.filter((h) => h !== q && !q.startsWith(h))
  saveHistory([q, ...rest])
}

function pickHistory(h) {
  keyword.value = h
  showHistory.value = false
  pushHistory(h)      // 再次点击的旧词置顶
  triggerSearch(0)    // 历史项点击要立刻出结果，不等防抖
}

function removeHistory(h) {
  saveHistory(history.value.filter((x) => x !== h))
  if (!history.value.length) showHistory.value = false
}

function clearHistory() {
  saveHistory([])
  showHistory.value = false
}

function onEnter() {
  showHistory.value = false
  pushHistory(keyword.value)
  triggerSearch(0)
}

function toggleMenu(m) {
  if (m === 'city' && cityLocked.value) {
    showToast('请先选择一个省份，再挑城市～')
    return
  }
  openMenu.value = openMenu.value === m ? null : m
}
function pickProvince(p) {
  activeProvince.value = p
  activeCity.value = '全部'
  openMenu.value = null
  load(true)
}
function pickCity(c) { activeCity.value = c; openMenu.value = null; load(true) }
function onDocClick(e) {
  if (openMenu.value && !e.target.closest('.regionpick')) openMenu.value = null
  if (showHistory.value && !e.target.closest('.search-wrap')) showHistory.value = false
}
function open(id) { router.push('/concert/' + id) }

// 搜索框输入防抖：输入停顿 350ms 后检索
// flush: 'sync' 让 keyword 变化立刻登记定时器，点历史项时才能用 triggerSearch(0) 覆盖掉防抖
let timer
function triggerSearch(delay = 350) {
  clearTimeout(timer)
  timer = setTimeout(() => load(true), delay)
}
watch(keyword, () => {
  if (showHistory.value) showHistory.value = false   // 开始输入就收起历史，避免遮挡结果
  triggerSearch()
}, { flush: 'sync' })

onMounted(async () => {
  try { regions.value = await getRegions() } catch (e) { regions.value = [] }
  loadHistory()   // 搜索历史来自 localStorage，无需请求后端

  // 接收首页/导航传来的分类与关键词
  const qcat = route.query.category
  const qkw = route.query.kw
  if (qcat) activeCat.value = String(qcat)

  // 首页选了城市后点「查看全部/分类」会带 city 过来：城市直接生效，
  // 省份由地区表反查补上，否则筛选栏会显示成「请先选省份」。
  const qcity = route.query.city
  if (qcity) {
    const c = String(qcity)
    activeCity.value = c
    const hit = regions.value.find((r) => r.cities.includes(c))
    if (hit) activeProvince.value = hit.province
  }

  if (qkw) {
    keyword.value = String(qkw)   // 设置关键词会触发上面的 watch，自动检索
  } else {
    load(true)
  }
  document.addEventListener('click', onDocClick)
})
onUnmounted(() => document.removeEventListener('click', onDocClick))
</script>

<template>
  <div>
    <SectionBanner title="全部演出" />

    <!-- 筛选栏 -->
    <div class="filters">
      <div class="chips">
        <button
          v-for="c in CATEGORIES" :key="c"
          class="chip" :class="{ on: activeCat === c }"
          @click="setCat(c)"
        >{{ c }}</button>
      </div>
      <div class="bar">
        <div class="search-wrap">
          <input
            v-model="keyword" class="search" type="text"
            placeholder="搜索演出、艺人、导演"
            @focus="showHistory = history.length > 0"
            @keydown.enter.prevent="onEnter"
          />
          <!-- 搜索历史：本地保存的最近检索词，点一下直接重搜 -->
          <div v-if="showHistory && history.length" class="hist">
            <div class="hist-head">
              <span>最近搜索</span>
              <button class="hist-clear" @click="clearHistory">清空</button>
            </div>
            <div v-for="h in history" :key="h" class="hist-row" @click="pickHistory(h)">
              <span class="hist-kw">{{ h }}</span>
              <button class="hist-del" title="删除这条" @click.stop="removeHistory(h)">×</button>
            </div>
          </div>
        </div>
        <!-- 省份 → 地级市 两级联动 -->
        <div class="regionpick">
          <button class="rbtn" v-ripple @click="toggleMenu('province')">
            <span>{{ activeProvince === '全部' ? '全部省份' : provinceLabel(activeProvince) }}</span>
            <span class="caret">▾</span>
          </button>
          <div v-if="openMenu === 'province'" class="rmenu">
            <button class="ropt" :class="{ on: activeProvince === '全部' }" @click="pickProvince('全部')">全部省份</button>
            <button
              v-for="r in regions" :key="r.province"
              class="ropt" :class="{ on: activeProvince === r.province }"
              @click="pickProvince(r.province)"
            >{{ provinceLabel(r.province) }}</button>
          </div>
        </div>

        <div class="regionpick">
          <button class="rbtn" :class="{ locked: cityLocked }" v-ripple @click="toggleMenu('city')">
            <span>{{ cityLocked ? '请先选省份' : activeCity === '全部' ? '全部城市' : cityLabel(activeCity) }}</span>
            <span class="caret">▾</span>
          </button>
          <div v-if="openMenu === 'city'" class="rmenu cities">
            <button class="ropt" :class="{ on: activeCity === '全部' }" @click="pickCity('全部')">
              {{ activeProvince }} · 全部城市
            </button>
            <button
              v-for="c in cityOptions" :key="c"
              class="ropt" :class="{ on: activeCity === c }"
              @click="pickCity(c)"
            >{{ cityLabel(c) }}</button>
          </div>
        </div>
      </div>
    </div>

    <p v-if="error" class="err">{{ error }}</p>
    <p v-else-if="loading && items.length === 0" class="loading">正在为你汇聚演出…</p>
    <p v-else-if="!loading && items.length === 0" class="empty">没有匹配的演出，换个筛选条件试试～</p>

    <div v-else class="card-grid">
      <ConcertCard
        v-for="it in items"
        :key="it.id"
        :concert="it"
        @open="open"
      />
    </div>

    <div v-if="items.length" class="more">
      <button v-if="!done" class="loadmore" :disabled="loading" @click="load()">
        {{ loading ? '加载中…' : '加载更多' }}
      </button>
      <p v-else class="end">— 已经到底啦，共 {{ items.length }} 场演出 —</p>
    </div>
  </div>
</template>

<style scoped>
.filters { margin: 16px 0 8px; background: #fff; border-radius: 12px; padding: 16px; box-shadow: 0 2px 10px rgba(0,0,0,0.04); }
.chips { display: flex; flex-wrap: wrap; gap: 8px; }
.chip {
  border: 1px solid #e6e6ec; background: #fff; color: #555;
  font-size: 13px; padding: 7px 14px; border-radius: 999px; cursor: pointer; transition: 0.15s;
}
.chip:hover { color: var(--brand); border-color: var(--brand); }
.chip.on {
  color: #fff; border-color: var(--brand); background: var(--brand); font-weight: 600;
}

.bar { display: flex; gap: 10px; margin-top: 12px; flex-wrap: wrap; }
/* 搜索框外框：作为历史下拉的定位容器，宽度与输入框一致 */
.search-wrap { position: relative; flex: 1; min-width: 200px; display: flex; }
.search {
  flex: 1; width: 100%; padding: 10px 14px; border-radius: 999px;
  border: 1px solid #e6e6ec; background: #f7f7fa; color: var(--text); outline: none;
}
.search:focus { border-color: var(--brand); background: #fff; }
.search::placeholder { color: #a0a0ad; }

/* 搜索历史下拉：点击输入框时展开最近检索词 */
.hist {
  position: absolute; top: calc(100% + 8px); left: 0; right: 0; z-index: 50;
  background: #fff; border: 1px solid #eeeef3; border-radius: 14px;
  box-shadow: 0 14px 34px rgba(0, 0, 0, 0.10);
  padding: 6px; max-height: 330px; overflow: auto;
}
.hist-head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 5px 8px 6px; font-size: 11.5px; color: #9a9aa6;
}
.hist-clear {
  border: none; background: none; color: #9a9aa6; font-size: 11.5px;
  cursor: pointer; padding: 2px 4px; border-radius: 5px;
}
.hist-clear:hover { color: var(--brand); }
.hist-row {
  display: flex; align-items: center; gap: 8px;
  padding: 9px 10px; border-radius: 9px; cursor: pointer;
  font-size: 13px; color: #3a3a44; transition: 0.12s;
}
.hist-row:hover { background: var(--brand-soft); color: var(--brand); }
.hist-kw { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hist-del {
  border: none; background: none; color: #c2c2cd; font-size: 15px; line-height: 1;
  cursor: pointer; padding: 0 3px; border-radius: 4px;
}
.hist-del:hover { color: #ff2d55; }

/* 自定义省份/城市下拉 */
.regionpick { position: relative; }
.rbtn {
  padding: 10px 14px; border-radius: 999px; border: 1px solid #e6e6ec;
  background: #fff; color: #444; outline: none; cursor: pointer;
  font-size: 13px; display: flex; align-items: center; gap: 8px;
  min-width: 130px; justify-content: space-between; transition: 0.15s;
}
.rbtn:hover { border-color: var(--brand); color: var(--brand); }
.rbtn.locked { color: #aaa; cursor: not-allowed; }
.rbtn.locked:hover { border-color: #e6e6ec; color: #aaa; }
.caret { font-size: 11px; opacity: 0.7; }
.rmenu {
  position: absolute; top: calc(100% + 6px); left: 0; z-index: 60;
  min-width: 150px; max-height: 300px; overflow: auto;
  background: #fff; border: 1px solid var(--card-border); border-radius: 10px;
  padding: 6px; display: flex; flex-direction: column; gap: 2px;
  box-shadow: 0 12px 30px rgba(0,0,0,0.12);
}
.rmenu.cities { min-width: 260px; display: grid; grid-template-columns: repeat(2, 1fr); }
.rmenu.cities .ropt:first-child { grid-column: 1 / -1; }
.ropt {
  background: none; border: none; color: #444; text-align: left; white-space: nowrap;
  padding: 8px 10px; border-radius: 6px; cursor: pointer; font-size: 13px; transition: 0.12s;
}
.ropt:hover { background: var(--brand-soft); color: var(--brand); }
.ropt.on { background: var(--brand); color: #fff; font-weight: 600; }

.loading, .empty { color: var(--muted); margin-top: 16px; }
.err { color: var(--brand); margin-top: 12px; }
.more { text-align: center; margin-top: 22px; }
.loadmore {
  border: 1px solid #e6e6ec; background: #fff; color: #444;
  padding: 11px 30px; border-radius: 999px; cursor: pointer; transition: 0.15s;
}
.loadmore:hover:not(:disabled) { border-color: var(--brand); color: var(--brand); }
.loadmore:disabled { opacity: 0.6; cursor: default; }
.end { color: var(--muted); font-size: 13px; }
</style>
