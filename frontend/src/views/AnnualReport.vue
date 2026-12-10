<script setup>
/**
 * 年度听演报告（/annual）。
 *
 * 结构参考 Github-Annual-Review 的分屏式年报与网易云年度总结 H5 的竖向翻页：
 * 一屏一个主题、滚动吸附、数字滚动计数、进屏才播动画。
 * 没有引入 Swiper / ECharts —— 滚动用 CSS scroll-snap，圆环用 conic-gradient，
 * 分享图用原生 canvas 手绘，避免为一份报告把前端包体翻倍。
 *
 * 数据全部来自后端 /api/report/annual（真实行为统计），页面不做任何补全或估算。
 */
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { store, showToast } from '../store'
import { getAnnualReport } from '../api/client'

const router = useRouter()
const data = ref(null)
const loading = ref(true)
const err = ref('')
const screen = ref(0)          // 当前屏序号，右侧圆点用
const revealed = ref({})       // 哪几屏已播过动画
const stats = ref({ interactions: 0, concerts: 0, cities: 0, avg_rating: 0 })

const YEAR = computed(() => data.value?.year || new Date().getFullYear())

const SCREENS = 8

// 报告是满屏深色页：body 也铺一层底色，避免滚动容器之外（或滚动越界时）露出白边
const bodyBgBefore = document.body.style.background
document.body.style.background = '#0b0b0f'

onMounted(async () => {
  if (!store.userId) {
    // 不强行跳转登录页：先给一个明确说明，避免被弹回首页后不知道发生了什么
    loading.value = false
    return
  }
  try {
    data.value = await getAnnualReport(store.userId, new Date().getFullYear())
  } catch (e) {
    err.value = '报告加载失败，请稍后重试'
  } finally {
    loading.value = false
  }
  // 调试 / 演示用：/annual?sc=3 直接跳到第 4 屏，省得逐屏滚动
  const sc = Number(new URLSearchParams(location.search).get('sc') || 0)
  if (sc > 0 && data.value && !data.value.insufficient) {
    await nextTick()
    await new Promise(r => setTimeout(r, 80))
    jumpTo(sc)
    // 海报是 lazy 加载的，图片撑开后会重排一次，320ms 后再对齐一次才不会跑偏
    setTimeout(() => jumpTo(sc), 320)
  }
  window.addEventListener('keydown', onKey)
})

// 跳到第 n 屏：必须用 instant，容器上有 scroll-behavior:smooth，
// 直接改 scrollTop 会拍到动画中间帧，卡片还停在半透明状态
let jumping = false
function jumpTo(sc) {
  const box = document.querySelector('.report')
  if (!box) return
  const n = Math.min(SCREENS - 1, sc)
  jumping = true
  box.scrollTo({ top: n * box.clientHeight, behavior: 'instant' })
  screen.value = n
  if (!revealed.value[n]) revealed.value = { ...revealed.value, [n]: true }
  if (n === 1 && !revealed.value.counted) {
    revealed.value = { ...revealed.value, counted: true }
    countUp()
  }
  // scrollTo 会异步派发 scroll 事件，这期间不要被 onScroll 改回旧屏号
  requestAnimationFrame(() => { jumping = false })
}

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  // 还原 body 底色，别把深色带到别的页面
  document.body.style.background = bodyBgBefore
})

function onKey(e) {
  if (['ArrowDown', 'ArrowRight', 'PageDown', ' '].includes(e.key)) { e.preventDefault(); go(1) }
  if (['ArrowUp', 'ArrowLeft', 'PageUp'].includes(e.key)) { e.preventDefault(); go(-1) }
}

function go(dir) {
  const next = Math.min(SCREENS - 1, Math.max(0, screen.value + dir))
  document.getElementById('sc' + next)?.scrollIntoView({ behavior: 'smooth' })
}

// ---- 滚动到某屏时：记录进度 + 触发该屏的数字动画 ----
function onScroll(e) {
  if (jumping) return          // 程序化跳屏期间的 scroll 事件不算用户滚动
  const el = e.target
  const i = Math.round(el.scrollTop / el.clientHeight)
  screen.value = i
  if (!revealed.value[i]) {
    revealed.value = { ...revealed.value, [i]: true }
    if (i === 1 && !revealed.value.counted) {
      revealed.value = { ...revealed.value, counted: true }
      countUp()
    }
  }
}

// 数字滚动：从 0 跳到真实值，纯前端表现，不改变数值本身
function countUp() {
  const targets = {
    interactions: data.value?.summary?.interactions || 0,
    concerts: data.value?.summary?.concerts || 0,
    cities: data.value?.summary?.cities || 0,
    avg_rating: data.value?.summary?.avg_rating || 0,
  }
  const t0 = performance.now()
  const dur = 900
  function tick(t) {
    const p = Math.min(1, (t - t0) / dur)
    const ease = 1 - Math.pow(1 - p, 3)
    stats.value = {
      interactions: Math.round(targets.interactions * ease),
      concerts: Math.round(targets.concerts * ease),
      cities: Math.round(targets.cities * ease),
      avg_rating: +(targets.avg_rating * ease).toFixed(1),
    }
    if (p < 1) requestAnimationFrame(tick)
  }
  requestAnimationFrame(tick)
}

// ---- 曲风圆环：用 conic-gradient 拼色，不依赖图表库 ----
const STYLE_COLORS = ['#ff2d55', '#ff7a45', '#ffc53d', '#4ec9b0', '#5b8cff', '#b37feb']
const donut = computed(() => {
  let acc = 0
  const parts = []
  for (const [i, s] of (data.value?.styles || []).entries()) {
    const from = acc
    acc += s.pct
    parts.push(`${STYLE_COLORS[i % STYLE_COLORS.length]} ${from}% ${acc}%`)
  }
  if (acc < 100) parts.push(`rgba(255,255,255,0.08) ${acc}% 100%`)
  return `conic-gradient(${parts.join(',')})`
})

const maxMonth = computed(() => Math.max(1, ...(data.value?.months || []).map(m => m.count)))
const maxCity = computed(() => Math.max(1, ...(data.value?.top_cities || []).map(c => c.count)))
const unlocked = computed(() => (data.value?.badges || []).filter(b => b.unlocked))

// ---- 分享图：原生 canvas 手绘一张竖版长图，可直接保存发朋友圈 ----
const sharing = ref(false)
function saveShare() {
  const d = data.value
  if (!d) return
  sharing.value = true
  try {
    const W = 1080, H = 1500
    const cv = document.createElement('canvas')
    cv.width = W; cv.height = H
    const ctx = cv.getContext('2d')

    // 背景渐变
    const g = ctx.createLinearGradient(0, 0, W, H)
    g.addColorStop(0, '#12121a'); g.addColorStop(0.55, '#1a0f16'); g.addColorStop(1, '#0b0b0f')
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H)

    // 顶部光斑
    const rg = ctx.createRadialGradient(W * 0.8, 120, 20, W * 0.8, 120, 520)
    rg.addColorStop(0, 'rgba(255,45,85,0.35)'); rg.addColorStop(1, 'rgba(255,45,85,0)')
    ctx.fillStyle = rg; ctx.fillRect(0, 0, W, 620)

    const font = (size, weight = '700') =>
      `${weight} ${size}px "PingFang SC","Microsoft YaHei",system-ui,sans-serif`

    ctx.fillStyle = 'rgba(255,255,255,0.55)'
    ctx.font = font(34, '500')
    ctx.fillText(`${d.username} 的演出年鉴`, 80, 120)

    ctx.fillStyle = '#fff'
    ctx.font = font(150, '800')
    ctx.fillText(String(d.year), 74, 280)

    ctx.fillStyle = '#ff2d55'
    ctx.font = font(48)
    ctx.fillText(d.persona?.name || '年度观众', 80, 360)

    ctx.fillStyle = 'rgba(255,255,255,0.65)'
    ctx.font = font(32, '400')
    ctx.fillText(d.persona?.desc || '', 80, 412)

    // 三个核心数字
    const nums = [
      [d.summary.interactions, '次互动'],
      [d.summary.concerts, '场演出'],
      [d.summary.cities, '座城市'],
    ]
    nums.forEach(([n, label], i) => {
      const x = 80 + i * 320
      ctx.fillStyle = '#fff'; ctx.font = font(92, '800')
      ctx.fillText(String(n), x, 580)
      ctx.fillStyle = 'rgba(255,255,255,0.55)'; ctx.font = font(30, '400')
      ctx.fillText(label, x, 626)
    })

    // 曲风条
    let y = 720
    ctx.fillStyle = 'rgba(255,255,255,0.45)'; ctx.font = font(30, '500')
    ctx.fillText('年度曲风构成', 80, y)
    y += 30
    ;(d.styles || []).slice(0, 4).forEach((s, i) => {
      y += 62
      ctx.fillStyle = STYLE_COLORS[i % STYLE_COLORS.length]
      ctx.fillRect(80, y - 24, Math.max(8, (W - 300) * s.pct / 100), 14)
      ctx.fillStyle = 'rgba(255,255,255,0.85)'; ctx.font = font(28, '500')
      ctx.fillText(`${s.name} ${s.pct}%`, 80, y + 26)
      y += 22
    })

    // 最关注的演出
    y += 60
    ctx.fillStyle = 'rgba(255,255,255,0.45)'; ctx.font = font(30, '500')
    ctx.fillText('最关注的演出', 80, y)
    y += 20
    ;(d.top_concerts || []).slice(0, 3).forEach((c, i) => {
      y += 56
      ctx.fillStyle = 'rgba(255,255,255,0.92)'; ctx.font = font(30, '500')
      const t = c.title.length > 26 ? c.title.slice(0, 26) + '…' : c.title
      ctx.fillText(`${i + 1}. ${t}`, 80, y)
    })

    // 页脚
    ctx.fillStyle = 'rgba(255,255,255,0.35)'; ctx.font = font(26, '400')
    ctx.fillText('演票 · 基于协同过滤的演唱会推荐', 80, H - 60)

    const a = document.createElement('a')
    a.download = `演票-${d.year}年度报告.png`
    a.href = cv.toDataURL('image/png')
    a.click()
    showToast('图片已生成，看一下下载栏')
  } catch (e) {
    showToast('生成图片失败，可以截图保存')
  } finally {
    sharing.value = false
  }
}

// ---- 最关注的演出：横向卡片轮播 ----
const cur = ref(0)                                              // 当前居中的那张
const top5 = computed(() => (data.value?.top_concerts || []).slice(0, 5))

/**
 * 按「与当前卡的距离」算位移/缩放，形成 coverflow：
 * 当前卡居中不透明，相邻卡向两侧退开并缩小变暗，再远的直接透明隐藏。
 * 全部走 transform/opacity，交给合成层，不触发重排。
 */
function slideStyle(i) {
  const n = top5.value.length || 1
  // 环形取最短距离：最后一张的「下一张」是第一张，两侧始终有卡，不会一边空着。
  // 少于 5 张时不环，否则左右两侧会各叠两张，反而乱。
  let o = i - cur.value
  if (n >= 5) {
    if (o > n / 2) o -= n
    if (o < -n / 2) o += n
  }
  const a = Math.abs(o)
  return {
    transform: `translate(-50%, -50%) translateX(${o * 72}%) scale(${o === 0 ? 1 : 0.86})`,
    // 只露左右各一张：再远的藏掉，否则五张叠在一起太乱
    opacity: a > 1 ? 0 : 1,
    filter: o === 0 ? 'none' : 'brightness(0.7) saturate(0.85)',
    zIndex: 20 - a,
    pointerEvents: o === 0 ? 'auto' : 'none',
  }
}

function step(i) {
  const len = top5.value.length
  if (!len) return
  // 环形翻页：到最后一张再点下一张回到第一张
  cur.value = ((cur.value + i) % len + len) % len
}

// 触摸/鼠标横向拖动超过 40px 就翻一张。dragged 用来吃掉跟手的 click，
// 否则「拖完松手」会被当成「点了某张卡」直接跳走。
let dragX = null
let dragged = false
function dragStart(e) { dragX = e.clientX; dragged = false }
function dragEnd(e) {
  if (dragX === null) return
  const dx = (e.clientX ?? dragX) - dragX
  dragX = null
  if (Math.abs(dx) > 40) {
    dragged = true
    step(dx < 0 ? 1 : -1)
    setTimeout(() => { dragged = false }, 260)
  }
}
// 点两侧的卡 = 把它转到中间；点中间那张 = 进演出详情
function tapShow(c, i) {
  if (dragged) return
  if (i !== cur.value) { cur.value = i; return }
  openConcert(c.id)
}

// 无海报时按品类配色，保证同一品类视觉一致（而不是随机撞色）
const GEN_TONE = {
  演唱会: ['#3b0f22', '#ff2d55'],
  Livehouse: ['#22122f', '#b37feb'],
  音乐节: ['#0f2b26', '#4ec9b0'],
  话剧: ['#2b2008', '#ffc53d'],
  音乐剧: ['#101f38', '#5b8cff'],
  戏曲: ['#2e1508', '#ff7a45'],
  儿童剧: ['#0f2436', '#45b7d1'],
}
function genStyle(c) {
  const [deep, glow] = GEN_TONE[c.category] || ['#241624', '#ff5d7a']
  return {
    background:
      `radial-gradient(120% 80% at 78% 6%, ${glow}55 0%, transparent 60%),` +
      `radial-gradient(100% 60% at 10% 100%, ${glow}22 0%, transparent 55%),` +
      `linear-gradient(158deg, ${deep} 0%, #0b0b10 80%)`,
  }
}
// 封面主字：品类首字（演唱会→演、话剧→话），没有品类就退到标题首字
function genMark(c) {
  return (c.category || c.title || '演出').slice(0, 1) || '演'
}

function openConcert(id) { router.push('/concert/' + id) }
</script>

<template>
  <div v-if="loading" class="state">正在盘点你这一年的足迹…</div>
  <div v-else-if="err" class="state">{{ err }}</div>

  <div v-else-if="!store.userId" class="state">
    <p class="big">登录后查看你的年度报告</p>
    <p class="hint">报告基于你真实的浏览、收藏与购票记录生成。</p>
    <router-link class="cta" to="/login">去登录</router-link>
  </div>

  <div v-else-if="data && data.insufficient" class="state">
    <p class="big">还差一点点</p>
    <p>{{ data.message }}</p>
    <p class="hint">你今年只有 {{ data.have }} 次互动，报告需要至少 5 次才有意义。</p>
    <button class="cta" @click="router.push('/browse')">去看演出 →</button>
  </div>

  <div v-else-if="data" class="report" @scroll.passive="onScroll">
    <!-- 全屏页没有顶栏，留一个出口 -->
    <button class="back" @click="router.push('/taste')">← 返回口味画像</button>
    <!-- 顶部细进度条：翻到第几屏一目了然 -->
    <div class="progress"><i :style="{ width: ((screen + 1) / SCREENS * 100) + '%' }"></i></div>
    <!-- 0 封面 -->
    <section id="sc0" class="screen cover" :class="{ on: screen === 0 }"><div class="card">
      <p class="kicker">{{ data.username }} · 年度听演报告</p>
      <h1>{{ YEAR }}</h1>
      <p class="sub">这一年，你和现场的距离</p>
      <p class="tip">向下滚动 · 或用 ↑ ↓ 翻页</p>
    </div>
    </section>

    <!-- 1 总览 -->
    <section id="sc1" class="screen" :class="{ on: screen === 1 }"><div class="card">
      <p class="tiny">这一年你的足迹</p>
      <div class="stats">
        <div class="stat"><b>{{ stats.interactions }}</b><span>次互动</span></div>
        <div class="stat"><b>{{ stats.concerts }}</b><span>场演出</span></div>
        <div class="stat"><b>{{ stats.cities }}</b><span>座城市</span></div>
        <div class="stat"><b>{{ stats.avg_rating || '—' }}</b><span>平均评分</span></div>
      </div>
      <p class="note">
        收藏 {{ data.summary.favorites }} 场 · 购票意向 {{ data.summary.buys }} 场 · 评价 {{ data.summary.ratings }} 次
        <template v-if="data.first.date"> · 第一条足迹在 {{ data.first.date.slice(0, 10) }}</template>
      </p>
    </div>
    </section>

    <!-- 2 最关注的演出 -->
    <section id="sc2" class="screen" :class="{ on: screen === 2 }"><div class="card">
      <p class="tiny">年度最关注的演出</p>
      <!-- 横向卡片轮播：一次只把一张推到正中间，两侧是缩小变暗的邻居卡 -->
      <div v-if="top5.length" class="deck"
           @pointerdown="dragStart" @pointerup="dragEnd" @pointercancel="dragEnd"
           @pointerleave="dragEnd">
        <div v-for="(c, i) in top5" :key="c.id" class="slide"
             :class="{ cur: i === cur }" :style="slideStyle(i)"
             @click="tapShow(c, i)">
          <div class="art">
            <img v-if="c.poster_url" :src="c.poster_url" alt="" loading="lazy"
                 draggable="false" @error="c.poster_url = ''" />
            <!-- 没有海报的演出：用品类配色 + 品类大字画一张封面，比灰方块/裂图好看 -->
            <div v-else class="gen" :style="genStyle(c)">
              <span class="gen-cat">{{ c.category || '演出' }}</span>
              <b>{{ genMark(c) }}</b>
              <span class="gen-city">{{ c.city }}</span>
            </div>
            <span class="no">{{ String(i + 1).padStart(2, '0') }}</span>
          </div>
          <div class="cap">
            <b>{{ c.title }}</b>
            <span>{{ c.artist }} · {{ c.city }}</span>
          </div>
        </div>
      </div>
      <p v-else class="note">今年还没有关注过演出。</p>

      <div v-if="top5.length > 1" class="deck-ctl">
        <button class="arw" @click="step(-1)" aria-label="上一张">←</button>
        <div class="pips">
          <i v-for="(c, i) in top5" :key="c.id" :class="{ on: i === cur }" @click="cur = i"></i>
        </div>
        <button class="arw" @click="step(1)" aria-label="下一张">→</button>
      </div>
    </div>
    </section>

    <!-- 3 城市 -->
    <section id="sc3" class="screen" :class="{ on: screen === 3 }"><div class="card">
      <p class="tiny">你的演出地图</p>
      <ul class="cities">
        <li v-for="c in data.top_cities" :key="c.name">
          <div class="row"><b>{{ c.name }}</b><span>{{ c.count }} 次</span></div>
          <div class="bar"><i :style="{ width: (c.count / maxCity * 100) + '%' }"></i></div>
          <small v-if="c.venue">{{ c.venue }}</small>
        </li>
      </ul>
      <p class="note">
        全年跑了 {{ data.summary.cities }} 座城市<template v-if="data.top_venue.name">，去得最多的是 {{ data.top_venue.name }}（{{ data.top_venue.count }} 次）</template>
      </p>
    </div>
    </section>

    <!-- 4 曲风 -->
    <section id="sc4" class="screen" :class="{ on: screen === 4 }"><div class="card">
      <p class="tiny">你的曲风构成</p>
      <div class="donut-wrap">
        <div class="donut" :style="{ background: donut }"><span>{{ data.styles[0]?.pct || 0 }}%</span></div>
        <ul class="legend">
          <li v-for="(s, i) in data.styles" :key="s.name">
            <i :style="{ background: STYLE_COLORS[i % STYLE_COLORS.length] }"></i>
            <span>{{ s.name }}</span>
            <b>{{ s.pct }}%</b>
          </li>
        </ul>
      </div>
      <p class="note">主力曲风是「{{ data.styles[0]?.name || '多元' }}」，占了 {{ data.styles[0]?.pct || 0 }}%。</p>
    </div>
    </section>

    <!-- 5 月度 -->
    <section id="sc5" class="screen" :class="{ on: screen === 5 }"><div class="card">
      <p class="tiny">这一年，你什么时候最想去看现场</p>
      <div class="months">
        <div v-for="m in data.months" :key="m.month" class="mcol"
             :class="{ peak: m.month === data.peak_month.month && m.count > 0 }">
          <i :style="{ height: Math.max(3, m.count / maxMonth * 100) + '%' }"></i>
          <span>{{ m.month }}</span>
        </div>
      </div>
      <p class="note">
        <template v-if="data.peak_month.count">
          {{ data.peak_month.month }} 月最活跃，一共 {{ data.peak_month.count }} 次互动。
        </template>
      </p>
    </div>
    </section>

    <!-- 6 人格 -->
    <section id="sc6" class="screen persona" :class="{ on: screen === 6 }"><div class="card">
      <p class="tiny">你的年度音乐人格</p>
      <h2>{{ data.persona.name }}</h2>
      <p class="desc">{{ data.persona.desc }}</p>
      <p class="reason">{{ data.persona.reason }}</p>
      <div class="compare">
        <div><b>¥{{ data.compare.avg_price_you }}</b><span>你看的演出均价</span></div>
        <div><b>¥{{ data.compare.avg_price_site }}</b><span>全站在售均价</span></div>
      </div>
    </div>
    </section>

    <!-- 7 徽章 + 分享 -->
    <section id="sc7" class="screen last" :class="{ on: screen === 7 }"><div class="card">
      <p class="tiny">你解锁的 {{ unlocked.length }} 枚徽章</p>
      <ul class="badges">
        <li v-for="b in unlocked" :key="b.key"><b>{{ b.name }}</b><span>{{ b.desc }}</span></li>
      </ul>
      <div class="actions">
        <button class="cta" :disabled="sharing" @click="saveShare">{{ sharing ? '正在生成…' : '保存成图片' }}</button>
        <button class="ghost" @click="router.push('/browse')">去看看这些演出 →</button>
      </div>
    </div>
    </section>

    <!-- 右侧进度点 -->
    <nav class="dots">
      <button v-for="i in SCREENS" :key="i" :class="{ on: screen === i - 1 }"
              @click="document.getElementById('sc' + (i - 1))?.scrollIntoView({ behavior: 'smooth' })"
              :aria-label="'第 ' + i + ' 屏'"></button>
    </nav>
  </div>
</template>

<style scoped>
.state {
  min-height: 70vh; display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 10px; color: var(--muted); font-size: 14px;
}
.state .big { font-size: 22px; font-weight: 700; color: var(--text); margin: 0; }
.state .hint { font-size: 12.5px; }
.state .cta, .actions .cta {
  margin-top: 8px; border: none; cursor: pointer; border-radius: 999px;
  padding: 11px 22px; background: var(--brand); color: #fff; font-weight: 700; font-size: 14px;
  text-decoration: none; display: inline-block;
}

/* 整页舞台色：深酒红 → 暖黑，卡片是奶油白，像一本演出年鉴 */
.report {
  /* 卡片内的墨色梯度：正文 / 次要 / 更淡 / 分隔线，统一走变量，改一处就全站一致 */
  --ink: #201218;
  --ink-2: rgba(32, 18, 24, 0.62);
  --ink-3: rgba(32, 18, 24, 0.44);
  --line: rgba(32, 18, 24, 0.1);
  --brand: #e11d48;

  height: 100vh;
  overflow-y: auto; overflow-x: hidden; scroll-snap-type: y mandatory; scroll-behavior: smooth;
  background:
    radial-gradient(88% 62% at 80% -8%, rgba(255, 45, 85, 0.42) 0%, transparent 62%),
    radial-gradient(64% 52% at 8% 102%, rgba(255, 122, 69, 0.2) 0%, transparent 62%),
    linear-gradient(168deg, #400d1f 0%, #240a14 44%, #100408 100%);
  color: var(--ink); margin: 0;
  scrollbar-width: none;
}
.report::-webkit-scrollbar { display: none; }

/* 每屏 = 一个吸附页，内容装在一张悬浮卡片里；滑动时卡片从缩放/半透明归位 */
.screen {
  height: 100vh; scroll-snap-align: start;
  display: flex; align-items: center; justify-content: center;
  padding: 78px 20px 48px; position: relative;
  overflow: hidden;
}

.card {
  width: min(940px, 100%);
  /* 高度跟着内容走：内容少的屏卡片就矮一点，不会出现一大片空白 */
  min-height: min(380px, 100%);
  max-height: 100%;
  padding: clamp(28px, 3.4vw, 46px);
  border-radius: 26px;
  display: flex; flex-direction: column; justify-content: center;
  background: linear-gradient(158deg, #fffaf6 0%, #fdece5 56%, #fbe1da 100%);
  border: 1px solid rgba(255, 255, 255, 0.9);
  box-shadow: 0 34px 84px rgba(56, 3, 18, 0.46), 0 2px 0 rgba(255, 255, 255, 0.75) inset;
  overflow-y: auto; overflow-x: hidden;
  scrollbar-width: none;
  position: relative;
  opacity: 0.5; transform: scale(0.94) translateY(12px);
  transition: transform 0.55s cubic-bezier(0.22, 0.61, 0.36, 1), opacity 0.45s ease;
}
.card::-webkit-scrollbar { display: none; }
/* 卡片右上角一层暖光，避免内容集中在左半边时右侧显得空 */
.card::before {
  content: ''; position: absolute; inset: 0; border-radius: inherit; pointer-events: none;
  background: radial-gradient(46% 64% at 97% 2%, rgba(255, 122, 69, 0.18), transparent 68%);
}
.screen.on .card { opacity: 1; transform: none; }

/* 封面右侧的超大衬线水印，压住右半边的留白 */
.screen.cover .card::after {
  content: '演'; position: absolute; right: -6px; bottom: -58px;
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif;
  font-size: clamp(220px, 30vw, 340px); font-weight: 800; line-height: 1;
  color: rgba(225, 29, 72, 0.07); pointer-events: none;
}

/* 卡片归位时，内部的每一行依次上浮，而不是整块一起淡入 */
.screen.on .card > * { animation: rise 0.62s cubic-bezier(0.22, 0.61, 0.36, 1) both; }
.screen.on .card > *:nth-child(2) { animation-delay: 0.06s; }
.screen.on .card > *:nth-child(3) { animation-delay: 0.12s; }
.screen.on .card > *:nth-child(4) { animation-delay: 0.18s; }
.screen.on .card > *:nth-child(5) { animation-delay: 0.24s; }
@keyframes rise {
  from { opacity: 0; transform: translateY(14px); }
  to { opacity: 1; transform: none; }
}

/* 顶部细进度条：随当前屏推进 */
.progress {
  position: fixed; top: 0; left: 0; right: 0; height: 2px; z-index: 7;
  background: rgba(255, 255, 255, 0.14);
}
.progress i {
  display: block; height: 100%; background: linear-gradient(90deg, #ff7a45, #ffd166);
  transition: width 0.45s cubic-bezier(0.22, 0.61, 0.36, 1);
}

/* 返回入口：固定在左上角，不随屏滚动 */
.back {
  position: fixed; top: 18px; left: 20px; z-index: 6;
  border: 1px solid rgba(255,255,255,0.16); background: rgba(255,255,255,0.04);
  color: rgba(255,255,255,0.7); border-radius: 999px;
  padding: 7px 14px; font-size: 12.5px; cursor: pointer; backdrop-filter: blur(6px);
}
.back:hover { color: #fff; border-color: rgba(255,255,255,0.4); }

/* 小标：宋体 + 字距 + 一道短红线，像书页上的栏目名 */
.tiny {
  margin: 0 0 22px; font-size: 14.5px; letter-spacing: 3px; color: var(--ink-2);
  display: flex; align-items: center; gap: 10px;
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif;
}
.tiny::before {
  content: ''; width: 20px; height: 2px; border-radius: 2px; flex: 0 0 20px;
  background: linear-gradient(90deg, #e11d48, #ff7a45);
}

/* 封面 */
.screen.cover .card { align-items: flex-start; justify-content: center; min-height: min(480px, 100%); }
.cover .kicker {
  margin: 0 0 4px; font-size: 14.5px; color: var(--ink-2); letter-spacing: 3px;
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif;
}
/* 年份：衬线大字 + 酒红到琥珀的渐变填充，整页的视觉锚点 */
.cover h1 {
  margin: 0; font-size: clamp(92px, 17vw, 176px); line-height: 0.94; font-weight: 800;
  letter-spacing: -5px;
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif;
  background: linear-gradient(104deg, #8d0726 0%, #e11d48 38%, #ff6b3d 72%, #f0a020 100%);
  -webkit-background-clip: text; background-clip: text; color: transparent;
  padding-right: 6px;
}
.cover .sub {
  margin: 16px 0 0; font-size: clamp(16px, 2.2vw, 22px); color: var(--ink-2);
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif; letter-spacing: 1px;
}
.cover .tip {
  position: absolute; bottom: 24px; left: 50%; transform: translateX(-50%);
  font-size: 12px; color: var(--ink-3); letter-spacing: 1px;
  animation: float 1.8s ease-in-out infinite;
}
@keyframes float { 0%, 100% { transform: translate(-50%, 0); } 50% { transform: translate(-50%, 6px); } }
/* 入场动画统一点亮了每一行，但提示语要保持上下浮动，不能被覆盖 */
.screen.on .cover .tip { animation: float 1.8s ease-in-out 0.4s infinite; }

/* 数字：宋体大字号，像年鉴上的页码 */
.stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 20px; }
.stat b {
  display: block; font-size: clamp(54px, 7.6vw, 104px); font-weight: 800; line-height: 0.95;
  letter-spacing: -3px; color: var(--ink);
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif;
}
.stat span { display: block; margin-top: 12px; font-size: 14px; color: var(--ink-2); letter-spacing: 1px; }
.note { margin-top: 30px; font-size: 14px; color: var(--ink-3); line-height: 1.85; }

/* 演出卡片轮播 */
.deck { position: relative; height: min(440px, 56vh); margin: 2px 0 0; touch-action: pan-y; }
/* 卡片后面一团很淡的暖光，像展台上的射灯，让中间那张浮起来 */
.deck::before {
  content: ''; position: absolute; left: 12%; right: 12%; top: 6%; bottom: 10%;
  background: radial-gradient(58% 52% at 50% 50%, rgba(255, 108, 96, 0.22), transparent 72%);
  filter: blur(18px); pointer-events: none;
}
.slide {
  position: absolute; left: 50%; top: 50%;
  width: clamp(206px, 26vw, 262px);
  transition: transform 0.52s cubic-bezier(0.22, 0.61, 0.36, 1), opacity 0.4s ease;
  will-change: transform, opacity;
}
.slide.cur { cursor: pointer; }
.art {
  position: relative; aspect-ratio: 3 / 4; border-radius: 14px; overflow: hidden;
  background: #14141a; box-shadow: 0 18px 44px rgba(0,0,0,0.55);
  border: 1px solid rgba(255,255,255,0.08);
}
.art img { width: 100%; height: 100%; object-fit: cover; display: block; }
.slide.cur .art {
  border-color: rgba(255,255,255,0.22);
  box-shadow: 0 26px 64px rgba(255,45,85,0.20), 0 18px 44px rgba(0,0,0,0.62);
}
/* 邻居卡上的程序化大字压暗，避免抢主卡的视线 */
.slide:not(.cur) .gen b { opacity: 0.45; }

/* 程序化封面：品类配色 + 品类大字 */
.gen {
  width: 100%; height: 100%; padding: 14px;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 6px;
}
.gen-cat {
  position: absolute; top: 12px; left: 12px;
  font-size: 10.5px; letter-spacing: 1.5px; color: rgba(255,255,255,0.55);
}
.gen b {
  font-size: 52px; font-weight: 800; line-height: 1; letter-spacing: -2px;
  color: rgba(255,255,255,0.92); text-shadow: 0 8px 30px rgba(0,0,0,0.55);
}
.gen-city {
  position: absolute; bottom: 12px; left: 0; right: 0; text-align: center;
  font-size: 10.5px; color: rgba(255,255,255,0.5); letter-spacing: 2px;
}

.no {
  position: absolute; right: 8px; bottom: 8px;
  font-size: 10.5px; font-weight: 700; font-variant-numeric: tabular-nums;
  color: rgba(255,255,255,0.85); background: rgba(0,0,0,0.5);
  padding: 2px 6px; border-radius: 999px; backdrop-filter: blur(4px);
}
.cap { height: 80px; padding: 10px 2px 0; text-align: center; overflow: hidden; transition: opacity 0.3s ease, transform 0.3s ease; }
/* 只有居中的那张显示标题：相邻卡也显示的话，两张卡的文字会叠在一起 */
.slide:not(.cur) .cap { opacity: 0; transform: translateY(6px); }
.cap b {
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  font-size: 15.5px; font-weight: 700; line-height: 1.42; overflow: hidden;
  color: var(--ink); letter-spacing: 0.3px;
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif;
}
.cap span {
  display: block; margin-top: 5px; font-size: 12px; color: var(--ink-3);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}

/* 左右箭头 + 圆点 */
.deck-ctl { display: flex; align-items: center; justify-content: center; gap: 16px; margin-top: 4px; }
.deck-ctl .arw {
  width: 32px; height: 32px; border-radius: 50%; cursor: pointer;
  border: 1px solid rgba(32, 18, 24, 0.16); background: rgba(32, 18, 24, 0.04);
  color: rgba(32, 18, 24, 0.72); font-size: 13px; line-height: 1;
  transition: background 0.2s, color 0.2s;
}
.deck-ctl .arw:hover:not(:disabled) { background: #201218; border-color: #201218; color: #fff; }
.deck-ctl .arw:disabled { opacity: 0.3; cursor: default; }
.pips { display: flex; align-items: center; gap: 7px; }
.pips i {
  width: 6px; height: 6px; border-radius: 50%; background: rgba(32, 18, 24, 0.2);
  cursor: pointer; transition: all 0.3s;
}
.pips i.on { width: 20px; border-radius: 3px; background: var(--brand); }

/* 城市 */
.cities { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 24px; }
.cities .row { display: flex; justify-content: space-between; font-size: 16px; margin-bottom: 9px; color: var(--ink); }
.cities .row span { color: var(--ink-2); }
.cities .bar { height: 7px; border-radius: 999px; background: rgba(32, 18, 24, 0.08); overflow: hidden; }
.cities .bar i { display: block; height: 100%; border-radius: 999px; background: linear-gradient(90deg, #e11d48, #ff7a45); }
.cities small { display: block; margin-top: 9px; font-size: 12.5px; color: var(--ink-3); }

/* 曲风圆环 */
.donut-wrap { display: flex; align-items: center; gap: clamp(20px, 5vw, 56px); flex-wrap: wrap; }
.donut {
  width: clamp(180px, 24vw, 250px); aspect-ratio: 1; border-radius: 50%;
  display: flex; align-items: center; justify-content: center; position: relative;
}
/* 中心镂空用卡片的奶油色，不能再用深色，否则像个洞 */
.donut::after {
  content: ''; position: absolute; inset: 26%; border-radius: 50%; background: #fdf0ea;
}
.donut span {
  position: relative; z-index: 1; font-size: 30px; font-weight: 800; color: var(--ink);
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif;
}
.legend { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 13px; min-width: 180px; }
.legend li { display: flex; align-items: center; gap: 10px; font-size: 14px; color: var(--ink); }
.legend i { width: 10px; height: 10px; border-radius: 3px; }
.legend b { margin-left: auto; font-variant-numeric: tabular-nums; }

/* 月份柱 */
.months { display: grid; grid-template-columns: repeat(12, 1fr); gap: 8px; align-items: end; height: 200px; }
.mcol { display: flex; flex-direction: column; justify-content: flex-end; align-items: center; height: 100%; gap: 8px; }
.mcol i { width: 100%; background: rgba(32, 18, 24, 0.13); border-radius: 3px 3px 0 0; transition: height 0.5s ease; }
.mcol.peak i { background: linear-gradient(180deg, #ff7a45, #e11d48); }
.mcol span { font-size: 10.5px; color: var(--ink-3); }

/* 人格 */
.persona h2 {
  margin: 0; font-size: clamp(46px, 8.4vw, 96px); font-weight: 800; letter-spacing: -3px; line-height: 1.04;
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif;
  color: var(--ink);
}
.persona .desc { margin: 20px 0 0; font-size: clamp(17px, 2.2vw, 22px); color: rgba(32, 18, 24, 0.74); line-height: 1.75; }
.persona .reason { margin: 12px 0 0; font-size: 14.5px; color: var(--ink-3); }
.compare { display: flex; gap: 56px; margin-top: 40px; }
.compare b {
  display: block; font-size: clamp(26px, 2.9vw, 38px); font-weight: 800; color: var(--ink);
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif;
}
.compare span { display: block; margin-top: 8px; font-size: 12.5px; color: var(--ink-3); letter-spacing: 0.5px; }

/* 徽章 */
.badges { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(172px, 1fr)); gap: 14px; }
.badges li { padding: 18px; border-radius: 12px; background: rgba(255, 255, 255, 0.62); border: 1px solid var(--line); }
.badges b {
  display: block; font-size: 16px; color: var(--ink);
  font-family: "Songti SC", "STSong", "SimSun", "Noto Serif SC", serif; letter-spacing: 1px;
}
.badges span { display: block; margin-top: 8px; font-size: 12px; color: var(--ink-3); line-height: 1.55; }
.actions { display: flex; gap: 12px; margin-top: 26px; flex-wrap: wrap; }
.actions .ghost {
  border: 1px solid rgba(32, 18, 24, 0.22); background: none; color: var(--ink);
  border-radius: 999px; padding: 11px 20px; font-size: 14px; cursor: pointer;
}
.actions .ghost:hover { background: rgba(32, 18, 24, 0.06); }
.actions .cta:disabled { opacity: 0.6; cursor: not-allowed; }

/* 进度点 */
.dots {
  position: fixed; right: 18px; top: 50%; transform: translateY(-50%);
  display: flex; flex-direction: column; gap: 8px; z-index: 5;
}
.dots button { width: 6px; height: 6px; border-radius: 50%; border: none; cursor: pointer; background: rgba(255, 255, 255, 0.28); padding: 0; }
.dots button.on { background: #ffd166; height: 16px; border-radius: 3px; }

@media (max-width: 720px) {
  .stats { grid-template-columns: repeat(2, 1fr); gap: 20px; }
  .screen { padding: 66px 14px 36px; }
  .card { min-height: min(360px, 100%); border-radius: 22px; padding: 22px 20px; }
  .dots { display: none; }
  .months { height: 150px; }
  .compare { gap: 28px; }
  .report { overflow-x: hidden; }
  /* 圆环 + 图例横排在窄屏放不下（160+20+180 > 可用宽度），改为上下堆叠 */
  .donut-wrap { flex-direction: column; align-items: flex-start; gap: 22px; }
  .legend { width: 100%; min-width: 0; }
  /* 手机上卡片更瘦、露出更多邻居，才看得出「可以左右滑」 */
  .deck { height: min(360px, 48vh); }
  .slide { width: clamp(140px, 42vw, 176px); }
  .gen b { font-size: 42px; }
  .cap { height: 74px; }
  /* 手机上把年份再撑大一点，封面才够气场 */
  .cover h1 { font-size: clamp(76px, 19vw, 120px); letter-spacing: -3px; }
  .tiny { font-size: 13.5px; letter-spacing: 2px; }
  /* 水印在大屏是构图，在小屏太大会被裁掉半个字，缩一号并往里收 */
  .screen.cover .card::after { font-size: 190px; right: -4px; bottom: -34px; }
}
</style>
