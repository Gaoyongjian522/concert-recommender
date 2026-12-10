<script setup>
/**
 * 我的订单（用户端）。
 *
 * 轻量交易链路：本站只沉淀「购票意向 + 售后申请」，支付与出票在官方平台完成。
 * 所以这里的操作只有三个：标记已购、取消未付款单、申请退票。
 * 状态机与后端一致，非法状态不会渲染对应按钮。
 */
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { store, showToast } from '../store'
import { getOrders, confirmOrder, cancelOrder, requestRefund } from '../api/client'
import SectionBanner from '../components/SectionBanner.vue'

const router = useRouter()

const STATUS = {
  pending: '待确认',
  confirmed: '已购',
  refund_requested: '退票审核中',
  refunded: '已退票',
  cancelled: '已取消',
  rejected: '退票已驳回',
}
const TABS = [
  { key: '', label: '全部' },
  { key: 'pending', label: '待确认' },
  { key: 'confirmed', label: '已购' },
  { key: 'refund_requested', label: '退票中' },
  { key: 'refunded', label: '已退票' },
]

const tab = ref('')
const orders = ref([])
const loading = ref(true)
const busy = ref(0)              // 正在操作的订单 id，防止重复点击
const refundFor = ref(null)      // 当前打开退票弹窗的订单
const refundReason = ref('')

const shown = computed(() => orders.value)

async function load() {
  if (!store.userId) { loading.value = false; return }
  loading.value = true
  try {
    orders.value = await getOrders(store.userId, tab.value)
  } catch (e) {
    orders.value = []
    showToast('订单加载失败，稍后再试')
  } finally {
    loading.value = false
  }
}

function pickTab(k) {
  tab.value = k
  load()
}

// 统一的异步操作包装：按钮 loading + 失败提示，成功后刷新列表
async function act(order, fn, okMsg) {
  busy.value = order.id
  try {
    await fn()
    showToast(okMsg)
    await load()
  } catch (e) {
    showToast(String(e.message || '操作失败').slice(0, 60))
  } finally {
    busy.value = 0
  }
}

const doConfirm = (o) => act(o, () => confirmOrder(o.id, store.userId), '已标记为已购')
const doCancel = (o) => act(o, () => cancelOrder(o.id, store.userId), '订单已取消')

function openRefund(o) {
  refundFor.value = o
  refundReason.value = ''
}
async function submitRefund() {
  const o = refundFor.value
  if (!o) return
  await act(o, () => requestRefund(o.id, store.userId, refundReason.value), '退票申请已提交，等待管理员审核')
  refundFor.value = null
}

function money(v) {
  const n = Number(v || 0)
  return '¥' + (Number.isInteger(n) ? n : n.toFixed(2))
}
function day(s) {
  if (!s) return ''
  const d = new Date(s)
  if (isNaN(d)) return ''
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

onMounted(load)
</script>

<template>
  <div>
    <SectionBanner title="我的订单">
      <template #meta>
        <span class="meta">{{ orders.length }} 笔</span>
      </template>
    </SectionBanner>

    <div class="tabs">
      <button v-for="t in TABS" :key="t.key" :class="{ on: tab === t.key }" @click="pickTab(t.key)">
        {{ t.label }}
      </button>
    </div>

    <p v-if="!store.userId" class="empty">请先登录后查看订单。<router-link to="/login" class="link">去登录</router-link></p>
    <p v-else-if="loading" class="empty">正在加载…</p>
    <p v-else-if="!shown.length" class="empty">还没有订单。去<router-link to="/browse" class="link">全部演出</router-link>挑一场吧。</p>

    <ul v-else class="list">
      <li v-for="o in shown" :key="o.id" class="row">
        <img v-if="o.concert" class="thumb" :src="o.concert.poster_url || `/posters/gen/${o.concert.id}.jpg`"
             :alt="o.concert.title" loading="lazy" @error="(e) => (e.target.style.visibility = 'hidden')" />

        <div class="main">
          <div class="title" @click="o.concert && router.push('/concert/' + o.concert.id)">
            {{ o.concert?.title || '演出已下架' }}
          </div>
          <div class="sub">
            <span v-if="o.concert">{{ o.concert.city }} · {{ o.concert.venue }}</span>
            <span v-if="o.concert">开演 {{ day(o.concert.start_time) }}</span>
          </div>
          <div class="sub dim">
            <span>{{ o.tier_zone || '未指定票档' }} × {{ o.quantity }}</span>
            <span>订单号 {{ o.order_no }}</span>
          </div>
        </div>

        <div class="right">
          <div class="amount">{{ money(o.amount) }}</div>
          <span class="state" :class="o.status">{{ STATUS[o.status] || o.status }}</span>
        </div>

        <div class="acts">
          <template v-if="o.status === 'pending'">
            <button :disabled="busy === o.id" @click="doConfirm(o)">标记已购</button>
            <button class="ghost" :disabled="busy === o.id" @click="doCancel(o)">取消</button>
          </template>
          <template v-else-if="o.status === 'confirmed'">
            <button class="ghost" :disabled="busy === o.id" @click="openRefund(o)">申请退票</button>
          </template>
          <span v-else-if="o.status === 'refund_requested'" class="wait">等待审核</span>
        </div>
      </li>
    </ul>

    <!-- 退票原因 -->
    <div v-if="refundFor" class="mask" @click.self="refundFor = null">
      <div class="panel">
        <h3>申请退票</h3>
        <p class="p-sub">{{ refundFor.concert?.title }}</p>
        <textarea v-model="refundReason" rows="4" placeholder="说明退票原因（例如行程冲突），便于管理员审核"></textarea>
        <p class="p-note">退票申请提交后由管理端审核；实际退款在官方购票渠道办理，本站不涉及资金。</p>
        <div class="p-actions">
          <button class="ghost" @click="refundFor = null">再想想</button>
          <button class="primary" :disabled="busy === refundFor.id" @click="submitRefund">提交申请</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.meta { font-size: 12.5px; color: var(--muted); }

.tabs { display: flex; gap: 4px; margin-bottom: 14px; border-bottom: 1px solid var(--card-border); }
.tabs button {
  border: none; background: none; cursor: pointer; padding: 8px 12px;
  font-size: 13px; color: #6b6b78; border-bottom: 2px solid transparent; margin-bottom: -1px;
}
.tabs button:hover { color: var(--text); }
.tabs button.on { color: var(--text); font-weight: 600; border-bottom-color: var(--text); }

.empty { color: var(--muted); font-size: 13px; padding: 40px 0; text-align: center; }
.link { color: var(--brand); }

.list { list-style: none; margin: 0; padding: 0; }
.row {
  display: grid; grid-template-columns: 64px 1fr auto auto; gap: 14px; align-items: center;
  background: #fff; border: 1px solid var(--card-border); border-radius: 10px;
  padding: 12px 14px; margin-bottom: 10px;
}
.thumb { width: 64px; height: 86px; object-fit: cover; border-radius: 6px; background: #f2f2f5; }
.main { min-width: 0; }
.title { font-size: 14px; font-weight: 600; cursor: pointer; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.title:hover { color: var(--brand); }
.sub { display: flex; gap: 12px; font-size: 11.5px; color: #6f6f7a; margin-top: 3px; flex-wrap: wrap; }
.sub.dim { color: #9a9aa6; }
.right { text-align: right; }
.amount { font-size: 15px; font-weight: 650; }
.state { font-size: 11.5px; color: #6f6f7a; }
.state.pending { color: #b26a00; }
.state.confirmed { color: #1e8e5a; }
.state.refund_requested { color: #8a5cc4; }
.state.refunded, .state.cancelled { color: #9a9aa6; }

.acts { display: flex; gap: 6px; }
.acts button {
  border: 1px solid var(--card-border); background: #fff; color: #3a3a44;
  font-size: 12px; padding: 6px 11px; border-radius: 7px; cursor: pointer; white-space: nowrap;
}
.acts button:hover { border-color: var(--text); }
.acts button.ghost { color: #77787f; }
.wait { font-size: 12px; color: #8a5cc4; }

.mask {
  position: fixed; inset: 0; z-index: 300; background: rgba(20, 20, 28, 0.42);
  display: flex; align-items: center; justify-content: center; padding: 18px;
}
.panel { width: 100%; max-width: 420px; background: #fff; border-radius: 14px; padding: 20px 22px; }
.panel h3 { margin: 0 0 4px; font-size: 16px; font-weight: 650; }
.p-sub { margin: 0 0 12px; font-size: 12.5px; color: var(--muted); }
.panel textarea {
  width: 100%; border: 1px solid var(--card-border); border-radius: 8px;
  padding: 9px 11px; font-size: 13px; font-family: inherit; outline: none; resize: vertical;
}
.panel textarea:focus { border-color: #c9c9d4; }
.p-note { margin: 10px 0 14px; font-size: 11.5px; color: var(--muted); line-height: 1.55; }
.p-actions { display: flex; justify-content: flex-end; gap: 8px; }
.p-actions button { font-size: 13px; padding: 8px 16px; border-radius: 8px; cursor: pointer; }
.p-actions .ghost { border: 1px solid var(--card-border); background: #fff; color: #6b6b78; }
.p-actions .primary { border: none; background: var(--text); color: #fff; font-weight: 600; }
.p-actions .primary:hover { background: var(--brand); }

@media (max-width: 700px) {
  .row { grid-template-columns: 56px 1fr auto; }
  .thumb { width: 56px; height: 76px; }
  .acts { grid-column: 1 / -1; justify-content: flex-end; }
}
</style>
