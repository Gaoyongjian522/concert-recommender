<script setup>
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { store, openGuide } from '../store'
import { getConcerts, recommend, getHotConcerts, getSyncStatus, triggerSync,
         getCityStats, getCityFeed } from '../api/client'
import { posterFor } from '../theme'
import ConcertCard from '../components/ConcertCard.vue'
import CityPicker from '../components/CityPicker.vue'

const router = useRouter()
const route = useRoute()

// 首页分类导航：与数据库里实际有数据的 8 个品类保持一致
// （体育/亲子/展览等库里没有数据，不设空区块）
const CATS = [
  { name: '演唱会', icon: '🎤' },
  { name: '音乐节', icon: '🎪' },
  { name: 'Livehouse', icon: '🎸' },
  { name: '话剧', icon: '🎭' },
  { name: '音乐剧', icon: '🎶' },
  { name: '相声', icon: '🗣️' },
  { name: '脱口秀', icon: '🎙️' },
  { name: '戏曲', icon: '🏮' },
]

const sections = ref([])   // 各分类区块：[{ name, icon, items }]
const recs = ref([])       // 登录后的个性化推荐
const loading = ref(true)

// ---------------- 首页城市筛选（单选） ----------------
// 选中城市后：轮播换成该城市热门，主区换成该城市全部演出，
// 列表到底再补「附近城市」；未选城市则保持原来的全国视图。
// 选择记在 localStorage，下次打开首页直接回到上次看的城市。
const CITY_KEY = 'home_city'
const city = ref('')
try { city.value = localStorage.getItem(CITY_KEY) || '' } catch (e) { /* 隐私模式下不可用 */ }
const cityStats = ref([])                     // [{ city, province, count }]，只含有演出的城市
const cityFeed = ref({ total: 0, items: [], nearby: [] })
const cityLoading = ref(false)

// 附近城市的演出拼成一个列表：卡片自带城市标签，一眼能分辨来自哪个城市
const nearbyCards = computed(() => (cityFeed.value.nearby || []).flatMap((n) => n.items || []))
const nearbyNames = computed(() =>
  (cityFeed.value.nearby || []).map((n) => `${n.city} ${Math.round(n.distance_km)}km`).join(' · '))
// 城市模式下的推荐只保留本城场次，避免「在上海」却推成都的演出
// 库里港澳存在「中国香港」写法，比较前统一去掉前缀，否则会被误过滤
const bareCity = (c) => (c || '').replace(/^中国/, '')
const visibleRecs = computed(() =>
  city.value ? recs.value.filter((r) => bareCity(r.city) === bareCity(city.value)) : recs.value)

// ---------------- 现场热榜（顶部大图轮播） ----------------
// 数据来自后端 /api/concerts/hot：先按热度取前 12 场，再随机抽 4 场，
// 所以每次打开/刷新首页看到的组合都不同，但每一场都来自真热门。
// 展示形式参照大麦首页：整幅大图 + 左侧信息 + 两侧箭头 + 右下指示点。
const slides = ref([])         // 本轮抽中的 4 场
const idx = ref(0)             // 当前展示第几张
const dragX = ref(0)           // 拖拽时的水平位移（松手归零）
const dragging = ref(false)    // 拖拽中关闭过渡，保证跟手
let timer = null               // 自动播放定时器
let drag = null                // 拖拽起始状态
let suppressClick = false      // 拖拽结束后抑制一次点击，避免误进详情页

async function loadHot() {
  try {
    // 选了城市就抽该城市的热门；城市太冷门（不足）时回退全国热门，
    // 保证顶部轮播永远有内容，不会出现空的黑块。
    let rows = city.value ? await getHotConcerts(4, 12, city.value) : []
    if (!rows || !rows.length) rows = await getHotConcerts(4, 12)
    slides.value = rows || []
  } catch (e) {
    slides.value = []
  }
  idx.value = 0
  startAuto()
}

// 城市视图：一次拿回「本市全部演出 + 附近城市热门」
async function loadCityData() {
  if (!city.value) {
    cityFeed.value = { total: 0, items: [], nearby: [] }
    return
  }
  cityLoading.value = true
  try {
    const d = await getCityFeed(city.value, { size: 120, nearbyK: 4, perCity: 5 })
    cityFeed.value = {
      total: d.total || 0,
      items: d.items || [],
      nearby: d.nearby || [],
    }
  } catch (e) {
    cityFeed.value = { total: 0, items: [], nearby: [] }
  } finally {
    cityLoading.value = false
  }
}

// 切换城市：Banner 与主区一起换，本地记住选择
// booting：首屏初始化阶段由 onMounted 统一加载，避免 watch 和 onMounted 各拉一遍
let booting = true
watch(city, (v) => {
  try { localStorage.setItem(CITY_KEY, v) } catch (e) { /* 忽略 */ }
  if (booting) return
  loadHot()
  loadCityData()
})

// 循环切换：4 张轮完回到第 1 张
function goto(i, manual = false) {
  const n = slides.value.length
  if (!n) return
  idx.value = ((i % n) + n) % n
  if (manual) restartAuto()
}
function go(dir) { goto(idx.value + dir, true) }

function startAuto() {
  stopAuto()
  if (slides.value.length > 1) timer = setInterval(() => goto(idx.value + 1), 5200)
}
function stopAuto() {
  if (timer) { clearInterval(timer); timer = null }
}
function restartAuto() { stopAuto(); startAuto() }

// 位移 = 当前页偏移 + 拖拽位移，Vue 响应式驱动
const railStyle = computed(() => ({
  transform: `translateX(calc(${-idx.value * 100}% + ${dragX.value}px))`,
}))

// 鼠标拖拽切换（触摸屏走浏览器原生手势，这里不拦截）
function onDown(e) {
  if (e.pointerType === 'touch') return
  drag = { x: e.clientX, moved: false }
  dragging.value = true
  stopAuto()
}
function onMove(e) {
  if (!drag) return
  const dx = e.clientX - drag.x
  if (Math.abs(dx) > 6) drag.moved = true
  dragX.value = dx
}
function onUp(e) {
  if (!drag) return
  const dx = e.clientX - drag.x
  const moved = drag.moved
  drag = null
  dragging.value = false
  suppressClick = moved
  // 先恢复过渡，再改页码：这样从「拖到一半」平滑滑到目标页，或者回弹归位
  requestAnimationFrame(() => {
    if (dx < -60) idx.value = Math.min(idx.value + 1, slides.value.length - 1)
    else if (dx > 60) idx.value = Math.max(idx.value - 1, 0)
    dragX.value = 0
  })
  startAuto()
  setTimeout(() => { suppressClick = false }, 80)
}

function cardClick(c) {
  if (suppressClick) return   // 刚刚是拖拽，不当作点击
  open(c.id)
}

// ---- Banner 上要用的格式化 ----
function md(t) {
  const d = new Date(t)
  return isNaN(d) ? '' : `${d.getMonth() + 1}/${d.getDate()}`
}
function wd(t) {
  const d = new Date(t)
  if (isNaN(d)) return ''
  const w = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()]
  const p = (n) => String(n).padStart(2, '0')
  return `${w} ${p(d.getHours())}:${p(d.getMinutes())}`
}
// 副标题：艺人名若已经出现在标题里就不重复（如「王靖雯《头等大事》巡回演唱会」）
function subText(c) {
  const a = (c.artist || '').trim()
  if (a && !c.title.includes(a)) return `${a} · ${c.category}`
  return c.category || ''
}

// 票价区间取自真实票档（price_tiers JSON），没有明细就如实写「以官方为准」
function priceRange(c) {
  try {
    const arr = JSON.parse(c.price_tiers || '[]')
    const ps = arr.map((x) => x.price).filter((n) => typeof n === 'number').sort((a, b) => a - b)
    if (!ps.length) return '以官方为准'
    return ps.length === 1 ? `¥${ps[0]}` : `¥${ps[0]} - ¥${ps[ps.length - 1]}`
  } catch (e) {
    return '以官方为准'
  }
}

// 并发拉取每个分类的前 5 场
async function loadSections() {
  const results = await Promise.all(
    CATS.map((c) => getConcerts({ category: c.name, size: 5 }).catch(() => []))
  )
  sections.value = CATS
    .map((c, i) => ({ ...c, items: results[i] || [] }))
    .filter((s) => s.items.length > 0)  // 没数据的分类不展示，避免空区块
}

// 个性化推荐：仅登录用户拉取（未登录首页照样能看到各分类内容）
// apply_pref=1 让后端叠加本次登录选的偏好（约束过滤 + 软偏好重排），
// 底分仍是 ItemCF / UserCF / 内容过滤的融合分。
async function loadRecs() {
  if (!store.userId) { recs.value = []; return }
  try {
    // log_exposure=1 让后端记录本轮曝光，用于「曝光多次却没点」的去重；
    // 首页默认还启用了 MMR 多样性重排、EE 探索与负反馈闭环（实验室里可逐项关闭）
    const r = await recommend({ user_id: store.userId, scene: 'home', k: 5,
                                apply_pref: true, log_exposure: true })
    recs.value = r.items || []
    // 摘要与放宽提示以后端返回的为准（「全部跳过」时摘要为空）
    store.prefSummary = r.pref_summary || ''
    store.prefRelaxed = r.pref_relaxed || ''
  } catch (e) { recs.value = [] }
}

// 负反馈：后端已记下 dislike 并挑好一条「屏幕上没出现过」的新推荐，
// 这里直接原地替换卡片，用户不需要刷新页面就能看到效果。
function onDismiss(cid, replacement) {
  const idx = recs.value.findIndex((x) => x.concert_id === cid)
  if (idx < 0) return
  if (replacement) recs.value.splice(idx, 1, replacement)
  else recs.value.splice(idx, 1)
}

// 偏好弹窗提交后立刻重刷推荐，不必刷新页面
watch(() => store.prefVersion, () => loadRecs())

// ---------------- 打开即更新：抓最新演出 ----------------
// 每次打开首页先问后端「上次抓取是什么时候」：
//   · 冷却期内（默认 20 分钟）→ 直接跳过，不打第三方票务站；
//   · 后台已在抓 → 不重复触发，只等结果；
//   · 否则静默触发一轮后台抓取，完成后把新演出并入页面。
// 全程不阻塞首屏：页面先用库里已有数据渲染，抓到新的再局部刷新。
const syncTip = ref('')      // 顶部轻提示文案
let freshChecked = false     // 单次会话只检查一次，避免路由来回切换反复触发
let freshTimer = null

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)) }

async function ensureFresh() {
  if (freshChecked) return
  freshChecked = true

  let st
  try { st = await getSyncStatus() } catch (e) { return }

  // 首次使用（从未同步过）走全量扫描，之后走增量
  const prevSyncAt = st.last_sync_at || ''
  const cooling = st.next_allowed_at && new Date(st.next_allowed_at) > new Date()

  if (!st.running && !cooling) {
    try { await triggerSync({ full: !st.last_sync_at }) } catch (e) { return }
  } else if (!st.running && cooling) {
    return  // 冷却中，无需动作
  }

  syncTip.value = '正在同步最新演出…'

  // 轮询等待本轮结束（首次全量约 2~4 分钟，给足 5 分钟上限）
  const deadline = Date.now() + 5 * 60 * 1000
  while (Date.now() < deadline) {
    await sleep(4000)
    let s
    try { s = await getSyncStatus() } catch (e) { continue }
    if (s.running) continue

    // 只有「同步时间戳变了」才算本轮真正跑完，避免冷却跳过时误报新增
    if (s.last_sync_at && s.last_sync_at !== prevSyncAt) {
      const n = (s.last_report && s.last_report.new_total) || 0
      if (n > 0) {
        await Promise.all([loadSections(), loadHot()])
        if (city.value) loadCityData()
        if (store.userId) loadRecs()
        syncTip.value = `已更新 ${n} 场新演出`
        freshTimer = setTimeout(() => { syncTip.value = '' }, 8000)
      } else {
        syncTip.value = ''
      }
    } else {
      syncTip.value = ''
    }
    return
  }
  syncTip.value = ''  // 超时不报错，下次打开会继续
}

onMounted(async () => {
  // 支持 /?city=苏州 直接进入某城市的视图（分享链接、从其他页面跳转都可用）
  const qcity = route.query.city
  if (qcity) city.value = String(qcity)

  loading.value = true
  // 城市选择器的数据源：只含有演出的城市，失败也不影响首页其余内容
  getCityStats().then((rows) => { cityStats.value = rows || [] }).catch(() => {})
  await Promise.all([loadSections(), loadRecs(), loadHot()])
  // 上次选过城市：首屏直接呈现该城市视图，不再闪一下全国内容
  if (city.value) await loadCityData()
  loading.value = false
  booting = false
  // 首屏渲染完再触发同步，用户不会感到卡顿
  ensureFresh()
})

// 离开首页时清掉定时器，避免后台空转
onBeforeUnmount(() => {
  stopAuto()
  if (freshTimer) clearTimeout(freshTimer)
})

function open(id) { router.push('/concert/' + id) }
// 分类跳转带上当前城市，避免用户从「上海」点进分类后又看到全国
function toCat(name) {
  const q = { category: name }
  if (city.value) q.city = city.value
  router.push({ path: '/browse', query: q })
}
// 城市区块的「查看全部」：只带城市，不带分类
function toCityAll() {
  if (city.value) router.push({ path: '/browse', query: { city: city.value } })
}
function onActed() { loadRecs() }
</script>

<template>
  <div>
    <!-- 现场热榜：大图轮播，每次打开随机抽 4 场最热演出 -->
    <section v-if="slides.length" class="banner" @mouseenter="stopAuto" @mouseleave="startAuto">
      <div
        class="rail"
        :class="{ dragging }"
        :style="railStyle"
        @pointerdown="onDown"
        @pointermove="onMove"
        @pointerup="onUp"
        @pointercancel="onUp"
        @pointerleave="onUp"
      >
        <article v-for="(c, i) in slides" :key="c.id" class="slide" @click="cardClick(c)">
          <!-- 背景：同一张海报模糊放大，营造氛围 -->
          <div class="bg" :style="{ backgroundImage: `url(${posterFor(c)})` }"></div>
          <div class="veil"></div>

          <div class="body">
            <div class="info">
              <h2 class="title">{{ c.title }}</h2>
              <p class="sub">{{ subText(c) }}</p>

              <div class="facts">
                <div class="fact">
                  <b>{{ md(c.start_time) }}</b>
                  <span>{{ wd(c.start_time) }}</span>
                </div>
                <div class="fact">
                  <b>{{ c.city }}</b>
                  <span>{{ c.venue }}</span>
                </div>
                <div class="fact" v-if="priceRange(c)">
                  <b>{{ priceRange(c) }}</b>
                </div>
              </div>
            </div>

            <div class="poster">
              <img :src="posterFor(c)" :alt="c.title" draggable="false" />
            </div>
          </div>
        </article>
      </div>

      <button class="arrow l" @click.stop="go(-1)" aria-label="上一场">‹</button>
      <button class="arrow r" @click.stop="go(1)" aria-label="下一场">›</button>

      <div class="dots">
        <button
          v-for="(c, i) in slides"
          :key="'d' + c.id"
          class="dot"
          :class="{ on: idx === i }"
          :aria-label="'第 ' + (i + 1) + ' 场'"
          @click.stop="goto(i, true)"
        ></button>
      </div>
    </section>

    <!-- 加载中占位，避免顶部塌陷 -->
    <section v-else class="banner banner-empty"><p>正在汇聚热门演出…</p></section>

    <!-- 城市筛选条：单选城市，选后整页切到该城市；附近城市可一键切换 -->
    <div class="city-bar">
      <CityPicker v-model="city" :cities="cityStats" />
      <p class="city-hint">
        <template v-if="city">
          找到 <b>{{ cityFeed.total }}</b> 场演出
          <template v-if="nearbyCards.length">· 看完继续看附近城市</template>
        </template>
        <template v-else>选一个城市，只看这个城市的演出</template>
      </p>
      <div v-if="city && cityFeed.nearby.length" class="nearby">
        <span>附近：</span>
        <button
          v-for="n in cityFeed.nearby"
          :key="n.city"
          @click="city = n.city"
        >{{ n.city }}<em>{{ Math.round(n.distance_km) }}km</em></button>
      </div>
    </div>

    <!-- 分类导航：一行纯文字，点击进入对应分类 -->
    <nav class="cat-nav">
      <button v-for="c in CATS" :key="c.name" class="cat-item" @click="toCat(c.name)">{{ c.name }}</button>
    </nav>

    <!-- 为你推荐（登录后出现；选了城市就只留本城场次） -->
    <section v-if="visibleRecs.length" class="block">
      <div class="block-head">
        <h2>为你推荐</h2>
        <div class="head-right">
          <button class="more" @click="router.push('/dimension')">查看全部 <span>›</span></button>
          <button class="pref-btn" @click="openGuide()">偏好</button>
        </div>
      </div>
      <!-- 本次登录选择的偏好摘要 / 条件过严时的自动放宽提示 -->
      <div v-if="store.prefSummary || store.prefRelaxed" class="pref-bar">
        <span v-if="store.prefSummary">本次偏好：<b>{{ store.prefSummary }}</b></span>
        <span v-if="store.prefRelaxed" class="relaxed">{{ store.prefRelaxed }}</span>
      </div>
      <div class="grid-5">
        <ConcertCard
          v-for="it in visibleRecs"
          :key="it.concert_id"
          :concert="it"
          :reason="it.reason"
          :dismissible="true"
          :visible-ids="visibleRecs.map((x) => x.concert_id)"
          @open="open"
          @acted="onActed"
          @dismiss="onDismiss"
        />
      </div>
    </section>

    <!-- 数据同步轻提示：只在真正抓到新演出时出现，8 秒后自动消失 -->
    <div v-if="syncTip" class="sync-tip">
      <span class="dot"></span>{{ syncTip }}
    </div>

    <!-- ============ 城市视图：本市全部演出 → 附近城市热门 ============ -->
    <section v-if="city" class="block">
      <div class="block-head">
        <h2>{{ city }}的演出</h2>
        <div class="head-right">
          <span class="count">共 {{ cityFeed.total }} 场</span>
          <button class="more" @click="toCityAll">查看全部 <span>›</span></button>
        </div>
      </div>
      <p v-if="cityLoading" class="loading">正在加载 {{ city }} 的演出…</p>
      <div v-else-if="cityFeed.items.length" class="grid-5">
        <ConcertCard
          v-for="it in cityFeed.items"
          :key="it.id"
          :concert="it"
          @open="open"
        />
      </div>
      <p v-else class="city-empty">{{ city }} 暂时没有在售演出，先看看附近城市 ↓</p>
    </section>

    <!-- 本市演出排完：按真实距离补附近城市，避免页面底部空着 -->
    <section v-if="city && nearbyCards.length" class="block">
      <div class="block-head">
        <h2>附近城市 · 热门演出</h2>
        <span class="count">{{ nearbyNames }}</span>
      </div>
      <div class="grid-5">
        <ConcertCard
          v-for="it in nearbyCards"
          :key="'near-' + it.id"
          :concert="it"
          @open="open"
        />
      </div>
    </section>

    <!-- 全国视图：按内容分类的分区 -->
    <template v-if="!city">
      <p v-if="loading" class="loading">正在为你汇聚演出…</p>

      <section v-for="s in sections" :key="s.name" class="block">
        <div class="block-head">
          <h2>{{ s.name }}</h2>
        <button class="more" @click="toCat(s.name)">查看全部 <span>›</span></button>
      </div>
      <div class="grid-5">
        <ConcertCard
          v-for="it in s.items"
          :key="it.id"
          :concert="it"
          @open="open"
        />
      </div>
      </section>

      <p v-if="!loading && !sections.length" class="loading">暂无演出数据</p>
    </template>
  </div>
</template>

<style scoped>
/* ============ 现场热榜 Banner ============ */
.banner {
  position: relative; margin-bottom: 18px; border-radius: 14px; overflow: hidden;
  background: #16161a; box-shadow: 0 10px 26px rgba(0, 0, 0, 0.16);
}
.banner-empty {
  height: 180px; display: flex; align-items: center; justify-content: center;
  color: rgba(255, 255, 255, 0.6); font-size: 13px;
}
/* 轮播轨道：整幅平移 */
.rail { display: flex; transition: transform 0.55s cubic-bezier(0.22, 0.61, 0.36, 1); }
.rail.dragging { transition: none; }

.slide { position: relative; flex: 0 0 100%; height: 320px; overflow: hidden; cursor: pointer; }
/* 背景 = 海报模糊放大，保证每张 banner 的色调都来自该演出本身 */
.bg {
  position: absolute; inset: -24px; background-size: cover; background-position: center;
  filter: blur(22px) saturate(1.25) brightness(0.72); transform: scale(1.15);
}
.veil {
  position: absolute; inset: 0;
  background: linear-gradient(90deg,
    rgba(8, 8, 12, 0.92) 0%, rgba(8, 8, 12, 0.72) 38%,
    rgba(8, 8, 12, 0.18) 68%, rgba(8, 8, 12, 0.45) 100%);
}
.body {
  position: relative; height: 100%; display: flex; align-items: center; gap: 32px;
  padding: 0 76px;
}
.info { flex: 1; min-width: 0; color: #fff; }
.kicker {
  display: flex; align-items: center; gap: 8px; margin: 0 0 12px;
  font-size: 12px; letter-spacing: 2px; color: #ffb3c1;
}
.live {
  width: 7px; height: 7px; border-radius: 50%; background: #ff2d55;
  box-shadow: 0 0 8px #ff2d55; animation: blink 1.6s infinite;
}
@keyframes blink { 0%, 100% { opacity: 1; } 50% { opacity: 0.35; } }
.title {
  margin: 0; font-size: 30px; line-height: 1.28; font-weight: 800; color: #fff;
  max-width: 660px; overflow: hidden;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
}
.sub { margin: 10px 0 0; font-size: 13px; color: rgba(255, 255, 255, 0.72); }

/* 日期 / 城市场馆 / 票价 三栏，参照票务 banner 的信息布局 */
.facts { display: flex; gap: 36px; margin: 22px 0 20px; }
.fact b { display: block; font-size: 22px; font-weight: 800; color: #fff; letter-spacing: 0.5px; }
.fact span {
  display: block; margin-top: 5px; font-size: 12px; color: rgba(255, 255, 255, 0.62);
  max-width: 230px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.cta {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 13px; color: #fff; padding: 8px 18px; border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.45);
  transition: background 0.2s, border-color 0.2s, box-shadow 0.2s;
}
.cta i { font-style: normal; transition: transform 0.2s; }
.slide:hover .cta { background: #ff2d55; border-color: #ff2d55; box-shadow: 0 6px 18px rgba(255, 45, 85, 0.42); }
.slide:hover .cta i { transform: translateX(3px); }

/* 右侧海报：轻微倾斜，悬停回正放大，形成互动反馈 */
.poster {
  flex: 0 0 224px; height: 288px; border-radius: 12px; overflow: hidden;
  box-shadow: 0 16px 36px rgba(0, 0, 0, 0.55);
  transform: rotate(1.4deg); transition: transform 0.35s;
}
.poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.slide:hover .poster { transform: rotate(0deg) scale(1.03); }
.slide:hover .bg { filter: blur(26px) saturate(1.25) brightness(0.62); }

/* 两侧箭头 */
.arrow {
  position: absolute; top: 50%; transform: translateY(-50%);
  width: 40px; height: 58px; border: none; cursor: pointer;
  background: rgba(0, 0, 0, 0.35); color: #fff; font-size: 26px; line-height: 1;
  display: flex; align-items: center; justify-content: center;
  transition: background 0.2s;
}
.arrow:hover { background: rgba(255, 45, 85, 0.9); }
.arrow.l { left: 0; border-radius: 0 8px 8px 0; }
.arrow.r { right: 0; border-radius: 8px 0 0 8px; }

/* 右下指示点：当前项拉长 */
.dots { position: absolute; right: 26px; bottom: 18px; display: flex; gap: 6px; }
.dot {
  width: 7px; height: 7px; padding: 0; border: none; border-radius: 99px;
  background: rgba(255, 255, 255, 0.45); cursor: pointer; transition: all 0.25s;
}
.dot.on { width: 22px; background: #fff; }

/* 城市筛选条：选择器 + 场次提示 + 附近城市快捷入口，一行放不下自动换行 */
.city-bar {
  display: flex; align-items: center; gap: 10px 14px; flex-wrap: wrap;
  margin: 0 0 14px;
}
.city-hint { margin: 0; font-size: 12.5px; color: var(--muted); }
.city-hint b { color: var(--brand); font-weight: 700; font-size: 14px; }
.nearby { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; color: var(--muted); }
.nearby button {
  border: 1px solid #ececf2; background: #fff; color: #4a4a55;
  border-radius: 999px; padding: 3px 10px; font-size: 12px; cursor: pointer;
  transition: border-color 0.15s, color 0.15s;
}
.nearby button:hover { border-color: var(--brand); color: var(--brand); }
.nearby em { font-style: normal; font-size: 10px; color: #b0b0bc; margin-left: 3px; }
.count { font-size: 12px; color: var(--muted); white-space: nowrap; }
.city-empty {
  margin: 14px 0 0; padding: 26px 0; text-align: center;
  color: #9a9aa6; font-size: 13px; background: #fafafc; border-radius: 10px;
}

/* 分类导航：一行文字胶囊，不用图标底色，避免 8 个粉圈抢视觉重心 */
.cat-nav {
  display: flex; gap: 6px; margin-bottom: 22px;
  overflow-x: auto; scrollbar-width: none; -ms-overflow-style: none;
}
.cat-nav::-webkit-scrollbar { display: none; }
.cat-item {
  border: 1px solid var(--card-border); background: #fff; color: #55555f;
  font-size: 12.5px; padding: 6px 13px; border-radius: 999px; cursor: pointer;
  white-space: nowrap; transition: border-color 0.15s, color 0.15s;
}
.cat-item:hover { border-color: var(--text); color: var(--text); }

/* 区块：去掉白卡容器，标题直接浮在页面底色上，卡片自身仍然是白的 */
.block { margin-bottom: 30px; }
.block-head {
  display: flex; align-items: center; justify-content: space-between; margin-bottom: 2px;
}
.block-head h2 {
  margin: 0; font-size: 16px; font-weight: 650; color: var(--text);
}
.h2-ico { font-size: 20px; }
.hint { color: var(--muted); font-size: 12px; }
/* 偏好引导：重新设置按钮 + 本次偏好摘要条 */
.head-right { display: flex; align-items: center; gap: 12px; }
.pref-btn {
  border: 1px solid #ffd9e2; background: var(--brand-soft); color: var(--brand);
  font-size: 12px; font-weight: 600; padding: 6px 12px; border-radius: 999px; cursor: pointer;
  white-space: nowrap; transition: 0.15s;
}
.pref-btn:hover { background: var(--brand); border-color: var(--brand); color: #fff; }
.pref-bar {
  margin-top: 10px; background: #fff8f9; border: 1px solid #ffe1e8; border-radius: 10px;
  padding: 9px 12px; font-size: 12px; color: #a03a55;
  display: flex; flex-wrap: wrap; gap: 6px 16px;
}
.pref-bar b { color: #c3244a; }
.pref-bar .relaxed { color: #a8791f; }
.more {
  border: none; background: none; cursor: pointer; color: var(--muted);
  font-size: 13px; display: flex; align-items: center; gap: 2px; transition: color 0.15s;
}
.more:hover { color: var(--brand); }
.more span { font-size: 18px; line-height: 1; }

/* 每行 5 张 */
.grid-5 {
  display: grid; grid-template-columns: repeat(5, 1fr); gap: 16px; margin-top: 14px;
}

.loading { color: var(--muted); text-align: center; padding: 30px 0; }

/* 同步提示条：浅色底 + 细边框，不抢 Banner 的视觉重心 */
.sync-tip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin: 14px 0 0;
  padding: 7px 14px;
  font-size: 13px;
  color: #4a5a6a;
  background: #f4f8f4;
  border: 1px solid #dbe7dc;
  border-radius: 999px;
}
.sync-tip .dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #3fa45b;
  animation: syncPulse 1.4s ease-in-out infinite;
}
@keyframes syncPulse {
  0%, 100% { opacity: .35; }
  50% { opacity: 1; }
}

@media (max-width: 1000px) {
  .grid-5 { grid-template-columns: repeat(4, 1fr); }
  .cat-nav { grid-template-columns: repeat(4, 1fr); }
  .body { padding: 0 58px; gap: 20px; }
  .title { font-size: 25px; }
  .poster { flex: 0 0 176px; height: 240px; }
}
@media (max-width: 700px) {
  .grid-5 { grid-template-columns: repeat(2, 1fr); }
  /* 手机端隐藏次要说明，保留「调整我的偏好」按钮 */
  .head-right .hint { display: none; }
  .pref-bar { font-size: 11.5px; }
  /* 手机端收窄信息区：隐藏海报、隐藏箭头，靠手势与指示点切换 */
  .slide { height: 272px; }
  .body { padding: 0 20px; }
  .poster { display: none; }
  .title { font-size: 19px; max-width: none; }
  .sub { font-size: 12px; }
  .facts { gap: 18px; margin: 16px 0 14px; }
  .fact b { font-size: 17px; }
  .fact span { max-width: 130px; font-size: 11px; }
  .arrow { display: none; }
  .dots { right: 14px; bottom: 12px; }
}
</style>
