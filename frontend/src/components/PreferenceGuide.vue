<script setup>
/**
 * 登录后的「推荐偏好提示」弹窗。
 *
 * 六项小偏好：票价预算 / 演出城市 / 演出时间 / 歌手 / 音乐风格 / 输入歌名找同类。
 * 每一项都有一个明确的「不限 XX」选项（点了即视为跳过、自动进下一题），
 * 底部也保留「跳过本题 / 跳过全部」作兜底。
 * 提交后偏好写入后端并按约束过滤 + 软偏好重排作用于首页协同过滤推荐。
 *
 * 设计原则：所有可选项都来自后端真实在售数据 ——
 * 票价/时间/风格/歌手/热门城市都来自 /api/preferences/options（库内真实在售演出统计），
 * 城市支持自由输入 + 真实热门城市快捷标签，不写死虚构城市与歌手，
 * 避免出现「选了却搜不到」的死选项。
 */
import { ref, reactive, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { store, applyPref, closeGuide, showToast } from '../store'
import { getPreferenceOptions, matchSong, savePreferences } from '../api/client'

const loading = ref(true)
const submitting = ref(false)
const error = ref('')
// degraded = 走后端失败，正在使用内置选项（城市/歌手改为手动输入）
const degraded = ref(false)

// 内置兜底选项：后端临时连不上（宕机、重启、网络抖动）时弹窗仍然可用。
// 票价档与时间窗是纯静态规则，与后端一致；风格只放主流几类；
// 城市 / 歌手 / 歌名本来就能手动输入，兜底时留空即可。
const FALLBACK = {
  // 后端连不上时的兜底城市快照：取自库内真实在售演出的热门城市（非虚构）。
  // 正常情况会被 /api/preferences/options 按真实场次数排序的结果覆盖。
  cities: [
    { name: '上海', count: 28 }, { name: '广州', count: 25 }, { name: '深圳', count: 25 },
    { name: '青岛', count: 23 }, { name: '杭州', count: 22 }, { name: '南京', count: 19 },
    { name: '北京', count: 17 }, { name: '西安', count: 16 },
  ],
  artists: [],
  styles: [
    { name: '华语流行', desc: '周杰伦、林俊杰、五月天这一挂' },
    { name: '港乐经典', desc: '陈奕迅、Beyond、粤语金曲' },
    { name: '摇滚', desc: '乐队、Livehouse、吉他现场' },
    { name: '民谣', desc: '赵雷、陈粒、独立唱作' },
    { name: '说唱', desc: '嘻哈、Trap、厂牌专场' },
    { name: '电子', desc: 'DJ、电音节、派对现场' },
    { name: '音乐剧', desc: '百老汇、中文原创音乐剧' },
  ],
  budgets: [
    { key: 'b300', label: '¥300 以内', min: 0, max: 300 },
    { key: 'b600', label: '¥300 - 600', min: 300, max: 600 },
    { key: 'b1000', label: '¥600 - 1000', min: 600, max: 1000 },
    { key: 'b2000', label: '¥1000 - 2000', min: 1000, max: 2000 },
    { key: 'b2000p', label: '¥2000 以上', min: 2000, max: 99999 },
  ],
  time_windows: [
    { key: 'weekend', label: '本周末', desc: '最近的一个周六、周日' },
    { key: 'this_month', label: '本月', desc: '当月 1 日到月底' },
    { key: 'next_3_months', label: '未来三个月', desc: '从今天起 90 天内' },
    { key: 'any', label: '不限时间', desc: '所有尚未开演的场次' },
  ],
  songs: [],
  hot_songs: [
    { song: '晴天' }, { song: '七里香' }, { song: '成都' }, { song: '海阔天空' },
    { song: '后来' }, { song: '平凡之路' }, { song: '夜空中最亮的星' }, { song: '孤勇者' },
  ],
}

const options = ref({ ...FALLBACK })

// 每小项独立记录「是否被跳过」，跳过只对本次选择生效
const skipped = reactive({
  budget: false, cities: false, time: false,
  artists: false, styles: false, song: false,
})
const budget = ref(null)
const cities = ref([])

// 城市题：输入框自由输入 + 真实热门城市快捷标签。
// 热门标签来自 /api/preferences/options 的 cities（库内真实在售演出按场次数排序），
// 输入时从同一份真实城市里做联想，保证「推荐的城市一定有演出」。
// 选中的城市追加到上面的 cities 数组（可多选，最多 4 个）。
const cityQuery = ref('')
const hotCities = computed(() => (options.value.cities || []).slice(0, 8)) // 真实热门城市 Top 8
const citySuggestions = computed(() => {
  const q = cityQuery.value.trim().toLowerCase()
  if (!q) return []
  return (options.value.cities || [])
    .filter(c => !cities.value.includes(c.name) && c.name.toLowerCase().includes(q))
    .slice(0, 8)
})

const timeWindow = ref(null)
const artists = ref([])
const artistQuery = ref('')
const styles = ref([])
const songQuery = ref('')
const songResult = ref(null)
const songLoading = ref(false)

const activeCount = computed(() => [
  budget.value, cities.value.length, timeWindow.value,
  artists.value.length, styles.value.length, songResult.value,
].filter(Boolean).length)

// ── 向导式呈现：一次只问一项 ──────────────────────────────
// 原来 6 项一屏列完，用户要面对一整面选项，压迫感强、容易直接关掉。
// 改成一步一题：每步都能「跳过本题」，随时能「跳过全部」，最后一步才提交。
const STEPS = [
  { key: 'budget', num: '01', title: '票价预算', sub: '按真实最低票档筛选' },
  { key: 'cities', num: '02', title: '演出城市', sub: '可多选，最多 4 个' },
  { key: 'time', num: '03', title: '演出时间', sub: '按开演日期实时计算' },
  { key: 'artists', num: '04', title: '想看的歌手', sub: '可输入任意歌手名' },
  { key: 'styles', num: '05', title: '喜欢的音乐风格', sub: '可多选' },
  { key: 'song', num: '06', title: '输入一首歌，找同类演出', sub: '歌名 → 曲风 → 相近歌手' },
]
// ── 分题主题色（创新点）──────────────────────────────────
// 六道题各配一套主题色：预算粉 / 城市蓝 / 时间紫 / 歌手橙 / 风格绿 / 歌名青。
// 每套含 主色(accent) / 浅底(soft) / 深字(deep) 三档：
//   accent 用于进度条、主按钮、选中态、题号；
//   soft   用于题头色块背景（打破纯白卡面的单调）；
//   deep   用于题头文字，保证在浅底上对比清晰。
// 通过 :style 绑到 .guide 根元素，CSS 里一律用 var(--step-*) 引用，切步即换肤。
const STEP_THEME = {
  budget:  { accent: '#ff2d55', soft: '#fff0f3', deep: '#a32449' }, // 粉
  cities:  { accent: '#2f7fe0', soft: '#eef5ff', deep: '#1c5fae' }, // 蓝
  time:    { accent: '#7c5cd6', soft: '#f4f0ff', deep: '#5b3fa8' }, // 紫
  artists: { accent: '#e5801a', soft: '#fff5e8', deep: '#a85c0a' }, // 橙
  styles:  { accent: '#18a372', soft: '#eaf8f2', deep: '#0f7350' }, // 绿
  song:    { accent: '#0e9aa7', soft: '#e8f7f8', deep: '#0a6f78' }, // 青
}
const theme = computed(() => STEP_THEME[cur.value.key] || STEP_THEME.budget)

const step = ref(0)
const cur = computed(() => STEPS[step.value])
const isLast = computed(() => step.value === STEPS.length - 1)
const skippedCount = computed(() => STEPS.filter(s => skipped[s.key]).length)

// ── 选完自动前进 ──────────────────────────────
// 单选（票价/时间）：选中后短延迟进下一题，先让用户看到高亮；
// 多选（城市/歌手/风格）：每次选中重置 1 秒计时，连续点选不会中途跳走，
// 城市/歌手选满 4 个则立即进；取消选中只清计时、不前进。
// 所有切步入口都先清计时器，避免退回上一步后被旧定时器带走。
let advanceTimer = null
function clearAdvance() {
  if (advanceTimer) { clearTimeout(advanceTimer); advanceTimer = null }
}
function scheduleAdvance(delay = 1000) {
  clearAdvance()
  advanceTimer = setTimeout(() => { advanceTimer = null; goNext() }, delay)
}
function goNext() {
  clearAdvance()
  if (isLast.value) submit()
  else nextStep()
}

function nextStep() { clearAdvance(); if (!isLast.value) step.value++ }
function prevStep() { clearAdvance(); if (step.value > 0) step.value-- }

// 跳过本题：本项不参与推荐，直接进下一项；已是最后一项则等同「提交」
function skipStep() {
  skipped[cur.value.key] = true
  if (isLast.value) submit()
  else nextStep()
}

// 城市改由「省份→城市」级联下拉选择，不再用手输联想；
// 歌手仍保留输入联想（歌手名单长，输入比逐级点选更快）。
const artistSuggestions = computed(() => {
  const q = artistQuery.value.trim()
  return options.value.artists
    .filter(a => !artists.value.includes(a.name) && (!q || a.name.toLowerCase().includes(q.toLowerCase())))
    .slice(0, 8)
})

// 单次请求带超时：后端被重启或卡住时不会无限等，8 秒即放弃
async function fetchOptionsOnce(timeoutMs = 8000) {
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), timeoutMs)
  try {
    return await getPreferenceOptions({ signal: ctrl.signal })
  } finally {
    clearTimeout(timer)
  }
}

/**
 * 加载真实选项。
 * 原来只请求一次，失败就把弹窗废掉（用户只看到「选项加载失败」）。
 * 现在：重试 2 次（0.4s / 0.8s 退避）→ 仍失败则切内置选项并给「重试」按钮，
 * 保证任何网络状况下向导都能走完。
 */
async function loadOptions() {
  loading.value = true
  error.value = ''
  // 后端刚启动需要几秒预热，退避间隔逐次拉长，总共给到约 4 秒机会
  const backoff = [600, 1200, 2000]
  for (let attempt = 0; attempt <= backoff.length; attempt++) {
    try {
      const data = await fetchOptionsOnce()
      options.value = { ...FALLBACK, ...data }
      degraded.value = false
      loading.value = false
      return
    } catch (e) {
      if (attempt < backoff.length) await new Promise(r => setTimeout(r, backoff[attempt]))
    }
  }
  options.value = { ...FALLBACK }
  degraded.value = true
  error.value = '后端暂时连不上，已改用内置选项；城市与歌手仍可直接输入。'
  loading.value = false
}

onMounted(() => { loadOptions() })
onBeforeUnmount(() => {
  clearAdvance()   // 组件卸载时兜底清理定时器
})

function toggleSkip(key) { skipped[key] = !skipped[key] }

// 每一题的「不限 XX」：明确表示这一项不参与筛选，等同于跳过并自动进下一题。
// 与底部「跳过本题」的区别只是入口更显眼、语义更直白；结果完全一致。
function pickUnlimited(key) {
  skipped[key] = true
  if (key === 'budget') budget.value = null
  else if (key === 'cities') { cities.value = []; cityQuery.value = '' }
  else if (key === 'time') timeWindow.value = null
  else if (key === 'artists') artists.value = []
  else if (key === 'styles') styles.value = []
  else if (key === 'song') { songQuery.value = ''; songResult.value = null; clearTimeout(songTimer) }
  goNext()
}
// 单选：选中后进下一题；再点一次取消选中则不前进
function pickBudget(b) {
  const cancel = budget.value?.key === b.key
  budget.value = cancel ? null : b
  cancel ? clearAdvance() : scheduleAdvance(420)
}
function pickTime(w) {
  const cancel = timeWindow.value?.key === w.key
  timeWindow.value = cancel ? null : w
  cancel ? clearAdvance() : scheduleAdvance(420)
}

function toggleCity(name) {
  const n = String(name).trim()
  if (!n) return
  if (cities.value.includes(n)) {
    cities.value = cities.value.filter(x => x !== n)
    clearAdvance() // 取消选中不前进
  } else if (cities.value.length < 4) {
    cities.value.push(n)
    // 选满 4 个立即进；否则停 1 秒，还想多选就继续点（计时会重置）
    if (cities.value.length >= 4) goNext()
    else scheduleAdvance(1000)
  } else {
    showToast('最多选 4 个城市哦')
  }
}
// 输入框回车 / 点联想 / 点热门标签：都走 toggleCity 的多选与自动前进逻辑，
// 之后再清空输入框，方便接着输入下一个城市。
function addCity() {
  const n = cityQuery.value.trim()
  if (!n) return
  // 输入框里若有同名真实城市（大小写/带"市"），优先用真实城市名
  const real = (options.value.cities || []).find(c => c.name === n || c.name === n.replace(/市$/, ''))
  toggleCity(real ? real.name : n)
  cityQuery.value = ''
}
function pickCity(name) { toggleCity(name); cityQuery.value = '' }

function toggleArtist(name) {
  const n = String(name).trim()
  if (!n) return
  if (artists.value.includes(n)) {
    artists.value = artists.value.filter(x => x !== n)
    clearAdvance() // 取消选中不前进
  } else if (artists.value.length < 4) {
    artists.value.push(n)
    if (artists.value.length >= 4) goNext()
    else scheduleAdvance(1000)
  } else {
    showToast('最多选 4 位歌手哦')
  }
  artistQuery.value = ''
}
function addArtist() { toggleArtist(artistQuery.value) }

function toggleStyle(name) {
  if (styles.value.includes(name)) {
    styles.value = styles.value.filter(x => x !== name)
    clearAdvance() // 取消选中不前进
  } else {
    styles.value.push(name)
    scheduleAdvance(1000) // 风格不限数量，停 1 秒后自动进（最后一题则提交）
  }
}

// 输入歌名后防抖调用后端：本地歌名知识表 → 曲风 / 相近歌手 / 同类真实演出
let songTimer = null
watch(songQuery, (q) => {
  clearTimeout(songTimer)
  if (!q.trim()) { songResult.value = null; songLoading.value = false; clearAdvance(); return }
  // 打字过程只做识别、不自动提交，避免边输边跳；明确点「找同类」才走 confirmMatch
  songTimer = setTimeout(() => runMatch(), 400)
})
async function runMatch(autoSubmit = false) {
  const q = songQuery.value.trim()
  if (!q) { songResult.value = null; return }
  songLoading.value = true
  try {
    songResult.value = await matchSong(q, 8)
    // 最后一题：识别成功后延迟提交，留时间让用户看到匹配结果
    if (autoSubmit && songResult.value) scheduleAdvance(1500)
  } catch (e) {
    songResult.value = null
  } finally {
    songLoading.value = false
  }
}
// 用户明确点「找同类」/回车 → 识别后自动提交
function confirmMatch() { runMatch(true) }
function pickSong(name) {
  songQuery.value = name
  clearTimeout(songTimer)
  runMatch(true)
}

// 组装后端约定的偏好 JSON：每项都带 skipped，未选项自动视为跳过
function buildPref() {
  const b = budget.value
  const t = timeWindow.value
  const r = songResult.value
  const q = songQuery.value.trim()
  return {
    budget: {
      skipped: skipped.budget || !b,
      ...(b ? { min: b.min, max: b.max, label: b.label } : {}),
    },
    cities: { skipped: skipped.cities || !cities.value.length, values: [...cities.value] },
    time: {
      skipped: skipped.time || !t || t.key === 'any',
      window: t?.key || 'any', label: t?.label || '',
    },
    artists: { skipped: skipped.artists || !artists.value.length, values: [...artists.value] },
    styles: { skipped: skipped.styles || !styles.value.length, values: [...styles.value] },
    song: {
      skipped: skipped.song || !q || !r || (!r.matched && !r.concerts?.length),
      query: q,
      song: r?.song || q,
      styles: r?.styles || [],
      related_artists: r?.related_artists || [],
      concert_ids: (r?.concerts || []).map(c => c.concert_id),
    },
  }
}

function isAllSkipped(pref) {
  return Object.values(pref).every(v => v.skipped)
}

async function persist(pref, isSkipAll) {
  submitting.value = true
  error.value = ''
  try {
    const res = await savePreferences(store.userId, pref)
    applyPref(pref, res.summary || '')
    showToast(isSkipAll ? '已跳过，按你的历史口味推荐' : '偏好已生效，正在重新推荐～')
  } catch (e) {
    // 后端暂不可用时不卡住用户：关掉弹窗，照常展示原有协同过滤推荐
    applyPref(null, '')
    showToast('偏好暂时没保存上，先看原有推荐吧')
  } finally {
    submitting.value = false
  }
}

function submit() {
  clearAdvance()
  const pref = buildPref()
  if (isAllSkipped(pref)) return skipAll()
  persist(pref, false)
}
function skipAll() { clearAdvance(); persist({ skipped_all: true }, true) }

// 点 × / 点遮罩 = 「这次先不设置」：前端立即回到原始协同过滤推荐，
// 后端顺手清空上次偏好（异步，不阻塞关闭动作），下次登录仍会重新询问。
async function dismiss() {
  clearAdvance()
  closeGuide() // 先让弹窗立刻消失，不等网络
  // 先把后端偏好清空，再通知首页刷新推荐，避免「刷新比清空先完成」的竞态
  try {
    if (store.userId) await savePreferences(store.userId, { skipped_all: true })
  } catch (e) { /* 后端不可用时前端仍回到原推荐 */ }
  applyPref(null, '')
}
</script>

<template>
  <div class="mask" @click.self="dismiss">
    <!-- 分题主题色：随当前题切换整套色板，切步即换肤 -->
    <div class="guide" :style="{ '--step-accent': theme.accent, '--step-soft': theme.soft, '--step-deep': theme.deep }">
      <header class="head">
        <div>
          <h2>这次想看什么样的演出？</h2>
          <p>共 6 项，选好会自动进入下一项；每项都可跳过，不选也能直接看推荐。</p>
        </div>
        <button class="close" aria-label="关闭" @click="dismiss">×</button>
      </header>

      <!-- 进度：第几项 + 已选/已跳过数量，让用户随时知道还有多远 -->
      <div class="bar">
        <span class="bar-text">
          第 <b>{{ step + 1 }}</b> / {{ STEPS.length }} 项 · 已选 {{ activeCount }} 项
          <template v-if="skippedCount"> · 已跳过 {{ skippedCount }}</template>
        </span>
        <div class="dots">
          <i v-for="(s, i) in STEPS" :key="s.key"
             :class="{ on: i === step, done: i < step, skip: skipped[s.key] }"></i>
        </div>
      </div>

      <p v-if="loading" class="loading">正在读取真实演出选项…</p>

      <div class="items" :key="step">
        <!-- 01 票价预算 -->
        <section v-show="step === 0" class="item" :class="{ off: skipped.budget }">
          <div class="item-head">
            <div class="label"><span class="num">01</span><b>票价预算</b><small>按真实最低票档筛选</small></div>
            <button v-if="skipped.budget" class="skip" @click="toggleSkip('budget')">重新选择</button>
          </div>
          <div v-if="!skipped.budget" class="body pills">
            <button v-for="b in options.budgets" :key="b.key" class="pill"
                    :class="{ on: budget && budget.key === b.key }" @click="pickBudget(b)">
              {{ b.label }}
            </button>
            <button class="pill unlimited" @click="pickUnlimited('budget')">不限预算</button>
          </div>
          <p v-else class="note">不限预算 · 各价位的演出都会参与推荐</p>
        </section>

        <!-- 02 演出城市 -->
        <section v-show="step === 1" class="item" :class="{ off: skipped.cities }">
          <div class="item-head">
            <div class="label"><span class="num">02</span><b>演出城市</b><small>可输入或点选热门城市，最多 4 个</small></div>
            <button v-if="skipped.cities" class="skip" @click="toggleSkip('cities')">重新选择</button>
          </div>
          <div v-if="!skipped.cities" class="body">
            <div v-if="cities.length" class="chips">
              <button v-for="c in cities" :key="c" class="chip on" @click="toggleCity(c)">{{ c }} ×</button>
            </div>
            <!-- 输入框：自由输入城市名，回车添加；联想来自真实城市列表 -->
            <div class="combo">
              <input v-model="cityQuery" placeholder="输入城市名，回车添加（如：厦门）"
                     @keydown.enter.prevent="addCity" />
              <button v-if="cityQuery.trim()" @click="addCity">添加</button>
            </div>
            <!-- 输入联想：只从库里真实有演出的城市里匹配 -->
            <div v-if="citySuggestions.length" class="suggest">
              <button v-for="c in citySuggestions" :key="c.name" @click="pickCity(c.name)">
                {{ c.name }}<small v-if="c.count != null">{{ c.count }}</small>
              </button>
            </div>
            <!-- 热门演唱会城市：来自接口真实在售演出 Top 8 -->
            <div v-else class="hot-cities">
              <span class="hot-label">热门演唱会城市</span>
              <button v-for="c in hotCities" :key="c.name" class="hot-chip"
                      :class="{ on: cities.includes(c.name) }" @click="pickCity(c.name)">
                {{ c.name }}<small v-if="c.count != null">{{ c.count }}</small>
              </button>
            </div>
            <button class="pill unlimited" @click="pickUnlimited('cities')">不限城市</button>
          </div>
          <p v-else class="note">不限城市 · 全国场次都会参与推荐</p>
        </section>

        <!-- 03 演出时间 -->
        <section v-show="step === 2" class="item" :class="{ off: skipped.time }">
          <div class="item-head">
            <div class="label"><span class="num">03</span><b>演出时间</b><small>按开演日期实时计算</small></div>
            <button v-if="skipped.time" class="skip" @click="toggleSkip('time')">重新选择</button>
          </div>
          <div v-if="!skipped.time" class="body pills">
            <button v-for="w in options.time_windows" :key="w.key" class="pill"
                    :class="{ on: timeWindow && timeWindow.key === w.key }" @click="pickTime(w)">
              {{ w.label }}
            </button>
          </div>
          <p v-else class="note">已跳过 · 所有未开演场次都会参与推荐</p>
        </section>

        <!-- 04 歌手 -->
        <section v-show="step === 3" class="item" :class="{ off: skipped.artists }">
          <div class="item-head">
            <div class="label"><span class="num">04</span><b>想看的歌手</b><small>可输入任意歌手名</small></div>
            <button v-if="skipped.artists" class="skip" @click="toggleSkip('artists')">重新选择</button>
          </div>
          <div v-if="!skipped.artists" class="body">
            <div v-if="artists.length" class="chips">
              <button v-for="a in artists" :key="a" class="chip on" @click="toggleArtist(a)">{{ a }} ×</button>
            </div>
            <div class="combo">
              <input v-model="artistQuery" placeholder="输入歌手名，回车添加" @keydown.enter.prevent="addArtist" />
              <button v-if="artistQuery.trim()" @click="addArtist">添加</button>
            </div>
            <div class="suggest">
              <button v-for="a in artistSuggestions" :key="a.name" @click="toggleArtist(a.name)">
                {{ a.name }}<small v-if="a.count != null">{{ a.count }}</small>
              </button>
            </div>
            <button class="pill unlimited" @click="pickUnlimited('artists')">不限歌手</button>
          </div>
          <p v-else class="note">不限歌手 · 不特别偏向某位歌手</p>
        </section>

        <!-- 05 音乐风格 -->
        <section v-show="step === 4" class="item" :class="{ off: skipped.styles }">
          <div class="item-head">
            <div class="label"><span class="num">05</span><b>喜欢的音乐风格</b><small>可多选</small></div>
            <button v-if="skipped.styles" class="skip" @click="toggleSkip('styles')">重新选择</button>
          </div>
          <div v-if="!skipped.styles" class="body pills styles">
            <button v-for="s in options.styles" :key="s.name" class="pill style"
                    :class="{ on: styles.includes(s.name) }" :title="s.desc" @click="toggleStyle(s.name)">
              {{ s.name }}<small v-if="s.count != null">{{ s.count }}</small>
            </button>
            <button class="pill unlimited" @click="pickUnlimited('styles')">不限风格</button>
          </div>
          <p v-else class="note">不限风格 · 各类风格都会出现</p>
        </section>

        <!-- 06 歌名找同类 -->
        <section v-show="step === 5" class="item" :class="{ off: skipped.song }">
          <div class="item-head">
            <div class="label"><span class="num">06</span><b>输入一首歌，找同类演出</b><small>歌名 → 曲风 → 相近歌手</small></div>
            <button v-if="skipped.song" class="skip" @click="toggleSkip('song')">重新选择</button>
          </div>
          <div v-if="!skipped.song" class="body">
            <div class="combo">
              <input v-model="songQuery" placeholder="例如：晴天 / 成都 / 海阔天空" @keydown.enter.prevent="confirmMatch" />
              <button @click="confirmMatch">找同类</button>
            </div>
            <div class="quick">
              <button v-for="s in options.hot_songs.slice(0, 8)" :key="s.song" @click="pickSong(s.song)">{{ s.song }}</button>
            </div>
            <button class="pill unlimited" @click="pickUnlimited('song')">不按歌名找</button>
            <p v-if="songLoading" class="hint">正在识别这首歌的曲风…</p>
            <div v-if="songResult && !songLoading" class="song-card">
              <p class="song-msg">{{ songResult.message }}</p>
              <p v-if="songResult.related_artists?.length" class="song-line">
                相近歌手：{{ songResult.related_artists.slice(0, 5).join(' / ') }}
              </p>
              <p v-if="songResult.concerts?.length" class="song-line dim">
                同类演出：{{ songResult.concerts.slice(0, 2).map(c => c.title.slice(0, 16)).join('、') }}…
              </p>
            </div>
          </div>
          <p v-else class="note">不按歌名找 · 直接用前面几项为你推荐</p>
        </section>
      </div>

      <p v-if="error" class="err">
        {{ error }}
        <button class="retry" :disabled="loading" @click="loadOptions">{{ loading ? '重试中…' : '重试' }}</button>
      </p>

      <footer>
        <button class="ghost skip-all" :disabled="submitting" @click="skipAll">跳过全部</button>
        <div class="actions">
          <button v-if="step > 0" class="ghost" :disabled="submitting" @click="prevStep">上一步</button>
          <button class="skip-one" :disabled="submitting" @click="skipStep">跳过本题</button>
          <button class="primary" :disabled="submitting" @click="isLast ? submit() : nextStep()">
            {{ submitting ? '正在应用…' : (isLast ? '用这些偏好推荐 →' : '下一步 →') }}
          </button>
        </div>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.mask {
  position: fixed; inset: 0; z-index: 200;
  background: rgba(20, 20, 28, 0.42);
  display: flex; align-items: center; justify-content: center;
  padding: 18px; backdrop-filter: blur(3px);
}
.guide {
  /* 三段式：头部、当前一项、底部操作栏。
     高度由内容撑开（不再让中段 flex:1 占满），避免只有几个胶囊时下半截全是空白 */
  display: flex; flex-direction: column;
  width: 100%; max-width: 660px; max-height: 88vh; overflow: hidden;
  background: #fff; border-radius: 16px; box-shadow: 0 24px 70px rgba(0, 0, 0, 0.22);
  padding: 18px 22px 14px;
}
.head {
  flex-shrink: 0;
  display: flex; align-items: flex-start; gap: 12px;
  border-bottom: 1px solid var(--card-border); padding-bottom: 10px;
}
/* 全局文字提对比：次要文字统一加深一档（--muted 偏浅），字号微增，解决"字不明显" */
.head h2 { margin: 0 0 5px; font-size: 18px; color: var(--text); }
.head p { margin: 0; font-size: 12.5px; color: #5f5f6b; line-height: 1.55; }
.close {
  margin-left: auto; border: none; background: #f3f3f6; color: #666;
  width: 30px; height: 30px; border-radius: 50%; font-size: 20px; line-height: 1; cursor: pointer;
}
.close:hover { background: var(--step-soft); color: var(--step-accent); }
.loading, .err { font-size: 13px; color: #5f5f6b; margin: 14px 0 0; }
.err { color: var(--step-accent); display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
/* 加载失败时的重试入口：小号文字按钮，不抢主按钮视觉 */
.retry {
  border: 1px solid var(--step-accent); background: #fff; color: var(--step-accent);
  border-radius: 999px; padding: 3px 10px; font-size: 12px; cursor: pointer;
}
.retry:hover:not(:disabled) { background: var(--step-accent); color: #fff; }
.retry:disabled { opacity: 0.6; cursor: not-allowed; }

/* 进度条：文字 + 6 个小段，已答/当前/跳过用不同颜色区分；当前段跟随主题色 */
.bar { flex-shrink: 0; display: flex; align-items: center; gap: 12px; padding: 9px 0 2px; }
.bar-text { font-size: 12.5px; color: #5f5f6b; white-space: nowrap; }
.bar-text b { color: var(--step-accent); font-size: 14px; }
.dots { margin-left: auto; display: flex; gap: 5px; }
.dots i { width: 20px; height: 4px; border-radius: 2px; background: #ececf1; transition: background 0.2s; }
.dots i.done { background: var(--step-accent); opacity: 0.45; }
.dots i.skip { background: #cccdd4; }
.dots i.on { background: var(--step-accent); }
.dots i.on.skip { background: #b9b9c4; }   /* 当前项恰好被跳过：灰，不误导成已答 */

/* 一次只显示一项，切步时整块重建以触发入场动画 */
.items {
  flex: 0 1 auto; overflow-y: auto; max-height: 52vh;
  padding: 6px 0 2px; min-height: 96px; animation: stepIn 0.22s ease;
}
@keyframes stepIn {
  from { opacity: 0; transform: translateX(16px); }
  to { opacity: 1; transform: none; }
}
.item { padding: 4px 0 2px; transition: opacity 0.2s; }
.item.off { opacity: 0.55; }
/* 题头色块：浅主题底 + 主题色左边线，打破纯白卡面的单调 */
.item-head {
  display: flex; align-items: center; gap: 10px;
  background: var(--step-soft); border-radius: 8px;
  padding: 8px 10px; border-left: 3px solid var(--step-accent);
}
.label { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.label .num {
  font-size: 11.5px; font-weight: 700; color: #fff; background: var(--step-accent);
  padding: 2px 6px; border-radius: 5px; letter-spacing: 1px;
}
.label b { font-size: 15px; color: var(--step-deep); }
.label small { font-size: 12px; color: var(--step-deep); opacity: 0.85; }
.skip {
  margin-left: auto; white-space: nowrap; flex-shrink: 0;
  border: 1px solid var(--card-border); background: #fff; color: #777;
  font-size: 12px; padding: 5px 11px; border-radius: 999px; cursor: pointer;
}
.skip:hover { border-color: var(--step-accent); color: var(--step-accent); }
.body { margin-top: 8px; }
.note { margin: 8px 0 0; font-size: 12.5px; color: #5f5f6b; }

/* 预算 / 时间 / 风格这类纯选项：等宽铺满整行，避免右侧留一大片空白。
   flex-basis 用 0 让五项严格均分；字号略收，保证「¥2000 以上」不换行。 */
.body.pills { display: flex; flex-wrap: wrap; gap: 8px; }
.body.pills .pill {
  flex: 1 1 0; min-width: 0; margin: 0; padding: 8px 6px;
  text-align: center; font-size: 12px; white-space: nowrap;
}
.body.pills.styles .pill { flex: 1 1 calc(25% - 6px); }

.pill {
  border: 1px solid var(--card-border); background: #fff; color: #444;
  font-size: 12.5px; padding: 7px 13px; border-radius: 999px;
  margin: 0 7px 7px 0; cursor: pointer; transition: 0.15s;
}
.pill:hover { border-color: var(--step-accent); color: var(--step-accent); }
.pill.on { background: var(--step-accent); border-color: var(--step-accent); color: #fff; font-weight: 600; }
.pill small, .suggest small { margin-left: 5px; opacity: 0.75; font-size: 10.5px; }
.pill.style small { margin-left: 4px; }
/* 「不限 XX」选项：用虚线边框与普通选项区分，选中即跳过该题 */
.pill.unlimited { border-style: dashed; color: #777; }
.pill.unlimited:hover { border-color: var(--step-accent); color: var(--step-accent); }

/* 热门演唱会城市：真实在售演出场次 Top 8，数字为在售场次数 */
.hot-cities { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 9px; }
.hot-label { font-size: 12px; color: #5f5f6b; margin-right: 2px; }
.hot-chip {
  border: 1px solid var(--card-border); background: #fff; color: #444;
  font-size: 12px; padding: 5px 10px; border-radius: 999px; cursor: pointer; transition: 0.15s;
}
.hot-chip:hover { border-color: var(--step-accent); color: var(--step-accent); }
.hot-chip.on { background: var(--step-accent); border-color: var(--step-accent); color: #fff; }
.hot-chip small { margin-left: 4px; opacity: 0.75; font-size: 10px; }

.chips { margin-bottom: 8px; }
.chip {
  border: 1px solid var(--step-accent); background: var(--step-soft); color: var(--step-deep);
  font-size: 12px; padding: 5px 10px; border-radius: 999px; margin: 0 6px 6px 0; cursor: pointer;
}
.combo { display: flex; gap: 8px; align-items: center; }
.combo input {
  flex: 1; min-width: 0; border: 1px solid var(--card-border); border-radius: 9px;
  padding: 9px 11px; font-size: 13px; outline: none; color: var(--text); background: #fafafb;
}
.combo input:focus { border-color: var(--step-accent); background: #fff; }
.combo button {
  border: none; background: var(--step-soft); color: var(--step-deep); font-weight: 600;
  font-size: 12.5px; padding: 9px 14px; border-radius: 9px; cursor: pointer; white-space: nowrap;
}
.suggest { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 9px; }
.suggest button, .quick button {
  border: 1px solid var(--card-border); background: #fff; color: #555;
  font-size: 12px; padding: 5px 10px; border-radius: 8px; cursor: pointer;
}
.suggest button:hover, .quick button:hover { border-color: var(--step-accent); color: var(--step-accent); }
.quick { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 9px; }
.quick button { font-size: 11.5px; color: #777; background: #fafafb; }
.hint { font-size: 12.5px; color: #5f5f6b; margin: 9px 0 0; }
.song-card {
  margin-top: 9px; background: var(--step-soft); border: 1px solid var(--step-accent);
  border-radius: 10px; padding: 10px 12px;
}
.song-msg { margin: 0 0 5px; font-size: 12.5px; color: var(--step-deep); line-height: 1.55; }
.song-line { margin: 3px 0 0; font-size: 11.5px; color: var(--step-deep); opacity: 0.85; }
.song-line.dim { opacity: 0.68; }

footer {
  flex-shrink: 0;
  display: flex; align-items: center; gap: 12px;
  padding-top: 10px; border-top: 1px solid var(--card-border); background: #fff;
}
.counter { font-size: 12.5px; color: #5f5f6b; white-space: nowrap; }
.actions { margin-left: auto; display: flex; gap: 8px; }
.actions button { cursor: pointer; font-size: 13px; border-radius: 999px; padding: 10px 16px; white-space: nowrap; }
.ghost { border: 1px solid var(--card-border); background: #fff; color: #666; }
.ghost:hover { color: var(--step-accent); border-color: var(--step-accent); }
/* 「跳过本题」比主按钮弱、又比「跳过全部」显眼：虚线边框区分它只作用于当前一项 */
.skip-one { border: 1px dashed #d5d5dd; background: #fff; color: #777; }
.skip-one:hover { border-color: var(--step-accent); color: var(--step-accent); }
.primary { border: none; background: var(--step-accent); color: #fff; font-weight: 700; }
.primary:hover { filter: brightness(0.92); }
button:disabled { opacity: 0.55; cursor: not-allowed; }

@media (max-width: 640px) {
  .guide { padding: 18px 16px 14px; max-height: 92vh; border-radius: 14px; }
  .head h2 { font-size: 17px; }
  footer { flex-direction: column; align-items: stretch; gap: 8px; }
  .counter { text-align: center; }
  .actions { margin-left: 0; }
  .actions button { flex: 1; padding: 10px 6px; font-size: 12px; }
  .skip-all { width: 100%; order: 2; }   /* 手机上把「跳过全部」放到最下面，避免误触 */
  .dots i { width: 14px; }
}
</style>
