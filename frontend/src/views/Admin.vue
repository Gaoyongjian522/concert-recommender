<script setup>
/**
 * 后端管理系统主界面（/admin/*
 *
 * 菜单与内容按开题报告的功能划分：
 *   1. 演出管理 —— 列表/筛选/新增/编辑/下架（人工维护入口）
 *   2. 订单管理 —— 独立页面 AdminOrders.vue
 *   3. 用户管理 —— 列表 + 画像与行为明细
 *   4. 算法监控 —— 引擎状态 + 重训练 + 按用户看 Top-K 归因
 *   5. 数据统计 —— 总览 + 品类/省份/城市/行为/评分分布
 *
 * 数据加载失败时显示「错误 + 重试」，不再静默显示「无数据」——
 * 之前 token 失效（后端重启即失效）会让整页看起来像库里没有数据。
 */
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import {
  recommend, getEvaluation, getSyncStatus, triggerSync,
  adminStats, adminUsers, adminUserDetail, adminRetrain, adminConcerts,
  adminCreateConcert, adminUpdateConcert, adminTakeDownConcert,
  getRegions,
} from '../api/client'
import { getAdminToken } from '../admin'
import { showToast } from '../store'
import { provinceLabel, cityLabel } from '../theme'

const router = useRouter()
const route = useRoute()
const token = ref(getAdminToken()?.token || '')

// 统一处理 401：client.js 已经清 token 并跳登录页，这里只需终止当前流程。
// 其他错误交给调用方显示在页面里（不再只弹一个一闪而过的 toast）。
async function guard(fn) {
  try {
    return await fn()
  } catch (e) {
    if (e.status === 401 || e.unauthorized) {
      showToast('登录已过期，请重新登录')
      return null
    }
    throw e
  }
}

/* ---------------- 页签由路由决定 ---------------- */
const TAB_BY_ROUTE = {
  'admin-concerts': 'concerts',
  'admin-users': 'users',
  'admin-recommend': 'recommend',
  'admin-dashboard': 'stats',
}
const TITLE = { concerts: '演出管理', users: '用户管理', recommend: '算法监控', stats: '数据统计' }
const tab = computed(() => TAB_BY_ROUTE[route.name] || 'concerts')

/* ---------------- 顶部：同步状态与数据概况 ---------------- */
const syncStatus = ref(null)
const syncing = ref(false)
const syncReport = ref(null)
let pollTimer = null

async function loadSyncStatus() {
  try { syncStatus.value = await getSyncStatus() } catch (e) { /* 状态条失败不影响主功能 */ }
}

function relTime(iso) {
  if (!iso) return '从未同步'
  const diff = Date.now() - new Date(iso).getTime()
  if (!Number.isFinite(diff) || diff < 0) return '刚刚'
  const m = Math.floor(diff / 60000)
  if (m < 1) return '刚刚'
  if (m < 60) return `${m} 分钟前`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h} 小时前`
  return `${Math.floor(h / 24)} 天前`
}

const lastSyncText = computed(() => relTime(syncStatus.value?.last_sync_at))
const probeState = computed(() => syncStatus.value?.sources?.city_probe || 'off')
const sources = computed(() => [
  { name: '大河票务抓取', ok: true },
  { name: '城市定向探测', ok: probeState.value === 'on', note: probeState.value === 'no_key' ? '未配 Key' : (probeState.value === 'off' ? '已关闭' : '') },
  { name: '国际票务源', ok: !!syncStatus.value?.sources?.ticketmaster, note: '未配 Key' },
])

// 同步是异步任务：触发后轮询，跑完自动刷新列表与统计，避免长时间转圈
async function doSync() {
  if (syncing.value) return
  syncing.value = true
  syncReport.value = null
  try {
    const r = await triggerSync({ force: true })
    if (r?.started || r?.reason === 'running') {
      showToast('已在后台同步，完成后自动刷新')
      startPolling()
    } else {
      syncing.value = false
      showToast(r?.reason === 'cooldown' ? '刚同步过，稍后再试' : '暂时无法开始同步')
      await loadSyncStatus()
    }
  } catch (e) {
    syncing.value = false
    showToast('同步失败：' + (e.message || ''))
  }
}

function startPolling() {
  clearTimeout(pollTimer)
  pollTimer = setTimeout(async () => {
    await loadSyncStatus()
    if (syncStatus.value?.running) { startPolling(); return }
    syncing.value = false
    syncReport.value = syncStatus.value?.last_report || null
    await Promise.all([loadConcerts(), loadStats()])
    showToast('同步完成，数据已刷新')
  }, 2500)
}
onBeforeUnmount(() => clearTimeout(pollTimer))

/* ---------------- 1. 演出管理 ---------------- */
const regions = ref([])
const activeProvince = ref('')
const activeCity = ref('')
const cityOptions = computed(() => {
  const hit = regions.value.find((r) => r.province === activeProvince.value)
  return hit ? hit.cities : []
})
const cityLocked = computed(() => !activeProvince.value)

const cFilters = ref({ category: '', province: '', city: '', keyword: '', page: 1 })
const concerts = ref([])
const cTotal = ref(0)
const cLoading = ref(false)
const cError = ref('')

async function loadRegions() {
  try { regions.value = await getRegions() } catch (e) { regions.value = [] }
}

async function loadConcerts() {
  cLoading.value = true
  cError.value = ''
  try {
    const r = await guard(() => adminConcerts(token.value, {
      page: cFilters.value.page, size: 20,
      category: cFilters.value.category,
      province: cFilters.value.province,
      city: cFilters.value.city,
      keyword: cFilters.value.keyword,
    }))
    if (!r) { cError.value = '登录已过期，请重新登录'; return }
    concerts.value = r.items || []
    cTotal.value = r.total || 0
  } catch (e) {
    concerts.value = []
    cTotal.value = 0
    cError.value = '加载失败：' + (e.message || '后端服务未启动')
  } finally {
    cLoading.value = false
  }
}

function pickProvince(p) {
  activeProvince.value = p
  activeCity.value = ''
  cFilters.value.province = p
  cFilters.value.city = ''
  cFilters.value.page = 1
  loadConcerts()
}
function pickCity(c) {
  activeCity.value = c
  cFilters.value.city = c
  cFilters.value.page = 1
  loadConcerts()
}
function searchConcerts() {
  cFilters.value.page = 1
  loadConcerts()
}
function resetFilters() {
  activeProvince.value = ''
  activeCity.value = ''
  cFilters.value = { category: '', province: '', city: '', keyword: '', page: 1 }
  loadConcerts()
}

// 最低票价：从 price_tiers JSON 里取最小值，没有明细显示「—」
function minPrice(c) {
  try {
    const arr = JSON.parse(c.price_tiers || '[]')
    const nums = arr.map((x) => Number(x.price)).filter((n) => n > 0)
    return nums.length ? '¥' + Math.min(...nums) : '—'
  } catch (e) {
    return '—'
  }
}
function fmtTime(s) {
  if (!s) return '—'
  return String(s).replace('T', ' ').slice(0, 16)
}
const SOURCE_LABEL = {
  real_dahe: '大河票务', real_probe: '城市探测', real_news: '资讯抓取',
  real_cn: '策展', manual: '人工录入', seed: '策展',
}
function sourceLabel(c) {
  return SOURCE_LABEL[c.source] || (c.source ? c.source : '—')
}

/* ---- 新增 / 编辑表单 ---- */
const formOpen = ref(false)
const saving = ref(false)
const formErr = ref('')
const form = ref(emptyForm())

function emptyForm() {
  return {
    id: null, title: '', artist: '', category: '演唱会',
    province: '', city: '', venue: '', start_time: '',
    prices: '', ticket_url: '', poster_url: '', platform: '', description: '',
  }
}

function openCreate() {
  form.value = emptyForm()
  formErr.value = ''
  formOpen.value = true
}

function openEdit(c) {
  form.value = {
    id: c.id,
    title: c.title || '',
    artist: c.artist || '',
    category: c.category || '演唱会',
    province: c.province || '',
    city: c.city || '',
    venue: c.venue || '',
    start_time: fmtTime(c.start_time) === '—' ? '' : fmtTime(c.start_time),
    prices: pricesOf(c.price_tiers),
    ticket_url: c.ticket_url || '',
    poster_url: c.poster_url || '',
    platform: c.platform || '',
    description: c.description || '',
  }
  formErr.value = ''
  formOpen.value = true
}

// JSON 票档 -> "280, 480, 680"，方便管理员手改
function pricesOf(raw) {
  try {
    return JSON.parse(raw || '[]').map((x) => x.price).filter((n) => n > 0).join(', ')
  } catch (e) {
    return ''
  }
}
// "280, 480" -> price_tiers JSON（与订单页的票档选择同一结构）
function tiersOf(text) {
  const nums = String(text || '').split(/[,，\s]+/).map(Number).filter((n) => n > 0)
  if (!nums.length) return ''
  return JSON.stringify(nums.map((p, i) => ({ zone: `票档${i + 1}（${p}元）`, area: '', price: p, note: '' })))
}

async function saveForm() {
  const f = form.value
  if (!f.title.trim()) { formErr.value = '演出标题不能为空'; return }
  if (!f.start_time.trim()) { formErr.value = '请填写开演时间，如 2026-12-01 19:30'; return }
  formErr.value = ''
  saving.value = true
  const body = {
    title: f.title.trim(), artist: f.artist.trim(), category: f.category,
    province: f.province.trim(), city: f.city.trim(), venue: f.venue.trim(),
    start_time: f.start_time.trim(), description: f.description.trim(),
    ticket_url: f.ticket_url.trim(), poster_url: f.poster_url.trim(),
    platform: f.platform.trim(), price_tiers: tiersOf(f.prices),
  }
  try {
    if (f.id) await adminUpdateConcert(token.value, f.id, body)
    else await adminCreateConcert(token.value, body)
    formOpen.value = false
    showToast(f.id ? '已保存修改' : '已新增演出')
    await Promise.all([loadConcerts(), loadStats()])
  } catch (e) {
    formErr.value = '保存失败：' + (e.message || '')
  } finally {
    saving.value = false
  }
}

async function takeDown(c) {
  if (!window.confirm(`确认下架《${c.title}》？\n下架后用户端不再展示，历史订单仍保留。`)) return
  try {
    await adminTakeDownConcert(token.value, c.id)
    showToast('已下架')
    await Promise.all([loadConcerts(), loadStats()])
  } catch (e) {
    showToast('下架失败：' + (e.message || ''))
  }
}

/* ---------------- 2. 用户管理 ---------------- */
const uFilters = ref({ keyword: '', page: 1 })
const users = ref([])
const uTotal = ref(0)
const uLoading = ref(false)
const uError = ref('')
const uDetail = ref(null)

async function loadUsers() {
  uLoading.value = true
  uError.value = ''
  try {
    const r = await guard(() => adminUsers(token.value, {
      page: uFilters.value.page, size: 20, keyword: uFilters.value.keyword,
    }))
    if (!r) { uError.value = '登录已过期，请重新登录'; return }
    users.value = r.items || []
    uTotal.value = r.total || 0
  } catch (e) {
    users.value = []
    uTotal.value = 0
    uError.value = '加载失败：' + (e.message || '')
  } finally {
    uLoading.value = false
  }
}
async function openUser(id) {
  const r = await guard(() => adminUserDetail(token.value, id))
  if (r) uDetail.value = r
}

/* ---------------- 3. 推荐算法监控 ---------------- */
const recUserId = ref('')
const recItems = ref([])
const recLoading = ref(false)
const retraining = ref(false)
const engineState = ref({ loaded: false, users: 0, w_itemcf: 0, w_usercf: 0, w_content: 0 })

async function loadRecommend() {
  const uid = parseInt(recUserId.value, 10)
  if (!uid) { showToast('请输入数字用户 ID'); return }
  recLoading.value = true
  try {
    const r = await recommend({ user_id: uid, scene: 'home', k: 10 })
    recItems.value = r.items || []
  } catch (e) {
    showToast('推荐查询失败：' + (e.message || ''))
    recItems.value = []
  } finally {
    recLoading.value = false
  }
}
async function doRetrain() {
  retraining.value = true
  const r = await guard(() => adminRetrain(token.value))
  retraining.value = false
  if (r) showToast('引擎已重训练')
}

/* ---------------- 4. 数据统计 ---------------- */
const stats = ref(null)
const statsError = ref('')
const evaluating = ref(false)
const evalData = ref(null)

async function loadStats() {
  statsError.value = ''
  try {
    const r = await guard(() => adminStats(token.value))
    if (!r) { statsError.value = '登录已过期，请重新登录'; return }
    stats.value = r
    engineState.value = {
      loaded: r.engine_loaded, users: r.engine_users,
      // 后端 /admin/stats 返回的是三路原始权重（w_itemcf / w_usercf / w_content），
      // 早期这里误读成 w_cf，导致「协同 undefined」。
      w_itemcf: r.w_itemcf, w_usercf: r.w_usercf, w_content: r.w_content,
    }
  } catch (e) {
    statsError.value = '加载失败：' + (e.message || '')
  }
}

async function loadEval() {
  evaluating.value = true
  try {
    evalData.value = await getEvaluation({ k: 10, users_limit: 80 })
  } catch (e) {
    showToast('评估失败：' + (e.message || ''))
  } finally {
    evaluating.value = false
  }
}

function bars(list, key = 'count') {
  const max = Math.max(1, ...list.map((x) => x[key]))
  return list.map((x) => ({ ...x, pct: (x[key] / max) * 100 }))
}
const catBars = computed(() => (stats.value ? bars(stats.value.category_dist) : []))
const provBars = computed(() =>
  stats.value ? bars(stats.value.province_dist.slice().sort((a, b) => b.count - a.count).slice(0, 12)) : []
)
const cityBars = computed(() => (stats.value ? bars(stats.value.city_top) : []))
const ratingBars = computed(() => (stats.value ? bars(stats.value.rating_dist, 'count') : []))

const behaviorDist = computed(() => {
  if (!stats.value) return []
  const s = stats.value
  return [
    { name: '点击', count: s.clicks, color: '#2f6fed' },
    { name: '收藏', count: s.favorites, color: '#1e8e5a' },
    { name: '购票', count: s.buys, color: '#c2410c' },
  ]
})
const behaviorBars = computed(() => bars(behaviorDist.value))

const overviewCards = computed(() => {
  const s = stats.value
  if (!s) return []
  return [
    { k: '在售演出', v: s.concerts },
    { k: '覆盖省份', v: (s.province_dist || []).filter((x) => x.name).length },
    { k: '用户总数', v: s.users },
    { k: '行为记录', v: s.behaviors },
    { k: '评分总数', v: s.ratings },
  ]
})

const evalCards = computed(() => {
  const o = evalData.value?.overview
  if (!o) return []
  return [
    { k: 'Precision@10', v: (o.precision_at_k * 100).toFixed(2) + '%' },
    { k: 'Recall@10', v: (o.recall_at_k * 100).toFixed(2) + '%' },
    { k: 'NDCG@10', v: o.ndcg_at_k.toFixed(4) },
    { k: 'RMSE', v: o.rmse.toFixed(3) },
    { k: 'MAE', v: o.mae.toFixed(3) },
    { k: '覆盖率', v: (o.coverage * 100).toFixed(1) + '%' },
    { k: '多样性', v: o.diversity.toFixed(3) },
    { k: '新颖性', v: o.novelty.toFixed(2) },
  ]
})

const totalPages = (total) => Math.max(1, Math.ceil(total / 20))
function gotoPage(delta, which) {
  const f = which === 'concert' ? cFilters.value : uFilters.value
  const next = Math.min(totalPages(which === 'concert' ? cTotal.value : uTotal.value), Math.max(1, f.page + delta))
  if (next === f.page) return
  f.page = next
  if (which === 'concert') loadConcerts()
  else loadUsers()
}

const CATEGORIES = ['演唱会', 'Livehouse', '音乐节', '话剧', '音乐剧', '相声', '脱口秀', '芭蕾舞剧', '戏曲']

watch(tab, (t) => {
  if (t === 'users' && !users.value.length) loadUsers()
  if (t === 'stats' && !stats.value) loadStats()
})

onMounted(() => {
  if (!token.value) {
    router.replace({ path: '/admin/login', query: { redirect: route.fullPath } })
    return
  }
  loadRegions()
  loadStats()
  loadSyncStatus()
  if (tab.value === 'concerts') loadConcerts()
  if (tab.value === 'users') loadUsers()
  // 调试/演示入口：/admin/concerts?form=new 直接展开新增表单
  if (route.query.form === 'new') openCreate()
})
</script>

<template>
  <div class="admin">
    <header class="page-head">
      <div class="head-main">
        <h1>{{ TITLE[tab] }}</h1>
        <p class="sub">
          在售 <b>{{ stats ? stats.concerts : '—' }}</b> 场
          · 覆盖 <b>{{ stats ? (stats.province_dist || []).filter(x => x.name).length : '—' }}</b> 个省份
          · 上次同步 {{ lastSyncText }}
        </p>
      </div>
      <div class="head-actions">
        <button class="btn dark" :disabled="syncing" @click="doSync">
          {{ syncing ? '同步中…' : '立即同步' }}
        </button>
      </div>
    </header>

    <!-- 数据源状态：让「同步不了」有据可查，而不是只转圈 -->
    <div class="status-row">
      <span v-for="s in sources" :key="s.name" class="src">
        <i :class="{ on: s.ok }"></i>{{ s.name }}<em v-if="s.note">（{{ s.note }}）</em>
      </span>
      <span class="grow"></span>
      <button class="link" @click="loadSyncStatus">刷新状态</button>
    </div>

    <div v-if="syncReport" class="banner">
      本次同步：过期下架 <b>{{ syncReport.expired || 0 }}</b> 场 ·
      票务站新增 <b>{{ syncReport.crawl_inserted || 0 }}</b> 场 ·
      城市探测新增 <b>{{ syncReport.probe_inserted || 0 }}</b> 场
      <template v-if="(syncReport.probe_cities || []).length">
        （{{ syncReport.probe_cities.join('、') }}）
      </template>
      · 库内共 <b>{{ syncReport.total_concerts || cTotal }}</b> 场
    </div>

    <!-- 1. 演出管理 -->
    <section v-show="tab === 'concerts'" class="panel">
      <div class="toolbar">
        <select class="sel" :value="activeProvince" @change="pickProvince($event.target.value)">
          <option value="">全部省份</option>
          <option v-for="r in regions" :key="r.province" :value="r.province">{{ provinceLabel(r.province) }}</option>
        </select>
        <select class="sel" :value="activeCity" :disabled="cityLocked" @change="pickCity($event.target.value)">
          <option value="">{{ cityLocked ? '先选省份' : '全部城市' }}</option>
          <option v-for="c in cityOptions" :key="c" :value="c">{{ cityLabel(c) }}</option>
        </select>
        <select class="sel" v-model="cFilters.category" @change="searchConcerts()">
          <option value="">全部品类</option>
          <option v-for="c in CATEGORIES" :key="c" :value="c">{{ c }}</option>
        </select>
        <input class="kw" v-model="cFilters.keyword" placeholder="搜索标题 / 艺人" @keyup.enter="searchConcerts()" />
        <button class="btn" @click="searchConcerts()">搜索</button>
        <button class="btn ghost" @click="resetFilters">重置</button>
        <span class="grow"></span>
        <button class="btn dark" @click="openCreate">+ 新增演出</button>
      </div>

      <table class="tbl">
        <thead>
          <tr>
            <th class="w-id">ID</th>
            <th>演出</th>
            <th class="w-cat">品类</th>
            <th class="w-place">城市 / 场馆</th>
            <th class="w-time">开演时间</th>
            <th class="w-price">最低票价</th>
            <th class="w-src">来源</th>
            <th class="w-op">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="c in concerts" :key="c.id">
            <td class="mono">{{ c.id }}</td>
            <td>
              <div class="cell-title">{{ c.title }}</div>
              <div class="cell-sub">{{ c.artist || '—' }}</div>
            </td>
            <td>{{ c.category }}</td>
            <td>
              <div>{{ c.city || '—' }}</div>
              <div class="cell-sub">{{ c.venue || '—' }}</div>
            </td>
            <td class="mono">{{ fmtTime(c.start_time) }}</td>
            <td class="mono">{{ minPrice(c) }}</td>
            <td><span class="src-tag">{{ sourceLabel(c) }}</span></td>
            <td class="ops">
              <button class="link" @click="openEdit(c)">编辑</button>
              <button class="link danger" @click="takeDown(c)">下架</button>
            </td>
          </tr>
          <tr v-if="cLoading">
            <td colspan="8" class="empty">加载中…</td>
          </tr>
          <tr v-else-if="cError">
            <td colspan="8" class="empty">
              {{ cError }}
              <button class="link" @click="loadConcerts">重新加载</button>
            </td>
          </tr>
          <tr v-else-if="!concerts.length">
            <td colspan="8" class="empty">
              没有符合条件的演出
              <button class="link" @click="resetFilters">清空筛选</button>
            </td>
          </tr>
        </tbody>
      </table>

      <div class="table-foot">
        <span class="meta">共 {{ cTotal }} 场 · 第 {{ cFilters.page }} / {{ totalPages(cTotal) }} 页</span>
        <div class="pager">
          <button @click="gotoPage(-1, 'concert')" :disabled="cFilters.page <= 1">上一页</button>
          <button @click="gotoPage(1, 'concert')" :disabled="cFilters.page >= totalPages(cTotal)">下一页</button>
        </div>
      </div>
    </section>

    <!-- 2. 用户管理 -->
    <section v-show="tab === 'users'" class="panel">
      <div class="toolbar">
        <input class="kw" v-model="uFilters.keyword" placeholder="按用户名搜索" @keyup.enter="uFilters.page = 1; loadUsers()" />
        <button class="btn" @click="uFilters.page = 1; loadUsers()">搜索</button>
        <span class="grow"></span>
        <span class="meta">共 {{ uTotal }} 个用户</span>
      </div>
      <table class="tbl">
        <thead>
          <tr><th class="w-id">ID</th><th>用户名</th><th>偏好地区</th><th class="num">评分</th><th class="num">点击</th><th class="num">收藏</th><th class="num">购票</th><th class="w-op">操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="u in users" :key="u.id">
            <td class="mono">{{ u.id }}</td>
            <td>{{ u.username }}</td>
            <td>{{ [u.province, u.city].filter(Boolean).join(' / ') || '—' }}</td>
            <td class="num mono">{{ u.ratings }}</td>
            <td class="num mono">{{ u.clicks }}</td>
            <td class="num mono">{{ u.favorites }}</td>
            <td class="num mono">{{ u.buys }}</td>
            <td class="ops"><button class="link" @click="openUser(u.id)">明细</button></td>
          </tr>
          <tr v-if="uLoading"><td colspan="8" class="empty">加载中…</td></tr>
          <tr v-else-if="uError"><td colspan="8" class="empty">{{ uError }} <button class="link" @click="loadUsers">重新加载</button></td></tr>
          <tr v-else-if="!users.length"><td colspan="8" class="empty">还没有注册用户</td></tr>
        </tbody>
      </table>
      <div class="table-foot">
        <span class="meta">第 {{ uFilters.page }} / {{ totalPages(uTotal) }} 页</span>
        <div class="pager">
          <button @click="gotoPage(-1, 'user')" :disabled="uFilters.page <= 1">上一页</button>
          <button @click="gotoPage(1, 'user')" :disabled="uFilters.page >= totalPages(uTotal)">下一页</button>
        </div>
      </div>

      <div v-if="uDetail" class="modal" @click.self="uDetail = null">
        <div class="modal-box">
          <h3>{{ uDetail.username }}（#{{ uDetail.id }}）</h3>
          <p class="line">偏好地区：{{ [uDetail.province, uDetail.city].filter(Boolean).join(' / ') || '未设置' }}</p>
          <h4 class="sub-h">评分记录（{{ uDetail.ratings.length }}）</h4>
          <ul class="list">
            <li v-for="r in uDetail.ratings" :key="r.concert_id">
              <span class="score">{{ r.score }}★</span> {{ r.title }} <em>— {{ r.artist }}</em>
            </li>
            <li v-if="!uDetail.ratings.length" class="muted">暂无评分</li>
          </ul>
          <h4 class="sub-h">行为明细（最近 {{ uDetail.behaviors.length }}）</h4>
          <ul class="list">
            <li v-for="(b, i) in uDetail.behaviors" :key="i">
              <span class="tag">{{ b.type }}</span> {{ b.title }}
              <em v-if="b.at">· {{ b.at }}</em>
            </li>
            <li v-if="!uDetail.behaviors.length" class="muted">暂无行为</li>
          </ul>
          <div class="form-foot"><button class="btn" @click="uDetail = null">关闭</button></div>
        </div>
      </div>
    </section>

    <!-- 3. 推荐算法监控 -->
    <section v-show="tab === 'recommend'" class="panel">
      <div class="engine-box">
        <div class="engine-state">
          引擎状态
          <b :class="engineState.loaded ? 'ok' : 'no'">{{ engineState.loaded ? '已加载' : '未加载' }}</b>
          · 有交互用户 {{ engineState.users }}
          · 融合权重 ItemCF {{ engineState.w_itemcf }} / UserCF {{ engineState.w_usercf }} / 内容 {{ engineState.w_content }}
        </div>
        <button class="btn" :disabled="retraining" @click="doRetrain">
          {{ retraining ? '重训练中…' : '手动重训练引擎' }}
        </button>
      </div>
      <div class="toolbar">
        <input class="kw" v-model="recUserId" placeholder="输入用户 ID，如 1" @keyup.enter="loadRecommend()" />
        <button class="btn" @click="loadRecommend()">查看该用户 Top-10 推荐</button>
      </div>
      <div v-if="recLoading" class="empty">计算中…</div>
      <ul v-else class="rec-list">
        <li v-for="(it, i) in recItems" :key="it.concert_id">
          <span class="rank">{{ i + 1 }}</span>
          <div class="rec-main">
            <div class="rec-title">{{ it.title }} <em>— {{ it.artist }} · {{ it.category }}</em></div>
            <div class="rec-reason">{{ it.reason }}</div>
            <div v-if="it.explain" class="rec-attr">
              <span class="bar cf" :style="{ width: (it.explain.cf * 100) + '%' }">协同 {{ (it.explain.cf * 100).toFixed(0) }}%</span>
              <span class="bar ct" :style="{ width: (it.explain.content * 100) + '%' }">内容 {{ (it.explain.content * 100).toFixed(0) }}%</span>
            </div>
          </div>
        </li>
        <li v-if="!recItems.length" class="muted">输入用户 ID 后查看其个性化推荐与归因</li>
      </ul>
    </section>

    <!-- 4. 数据统计 -->
    <section v-show="tab === 'stats'" class="panel">
      <div v-if="statsError" class="empty">{{ statsError }} <button class="link" @click="loadStats">重新加载</button></div>
      <div v-else-if="!stats" class="empty">加载中…</div>
      <template v-else>
        <div class="cards">
          <div v-for="c in overviewCards" :key="c.k" class="card"><div class="c-k">{{ c.k }}</div><div class="c-v">{{ c.v }}</div></div>
        </div>
        <div class="grid2">
          <div class="chart-card">
            <h4>品类分布</h4>
            <div v-for="b in catBars" :key="b.name" class="hbar">
              <span class="lbl">{{ b.name }}</span>
              <span class="track"><span class="fill" :style="{ width: b.pct + '%' }"></span></span>
              <span class="val">{{ b.count }}</span>
            </div>
          </div>
          <div class="chart-card">
            <h4>省份分布（Top 12）</h4>
            <div v-for="b in provBars" :key="b.name" class="hbar">
              <span class="lbl">{{ b.name || '未标注' }}</span>
              <span class="track"><span class="fill alt" :style="{ width: b.pct + '%' }"></span></span>
              <span class="val">{{ b.count }}</span>
            </div>
          </div>
          <div class="chart-card">
            <h4>城市 Top 10</h4>
            <div v-for="b in cityBars" :key="b.name" class="hbar">
              <span class="lbl">{{ b.name }}</span>
              <span class="track"><span class="fill" :style="{ width: b.pct + '%' }"></span></span>
              <span class="val">{{ b.count }}</span>
            </div>
          </div>
          <div class="chart-card">
            <h4>用户行为分布</h4>
            <div v-for="(b, i) in behaviorBars" :key="b.name" class="hbar">
              <span class="lbl">{{ b.name }}</span>
              <span class="track"><span class="fill" :style="{ width: b.pct + '%; background: ' + behaviorDist[i].color }"></span></span>
              <span class="val">{{ b.count }}</span>
            </div>
            <h4 style="margin-top:14px">评分分布</h4>
            <!-- 评分档位多（2.5~5.0 共 26 档），限高滚动，避免把整行卡片拉得过长 -->
            <div class="scroll-list">
              <div v-for="b in ratingBars" :key="b.score" class="hbar">
                <span class="lbl">{{ b.score }}★</span>
                <span class="track"><span class="fill alt" :style="{ width: b.pct + '%' }"></span></span>
                <span class="val">{{ b.count }}</span>
              </div>
            </div>
          </div>
        </div>

        <div class="eval-block">
          <div class="eval-head">
            <h4>算法评估指标（留一法离线评估）</h4>
            <button class="btn" :disabled="evaluating" @click="loadEval()">
              {{ evaluating ? '评估中…（约1分钟）' : (evalData ? '重新计算' : '加载评估指标') }}
            </button>
          </div>
          <div v-if="evalCards.length" class="cards">
            <div v-for="c in evalCards" :key="c.k" class="card"><div class="c-k">{{ c.k }}</div><div class="c-v">{{ c.v }}</div></div>
          </div>
          <table v-if="evalData && evalData.compare" class="tbl">
            <thead><tr><th>算法</th><th class="num">准确率</th><th class="num">召回率</th><th class="num">NDCG</th><th class="num">多样性</th><th class="num">覆盖演出</th></tr></thead>
            <tbody>
              <tr v-for="r in evalData.compare" :key="r.algo" :class="{ hi: r.algo === '混合推荐' }">
                <td>{{ r.algo }}</td>
                <td class="num mono">{{ (r.precision * 100).toFixed(2) }}%</td>
                <td class="num mono">{{ (r.recall * 100).toFixed(2) }}%</td>
                <td class="num mono">{{ r.ndcg.toFixed(4) }}</td>
                <td class="num mono">{{ r.diversity.toFixed(3) }}</td>
                <td class="num mono">{{ r.coverage }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </section>

    <!-- 新增 / 编辑演出 -->
    <div v-if="formOpen" class="modal" @click.self="formOpen = false">
      <div class="modal-box wide">
        <h3>{{ form.id ? '编辑演出' : '新增演出' }}</h3>
        <p v-if="form.id" class="line muted">#{{ form.id }} · 留空的项不会被清空</p>
        <div class="form-grid">
          <label class="full"><span>标题 *</span><input v-model="form.title" placeholder="如 周杰伦嘉年华世界巡回演唱会" /></label>
          <label><span>艺人</span><input v-model="form.artist" placeholder="如 周杰伦" /></label>
          <label><span>品类</span>
            <select v-model="form.category">
              <option v-for="c in CATEGORIES" :key="c" :value="c">{{ c }}</option>
            </select>
          </label>
          <label><span>省份</span>
            <input v-model="form.province" list="prov-list" placeholder="如 福建" />
            <datalist id="prov-list">
              <option v-for="r in regions" :key="r.province" :value="r.province" />
            </datalist>
          </label>
          <label><span>城市</span><input v-model="form.city" placeholder="如 厦门" /></label>
          <label class="full"><span>场馆</span><input v-model="form.venue" placeholder="如 厦门奥林匹克体育中心" /></label>
          <label><span>开演时间 *</span><input v-model="form.start_time" placeholder="2026-12-01 19:30" /></label>
          <label><span>票档价格（逗号分隔）</span><input v-model="form.prices" placeholder="280, 480, 680" /></label>
          <label class="full"><span>购票链接</span><input v-model="form.ticket_url" placeholder="https://..." /></label>
          <label class="full"><span>海报地址</span><input v-model="form.poster_url" placeholder="/posters/concerts/78.jpg 或图片直链" /></label>
          <label class="full"><span>简介</span><textarea v-model="form.description" rows="3" placeholder="演出介绍，可留空"></textarea></label>
        </div>
        <p v-if="formErr" class="form-err">{{ formErr }}</p>
        <div class="form-foot">
          <button class="btn ghost" @click="formOpen = false">取消</button>
          <button class="btn dark" :disabled="saving" @click="saveForm">{{ saving ? '保存中…' : '保存' }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 管理端视觉：白底、细边框、无渐变，信息密度优先 */
.admin { max-width: 1180px; margin: 0 auto; }
.page-head {
  display: flex; align-items: flex-end; gap: 16px; flex-wrap: wrap;
  padding: 0 0 14px; margin-bottom: 12px; border-bottom: 1px solid var(--card-border);
}
.page-head h1 { margin: 0 0 4px; font-size: 21px; font-weight: 700; letter-spacing: -0.01em; }
.page-head .sub { margin: 0; font-size: 12.5px; color: var(--muted); }
.page-head .sub b { color: var(--text); font-weight: 600; }
.head-actions { margin-left: auto; display: flex; gap: 8px; }

.status-row {
  display: flex; align-items: center; gap: 16px; flex-wrap: wrap;
  padding: 8px 12px; margin-bottom: 14px; border-radius: 8px;
  background: #f7f7f9; font-size: 12px; color: #6b6b78;
}
.status-row .src { display: inline-flex; align-items: center; gap: 6px; }
.status-row .src i { width: 6px; height: 6px; border-radius: 50%; background: #c9c9d2; }
.status-row .src i.on { background: #1e9e5a; }
.status-row .src em { font-style: normal; color: #9a9aa6; }
.grow { flex: 1; }

.banner {
  margin: 0 0 14px; padding: 9px 14px; border-radius: 8px; font-size: 12.5px; color: #4a4a55;
  background: #f2f7ff; border: 1px solid #dbe6fb;
}
.banner b { color: var(--text); }

.panel { background: #fff; border: 1px solid var(--card-border); border-radius: 12px; padding: 16px; }

.toolbar { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 12px; }
.toolbar input, .toolbar select {
  padding: 8px 10px; border-radius: 7px; border: 1px solid var(--card-border);
  background: #fff; color: var(--text); font-size: 13px; outline: none;
}
.toolbar input:focus, .toolbar select:focus { border-color: #b9b9c4; }
.toolbar .kw { min-width: 200px; }
.toolbar select { max-width: 150px; }
.btn {
  border: 1px solid var(--card-border); background: #fff; color: #444;
  padding: 8px 14px; border-radius: 7px; cursor: pointer; font-size: 13px; transition: 0.15s;
  box-shadow: none;   /* 覆盖全局 .btn 的粉色投影，管理端不做发光按钮 */
}
.btn:hover:not(:disabled) { border-color: #8f8f9c; color: var(--text); box-shadow: none; transform: none; }
.btn:disabled { opacity: 0.55; cursor: default; }
.btn.dark { background: #1c1c22; border-color: #1c1c22; color: #fff; font-weight: 600; }
.btn.dark:hover:not(:disabled) { background: #33333c; border-color: #33333c; }
.btn.ghost { color: #77777f; }
.meta { color: var(--muted); font-size: 12.5px; }

.tbl { width: 100%; border-collapse: collapse; font-size: 13px; table-layout: fixed; }
.tbl th, .tbl td { padding: 10px 10px; text-align: left; border-bottom: 1px solid #f0f0f3; vertical-align: middle; }
.tbl th { color: var(--muted); font-weight: 500; font-size: 12px; white-space: nowrap; }
.tbl tbody tr:hover td { background: #fafafb; }
.tbl tr.hi td { background: #f4f7ff; font-weight: 600; }
.tbl .num { text-align: right; }
.mono { font-variant-numeric: tabular-nums; color: #55555f; white-space: nowrap; }
.w-id { width: 56px; }
.w-cat { width: 86px; }
.w-place { width: 200px; }
.w-time { width: 130px; }
.w-price { width: 86px; }
.w-src { width: 82px; }
.w-op { width: 92px; }

.cell-title { font-weight: 500; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cell-sub { color: var(--muted); font-size: 11.5px; margin-top: 2px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.src-tag { display: inline-block; padding: 1px 7px; border-radius: 5px; background: #f2f2f5; color: #66666f; font-size: 11px; }
.ops { white-space: nowrap; }
.ops .link + .link { margin-left: 10px; }

.empty { text-align: center; color: var(--muted); padding: 26px; font-size: 13px; }
.link { color: #2f6fed; cursor: pointer; background: none; border: none; font-size: 13px; padding: 0; font-weight: 500; }
.link:hover { text-decoration: underline; }
.link.danger { color: #c0392b; }

.table-foot { display: flex; align-items: center; gap: 12px; margin-top: 12px; }
.pager { margin-left: auto; display: flex; gap: 8px; }
.pager button {
  padding: 6px 12px; border-radius: 6px; border: 1px solid var(--card-border);
  background: #fff; color: #444; cursor: pointer; font-size: 12.5px;
}
.pager button:disabled { opacity: 0.4; cursor: default; }

/* 弹窗 */
.modal { position: fixed; inset: 0; background: rgba(20,20,26,0.42); display: flex; align-items: center; justify-content: center; z-index: 200; padding: 20px; }
.modal-box {
  width: 460px; max-width: 96vw; max-height: 90vh; overflow-y: auto;
  background: #fff; border-radius: 12px; padding: 20px 22px; box-shadow: 0 24px 60px rgba(0,0,0,0.2);
}
.modal-box.wide { width: 640px; }
.modal-box h3 { margin: 0 0 8px; font-size: 17px; }
.line { color: #4a4a55; font-size: 13px; margin: 4px 0; }

.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 12px; margin-top: 12px; }
.form-grid .full { grid-column: 1 / -1; }
.form-grid label { display: flex; flex-direction: column; gap: 5px; font-size: 12px; color: #6b6b78; }
.form-grid input, .form-grid select, .form-grid textarea {
  border: 1px solid var(--card-border); border-radius: 7px; padding: 8px 10px;
  font-size: 13px; color: var(--text); background: #fff; outline: none; font-family: inherit;
}
.form-grid input:focus, .form-grid select:focus, .form-grid textarea:focus { border-color: #8f8f9c; }
.form-grid textarea { resize: vertical; }
.form-err { margin: 10px 0 0; font-size: 12.5px; color: #c0392b; }
.form-foot { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }

.sub-h { margin: 16px 0 6px; font-size: 13px; color: var(--text); }
.list { margin: 0; padding: 0; list-style: none; font-size: 13px; }
.list li { padding: 6px 0; border-bottom: 1px solid #f2f2f5; color: #444; }
.list em { color: var(--muted); font-style: normal; }
.score { color: #b26a00; font-weight: 600; margin-right: 4px; }
.tag { display: inline-block; padding: 1px 7px; border-radius: 5px; font-size: 11px; background: #f2f2f5; color: #66666f; margin-right: 6px; }
.muted { color: var(--muted); }

/* 算法监控 */
.engine-box { display: flex; gap: 16px; align-items: center; flex-wrap: wrap; margin-bottom: 12px; }
.engine-state { color: #4a4a55; font-size: 13px; }
.engine-state b.ok { color: #1e8e5a; }
.engine-state b.no { color: #c0392b; }
.rec-list { list-style: none; margin: 0; padding: 0; }
.rec-list li { display: flex; gap: 12px; padding: 12px 0; border-bottom: 1px solid #f2f2f5; }
.rank {
  width: 24px; height: 24px; flex: 0 0 24px; border-radius: 6px;
  display: flex; align-items: center; justify-content: center;
  background: #1c1c22; color: #fff; font-weight: 600; font-size: 12px;
}
.rec-title { font-weight: 500; }
.rec-title em { color: var(--muted); font-style: normal; font-weight: 400; font-size: 12px; }
.rec-reason { color: #6b6b78; font-size: 12px; margin: 3px 0; }
.rec-attr { display: flex; gap: 4px; height: 16px; border-radius: 4px; overflow: hidden; max-width: 260px; }
.rec-attr .bar { font-size: 10px; color: #fff; display: flex; align-items: center; padding: 0 4px; white-space: nowrap; }
.rec-attr .cf { background: #2f6fed; }
.rec-attr .ct { background: #c2410c; }

/* 统计 */
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 16px; }
.card { background: #fff; border: 1px solid var(--card-border); border-radius: 10px; padding: 12px 14px; }
.c-k { color: var(--muted); font-size: 12px; }
.c-v { font-size: 22px; font-weight: 700; margin-top: 4px; color: var(--text); font-variant-numeric: tabular-nums; }

.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.chart-card { background: #fff; border: 1px solid var(--card-border); border-radius: 10px; padding: 14px 16px; }
.chart-card h4 { margin: 0 0 10px; font-size: 13.5px; font-weight: 600; }
.hbar { display: flex; align-items: center; gap: 8px; margin: 6px 0; font-size: 12px; }
.hbar .lbl { width: 84px; color: #4a4a55; flex: 0 0 84px; text-align: right; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hbar .track { flex: 1; background: #f2f2f5; border-radius: 4px; height: 12px; overflow: hidden; }
.hbar .fill { display: block; height: 100%; background: #1c1c22; border-radius: 4px; }
.hbar .fill.alt { background: #8a8a96; }
.hbar .val { width: 44px; color: var(--muted); flex: 0 0 44px; font-variant-numeric: tabular-nums; }
.scroll-list { max-height: 230px; overflow-y: auto; padding-right: 4px; }

.eval-block { margin-top: 18px; }
.eval-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.eval-head h4 { margin: 0; font-size: 14px; font-weight: 600; }

@media (max-width: 900px) {
  .grid2 { grid-template-columns: 1fr; }
  .tbl { table-layout: auto; }
  .tbl th, .tbl td { padding: 8px 8px; }
  .w-place, .w-src { display: none; }
  .form-grid { grid-template-columns: 1fr; }
  .modal-box.wide { width: 100%; }
}
</style>
