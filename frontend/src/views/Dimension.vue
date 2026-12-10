<script setup>
/**
 * 推荐页（原「懂你推荐」）。
 *
 * 与首页的「为你推荐」合并为一个入口后的完整版：
 *   · 首页只放 5 张做预览，标题右侧「查看全部」进入这里；
 *   · 这里取 24 场，并启用与首页同一套能力 —— 偏好约束、推荐理由、
 *     多样性重排、探索项、曝光去重、不感兴趣即时补位。
 *
 * 之所以合并：原先导航里的「懂你推荐」和首页推荐区调的是同一个接口、
 * 同一套融合分，只是数量 12 vs 5，且关掉了理由与反馈，属于重复入口。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { store, openGuide } from '../store'
import { recommend } from '../api/client'
import ConcertCard from '../components/ConcertCard.vue'
import SectionBanner from '../components/SectionBanner.vue'

const router = useRouter()
const items = ref([])
const loading = ref(true)
const error = ref('')

// 负反馈补位需要知道「屏幕上已经有哪些」，直接取当前列表
const visibleIds = computed(() => items.value.map((x) => x.concert_id))

async function load() {
  if (!store.userId) { items.value = []; loading.value = false; return }
  loading.value = true
  error.value = ''
  try {
    // 与首页共用 home 场景：同一套三路融合召回 + 归因 + 多样性重排，
    // 只是这里一次给 24 场（首页只做 5 场预览），保证「查看更多」看到的是同一份推荐的延续。
    // apply_pref 叠加本次偏好；log_exposure 记录曝光，用于「看过却不点」的去重
    const r = await recommend({
      user_id: store.userId,
      scene: 'home',
      k: 24,
      apply_pref: true,
      log_exposure: true,
    })
    items.value = r.items || []
    store.prefSummary = r.pref_summary || ''
    store.prefRelaxed = r.pref_relaxed || ''
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}
onMounted(load)

function open(id) { router.push('/concert/' + id) }
// 收藏 / 评分 / 购票后重新取一批，让推荐跟着行为变化
function onActed() { load() }

// 不感兴趣：后端已挑好一条没出现过的演出，原地替换，用户不用刷新
function onDismiss(cid, replacement) {
  const i = items.value.findIndex((x) => x.concert_id === cid)
  if (i < 0) return
  if (replacement) items.value.splice(i, 1, replacement)
  else items.value.splice(i, 1)
}
</script>

<template>
  <div>
    <SectionBanner title="为你推荐">
      <template #meta>
        <div v-if="store.userId" class="head-right">
          <span v-if="items.length" class="count">共 {{ items.length }} 场</span>
          <button class="pref-btn" @click="openGuide()">调整偏好</button>
        </div>
      </template>
    </SectionBanner>

    <!-- 本次偏好的摘要 / 条件过严时的自动放宽提示 -->
    <div v-if="store.userId && (store.prefSummary || store.prefRelaxed)" class="pref-bar">
      <span v-if="store.prefSummary">本次偏好：<b>{{ store.prefSummary }}</b></span>
      <span v-if="store.prefRelaxed" class="relaxed">{{ store.prefRelaxed }}</span>
    </div>

    <div v-if="!store.userId" class="empty">
      <div class="emoji">💡</div>
      <p>登录后，我会根据你看过的演出，为你找到最对胃口的那一场。</p>
      <router-link to="/login" class="btn">去登录 / 体验</router-link>
    </div>

    <p v-else-if="error" class="err">{{ error }}</p>
    <p v-else-if="loading" class="loading">正在根据你的口味挑选…</p>

    <div v-else-if="items.length" class="card-grid">
      <ConcertCard
        v-for="it in items"
        :key="it.concert_id"
        :concert="it"
        :reason="it.reason"
        :dismissible="true"
        :visible-ids="visibleIds"
        @open="open"
        @acted="onActed"
        @dismiss="onDismiss"
      />
    </div>

    <div v-else class="empty">
      <div class="emoji">🎧</div>
      <p>还没有足够的观看记录，先去逛逛，我会越推越准。</p>
      <router-link to="/browse" class="btn">去看看演出</router-link>
    </div>
  </div>
</template>

<style scoped>
.head-right { margin-left: auto; display: flex; align-items: center; gap: 12px; }
.count { font-size: 12.5px; color: var(--muted); }
.pref-btn {
  border: 1px solid #ffd9e2; background: var(--brand-soft); color: var(--brand);
  font-size: 12px; font-weight: 600; padding: 6px 12px; border-radius: 999px; cursor: pointer;
  white-space: nowrap; transition: 0.15s;
}
.pref-btn:hover { background: var(--brand); border-color: var(--brand); color: #fff; }

.pref-bar {
  margin: -6px 0 14px; background: #fff8f9; border: 1px solid #ffe1e8; border-radius: 10px;
  padding: 9px 12px; font-size: 12px; color: #a03a55;
  display: flex; flex-wrap: wrap; gap: 6px 16px;
}
.pref-bar b { color: #c3244a; }
.pref-bar .relaxed { color: #a8791f; }

.empty {
  margin-top: 30px; text-align: center; padding: 40px 20px;
  background: var(--card-bg); border: 1px solid var(--card-border); border-radius: 18px;
}
.empty .emoji { font-size: 52px; }
.empty p { color: var(--muted); margin: 12px 0 18px; }
.err { color: var(--brand); margin-top: 12px; }
.loading { color: var(--muted); text-align: center; padding: 40px 0; }
</style>
