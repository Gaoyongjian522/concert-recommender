<script setup>
/**
 * 管理端 · 订单管理。
 *
 * 只做两件事：确认用户已付款的单、审核退票申请。
 * 表格不设竖线，靠行距与字号区分层级；每个状态只渲染合法的那几个操作。
 */
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { adminOrders, adminAuditOrder } from '../api/client'
import { getAdminToken, clearAdmin } from '../admin'
import { showToast } from '../store'

const router = useRouter()
const token = ref(getAdminToken()?.token || '')

const TABS = [
  { key: '', label: '全部' },
  { key: 'pending', label: '待确认' },
  { key: 'confirmed', label: '已购' },
  { key: 'refund_requested', label: '退票申请' },
  { key: 'refunded', label: '已退票' },
  { key: 'cancelled', label: '已取消' },
]
const STATUS = {
  pending: '待确认', confirmed: '已购', refund_requested: '退票申请',
  refunded: '已退票', cancelled: '已取消', rejected: '已驳回',
}

const tab = ref('')
const keyword = ref('')
const page = ref(1)
const size = 20
const rows = ref([])
const total = ref(0)
const counts = ref({})
const loading = ref(false)
const busy = ref(0)

const pages = computed(() => Math.max(1, Math.ceil(total.value / size)))

async function load() {
  loading.value = true
  try {
    const r = await adminOrders(token.value, {
      page: page.value, size, status: tab.value, keyword: keyword.value.trim(),
    })
    rows.value = r.items || []
    total.value = r.total || 0
    counts.value = r.counts || {}
  } catch (e) {
    if (e.status === 401) {
      clearAdmin()
      showToast('登录已失效，请重新登录')
      router.replace('/admin/login')
      return
    }
    showToast('订单加载失败：' + (e.message || ''))
  } finally {
    loading.value = false
  }
}

function pickTab(k) { tab.value = k; page.value = 1; load() }
function search() { page.value = 1; load() }
function go(p) { page.value = Math.min(pages.value, Math.max(1, p)); load() }

async function audit(o, action) {
  const label = { confirm: '确认已购', refund: '同意退票', reject: '驳回退票' }[action]
  busy.value = o.id
  try {
    await adminAuditOrder(token.value, o.id, action)
    showToast('已' + label)
    await load()
  } catch (e) {
    showToast(String(e.message || '操作失败').slice(0, 60))
  } finally {
    busy.value = 0
  }
}

function money(v) { return '¥' + Number(v || 0).toFixed(2) }
function day(s) {
  if (!s) return ''
  const d = new Date(s)
  if (isNaN(d)) return s
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

onMounted(load)
</script>

<template>
  <div>
    <header class="head">
      <div>
        <h1>订单管理</h1>
        <p class="sub">
          共 <b>{{ total }}</b> 笔
          · 待确认 <b>{{ counts.pending || 0 }}</b>
          · 退票申请 <b>{{ counts.refund_requested || 0 }}</b>
        </p>
      </div>
    </header>

    <div class="bar">
      <div class="tabs">
        <button v-for="t in TABS" :key="t.key" :class="{ on: tab === t.key }" @click="pickTab(t.key)">
          {{ t.label }}
          <small v-if="counts[t.key]">{{ counts[t.key] }}</small>
        </button>
      </div>
      <input v-model="keyword" class="search" placeholder="单号 / 联系人 / 手机号" @keyup.enter="search" />
    </div>

    <p v-if="loading" class="empty">正在加载…</p>
    <p v-else-if="!rows.length" class="empty">没有符合条件的订单。</p>

    <table v-else class="tbl">
      <thead>
        <tr>
          <th>单号</th><th>用户</th><th>演出</th><th>票档 / 张数</th>
          <th class="r">金额</th><th>状态</th><th>下单时间</th><th class="r">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="o in rows" :key="o.id">
          <td class="mono">{{ o.order_no }}</td>
          <td>{{ o.username || ('#' + o.user_id) }}</td>
          <td class="ellipsis">
            {{ o.concert_title }}
            <small>{{ o.city }}</small>
          </td>
          <td>{{ o.tier_zone || '—' }} × {{ o.quantity }}</td>
          <td class="r">{{ money(o.amount) }}</td>
          <td><span class="state" :class="o.status">{{ STATUS[o.status] || o.status }}</span></td>
          <td class="dim">{{ day(o.created_at) }}</td>
          <td class="r acts">
            <template v-if="o.status === 'pending'">
              <button :disabled="busy === o.id" @click="audit(o, 'confirm')">确认已购</button>
            </template>
            <template v-else-if="o.status === 'refund_requested'">
              <button :disabled="busy === o.id" @click="audit(o, 'refund')">同意</button>
              <button class="ghost" :disabled="busy === o.id" @click="audit(o, 'reject')">驳回</button>
            </template>
            <span v-else class="dim">—</span>
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="pages > 1" class="pager">
      <button :disabled="page <= 1" @click="go(page - 1)">上一页</button>
      <span>{{ page }} / {{ pages }}</span>
      <button :disabled="page >= pages" @click="go(page + 1)">下一页</button>
    </div>
  </div>
</template>

<style scoped>
.head { display: flex; align-items: flex-end; gap: 16px; padding: 0 0 14px; border-bottom: 1px solid var(--card-border); margin-bottom: 12px; }
.head h1 { margin: 0 0 4px; font-size: 21px; font-weight: 700; letter-spacing: -0.01em; }
.head .sub { margin: 0; font-size: 12.5px; color: var(--muted); }
.head .sub b { color: var(--text); font-weight: 600; }

.bar { display: flex; align-items: center; gap: 14px; margin-bottom: 6px; flex-wrap: wrap; }
.tabs { display: flex; gap: 2px; }
.tabs button {
  border: none; background: none; cursor: pointer; padding: 6px 10px;
  font-size: 12.5px; color: #6b6b78; border-bottom: 2px solid transparent;
}
.tabs button.on { color: var(--text); font-weight: 600; border-bottom-color: var(--text); }
.tabs small { margin-left: 4px; color: #a0a0ac; font-size: 11px; }
.search {
  margin-left: auto; width: 200px; border: 1px solid var(--card-border); border-radius: 7px;
  padding: 7px 10px; font-size: 12.5px; outline: none; background: #fff;
}
.search:focus { border-color: #c9c9d4; }

.empty { color: var(--muted); font-size: 13px; padding: 36px 0; text-align: center; }

.tbl { width: 100%; border-collapse: collapse; background: #fff; border: 1px solid var(--card-border); border-radius: 10px; overflow: hidden; }
.tbl th {
  text-align: left; font-weight: 500; font-size: 11.5px; color: #8a8a95;
  padding: 9px 12px; border-bottom: 1px solid var(--card-border); background: #fbfbfc;
}
.tbl td { padding: 10px 12px; border-bottom: 1px solid #f2f2f5; font-size: 12.5px; vertical-align: middle; }
.tbl tr:last-child td { border-bottom: none; }
.tbl tr:hover td { background: #fcfcfd; }
.r { text-align: right; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; color: #55555f; }
.dim { color: #9a9aa6; font-size: 11.5px; }
.ellipsis { max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ellipsis small { color: #9a9aa6; margin-left: 6px; font-size: 11px; }
.state { font-size: 11.5px; }
.state.pending { color: #b26a00; }
.state.confirmed { color: #1e8e5a; }
.state.refund_requested { color: #8a5cc4; }
.state.refunded, .state.cancelled { color: #9a9aa6; }

.acts { white-space: nowrap; }
.acts button {
  border: 1px solid var(--card-border); background: #fff; color: #3a3a44;
  font-size: 11.5px; padding: 5px 10px; border-radius: 6px; cursor: pointer; margin-left: 5px;
}
.acts button:hover { border-color: var(--text); }
.acts button.ghost { color: #77787f; }

.pager { display: flex; align-items: center; justify-content: center; gap: 12px; margin-top: 14px; font-size: 12.5px; color: #6b6b78; }
.pager button { border: 1px solid var(--card-border); background: #fff; border-radius: 7px; padding: 6px 12px; cursor: pointer; font-size: 12px; }
.pager button:disabled { opacity: 0.45; cursor: not-allowed; }
</style>
