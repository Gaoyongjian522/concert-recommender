<script setup>
/**
 * 演出卡片：全站唯一的列表单元，首页 / 全部演出 / 热门 / 懂你推荐共用。
 *
 * 设计取向：一张卡只讲三件事 —— 是什么（海报+标题）、在哪天在哪（场馆+日期）、多少钱（真实票档）。
 * 其余信息（推荐理由、语义匹配度、协同占比）收进海报底部的悬停层，不占版面的同时不丢信息；
 * 收藏 / 评分降级为图标，只有「购票」是实心主按钮。
 */
import { computed, ref } from 'vue'
import { store, showToast } from '../store'
import { postBehavior, postRating } from '../api/client'
import { categoryMeta, posterFor, regionLabel } from '../theme'

const props = defineProps({
  concert: { type: Object, required: true },
  reason: { type: String, default: '' },
  rank: { type: Number, default: 0 },
  // 只有登录后的「为你推荐」卡片才显示负反馈入口；
  // visibleIds 供后端挑一条不在当前屏幕上的演出即时补位
  dismissible: { type: Boolean, default: false },
  visibleIds: { type: Array, default: () => [] },
})

// 只对外抛三个事件：open 打开详情、acted 行为后刷新、dismiss 负反馈替换
const emit = defineEmits(['open', 'acted', 'dismiss'])

const meta = computed(() => categoryMeta(props.concert.category))
const poster = computed(() => posterFor(props.concert))

// 图片加载失败（合成图还没来得及生成、或文件被清理）时退回品类氛围图，
// 保证卡片不会出现破图。
const posterBroken = ref(false)
const posterSrc = computed(() => (posterBroken.value ? meta.value.poster : poster.value))
const onPosterError = () => { if (!posterBroken.value) posterBroken.value = true }
const region = computed(() => regionLabel(props.concert.province, props.concert.city))

// ── 位置信息：城市必须在正面第一眼看到 ─────────────────────
// 同一轮巡演的海报完全一样，卡片之间唯一的差别就是「哪个城市、哪天」。
// 所以城市单独做成一个深色胶囊，场馆退居其后；城市缺失才退回省份全称。
const cityName = computed(() => (props.concert.city || '').trim())
const placeChip = computed(() => cityName.value || (props.concert.province || '').trim() || region.value)
// 场馆名里常自带城市前缀（"成都·五粮液体育中心"），和城市胶囊重复，去掉前缀
const venueText = computed(() => {
  let v = String(props.concert.venue || '').trim()
  if (!v) return ''
  const c = cityName.value
  if (c && v.startsWith(c)) {
    v = v.slice(c.length).replace(/^[·•\-—、,，\s]+/, '')
  }
  // 去掉前缀后若只剩空壳（本来就只写了城市），就不再重复展示
  return v === c ? '' : v
})

// 推荐接口返回 concert_id，列表/详情接口返回 id，两者兼容
const cid = computed(() => props.concert.concert_id || props.concert.id)

// ── 推荐卡「可解释性」前置 ──────────────────────────────────
// 原来归因只藏在悬停浮层里，用户不悬停就看不见，协同过滤的价值被埋没。
// 这里把「契合度 + 推荐理由 + 命中标签」搬到卡片正面常驻。
// 只有推荐接口返回的卡片才带 explain / reason / pref_hits / score；
// 其它页面（全部演出/热门/详情）走列表接口，没有这些字段，isRec 为 false，
// 卡片外观完全不变 —— 一处组件、两种形态，互不影响。
const isRec = computed(() => !!(
  props.concert.explain || props.reason || (props.concert.pref_hits || []).length
))
// 契合度：score 是 0~1 的融合相似度分，直接换算成百分制指示（非概率，仅表强弱）
const matchPct = computed(() => {
  const s = Number(props.concert.score)
  return s > 0 ? Math.min(99, Math.max(1, Math.round(s * 100))) : 0
})
// 命中标签：优先用户偏好命中（pref_hits，如"你选的城市"），
// 没有偏好时退回协同归因标签（explain.tags，如歌手/城市，即"相似依据"）。
const hitTags = computed(() => {
  const hits = props.concert.pref_hits || []
  if (hits.length) return hits.slice(0, 2).map(t => ({ text: t, kind: 'pref' }))
  const tags = props.concert.explain?.tags || []
  return tags.slice(0, 2).filter(Boolean).map(t => ({ text: t, kind: 'sim' }))
})

// 票价：只解析真实票档明细，取最低价。
// 拿不到明细就整行不显示 —— 宁可留白，也不写「¥580 起」这类凭空推测的数字。
const price = computed(() => {
  const raw = props.concert.price_tiers
  if (!raw) return ''
  try {
    const arr = JSON.parse(raw)
    const nums = arr.map((x) => Number(x.price)).filter((n) => n > 0)
    if (!nums.length) return ''
    return '¥' + Math.min(...nums) + ' 起'
  } catch (e) {
    return ''
  }
})

// 时间：2026-10-30 19:30:00 -> 10.30 周五
const dateText = computed(() => {
  const s = props.concert.start_time
  if (!s) return ''
  const d = new Date(String(s).replace(' ', 'T'))
  if (isNaN(d.getTime())) return ''
  const w = ['日', '一', '二', '三', '四', '五', '六'][d.getDay()]
  return `${d.getMonth() + 1}.${String(d.getDate()).padStart(2, '0')} 周${w}`
})

// 生命周期：预售（未到开售时间）/ 在售。已结束的由后端直接过滤，不会出现在列表里
const isPresale = computed(() => props.concert.sale_status === 'presale')
const saleText = computed(() => {
  const s = props.concert.sale_start_time
  if (!s) return '待定'
  const d = new Date(String(s).replace(' ', 'T'))
  if (isNaN(d.getTime())) return '待定'
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `${d.getMonth() + 1}/${d.getDate()} ${hh}:${mm} 开售`
})

// 同一轮巡演在多城开演时，列表里只展示这一场，角标告诉用户「还有别的城市」
const seriesBadge = computed(() => {
  const n = Number(props.concert.series_count) || 0
  if (n <= 1) return ''
  const cities = (props.concert.series_cities || []).length
  return cities > 1 ? `${cities} 城 ${n} 场` : `${n} 场`
})

const showStars = ref(false)
const myScore = ref(0)

// 收藏
async function fav() {
  if (!store.userId) { showToast('请先登录再收藏哦'); return }
  try {
    await postBehavior({ user_id: store.userId, concert_id: cid.value, behavior_type: 'favorite' })
    showToast('已加入收藏')
    emit('acted')
  } catch (e) {
    showToast('收藏失败了，稍后再试试')
  }
}

// 评分
async function doRate(score) {
  if (!store.userId) { showToast('请先登录再评分哦'); return }
  try {
    await postRating({ user_id: store.userId, concert_id: cid.value, score })
    myScore.value = score
    showStars.value = false
    showToast(`已打 ${score} 分`)
    emit('acted')
  } catch (e) {
    showToast('评分失败了，稍后再试试')
  }
}

// 负反馈：写入 dislike 行为，后端会排除该演出并压低其相似邻居的分数，
// 同时返回一条「屏幕上没出现过」的新推荐，前端无需刷新即可替换这张卡片。
async function dislike() {
  if (!store.userId) { showToast('请先登录哦'); return }
  try {
    const res = await postBehavior({
      user_id: store.userId,
      concert_id: cid.value,
      behavior_type: 'dislike',
      visible_ids: props.visibleIds,
    })
    showToast('已记录，会少推这类演出')
    emit('dismiss', cid.value, res.replacement || null)
  } catch (e) {
    showToast('操作失败了，稍后再试试')
  }
}

// 购票：记录意向 + 跳转票务平台
async function openTicket() {
  if (store.userId) {
    try {
      await postBehavior({ user_id: store.userId, concert_id: cid.value, behavior_type: 'buy' })
      emit('acted')
    } catch (e) { /* 行为记录失败不影响跳转 */ }
  }
  const url = props.concert.ticket_url
  if (url) {
    window.open(url, '_blank', 'noopener')
    showToast('已为你打开购票页')
  } else {
    showToast('这场演出暂未提供购票链接')
  }
}
</script>

<template>
  <div class="card" v-ripple @click="emit('open', cid)">
    <!-- 竖版海报（3:4） -->
    <div class="poster">
      <img class="photo" :src="posterSrc" :alt="concert.title" loading="lazy" @error="onPosterError" />

      <!-- 角标：热度排名 / 契合度环 / 预售，放进同一容器自动横向排列不重叠 -->
      <div class="badges">
        <span v-if="rank" class="rank" :class="{ top: rank <= 3 }">{{ rank }}</span>
        <!-- 推荐卡专属：契合度环（融合分换算），常驻左上角，一眼看到推荐强度 -->
        <div v-if="isRec && matchPct" class="match-ring" :style="{ '--pct': matchPct + '%' }">
          <span>{{ matchPct }}<small>%</small></span>
        </div>
        <span v-if="isPresale" class="presale">预售</span>
      </div>

      <!-- 同轮巡演在多城开演：提示这张卡代表一整轮，点进去可换城市 -->
      <span v-if="seriesBadge" class="multi-stop">{{ seriesBadge }}</span>

      <!-- 不感兴趣：悬停才出现，避免常驻按钮诱导误点 -->
      <button v-if="dismissible" class="dislike" title="不感兴趣" @click.stop="dislike">×</button>
    </div>

    <div class="body">
      <div class="title">{{ concert.title }}</div>

      <!-- 推荐卡专属：常驻推荐理由 + 命中标签，把协同过滤的归因摆到前台 -->
      <template v-if="isRec">
        <p v-if="reason" class="why-line">{{ reason }}</p>
        <div v-if="hitTags.length" class="hit-tags">
          <span v-for="(t, i) in hitTags" :key="i" class="tag" :class="t.kind">
            {{ t.kind === 'pref' ? '✓' : '◆' }} {{ t.text }}
          </span>
        </div>
      </template>

      <!-- 位置与场次：城市胶囊最醒目，日期加粗紧随，价格靠右对齐 —— 一屏扫过去就能分辨 -->
      <div class="meta">
        <div class="place">
          <span v-if="placeChip" class="city">{{ placeChip }}</span>
          <span v-if="venueText" class="venue">{{ venueText }}</span>
        </div>
        <div class="facts">
          <span class="when">
            {{ dateText }}
            <template v-if="isPresale"> · {{ saleText }}</template>
          </span>
          <span class="price" v-if="price">{{ price }}</span>
        </div>
      </div>

      <div class="acts" @click.stop>
        <button class="ico-btn" :class="{ on: myScore }" title="收藏" @click="fav">
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M8 13.3C6.2 12 2 9 2 6.1A3.1 3.1 0 0 1 8 4.6 3.1 3.1 0 0 1 14 6.1C14 9 9.8 12 8 13.3Z"
                  fill="none" stroke="currentColor" stroke-width="1.35" stroke-linejoin="round" />
          </svg>
        </button>
        <button class="ico-btn" :class="{ on: myScore }" title="评分" @click="showStars = !showStars">
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M8 2.2 9.75 5.85 13.8 6.4 10.9 9.25 11.6 13.3 8 11.4 4.4 13.3 5.1 9.25 2.2 6.4 6.25 5.85Z"
                  fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" />
          </svg>
        </button>
        <button class="buy" @click="openTicket">{{ isPresale ? '预约' : '购票' }}</button>
      </div>

      <!-- 星级选择 -->
      <div v-if="showStars" class="stars" @click.stop>
        <button
          v-for="n in 5" :key="n"
          class="star" :class="{ on: n <= myScore }"
          @click="doRate(n)"
        >★</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.card {
  background: #fff;
  border: 1px solid var(--card-border);
  border-radius: 10px;
  overflow: hidden;
  cursor: pointer;
  transition: transform 0.18s, box-shadow 0.18s, border-color 0.18s;
  height: 100%;
  display: flex; flex-direction: column;
}
.card:hover {
  transform: translateY(-2px);
  border-color: #dddde5;
  box-shadow: 0 8px 22px rgba(20, 20, 30, 0.07);
}

/* 竖版海报 */
.poster {
  position: relative;
  aspect-ratio: 3 / 4;
  background: #f2f2f5;
  overflow: hidden;
}
.poster .photo { width: 100%; height: 100%; object-fit: cover; display: block; }

.badges { position: absolute; top: 8px; left: 8px; z-index: 3; display: flex; gap: 5px; align-items: center; }
.badges .rank {
  width: 22px; height: 22px; display: flex; align-items: center; justify-content: center;
  border-radius: 50%; background: rgba(0, 0, 0, 0.55); color: #fff;
  font-weight: 700; font-size: 12px;
}
.badges .rank.top { background: #ff2d55; }
.badges .presale {
  background: #fff; color: #ff2d55; font-size: 10.5px; font-weight: 600;
  padding: 2px 6px; border-radius: 4px; letter-spacing: 0.5px;
}

/* 推荐卡专属：契合度环 —— 用圆锥渐变按融合分画出圆环，中心显示百分制数值 */
.badges .match-ring {
  width: 30px; height: 30px; border-radius: 50%;
  background: conic-gradient(#ff2d55 var(--pct), rgba(255, 255, 255, 0.45) 0);
  display: flex; align-items: center; justify-content: center;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.18);
}
.badges .match-ring > span {
  width: 24px; height: 24px; border-radius: 50%;
  background: rgba(18, 18, 24, 0.72); color: #fff;
  display: flex; align-items: center; justify-content: center;
  font-size: 11px; font-weight: 700; line-height: 1;
}
.badges .match-ring small { font-size: 7px; margin-left: 0.5px; opacity: 0.85; }

/* 巡演角标：压在海报右下角，悬停时让位给推荐理由层 */
.multi-stop {
  position: absolute; right: 8px; bottom: 8px; z-index: 3;
  padding: 3px 8px; border-radius: 999px;
  background: rgba(12, 12, 16, 0.62); color: #fff;
  font-size: 10.5px; font-weight: 600; letter-spacing: 0.3px;
  backdrop-filter: blur(4px);
  transition: opacity 0.18s;
}
.card:hover .multi-stop { opacity: 0; }

/* 不感兴趣：默认隐形，悬停淡入 */
.dislike {
  position: absolute; top: 7px; right: 7px; z-index: 4;
  width: 22px; height: 22px; border-radius: 50%; border: none;
  background: rgba(0, 0, 0, 0.5); color: #fff;
  font-size: 14px; line-height: 1; cursor: pointer;
  opacity: 0; transition: opacity 0.15s, background 0.15s;
}
.card:hover .dislike { opacity: 1; }
.dislike:hover { background: #ff2d55; }

.body { padding: 10px 12px 12px; display: flex; flex-direction: column; flex: 1; }

.title {
  font-weight: 600; font-size: 13.5px; line-height: 1.45; color: var(--text);
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden; min-height: 39px;
}

/* 推荐理由常驻行：淡粉底 + 左侧竖线，和悬停层的黑底白字区分开 */
.why-line {
  margin: 7px 0 0; padding: 6px 8px;
  background: #fff2f5; border-left: 2px solid #ff2d55; border-radius: 0 5px 5px 0;
  color: #a32449; font-size: 11px; line-height: 1.5;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
/* 命中标签：pref 为\"命中你的偏好\"（实心粉），sim 为\"相似依据\"（灰底） */
.hit-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }
.hit-tags .tag {
  font-size: 10px; line-height: 1.4; padding: 2px 6px; border-radius: 999px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%;
}
.hit-tags .tag.pref { background: #ff2d55; color: #fff; }
.hit-tags .tag.sim { background: #f2f2f6; color: #8a8a95; }

.meta { margin-top: 6px; display: flex; flex-direction: column; gap: 4px; }
.place { display: flex; align-items: center; gap: 6px; min-width: 0; }
/* 城市胶囊：深色实心，是卡片上颜色最重的信息块，扫视时先被看到 */
.city {
  flex: 0 0 auto;
  padding: 1px 7px; border-radius: 4px;
  background: #2b2b34; color: #fff;
  font-size: 10.5px; font-weight: 700; letter-spacing: 0.4px; line-height: 1.6;
}
.venue {
  color: #85858f; font-size: 11.5px; line-height: 1.5;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
/* 日期与价格同一行：左边日期加粗（第二眼信息），右边价格右对齐（决策信息） */
.facts { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.when {
  color: #3d3d47; font-size: 12px; font-weight: 600; line-height: 1.5;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.price { flex: 0 0 auto; color: var(--text); font-weight: 700; font-size: 13.5px; }

.acts { margin-top: auto; padding-top: 10px; display: flex; align-items: center; gap: 6px; }
.ico-btn {
  width: 30px; height: 30px; flex: 0 0 auto;
  display: flex; align-items: center; justify-content: center;
  border: none; background: none; color: #b4b4bf; cursor: pointer; border-radius: 7px;
  transition: color 0.15s, background 0.15s;
}
.ico-btn svg { width: 15px; height: 15px; }
.ico-btn:hover { color: var(--text); background: #f4f4f7; }
.ico-btn.on { color: #ff2d55; }

.buy {
  flex: 1; border: none; border-radius: 7px; cursor: pointer;
  background: var(--text); color: #fff;
  font-size: 12.5px; font-weight: 600; padding: 7px 10px;
  transition: background 0.15s;
}
.buy:hover { background: #ff2d55; }

.stars { margin-top: 8px; display: flex; gap: 3px; justify-content: center; }
.star {
  background: none; border: none; cursor: pointer; font-size: 17px; line-height: 1;
  color: #dcdce3; padding: 0 1px; transition: 0.12s;
}
.star:hover, .star.on { color: #ffb400; }
</style>
