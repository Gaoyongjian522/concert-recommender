<script setup>
import { ref, onMounted, watch, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, showToast } from '../store'
import { getConcert, similar, postBehavior, postRating, createOrder } from '../api/client'
import { categoryMeta, posterFor, galleryFor, priceText, regionLabel, provinceLabel, cityLabel } from '../theme'
import ConcertCard from '../components/ConcertCard.vue'

const route = useRoute()
const router = useRouter()
const concert = ref(null)
const similars = ref([])
const error = ref('')
const rated = ref(false)
const showStars = ref(false)
const myScore = ref(0)

const meta = computed(() => (concert.value ? categoryMeta(concert.value.category) : null))
const poster = computed(() => (concert.value ? posterFor(concert.value) : ''))
const gallery = computed(() => (concert.value ? galleryFor(concert.value) : []))

// 生命周期三态：由后端按当前时间实时计算（presale 预售 / onsale 售票中 / ended 已结束）。
// 已结束的演出会从列表和推荐里下架，但用户从收藏或旧链接仍可能直接进到详情页，
// 这里要明确告知「已结束」并关闭购票入口，避免误导。
const saleState = computed(() => concert.value?.sale_status || 'onsale')
const isEnded = computed(() => saleState.value === 'ended')
const isPresale = computed(() => saleState.value === 'presale')
const statusText = computed(() => ({ presale: '预售中 · 待开售', onsale: '售票中', ended: '演出已结束' }[saleState.value] || '售票中'))
// 预售场次展示「哪天几点开售」，格式与列表卡片保持一致
const saleTimeText = computed(() => {
  const t = concert.value?.sale_start_time
  if (!t) return ''
  const d = new Date(t)
  if (isNaN(d)) return ''
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getMonth() + 1}/${d.getDate()} ${p(d.getHours())}:${p(d.getMinutes())} 开售`
})

const dateText = computed(() => {
  if (!concert.value) return ''
  const d = new Date(concert.value.start_time)
  if (isNaN(d)) return ''
  const week = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()]
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日 ${week}`
})

// 巡演场次：同一轮巡演在其他城市的落地场次（后端按系列归一后给出）。
// 首页/列表已经把同系列折叠成一张卡，用户点进来后在这里换城市，
// 这样「一个人本轮巡演的十来个城市」只在详情页展开一次，不占首页版面。
const seriesSessions = computed(() => concert.value?.series_sessions || [])

function mmdd(t) {
  const d = new Date(String(t).replace(' ', 'T'))
  if (isNaN(d.getTime())) return ''
  return `${d.getMonth() + 1}.${String(d.getDate()).padStart(2, '0')}`
}
function weekday(t) {
  const d = new Date(String(t).replace(' ', 'T'))
  if (isNaN(d.getTime())) return ''
  return '周' + ['日', '一', '二', '三', '四', '五', '六'][d.getDay()]
}
function goSession(s) {
  if (!concert.value || s.id === concert.value.id) return
  router.push('/concert/' + s.id)
}

// 场次明细：连开多天的演出（如「连唱三天」）把每天都列在这里，
// 避免按日期拆成多条重复演出。数据为 JSON 字符串，解析失败按「无明细」处理。
const sessions = computed(() => {
  const raw = concert.value && concert.value.sessions
  if (!raw) return []
  try {
    const v = JSON.parse(raw)
    return Array.isArray(v) ? v : []
  } catch (e) {
    return []
  }
})

// 全部票档的价格区间（用于顶部「票价」概览）
const tierRange = computed(() => {
  if (!tiers.value.length) return null
  const prices = tiers.value.map((x) => x.price || 0)
  return { min: Math.min(...prices), max: Math.max(...prices) }
})

// 票价档位：内场 / 看台分区定价明细
const tiers = computed(() => {
  const raw = concert.value && concert.value.price_tiers
  if (!raw) return []
  try {
    const v = JSON.parse(raw)
    return Array.isArray(v) ? v : []
  } catch (e) {
    return []
  }
})

// 按「区域」分组票价（内场 / 看台），便于分区展示并给出价格区间
const tierGroups = computed(() => {
  const map = {}
  for (const t of tiers.value) {
    const k = t.area || '其他'
    if (!map[k]) map[k] = []
    map[k].push(t)
  }
  return Object.keys(map).map((area) => {
    const list = map[area].slice().sort((a, b) => (b.price || 0) - (a.price || 0))
    const prices = list.map((x) => x.price || 0)
    return { area, list, min: Math.min(...prices), max: Math.max(...prices) }
  })
})

const artistBio = computed(() => {
  if (!concert.value) return ''
  const { artist, category, city } = concert.value
  const c = (category || '').includes('Livehouse') ? 'Livehouse' : (category || '').includes('音乐节') ? '音乐节' : '演唱会'
  return `${artist}是华语乐坛极具人气的音乐人，以细腻的现场感染力打动观众。本次${c}巡演${city}站将带来多首经典与新作，是一场值得专程前往的现场体验。`
})
// 完整地址：省份全称 + 城市全称，如「广东省广州市」「北京市」「新疆维吾尔自治区乌鲁木齐市」
const regionText = computed(() => {
  if (!concert.value) return ''
  return regionLabel(concert.value.province, concert.value.city)
})

const venueBio = computed(() => {
  if (!concert.value) return ''
  return `${concert.value.venue}位于${regionText.value}，是当地颇具代表性的演出场地，音响与舞美俱佳，观演体验一流。`
})

async function load() {
  error.value = ''
  rated.value = false
  myScore.value = 0
  const id = route.params.id
  try {
    concert.value = await getConcert(id)
  } catch (e) {
    // 详情本身加载失败才报错；不要把相似推荐的失败算进来
    error.value = e.message
    similars.value = []
    return
  }
  // 相似演出单独容错：即便这一块出问题，详情内容也要正常显示出来
  try {
    const r = await similar(id, store.userId || 0, 10)
    similars.value = r.items || []
  } catch (e) {
    similars.value = []
  }
}
onMounted(load)
watch(() => route.params.id, load)

function open(id) { router.push('/concert/' + id) }

// 收藏
async function fav() {
  if (!concert.value) return
  if (!store.userId) { showToast('请先登录再收藏哦'); return }
  try {
    await postBehavior({ user_id: store.userId, concert_id: concert.value.id, behavior_type: 'favorite' })
    showToast('已加入收藏 ♡')
  } catch (e) {
    showToast('收藏失败了，稍后再试试')
  }
}

// 评分：点「评分」展开星星，再点具体分数提交
async function doRate(score) {
  if (!concert.value) return
  if (!store.userId) { showToast('请先登录再评分哦'); return }
  try {
    await postRating({ user_id: store.userId, concert_id: concert.value.id, score })
    myScore.value = score
    rated.value = true
    showStars.value = false
    showToast(`已打 ${score} 分，推荐会越来越懂你`)
  } catch (e) {
    showToast('评分失败了，稍后再试试')
  }
}

// ---------------- 轻量交易：购票意向单 ----------------
// 点「立即购票」不再直接跳外部：先生成一张意向单（选票档/张数/联系人），
// 再打开官方购票页；用户付完款回到「我的订单」标记已购，需要退票时提交申请。
// 不做站内选座与支付 —— 本课题主线是推荐，交易链路只承担「决策落地」这一环。
const orderOpen = ref(false)
const orderTier = ref('')
const orderQty = ref(1)
const orderName = ref('')
const orderPhone = ref('')
const orderSubmitting = ref(false)

const orderTiers = computed(() => tiers.value.filter((t) => (t.price || 0) > 0))
const orderUnit = computed(() => {
  const hit = orderTiers.value.find((t) => t.zone === orderTier.value)
  return Number(hit?.price) || Number(orderTiers.value[0]?.price) || 0
})
const orderAmount = computed(() => (orderUnit.value * orderQty.value).toFixed(2))

function openOrder() {
  if (!concert.value) return
  if (!store.userId) { showToast('请先登录再下单'); return }
  orderTier.value = orderTiers.value[0]?.zone || ''
  orderQty.value = 1
  orderName.value = store.username || ''
  orderPhone.value = ''
  orderOpen.value = true
}

async function submitOrder() {
  if (orderSubmitting.value) return
  orderSubmitting.value = true
  try {
    await createOrder({
      user_id: store.userId,
      concert_id: concert.value.id,
      tier_zone: orderTier.value,
      quantity: orderQty.value,
      contact_name: orderName.value.trim(),
      contact_phone: orderPhone.value.trim(),
    })
    showToast('订单已生成，去官方完成支付后回来标记已购')
    const url = concert.value.ticket_url
    if (url) window.open(url, '_blank', 'noopener')
    orderOpen.value = false
    router.push('/orders')
  } catch (e) {
    showToast('下单失败：' + String(e.message || '').slice(0, 60))
  } finally {
    orderSubmitting.value = false
  }
}
</script>

<template>
  <div v-if="concert" class="detail">
    <button class="back" @click="router.back()">← 返回</button>

    <!-- 大图头图 -->
    <div class="hero">
      <img class="hero-img" :src="poster" :alt="concert.title" />
      <div class="hero-veil"></div>
      <div class="hero-info">
        <span class="h-tag">{{ concert.category }}</span>
        <h1>{{ concert.title }}</h1>
        <p>{{ concert.artist }} · {{ regionText }} · {{ concert.venue }}</p>
      </div>
    </div>

    <!-- 关键资讯条 -->
    <div class="facts">
      <div class="fact"><span class="f-k">📅 演出时间</span><span class="f-v">{{ dateText }}<em v-if="sessions.length > 1" class="f-em">起 · 共 {{ sessions.length }} 场</em></span></div>
      <div class="fact"><span class="f-k">🗺️ 省份</span><span class="f-v">{{ provinceLabel(concert.province) || '—' }}</span></div>
      <div class="fact"><span class="f-k">📍 城市</span><span class="f-v">{{ cityLabel(concert.city) }}</span></div>
      <div class="fact wide"><span class="f-k">🧭 演出地点</span><span class="f-v">{{ regionText }}</span></div>
      <div class="fact"><span class="f-k">🏟️ 场馆</span><span class="f-v">{{ concert.venue }}</span></div>
      <div class="fact"><span class="f-k">🎟️ 票价</span><span class="f-v">{{ tierRange ? '¥' + tierRange.min + ' - ¥' + tierRange.max : priceText(concert.price_tier) }}</span></div>
      <div class="fact"><span class="f-k">🏷️ 平台</span><span class="f-v">{{ concert.platform || '大麦网' }}</span></div>
      <div class="fact"><span class="f-k">⏱️ 时长</span><span class="f-v">{{ concert.duration || '以现场为准' }}</span></div>
      <div class="fact"><span class="f-k">🗣️ 语言</span><span class="f-v">{{ concert.language || '中文' }}</span></div>
      <div class="fact"><span class="f-k">🎫 状态</span><span class="f-v" :class="{ on: !isEnded, off: isEnded }">{{ statusText }}<em v-if="isPresale && saleTimeText" class="f-em"> · {{ saleTimeText }}</em></span></div>
    </div>

    <!-- 巡演场次：同一轮巡演的其它城市站点，点一下切到对应场次 -->
    <section v-if="seriesSessions.length > 1" class="block">
      <h3>🗺️ 选择场次 <span class="cnt">共 {{ seriesSessions.length }} 站</span></h3>
      <div class="stops">
        <button
          v-for="s in seriesSessions"
          :key="s.id"
          class="stop"
          :class="{ on: s.id === concert.id }"
          @click="goSession(s)"
        >
          <b>{{ s.city }}</b>
          <span>{{ mmdd(s.start_time) }} {{ weekday(s.start_time) }}</span>
        </button>
      </div>
      <p class="tip-line">同一轮巡演在不同城市各有一场，点击城市可切换查看该场的场馆、票价与购票链接。</p>
    </section>

    <!-- 场次明细：连开多天的演出（如 11/13-15 连唱三天） -->
    <section v-if="sessions.length" class="block">
      <h3>📅 演出场次 <span class="cnt">共 {{ sessions.length }} 场</span></h3>
      <div class="sessions">
        <div v-for="(s, i) in sessions" :key="i" class="sess" :class="{ first: i === 0 }">
          <span class="s-date">{{ s.date }}</span>
          <span class="s-week">{{ s.weekday }}</span>
          <span class="s-time">{{ s.time }}</span>
          <span v-if="s.note" class="s-note">{{ s.note }}</span>
        </div>
      </div>
      <p class="tip-line">同一场演出连开 {{ sessions.length }} 场，购票时在购票页选择你要去的场次。</p>
    </section>

    <!-- 票价档位：按内场 / 看台分区展示每类座位价格 -->
    <section v-if="tiers.length" class="block">
      <h3>🎟️ 票价档位 <span class="cnt">共 {{ tiers.length }} 档</span></h3>
      <div v-for="g in tierGroups" :key="g.area" class="tier-group">
        <div class="tg-head">
          <span class="tg-area">{{ g.area }}</span>
          <span class="tg-range">¥{{ g.min }} - ¥{{ g.max }}</span>
        </div>
        <div v-for="t in g.list" :key="t.zone" class="tier-row">
          <span class="t-zone">{{ t.zone }}</span>
          <span v-if="t.note" class="t-note">{{ t.note }}</span>
          <span class="t-price">¥{{ t.price }}</span>
        </div>
      </div>
      <p class="tip-line">票价与票档以官方售票平台实时页面为准。</p>
    </section>

    <!-- 图集 -->
    <div class="gallery">
      <img v-for="(g, i) in gallery" :key="i" :src="g" :alt="concert.title + ' 现场'" loading="lazy" />
    </div>

    <!-- 演出详情 -->
    <section class="block">
      <h3>📝 演出详情</h3>
      <p class="desc">{{ concert.description }}</p>
    </section>

    <section class="block">
      <h3>🎤 关于艺人</h3>
      <p class="desc">{{ artistBio }}</p>
    </section>

    <section class="block">
      <h3>🏟️ 关于场馆</h3>
      <p class="desc">{{ venueBio }}</p>
    </section>

    <section class="block">
      <h3>💡 温馨提示</h3>
      <ul class="tips">
        <li>本场为实名入场，请携带有效证件；电子票请提前截图保存。</li>
        <li>演出具体开演时间以现场公告为准，建议提前 60 分钟到场。</li>
        <li>1.2 米以下儿童谢绝入场，1.2 米以上凭票入场。</li>
        <li>场馆内禁止携带专业摄录设备与危险品，感谢配合。</li>
      </ul>
    </section>

    <!-- 操作 -->
    <div class="actions" @click.stop>
      <button v-if="isEnded" class="btn buy ended" disabled>演出已结束</button>
      <button v-else class="btn buy" v-ripple @click="openOrder">{{ isPresale ? '预约开售提醒 ♡' : '立即购票' }}</button>
      <button class="btn" v-ripple @click="fav">♡ 收藏</button>
      <button class="btn" v-ripple @click="showStars = !showStars">
        {{ myScore ? `已评 ${myScore}★` : '评分' }}
      </button>
    </div>

    <!-- 点击「评分」后展开的星级选择 -->
    <div v-if="showStars" class="stars" @click.stop>
      <span>这场演出值几星？</span>
      <button
        v-for="n in 5" :key="n"
        class="star" :class="{ on: n <= myScore }"
        @click="doRate(n)"
      >★</button>
    </div>

    <!-- 相似演出 -->
    <h3 class="sec">💞 相似演出 · 你可能也会喜欢</h3>
    <p class="hint">和这场风格相近的演出，挑一场加入心愿单吧。</p>
    <p v-if="error" class="err">{{ error }}</p>
    <div class="card-grid">
      <ConcertCard
        v-for="it in similars"
        :key="it.concert_id"
        :concert="it"
        :reason="it.reason"
        @open="open"
      />
    </div>

    <!-- 下单面板：选票档与张数 → 生成意向单 → 跳官方支付 -->
    <div v-if="orderOpen" class="order-mask" @click.self="orderOpen = false">
      <div class="order-panel">
        <header class="op-head">
          <h3>确认购票信息</h3>
          <button class="op-x" @click="orderOpen = false">×</button>
        </header>

        <p class="op-title">{{ concert.title }}</p>
        <p class="op-sub">{{ dateText }} · {{ concert.venue }}</p>

        <div class="op-field">
          <label>票档</label>
          <div class="op-tiers">
            <button v-for="t in orderTiers" :key="t.zone"
                    :class="{ on: orderTier === t.zone }" @click="orderTier = t.zone">
              {{ t.zone }} <small>¥{{ t.price }}</small>
            </button>
            <span v-if="!orderTiers.length" class="op-none">该场未公布票档，按官方页面价格购买</span>
          </div>
        </div>

        <div class="op-field">
          <label>张数</label>
          <div class="qty">
            <button @click="orderQty = Math.max(1, orderQty - 1)">−</button>
            <b>{{ orderQty }}</b>
            <button @click="orderQty = Math.min(6, orderQty + 1)">+</button>
            <span class="op-hint">单笔最多 6 张</span>
          </div>
        </div>

        <div class="op-field two">
          <div>
            <label>观演人</label>
            <input v-model="orderName" placeholder="姓名" />
          </div>
          <div>
            <label>手机号</label>
            <input v-model="orderPhone" placeholder="接收开演提醒" />
          </div>
        </div>

        <div class="op-total">
          <span>合计</span>
          <b>¥{{ orderAmount }}</b>
        </div>

        <p class="op-note">本站不收款。生成订单后会打开官方购票页，支付与出票均在官方平台完成。</p>

        <button class="op-submit" :disabled="orderSubmitting" @click="submitOrder">
          {{ orderSubmitting ? '正在生成…' : '生成订单并前往购票' }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.detail { padding-bottom: 30px; }
.back {
  border: 1px solid var(--card-border); background: #fff; color: #444;
  padding: 7px 14px; border-radius: 999px; cursor: pointer; margin-bottom: 14px; transition: 0.15s;
}
.back:hover { border-color: var(--brand); color: var(--brand); }

.hero { position: relative; border-radius: 20px; overflow: hidden; min-height: 260px; display: flex; align-items: flex-end; box-shadow: 0 12px 30px rgba(0, 0, 0, 0.12); }
.hero-img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
.hero-veil { position: absolute; inset: 0; background: linear-gradient(180deg, rgba(8, 5, 20, 0.1), rgba(8, 5, 20, 0.85)); }
.hero-info { position: relative; z-index: 2; padding: 26px; }
.hero-info h1 { margin: 8px 0 6px; font-size: 28px; color: #fff; text-shadow: 0 2px 12px rgba(0, 0, 0, 0.5); }
.hero-info p { margin: 0; color: rgba(255, 255, 255, 0.92); font-size: 15px; }
.h-tag { display: inline-block; background: rgba(0, 0, 0, 0.4); color: #fff; font-size: 12px; padding: 3px 12px; border-radius: 999px; }

.facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin: 18px 0; }
.fact { background: var(--card-bg); border: 1px solid var(--card-border); border-radius: 14px; padding: 12px 14px; display: flex; flex-direction: column; gap: 4px; }
.fact.wide { grid-column: 1 / -1; background: var(--brand-soft); }
.f-k { color: var(--muted); font-size: 12px; }
.f-v { color: var(--text); font-size: 15px; font-weight: 600; }
.f-v.on { color: #1e8e5a; }
.f-v.off { color: var(--text-3); }
.f-em { font-style: normal; color: var(--neon-pink); font-size: 12px; margin-left: 4px; }

/* 巡演场次：横向滚动的城市胶囊，当前场次高亮 */
.stops {
  display: flex; gap: 8px; overflow-x: auto; padding: 2px 0 8px;
  scrollbar-width: none; -ms-overflow-style: none;
}
.stops::-webkit-scrollbar { display: none; }
.stop {
  flex: 0 0 auto; min-width: 86px;
  display: flex; flex-direction: column; align-items: center; gap: 3px;
  background: var(--card-bg); border: 1px solid var(--card-border);
  border-radius: 12px; padding: 9px 14px; cursor: pointer;
  transition: border-color 0.15s, background 0.15s, transform 0.15s;
}
.stop b { font-size: 14px; font-weight: 650; color: var(--text); }
.stop span { font-size: 11.5px; color: var(--muted); }
.stop:hover { border-color: #d9d9e3; transform: translateY(-1px); }
.stop.on {
  background: var(--brand-soft); border-color: var(--brand);
}
.stop.on b { color: var(--brand); }
.stop.on span { color: var(--brand); }

/* 场次明细：连开多场时逐个列出 */
.block .cnt { font-size: 12px; color: var(--muted); font-weight: 400; margin-left: 6px; }
.sessions { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; }
.sess {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  background: var(--card-bg); border: 1px solid var(--card-border);
  border-radius: 12px; padding: 10px 12px;
}
.sess.first { border-color: var(--brand); background: var(--brand-soft); }
.s-date { color: var(--text); font-weight: 600; font-size: 14px; }
.s-week { color: var(--muted); font-size: 12px; }
.s-time { color: #b26a00; font-size: 13px; font-weight: 700; }
.s-note { font-size: 11px; color: var(--neon-pink); border: 1px solid currentColor; padding: 1px 7px; border-radius: 999px; }

/* 票价档位：按内场 / 看台分区展示每类座位价格 */
.tier-group { margin-bottom: 12px; border: 1px solid var(--card-border); border-radius: 12px; overflow: hidden; }
.tg-head { display: flex; justify-content: space-between; align-items: center; padding: 9px 14px; background: rgba(255,46,151,0.12); }
.tg-area { color: var(--text); font-weight: 700; font-size: 14px; }
.tg-range { color: var(--neon-pink); font-size: 13px; font-weight: 700; }
.tier-row { display: flex; align-items: center; gap: 10px; padding: 9px 14px; border-top: 1px solid var(--card-border); }
.t-zone { color: var(--text); font-size: 14px; min-width: 76px; font-weight: 600; }
.t-note { color: var(--muted); font-size: 12px; flex: 1; }
.t-price { color: var(--brand); font-weight: 700; font-size: 15px; margin-left: auto; }
.tip-line { margin: 8px 0 0; color: var(--muted); font-size: 12px; }

.gallery { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin: 6px 0 8px; }
.gallery img { width: 100%; height: 130px; object-fit: cover; border-radius: 12px; border: 1px solid var(--card-border); }

.block { margin-top: 22px; }
.block h3 { margin: 0 0 8px; font-size: 17px; }
.desc { margin: 0; line-height: 1.8; color: #444; font-size: 14px; }
.tips { margin: 0; padding-left: 18px; color: #444; font-size: 14px; line-height: 1.9; }

.actions { display: flex; gap: 12px; margin-top: 22px; flex-wrap: wrap; }
.btn {
  border: 1px solid #e6e6ec; background: #fff; color: #444;
  font-size: 14px; padding: 11px 22px; border-radius: 999px; cursor: pointer; transition: 0.15s;
}
.btn:hover { background: var(--brand-soft); border-color: var(--brand); color: var(--brand); }
.btn.buy { background: var(--brand); border: none; color: #fff; box-shadow: 0 6px 18px rgba(255, 45, 85, 0.3); font-weight: 700; }
/* 已结束的演出：购票按钮变为不可点的灰色态 */
.btn.buy.ended { background: var(--surface-2); color: var(--text-3); box-shadow: none; cursor: not-allowed; }

/* 星级评分 */
.stars { margin-top: 12px; display: flex; align-items: center; gap: 4px; color: var(--muted); font-size: 13px; }
.star { background: none; border: none; cursor: pointer; font-size: 22px; line-height: 1; color: #dcdce3; padding: 0 2px; transition: 0.12s; }
.star:hover { color: #ffd166; transform: scale(1.15); }
.star.on { color: #ffd166; }

.sec { margin: 30px 0 4px; font-size: 18px; }
.hint { color: var(--muted); font-size: 13px; margin: 0 0 6px; }
.err { color: var(--brand); }
.card-grid { margin-top: 8px; }
/* ---------------- 下单面板 ---------------- */
.order-mask {
  position: fixed; inset: 0; z-index: 300;
  background: rgba(20, 20, 28, 0.42);
  display: flex; align-items: center; justify-content: center; padding: 18px;
  backdrop-filter: blur(3px);
}
.order-panel {
  width: 100%; max-width: 460px; max-height: 90vh; overflow-y: auto;
  background: #fff; border-radius: 14px; padding: 20px 22px 18px;
  box-shadow: 0 24px 70px rgba(0, 0, 0, 0.22);
}
.op-head { display: flex; align-items: center; margin-bottom: 6px; }
.op-head h3 { margin: 0; font-size: 16px; font-weight: 650; }
.op-x {
  margin-left: auto; width: 26px; height: 26px; border: none; border-radius: 50%;
  background: #f3f3f6; color: #777; font-size: 17px; line-height: 1; cursor: pointer;
}
.op-x:hover { background: var(--brand-soft); color: var(--brand); }
.op-title { margin: 6px 0 2px; font-size: 14.5px; font-weight: 600; }
.op-sub { margin: 0 0 14px; font-size: 12px; color: var(--muted); }

.op-field { margin-bottom: 13px; }
.op-field > label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 6px; }
.op-tiers { display: flex; flex-wrap: wrap; gap: 6px; }
.op-tiers button {
  border: 1px solid var(--card-border); background: #fff; color: #4a4a55;
  font-size: 12.5px; padding: 6px 11px; border-radius: 7px; cursor: pointer;
}
.op-tiers button small { opacity: 0.65; margin-left: 3px; }
.op-tiers button.on { border-color: var(--text); color: var(--text); font-weight: 600; }
.op-none { font-size: 12px; color: var(--muted); }

.qty { display: flex; align-items: center; gap: 8px; }
.qty button {
  width: 28px; height: 28px; border: 1px solid var(--card-border); background: #fff;
  border-radius: 7px; cursor: pointer; font-size: 15px; line-height: 1;
}
.qty b { min-width: 24px; text-align: center; font-size: 14px; }
.op-hint { font-size: 11.5px; color: var(--muted); margin-left: 4px; }

.op-field.two { display: flex; gap: 10px; }
.op-field.two > div { flex: 1; }
.op-field input {
  width: 100%; border: 1px solid var(--card-border); border-radius: 8px;
  padding: 8px 10px; font-size: 13px; outline: none; color: var(--text);
}
.op-field input:focus { border-color: #c9c9d4; }

.op-total { display: flex; align-items: baseline; gap: 8px; padding: 10px 0 4px; border-top: 1px solid var(--card-border); }
.op-total span { font-size: 12px; color: var(--muted); }
.op-total b { font-size: 20px; font-weight: 700; }
.op-note { margin: 6px 0 14px; font-size: 11.5px; color: var(--muted); line-height: 1.55; }
.op-submit {
  width: 100%; border: none; background: var(--text); color: #fff;
  font-size: 13.5px; font-weight: 600; padding: 11px; border-radius: 9px; cursor: pointer;
  transition: background 0.15s;
}
.op-submit:hover { background: var(--brand); }
.op-submit:disabled { opacity: 0.6; cursor: not-allowed; }
</style>
