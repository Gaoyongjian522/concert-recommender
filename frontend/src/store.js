import { reactive } from 'vue'
import { login, register } from './api/client'

// 轻量全局状态：当前登录用户 + 全局轻提示 + 登录偏好引导。
export const store = reactive({
  userId: null,
  username: '',
  city: '',
  toast: '',       // 操作反馈提示文案，为空则不显示
  guideOpen: false, // 登录后的「推荐偏好提示」是否展开
  prefs: null,      // 本次会话选的偏好（null / skipped_all 表示不看偏好）
  prefSummary: '',  // 一句话摘要，展示在首页推荐区
  prefRelaxed: '',  // 条件过严时后端给出的自动放宽提示
  prefVersion: 0,   // 偏好变更计数：首页监听它来刷新推荐
})

const KEY = 'cr_user'

// 调试 / 答辩演示开关：URL 带 ?guide=force 时直接展开偏好引导，不要求登录态。
// 用途：只调弹窗样式或临场演示时，不必先走一遍登录。
try {
  if (typeof location !== 'undefined'
      && new URLSearchParams(location.search).get('guide') === 'force') {
    store.guideOpen = true
  }
} catch (e) { /* 非浏览器环境忽略 */ }

// 弹窗按「会话 + 用户」记一次：同一标签页刷新不再弹，新会话/换账号会重新弹。
// 用 sessionStorage 而非 localStorage，关闭浏览器后下次打开就是新会话。
const GUIDE_KEY = 'cr_guide_shown_'

// 写入用户信息，并持久化到 localStorage，刷新页面也能保持登录
export function setUser(u) {
  store.userId = u.id
  store.username = u.username || ''
  store.city = u.city || ''
  try {
    localStorage.setItem(
      KEY,
      JSON.stringify({ id: u.id, username: store.username, city: store.city })
    )
  } catch (e) {
    /* 隐私模式下 localStorage 不可用时忽略 */
  }
  // 登录成功后拉起偏好提示（每个新会话、每个账号各一次）
  maybeOpenGuide(u.id)
}

// 判断本次会话是否已对该用户提示过；force=true 用于「重新设置偏好」
export function maybeOpenGuide(userId, force = false) {
  if (!userId) return
  // 答辩演示 / 页面调试：URL 带 ?guide=0 时本次不自动弹引导。
  // 只抑制「自动弹出」，force=true 的「调整我的偏好」按钮仍然正常可用。
  if (!force) {
    try {
      if (new URLSearchParams(location.search).get('guide') === '0') return
    } catch (e) { /* location 不可用时忽略 */ }
  }
  try {
    const key = GUIDE_KEY + userId
    if (!force && sessionStorage.getItem(key)) return
    sessionStorage.setItem(key, '1')
  } catch (e) {
    /* sessionStorage 不可用时仍然允许弹出 */
  }
  store.guideOpen = true
}

// 手动重新设置偏好（首页「调整我的偏好」按钮 / 登录页主动登录）
export function openGuide() { maybeOpenGuide(store.userId, true) }
export function closeGuide() { store.guideOpen = false }

// 偏好提交成功后写入全局状态，并通知首页刷新推荐
export function applyPref(pref, summary = '') {
  store.prefs = pref || null
  store.prefSummary = summary || ''
  store.prefRelaxed = ''
  store.prefVersion += 1
  store.guideOpen = false
}

// 退出登录
export function clearUser() {
  store.userId = null
  store.username = ''
  store.city = ''
  store.guideOpen = false
  store.prefs = null
  store.prefSummary = ''
  store.prefRelaxed = ''
  try { localStorage.removeItem(KEY) } catch (e) {}
}

// 弹出一条轻提示，1.8 秒后自动消失
let toastTimer = null
export function showToast(msg) {
  store.toast = msg
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { store.toast = '' }, 1800)
}

// 应用启动时调用：优先恢复上次登录；没有则自动登录体验账号，
// 保证推荐、收藏、评分、购票等功能开箱即用（不必先手动登录）。
export async function initStore() {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || 'null')
    if (saved && saved.id) {
      store.userId = saved.id
      store.username = saved.username || ''
      store.city = saved.city || ''
      // 恢复登录同样算一次「本次会话进入」，按规则拉起提示
      maybeOpenGuide(saved.id)
      return
    }
  } catch (e) {
    /* 解析失败则走自动登录 */
  }

  try {
    // 体验账号：数据生成器预置的 user_000 / 123456
    const u = await login({ username: 'user_000', password: '123456' })
    setUser(u)
  } catch (e) {
    try {
      // 兜底：现场注册一个游客账号
      const uname = 'guest_' + Math.floor(Math.random() * 100000)
      const u = await register({ username: uname, password: '123456', city: '北京' })
      setUser(u)
    } catch (e2) {
      /* 后端不可用时保持未登录，页面会给出相应提示 */
    }
  }
}
