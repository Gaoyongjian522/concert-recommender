<script setup>
/**
 * 算法实验室（评估大屏）
 *
 * 作用：把推荐系统的「效果」用可量化的方式呈现出来，回答三个问题：
 *   1. 推荐准不准 —— Precision@K / Recall@K / NDCG@K
 *   2. 预测评分误差多大 —— RMSE / MAE
 *   3. 系统健不健康 —— 覆盖率 / 多样性 / 新颖性
 * 并给出 K 值曲线与 5 种算法的横向对比，以及融合权重的敏感性扫描。
 *
 * 评估协议：按时间留出（每位用户最近 30% 交互作测试集，其余作训练集），
 * 所有算法共用同一份划分，保证对比公平；演唱会推荐是强时序场景，
 * 用「过去预测未来」比随机留出更贴近线上行为。
 */
import { ref, computed, onMounted } from 'vue'
import { store } from '../store'
import {
  getEvaluation, getEvaluationAdvanced,
  getDebugOptions, getDebugRecall, getDebugSimilarity, getDebugNeighbors,
} from '../api/client'
import SectionBanner from '../components/SectionBanner.vue'

const data = ref(null)
const loading = ref(false)
const error = ref('')
const scanning = ref(false)

async function load(force = false) {
  loading.value = true
  error.value = ''
  try {
    data.value = await getEvaluation({ k: 10, users_limit: 80, force: force ? 1 : 0 })
  } catch (e) {
    error.value = e.message || '评估失败'
  } finally {
    loading.value = false
  }
}

// 附带权重敏感性扫描（耗时更久，按需触发）
async function loadWithScan() {
  scanning.value = true
  error.value = ''
  try {
    data.value = await getEvaluation({ k: 10, users_limit: 80, scan: 1, force: 1 })
  } catch (e) {
    error.value = e.message || '扫描失败'
  } finally {
    scanning.value = false
  }
}

// ==================== 交互式调试台（新增） ====================
// 所有开关与权重只作用于本次请求，绝不写回后端配置；
// 现场拖动即可看到三路召回与最终 Top-K 的变化，答辩可互动演示。
const lab = ref({
  mmr: true, ee: true, dedup: true, proxy: true,
  mmr_lambda: 0.85, ee_epsilon: 0.1,
  w_itemcf: 0.8, w_usercf: 0.1, w_content: 0.6,
})
const recall = ref(null)
const heat = ref(null)
const neigh = ref(null)
const labLoading = ref(false)
const labError = ref('')

// 补充实验：分群 / LOO / 负采样 / 显著性 / 消融，耗时较久，按需触发
const advanced = ref(null)
const advLoading = ref(false)
const advError = ref('')

const labParams = computed(() => ({
  user_id: store.userId, k: 6,
  mmr: lab.value.mmr ? 1 : 0,
  ee: lab.value.ee ? 1 : 0,
  dedup: lab.value.dedup ? 1 : 0,
  proxy: lab.value.proxy ? 1 : 0,
  mmr_lambda: lab.value.mmr_lambda,
  ee_epsilon: lab.value.ee_epsilon,
  w_itemcf: lab.value.w_itemcf,
  w_usercf: lab.value.w_usercf,
  w_content: lab.value.w_content,
}))

async function loadLab() {
  if (!store.userId) return
  labLoading.value = true
  labError.value = ''
  try {
    const [r, h, n] = await Promise.all([
      getDebugRecall(labParams.value),
      getDebugSimilarity(store.userId, 6),
      getDebugNeighbors(store.userId, 5),
    ])
    recall.value = r
    heat.value = h
    neigh.value = n
  } catch (e) {
    labError.value = e.message || '调试数据加载失败'
  } finally {
    labLoading.value = false
  }
}

async function loadAdvanced() {
  advLoading.value = true
  advError.value = ''
  try {
    advanced.value = await getEvaluationAdvanced({ k: 10, users_limit: 80 })
  } catch (e) {
    advError.value = e.message || '补充实验跑失败了'
  } finally {
    advLoading.value = false
  }
}

function resetLab() {
  lab.value = {
    mmr: true, ee: true, dedup: true, proxy: true,
    mmr_lambda: 0.85, ee_epsilon: 0.1,
    w_itemcf: 0.8, w_usercf: 0.1, w_content: 0.6,
  }
  loadLab()
}

// 热力图单元格底色：值越大越红，直观展示 ItemCF 共现相似度
function heatBg(v) {
  const a = Math.max(0, Math.min(1, Number(v) || 0))
  return { background: `rgba(255, 65, 95, ${(a * 0.72).toFixed(2)})` }
}

async function initLab() {
  if (!store.userId) return
  try {
    const o = await getDebugOptions()
    lab.value.mmr = o.defaults.mmr
    lab.value.ee = o.defaults.ee
    lab.value.dedup = o.defaults.dedup
    lab.value.proxy = o.defaults.proxy
    lab.value.mmr_lambda = o.defaults.mmr_lambda
    lab.value.ee_epsilon = o.defaults.ee_epsilon
    lab.value.w_itemcf = o.weights.w_itemcf
    lab.value.w_usercf = o.weights.w_usercf
    lab.value.w_content = o.weights.w_content
  } catch (e) { /* 取不到默认值就用上面的内置值 */ }
  loadLab()
}

onMounted(() => { load(); initLab() })

const pct = (v) => (v * 100).toFixed(2) + '%'
const num = (v) => (typeof v === 'number' ? v.toFixed(4) : '—')

// 指标卡片：值 + 一句话解释（面向非专业读者，也是答辩时的口径）
const cards = computed(() => {
  const o = data.value?.overview
  if (!o) return []
  return [
    { k: '准确率 Precision@10', v: pct(o.precision_at_k), d: '推荐 10 场里有几场是你真的喜欢的' },
    { k: '召回率 Recall@10', v: pct(o.recall_at_k), d: '你喜欢的演出里，有多少被找了出来' },
    { k: '排序质量 NDCG@10', v: num(o.ndcg_at_k), d: '越靠前越相关则得分越高，衡量「排得好不好」' },
    { k: '评分误差 RMSE', v: num(o.rmse), d: '预测评分与真实评分的偏差，越小越准' },
    { k: '平均绝对误差 MAE', v: num(o.mae), d: '平均差多少分，越小越准' },
    { k: '覆盖率 Coverage', v: pct(o.coverage), d: '推荐能触达多少比例的演出，越高越不「偏食」' },
    { k: '多样性 Diversity', v: num(o.diversity), d: '一次推荐列表里的演出彼此有多不一样' },
    { k: '新颖性 Novelty', v: num(o.novelty), d: '是否推了你不知道的冷门好演出' },
  ]
})

// ---------------- K 值曲线（纯 SVG 手绘） ----------------
const W = 660, H = 260, PL = 56, PR = 16, PT = 18, PB = 42
const curve = computed(() => data.value?.curve || [])
const curveMax = computed(() => {
  const vals = curve.value.flatMap((c) => [c.precision, c.recall, c.ndcg])
  return Math.max(0.0001, ...vals) * 1.2
})
const cx = (i) => PL + (i * (W - PL - PR)) / Math.max(1, curve.value.length - 1)
const cy = (v) => H - PB - (v / curveMax.value) * (H - PT - PB)
function linePath(key) {
  return curve.value.map((c, i) => `${i ? 'L' : 'M'}${cx(i)},${cy(c[key])}`).join(' ')
}
const yTicks = computed(() => {
  const m = curveMax.value
  return [0, m / 2, m].map((v) => ({ v, y: cy(v), label: (v * 100).toFixed(1) + '%' }))
})

// ---------------- 算法对比柱状图 ----------------
const compare = computed(() => data.value?.compare || [])
const BW = 660, BH = 280, BL = 56, BB = 56
const barMax = computed(() => Math.max(0.0001, ...compare.value.map((r) => r.ndcg)) * 1.2)
const barW = computed(() => (BW - BL - 20) / Math.max(1, compare.value.length) - 14)
const barX = (i) => BL + i * ((BW - BL - 20) / Math.max(1, compare.value.length)) + 7
const barH = (v) => (v / barMax.value) * (BH - BB - 24)
const barY = (v) => BH - BB - barH(v)
const BAR_COLORS = ['#c9ced9', '#f7a6b8', '#ffc46b', '#7fb8f5',
                    '#b8a6f7', '#9fd8c0', '#ff8a00', '#ff2d55']

// 权重扫描曲线
const scan = computed(() => data.value?.weight_scan || [])
const scanMax = computed(() => Math.max(0.0001, ...scan.value.map((s) => s.ndcg)) * 1.2)
const sx = (i) => PL + (i * (W - PL - PR)) / Math.max(1, scan.value.length - 1)
const sy = (v) => H - PB - (v / scanMax.value) * (H - PT - PB)
const scanPath = computed(() => scan.value.map((s, i) => `${i ? 'L' : 'M'}${sx(i)},${sy(s.ndcg)}`).join(' '))
const bestScan = computed(() => {
  if (!scan.value.length) return null
  return scan.value.reduce((a, b) => (b.ndcg > a.ndcg ? b : a))
})
</script>

<template>
  <div>
    <SectionBanner title="算法实验室" />

    <div v-if="loading && !data" class="state">
      <p class="loading">正在离线评估：划分训练/测试集 → 训练模型 → 计算指标…</p>
      <p class="tip">首次计算约需 1 分钟（5 种算法 × 80 位用户），之后会缓存，秒开。</p>
    </div>

    <p v-else-if="error" class="err">评估失败：{{ error }}</p>

    <template v-else-if="data && !data.empty">
      <!-- 核心指标 -->
      <h3 class="sec">📊 核心指标一览</h3>
      <p class="hint">
        评估用户 {{ data.n_users }} 位 · 演出 {{ data.n_concerts }} 场 · 推荐长度 K={{ data.k }}
        · 融合权重 ItemCF {{ data.weights.w_itemcf }} / UserCF {{ data.weights.w_usercf }} / 内容 {{ data.weights.w_content }}
        <span v-if="data.cached" class="cached">（缓存结果）</span>
      </p>
      <div class="cards">
        <div v-for="c in cards" :key="c.k" class="card">
          <div class="c-k">{{ c.k }}</div>
          <div class="c-v">{{ c.v }}</div>
          <div class="c-d">{{ c.d }}</div>
        </div>
      </div>

      <!-- K 值曲线 -->
      <h3 class="sec">📈 Top-K 曲线：推荐列表多长合适？</h3>
      <p class="hint">K 增大通常召回率上升、准确率下降，需要在两者间取平衡（论文里就是这张图）。</p>
      <div class="chart">
        <svg :viewBox="`0 0 ${W} ${H}`" class="svg">
          <line v-for="t in yTicks" :key="t.v" :x1="PL" :y1="t.y" :x2="W - PR" :y2="t.y"
                stroke="rgba(0,0,0,0.08)" />
          <text v-for="t in yTicks" :key="'l' + t.v" :x="PL - 8" :y="t.y + 4"
                text-anchor="end" class="ax">{{ t.label }}</text>
          <text v-for="(c, i) in curve" :key="c.k" :x="cx(i)" :y="H - PB + 20"
                text-anchor="middle" class="ax">K={{ c.k }}</text>

          <path :d="linePath('precision')" fill="none" stroke="#ff2d55" stroke-width="2.5" />
          <path :d="linePath('recall')" fill="none" stroke="#1e8e5a" stroke-width="2.5" />
          <path d="" fill="none" />
          <path :d="linePath('ndcg')" fill="none" stroke="#ff8a00" stroke-width="2.5" />
          <circle v-for="(c, i) in curve" :key="'p' + i" :cx="cx(i)" :cy="cy(c.precision)" r="3.5" fill="#ff2d55" />
          <circle v-for="(c, i) in curve" :key="'r' + i" :cx="cx(i)" :cy="cy(c.recall)" r="3.5" fill="#1e8e5a" />
          <circle v-for="(c, i) in curve" :key="'n' + i" :cx="cx(i)" :cy="cy(c.ndcg)" r="3.5" fill="#ff8a00" />

          <g class="legend">
            <rect x="PL" :y="H - 16" width="10" height="10" fill="#ff2d55" rx="2" />
            <text :x="PL + 16" :y="H - 7" class="ax">准确率 Precision</text>
            <rect :x="PL + 140" :y="H - 16" width="10" height="10" fill="#1e8e5a" rx="2" />
            <text :x="PL + 156" :y="H - 7" class="ax">召回率 Recall</text>
            <rect :x="PL + 270" :y="H - 16" width="10" height="10" fill="#ff8a00" rx="2" />
            <text :x="PL + 286" :y="H - 7" class="ax">NDCG</text>
          </g>
        </svg>
      </div>

      <!-- 算法对比 -->
      <h3 class="sec">⚖️ 八种算法横向对比（同一份数据划分）</h3>
      <p class="hint">
        热门基线只按人气排（对照组）；隐式 ALS / BPR-MF 是隐语义模型对照；
        三路混合 = ItemCF 主 + UserCF 辅 + 内容兜底加权融合，是本系统采用方案。
      </p>
      <div class="chart">
        <svg :viewBox="`0 0 ${BW} ${BH}`" class="svg">
          <line :x1="BL" :y1="BH - BB" :x2="BW - 12" :y2="BH - BB" stroke="rgba(0,0,0,0.18)" />
          <g v-for="(r, i) in compare" :key="r.algo">
            <rect :x="barX(i)" :y="barY(r.ndcg)" :width="barW" :height="barH(r.ndcg)"
                  :fill="BAR_COLORS[i % BAR_COLORS.length]" rx="5" />
            <text :x="barX(i) + barW / 2" :y="barY(r.ndcg) - 8" text-anchor="middle" class="val">
              {{ (r.ndcg * 100).toFixed(2) }}%
            </text>
            <text :x="barX(i) + barW / 2" :y="BH - BB + 20" text-anchor="middle" class="ax">{{ r.algo }}</text>
            <text :x="barX(i) + barW / 2" :y="BH - BB + 38" text-anchor="middle" class="sub">
              P {{ (r.precision * 100).toFixed(1) }}% · 多样 {{ r.diversity.toFixed(2) }}
            </text>
          </g>
          <text :x="BL - 8" :y="24" text-anchor="end" class="ax">NDCG</text>
        </svg>
      </div>

      <table class="tbl">
        <thead>
          <tr><th>算法</th><th>准确率</th><th>召回率</th><th>NDCG</th><th>多样性</th><th>新颖性</th><th>覆盖演出</th></tr>
        </thead>
        <tbody>
          <tr v-for="r in compare" :key="r.algo" :class="{ hi: r.algo === '三路混合' }">
            <td>{{ r.algo }}</td>
            <td>{{ (r.precision * 100).toFixed(2) }}%</td>
            <td>{{ (r.recall * 100).toFixed(2) }}%</td>
            <td>{{ r.ndcg.toFixed(4) }}</td>
            <td>{{ r.diversity.toFixed(3) }}</td>
            <td>{{ r.novelty.toFixed(2) }}</td>
            <td>{{ r.coverage }}</td>
          </tr>
        </tbody>
      </table>

      <!-- 权重扫描 -->
      <h3 class="sec">🎚️ 融合权重怎么定的？</h3>
      <p class="hint">
        固定同一份划分，扫描「协同过滤权重 w_cf」从 0 到 1 时的 NDCG，选最优值作为系统默认权重。
      </p>
      <template v-if="scan.length">
        <div class="chart">
          <svg :viewBox="`0 0 ${W} ${H}`" class="svg">
            <line v-for="t in [0, scanMax / 2, scanMax]" :key="t" :x1="PL" :y1="sy(t)"
                  :x2="W - PR" :y2="sy(t)" stroke="rgba(0,0,0,0.08)" />
            <path :d="scanPath" fill="none" stroke="#ff8a00" stroke-width="2.5" />
            <circle v-for="(s, i) in scan" :key="i" :cx="sx(i)" :cy="sy(s.ndcg)" r="4" fill="#ff8a00" />
            <text v-for="(s, i) in scan" :key="'x' + i" :x="sx(i)" :y="H - PB + 20"
                  text-anchor="middle" class="ax">{{ s.w_cf }}</text>
            <text :x="PL - 8" :y="20" text-anchor="end" class="ax">NDCG</text>
            <text :x="PL" :y="H - 7" class="ax">横轴：协同过滤权重 w_cf（1-w_cf 为内容过滤权重）</text>
          </svg>
        </div>
        <p v-if="bestScan" class="best">
          最优权重：w_cf = {{ bestScan.w_cf }} / w_content = {{ bestScan.w_content }}
          （NDCG {{ bestScan.ndcg.toFixed(4) }}），即系统当前采用的配比。
        </p>
      </template>
      <button v-else class="btn" :disabled="scanning" @click="loadWithScan">
        {{ scanning ? '扫描中…（约1分钟）' : '跑一次权重敏感性扫描' }}
      </button>

      <!-- 指标口径说明 -->
      <h3 class="sec">📖 指标口径（答辩/论文可直接引用）</h3>
      <ul class="tips">
        <li><b>评估协议</b>：按时间留出，每位用户最近 30% 的交互作测试集、其余作训练集；所有算法共用同一划分。</li>
        <li><b>Precision@K</b> = 推荐 K 场中命中测试集的比例；<b>Recall@K</b> = 测试集被推荐命中的比例。</li>
        <li><b>NDCG@K</b>：对命中位置加权（越靠前得分越高），再与理想排序归一化，衡量排序质量。</li>
        <li><b>RMSE / MAE</b>：ItemCF 预测评分与真实评分的偏差；数值越小，评分预测越准。</li>
        <li><b>覆盖率</b>：推荐结果触及的演出占全库比例，衡量长尾发掘能力。</li>
        <li><b>多样性</b>：单次推荐列表内两两内容相似度的补（1 - 平均相似度），越高越不重复。</li>
        <li><b>新颖性</b>：推荐项的平均自信息 -log₂(p)，越高说明越能推冷门好物。</li>
        <li><b>指标偏低说明</b>：演示库为 148 位用户 × 200 场真实演出、密度约 8%，交互稀疏使命中率天然偏低；真实业务数据变密后会显著上升。</li>
        <li><b>行为数据声明</b>：演出均来自真实票务来源，用户行为为带潜在口味簇的可复现模拟数据，答辩须主动说明。</li>
      </ul>

      <div class="actions">
        <button class="btn" :disabled="loading" @click="load(true)">
          {{ loading ? '评估中…' : '重新计算（忽略缓存）' }}
        </button>
      </div>
    </template>

    <p v-else-if="data && data.empty" class="state">{{ data.message }}</p>

    <!-- ============ 新增：交互式调试台 ============ -->
    <template v-if="store.userId">
      <h3 class="sec">🧪 交互式调试台：三路召回与排序层</h3>
      <p class="hint">
        当前用户 #{{ store.userId }}。开关与滑块只对本次预览生效，不写回系统配置；
        关掉某一项即可现场对比「有 / 无」该能力的推荐差异。
      </p>

      <div class="panel">
        <div class="switches">
          <label class="sw"><input type="checkbox" v-model="lab.mmr" /> MMR 多样性重排</label>
          <label class="sw"><input type="checkbox" v-model="lab.ee" /> ε-greedy 探索</label>
          <label class="sw"><input type="checkbox" v-model="lab.dedup" /> 负反馈 / 曝光去重</label>
          <label class="sw"><input type="checkbox" v-model="lab.proxy" /> 新演出属性投影</label>
        </div>
        <div class="sliders">
          <label>MMR λ <b>{{ lab.mmr_lambda }}</b>
            <input type="range" min="0.3" max="1" step="0.05" v-model.number="lab.mmr_lambda" />
            <small>越小越打散同艺人 / 同城市场次</small>
          </label>
          <label>EE ε <b>{{ lab.ee_epsilon }}</b>
            <input type="range" min="0" max="0.3" step="0.05" v-model.number="lab.ee_epsilon" />
            <small>Top-K 中长尾候选的占比</small>
          </label>
          <label>ItemCF 权重 <b>{{ lab.w_itemcf }}</b>
            <input type="range" min="0" max="1.5" step="0.1" v-model.number="lab.w_itemcf" />
          </label>
          <label>UserCF 权重 <b>{{ lab.w_usercf }}</b>
            <input type="range" min="0" max="1.5" step="0.1" v-model.number="lab.w_usercf" />
          </label>
          <label>内容权重 <b>{{ lab.w_content }}</b>
            <input type="range" min="0" max="1.5" step="0.1" v-model.number="lab.w_content" />
          </label>
        </div>
        <div class="lab-actions">
          <button class="btn" :disabled="labLoading" @click="loadLab">
            {{ labLoading ? '计算中…' : '应用并刷新' }}
          </button>
          <button class="btn" @click="resetLab">恢复线上默认</button>
          <router-link class="btn link" to="/taste">看我的口味画像 →</router-link>
          <span v-if="labError" class="err">{{ labError }}</span>
        </div>
      </div>

      <h4 class="sub-sec">五路结果并排（同一用户、同一次请求）</h4>
      <div v-if="recall" class="recall-grid">
        <div v-for="p in recall.parts" :key="p.key" class="recall-col"
             :class="{ final: p.key === 'final' }">
          <div class="rc-head">{{ p.name }}</div>
          <ol>
            <li v-for="it in p.items" :key="it.concert_id">
              <span class="rc-title">{{ it.title }}</span>
              <span class="rc-score">{{ it.score.toFixed(3) }}</span>
            </li>
          </ol>
        </div>
      </div>

      <h4 class="sub-sec">ItemCF 相似度热力图（历史演出 × 候选演出）</h4>
      <p class="hint">颜色越红表示共现相似度越高；这正是「看过 A 的人也看 B」的证据来源。</p>
      <table v-if="heat && heat.matrix.length" class="heat">
        <thead>
          <tr>
            <th>历史 / 候选</th>
            <th v-for="c in heat.candidates" :key="c.concert_id">{{ c.title.slice(0, 6) }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, i) in heat.matrix" :key="i">
            <th>{{ (heat.history[i]?.title || '').slice(0, 8) }}</th>
            <td v-for="(v, j) in row" :key="j" :style="heatBg(v)">{{ v.toFixed(2) }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="heat && heat.proxy_items.length" class="hint">
        使用属性投影代理的新演出：{{ heat.proxy_items.map((x) => x.title).join('、') }}
      </p>
      <p v-else class="hint">当前库里 200 场演出都已有交互，暂无需要属性投影的新演出。</p>

      <h4 class="sub-sec">近邻用户（UserCF 的「协同」证据）</h4>
      <div v-if="neigh" class="peer-grid">
        <div v-for="n in neigh.neighbors" :key="n.user_id" class="peer">
          <div class="peer-h">观众 #{{ n.user_id }} <span>{{ (n.similarity * 100).toFixed(1) }}%</span></div>
          <div class="peer-b">共同看过 {{ n.n_shared }} 场<span v-if="n.shared.length"> · {{ n.shared.slice(0, 2).map((x) => x.title).join('、') }}</span></div>
        </div>
      </div>
    </template>
    <p v-else class="state">登录后可查看交互式调试台。</p>

    <!-- ============ 新增：补充实验 ============ -->
    <h3 class="sec">🔬 补充实验：结论稳不稳、提升显不显著</h3>
    <p class="hint">
      分群评估 / Leave-One-Out / 负采样 / 配对 bootstrap 显著性检验 / MMR·EE 消融。
      首次计算约需 40 秒，结果会缓存。
    </p>
    <button class="btn" :disabled="advLoading" @click="loadAdvanced">
      {{ advLoading ? '正在跑补充实验…' : (advanced ? '重新跑补充实验' : '跑一次补充实验') }}
    </button>
    <span v-if="advError" class="err">{{ advError }}</span>

    <div v-if="advanced" class="adv">
      <h4 class="sub-sec">按活跃度分群（NDCG@10）</h4>
      <p class="hint">看平均值是否掩盖了新用户；冷启动群样本少，结论需谨慎解读。</p>
      <table class="tbl">
        <thead><tr><th>用户群</th><th>人数</th><th>热门基线</th><th>ItemCF-改进</th><th>三路混合</th></tr></thead>
        <tbody>
          <tr v-for="g in advanced.by_group" :key="g.group">
            <td>{{ g.group }}</td><td>{{ g.n_users }}</td>
            <td>{{ g.strategies['热门基线'] ?? '—' }}</td>
            <td>{{ g.strategies['ItemCF-改进'] ?? '—' }}</td>
            <td>{{ g.strategies['三路混合'] ?? '—' }}</td>
          </tr>
        </tbody>
      </table>

      <h4 class="sub-sec">更严格的评估协议</h4>
      <div class="kv">
        <span>Leave-One-Out HR@10：三路混合 <b>{{ advanced.loo['三路混合'].hr_at_k }}</b> · ItemCF <b>{{ advanced.loo['ItemCF-改进'].hr_at_k }}</b></span>
        <span>负采样 HitRatio@10：三路混合 <b>{{ advanced.negative_sampling.hit_ratio_at_k['三路混合'] }}</b> · ItemCF <b>{{ advanced.negative_sampling.hit_ratio_at_k['ItemCF-改进'] }}</b></span>
      </div>
      <p class="hint">{{ advanced.note }}</p>

      <h4 class="sub-sec">配对 bootstrap 显著性检验（三路混合 vs ItemCF-改进）</h4>
      <div class="kv">
        <span>平均 NDCG 差值 <b>{{ advanced.bootstrap.test.mean_diff.toFixed(4) }}</b></span>
        <span>95% 置信区间 <b>[{{ advanced.bootstrap.test.ci_low.toFixed(4) }}, {{ advanced.bootstrap.test.ci_high.toFixed(4) }}]</b></span>
        <span>双尾 p 值 <b>{{ advanced.bootstrap.test.p_value.toFixed(4) }}</b></span>
      </div>
      <p class="hint">{{ advanced.bootstrap.note }}</p>
      <table class="tbl">
        <thead><tr><th>留出比例</th><th>测试用户</th><th>三路混合</th><th>ItemCF-改进</th></tr></thead>
        <tbody>
          <tr v-for="r in advanced.bootstrap.per_ratio" :key="r.ratio">
            <td>{{ r.ratio }}</td><td>{{ r.n_users }}</td><td>{{ r.hybrid }}</td><td>{{ r.itemcf }}</td>
          </tr>
        </tbody>
      </table>

      <h4 class="sub-sec">MMR / EE 消融：准确率与多样性的权衡</h4>
      <table class="tbl">
        <thead><tr><th>配置</th><th>NDCG@10</th><th>多样性</th><th>新颖性</th><th>覆盖率</th></tr></thead>
        <tbody>
          <tr v-for="a in advanced.ablation" :key="a.config" :class="{ hi: a.config === '线上默认 MMR+EE' }">
            <td>{{ a.config }}</td><td>{{ a.ndcg }}</td><td>{{ a.diversity }}</td>
            <td>{{ a.novelty }}</td><td>{{ a.coverage }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.state { margin-top: 20px; }
.loading { color: var(--text); font-size: 15px; }
.tip { color: var(--muted); font-size: 13px; }
.err { color: var(--brand); }
.sec { margin: 30px 0 6px; font-size: 18px; }
.hint { color: var(--muted); font-size: 13px; margin: 0 0 10px; }
.cached { color: #b26a00; }

.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
.card {
  background: var(--card-bg); border: 1px solid var(--card-border);
  border-radius: 14px; padding: 14px 16px;
}
.c-k { color: var(--muted); font-size: 12px; }
.c-v {
  font-size: 24px; font-weight: 800; margin: 6px 0 4px;
  background: linear-gradient(135deg, var(--neon-pink), var(--neon-purple));
  -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent;
}
.c-d { color: #6b6b78; font-size: 12px; line-height: 1.5; }

.chart {
  background: var(--card-bg); border: 1px solid var(--card-border);
  border-radius: 14px; padding: 10px 6px; margin-bottom: 10px;
}
.svg { width: 100%; height: auto; }
.ax { fill: var(--muted); font-size: 11px; }
.val { fill: var(--text); font-size: 11px; font-weight: 700; }
.sub { fill: #9a9aa6; font-size: 10px; }

.tbl { width: 100%; border-collapse: collapse; margin-top: 4px; font-size: 13px; }
.tbl th, .tbl td { padding: 9px 10px; text-align: right; border-bottom: 1px solid var(--card-border); }
.tbl th:first-child, .tbl td:first-child { text-align: left; }
.tbl th { color: var(--muted); font-weight: 600; }
.tbl tr.hi td { color: #c2185b; background: var(--brand-soft); font-weight: 600; }

.tips { margin: 0; padding-left: 18px; color: #444; font-size: 13px; line-height: 1.9; }
.best { color: #b26a00; font-size: 13px; margin-top: 6px; }
.actions { margin-top: 22px; }
.btn {
  border: 1px solid #e6e6ec; background: #fff; color: #444;
  padding: 10px 22px; border-radius: 999px; cursor: pointer; transition: 0.15s;
}
.btn:hover:not(:disabled) { border-color: var(--brand); color: var(--brand); background: var(--brand-soft); }
.btn:disabled { opacity: 0.6; cursor: default; }

/* ---------------- 新增：交互式调试台 ---------------- */
.panel {
  background: var(--card-bg); border: 1px solid var(--card-border);
  border-radius: 14px; padding: 16px 18px;
}
.switches { display: flex; flex-wrap: wrap; gap: 10px 22px; margin-bottom: 14px; }
.sw { font-size: 13px; color: #444; display: flex; align-items: center; gap: 6px; cursor: pointer; }
.sw input { accent-color: var(--brand); }
.sliders { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px 18px; }
.sliders label { font-size: 12px; color: #555; display: block; }
.sliders b { color: var(--brand); }
.sliders input[type="range"] { width: 100%; accent-color: var(--brand); display: block; margin: 6px 0 2px; }
.sliders small { color: var(--muted); font-size: 11px; }
.lab-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-top: 16px; }
.link { text-decoration: none; display: inline-block; }
.sub-sec { margin: 26px 0 8px; font-size: 15px; }
.recall-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }
.recall-col { background: var(--card-bg); border: 1px solid var(--card-border); border-radius: 12px; padding: 10px 12px; min-width: 0; }
.recall-col.final { border-color: var(--brand); background: #fff8f9; }
.rc-head { font-size: 12px; font-weight: 600; color: var(--brand-dark); margin-bottom: 8px; min-height: 32px; }
.recall-col ol { margin: 0; padding-left: 18px; }
.recall-col li { font-size: 11px; line-height: 1.55; margin-bottom: 5px; color: #444; }
.rc-title { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rc-score { color: #a0a0ac; font-size: 10px; }
.heat { width: 100%; border-collapse: collapse; font-size: 11px; }
.heat th, .heat td { padding: 7px 6px; border: 1px solid #fff; text-align: center; }
.heat thead th { background: #fafafd; color: #666; font-weight: 500; max-width: 90px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.heat tbody th { background: #fafafd; color: #666; font-weight: 500; text-align: left; max-width: 110px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.heat td { color: #333; }
.peer-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 10px; }
.peer { background: var(--card-bg); border: 1px solid var(--card-border); border-radius: 10px; padding: 10px 12px; }
.peer-h { font-size: 13px; font-weight: 600; display: flex; justify-content: space-between; }
.peer-h span { color: var(--brand); font-size: 12px; }
.peer-b { font-size: 11px; color: var(--muted); margin-top: 6px; line-height: 1.5; }
.adv { margin-top: 18px; }
.kv { display: flex; flex-wrap: wrap; gap: 10px; margin: 10px 0; }
.kv span {
  background: var(--card-bg); border: 1px solid var(--card-border);
  border-radius: 10px; padding: 9px 14px; font-size: 13px; color: #555;
}
.kv b { color: var(--brand); }
@media (max-width: 900px) {
  .recall-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 520px) {
  .recall-grid { grid-template-columns: 1fr; }
}
</style>
