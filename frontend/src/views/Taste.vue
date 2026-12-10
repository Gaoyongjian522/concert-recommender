<script setup>
/**
 * 用户口味画像页（/taste）
 *
 * 目的：把协同过滤的「黑盒」讲清楚——用户能看到自己的口味标签、
 * 系统认为和他最像的几位观众、以及「一次点击是怎么带出一批相似演出的」。
 * 数据全部来自 /api/debug/taste，复用引擎已有的 explain() 归因口径，
 * 不另造一套算法，答辩时可直接对照首页推荐结果讲。
 */
import { ref, computed, onMounted } from 'vue'
import { store } from '../store'
import { getDebugTaste } from '../api/client'
import SectionBanner from '../components/SectionBanner.vue'

const data = ref(null)
const loading = ref(false)
const error = ref('')
const YEAR = new Date().getFullYear()   // 年度报告入口文案用，避免在模板里调全局 Date

async function load() {
  if (!store.userId) { data.value = null; return }
  loading.value = true
  error.value = ''
  try {
    data.value = await getDebugTaste(store.userId)
  } catch (e) {
    error.value = e.message || '画像加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)

const tags = computed(() => data.value?.tags || [])
const maxWeight = computed(() => Math.max(1, ...tags.value.map((t) => t.weight)))
function tagSize(w) { return 12 + Math.round((w / maxWeight.value) * 10) }
const neighbors = computed(() => data.value?.neighbors || [])
const timeline = computed(() => data.value?.timeline || [])
const TYPE_TEXT = { click: '看过', favorite: '收藏了', buy: '购票意向' }
</script>

<template>
  <div>
    <SectionBanner title="口味画像">
      <template #meta>
        <!-- 年度报告入口：年度维度比单品画像更适合截图分享 -->
        <router-link v-if="store.userId" class="annual-entry" to="/annual">
          我的 {{ YEAR }} 年度报告 →
        </router-link>
      </template>
    </SectionBanner>

    <div v-if="!store.userId" class="state">
      <p>登录后即可查看你的口味画像。</p>
      <router-link class="btn" to="/login">去登录</router-link>
    </div>

    <div v-else-if="loading && !data" class="state"><p class="loading">正在分析你的口味…</p></div>
    <div v-else-if="error" class="state"><p class="tip">{{ error }}</p></div>

    <div v-else-if="data" class="wrap">
      <!-- 内部工具（算法实验室）不在用户端暴露：这类工程术语与调参界面属于管理端 -->
      <div class="summary">
        你共有 <b>{{ data.n_interactions }}</b> 场有效交互，
        系统据此为你匹配了 <b>{{ neighbors.length }}</b> 位口味相近的观众。
      </div>

      <!-- 口味标签云：字号越大代表该标签在你历史里的加权分值越高 -->
      <section class="panel">
        <h2>口味标签</h2>
        <div v-if="tags.length" class="cloud">
          <span
            v-for="t in tags" :key="t.name"
            class="tag-item"
            :style="{ fontSize: tagSize(t.weight) + 'px' }"
          >{{ t.name }}<i>{{ t.weight }}</i></span>
        </div>
        <p v-else class="desc">还没有足够的交互，先去收藏几场演出吧。</p>
      </section>

      <!-- 近邻用户：UserCF 的「协同」证据 -->
      <section class="panel">
        <h2>与你口味相近的观众</h2>
        <div class="neighbors">
          <div v-for="(n, i) in neighbors" :key="n.user_id" class="neighbor">
            <div class="n-head">
              <span class="n-name">观众 #{{ n.user_id }}</span>
            </div>
            <div class="n-shared">共同看过 {{ n.n_shared }} 场<span v-if="n.shared.length"> · {{ n.shared.slice(0, 2).map((x) => x.title).join('、') }}</span></div>
          </div>
        </div>
      </section>

      <!-- 依据时间线：一次行为 → ItemCF 相似演出 -->
      <section class="panel">
        <h2>推荐依据时间线</h2>
        <div v-if="timeline.length" class="timeline">
          <div v-for="(t, i) in timeline" :key="i" class="tl-row">
            <span class="dot"></span>
            <div class="tl-body">
              <div class="tl-title">{{ TYPE_TEXT[t.type] || t.type }}《{{ t.title || '#' + t.concert_id }}》</div>
              <div class="tl-sub" v-if="t.triggered_titles.length">
                带出相似演出：{{ t.triggered_titles.join('、') }}
              </div>
            </div>
          </div>
        </div>
        <p v-else class="desc">暂无行为记录。</p>
      </section>
    </div>
  </div>
</template>

<style scoped>
.wrap { max-width: 980px; margin: 0 auto; padding: 22px 20px 60px; }
.state { max-width: 980px; margin: 0 auto; padding: 60px 20px; text-align: center; color: var(--muted); }
.btn { display: inline-block; margin-top: 12px; padding: 8px 20px; border-radius: 999px; background: var(--brand); color: #fff; }
.summary { background: #fff8f9; border: 1px solid #ffe1e8; border-radius: 12px; padding: 14px 18px; margin-bottom: 18px; font-size: 14px; color: #444; }
.summary b { color: var(--brand); }
.panel { background: #fff; border: 1px solid var(--card-border); border-radius: 14px; padding: 20px 22px; margin-bottom: 18px; }
.panel h2 { font-size: 17px; margin: 0 0 6px; }
.desc { color: var(--muted); font-size: 12px; margin: 0 0 16px; }
.cloud { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.tag-item { background: #fff2f5; color: var(--brand-dark); border: 1px solid #ffdfe7; border-radius: 999px; padding: 5px 12px; font-weight: 500; }
.tag-item i { font-style: normal; color: #c98; font-size: 11px; margin-left: 6px; }
.neighbors { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 12px; }
.neighbor { border: 1px solid #eeeef3; border-radius: 10px; padding: 12px 14px; }
.n-head { display: flex; justify-content: space-between; font-size: 13px; margin-bottom: 8px; }
.n-name { font-weight: 600; }
.n-shared { font-size: 11px; color: var(--muted); line-height: 1.5; }
.timeline { border-left: 2px solid #ffe1e8; margin-left: 6px; padding-left: 18px; }
.tl-row { position: relative; margin-bottom: 16px; }
.dot { position: absolute; left: -25px; top: 5px; width: 10px; height: 10px; border-radius: 50%; background: var(--brand); border: 2px solid #fff; }
.tl-title { font-size: 14px; color: #333; }
.tl-sub { font-size: 12px; color: var(--muted); margin-top: 4px; line-height: 1.5; }
.loading { color: var(--muted); }
.tip { color: var(--muted); }

/* 年度报告入口：页头右侧，描边按钮，不与主流程抢视觉 */
.annual-entry {
  margin-left: auto; font-size: 12.5px; font-weight: 600;
  color: var(--brand); border: 1px solid rgba(255, 45, 85, 0.35);
  border-radius: 999px; padding: 5px 12px; white-space: nowrap;
  transition: background 0.15s, color 0.15s;
}
.annual-entry:hover { background: var(--brand); color: #fff; border-color: var(--brand); }
@media (max-width: 700px) {
  .wrap { padding: 16px 12px 40px; }
}
</style>
