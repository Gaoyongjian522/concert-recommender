// 后端 API 客户端。
// 默认走相对路径 ''，由 Vite 开发服务器把 /api 代理到后端（见 vite.config.js），
// 这样在本机访问或同局域网其他设备访问都能正常工作，无需写死 IP。
// 若要直连指定后端地址，可在 frontend/.env 设置 VITE_API_BASE=http://192.168.x.x:8000
import { clearAdmin } from '../admin'

const BASE = import.meta.env.VITE_API_BASE || ''

async function api(path, opts = {}) {
  const res = await fetch(BASE + path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(text || `HTTP ${res.status}`)
  }
  return res.json()
}

export const getConcerts = (params = {}) =>
  api('/api/concerts?' + new URLSearchParams(params))

export const getConcert = (id) => api('/api/concerts/' + id)

// 首页热榜轮播：后端按热度取前 pool 场，再从里面随机抽 k 场（每次打开都不一样）
// 传了 city 就只从该城市的热门里抽（首页选了城市后）
export const getHotConcerts = (k = 4, pool = 12, city = '') =>
  api(`/api/concerts/hot?k=${k}&pool=${pool}` + (city ? `&city=${encodeURIComponent(city)}` : ''))

// 首页城市选择器：只返回还有未来演出的城市（含省份、场次数），按场次降序
export const getCityStats = () => api('/api/concerts/cities')

// 首页「按城市看演出」：该城市全部演出 + 附近城市热门（按真实距离）
export const getCityFeed = (city, { size = 60, nearbyK = 4, perCity = 5 } = {}) =>
  api(`/api/concerts/city-feed?city=${encodeURIComponent(city)}`
    + `&size=${size}&nearby_k=${nearbyK}&per_city=${perCity}`)

// 全国「省份 -> 地级市」数据，用于省市两级联动筛选
export const getRegions = () => api('/api/regions')

// ---- 数据同步 ----
// 首页每次打开都会检查一次：距上次抓取超过冷却时间就静默触发后台同步，
// 抓完自动把新演出并入列表（不阻塞首屏渲染）。
export const getSyncStatus = () => api('/api/sync/status')

export const triggerSync = ({ full = false, force = false } = {}) =>
  api(`/api/sync/refresh?full=${full ? 1 : 0}&force=${force ? 1 : 0}`, {
    method: 'POST',
  })

export const register = (body) =>
  api('/api/users/register', { method: 'POST', body: JSON.stringify(body) })

export const login = (body) =>
  api('/api/users/login', { method: 'POST', body: JSON.stringify(body) })

// apply_pref=1 时后端会叠加本次登录选择的偏好（约束过滤 + 重排序），
// 其他页面不带这个参数，保持原始协同过滤结果。
// log_exposure=1 让后端记录本轮曝光，用于「看过多次却没点」的去重；
// rest 里可传实验室开关（mmr / ee / dedup / 权重），只对本次请求生效。
export const recommend = ({ user_id, scene = 'home', concert_id, k = 12,
                            apply_pref = false, log_exposure = false, ...rest }) => {
  const p = new URLSearchParams({ user_id, scene, k })
  if (concert_id) p.set('concert_id', concert_id)
  if (apply_pref) p.set('apply_pref', '1')
  if (log_exposure) p.set('log_exposure', '1')
  Object.entries(rest).forEach(([key, val]) => {
    if (val !== undefined && val !== null) p.set(key, String(val))
  })
  return api('/api/recommend?' + p)
}

// ---------------- 登录时的交互式偏好引导 ----------------
// 弹窗里的真实选项：城市 / 歌手 / 音乐风格 / 预算档 / 时间窗 / 可联想歌名
// opts 可传 signal，供弹窗做超时控制与重试
export const getPreferenceOptions = (opts) => api('/api/preferences/options', opts)

// 输入歌名 -> 曲风 + 相近歌手 + 库里同类真实演出
export const matchSong = (q, k = 8) =>
  api(`/api/preferences/song?q=${encodeURIComponent(q)}&k=${k}`)

export const getPreferences = (userId) => api(`/api/users/${userId}/preferences`)

// 年度听演报告：按自然年统计真实行为（浏览/收藏/购票/评分/订单）
export const getAnnualReport = (userId, year = 0) =>
  api(`/api/report/annual?user_id=${userId}&year=${year}`)

export const savePreferences = (userId, pref) =>
  api(`/api/users/${userId}/preferences`, {
    method: 'PUT', body: JSON.stringify({ pref }),
  })

export const similar = (concert_id, user_id = 0, k = 10) =>
  api(`/api/concerts/${concert_id}/similar?user_id=${user_id}&k=${k}`)

export const postRating = (body) =>
  api('/api/ratings', { method: 'POST', body: JSON.stringify(body) })

export const postBehavior = (body) =>
  api('/api/behaviors', { method: 'POST', body: JSON.stringify(body) })

// 离线评估大屏：核心指标 + K 值曲线 + 8 种算法横向对比（+ 可选权重扫描）
export const getEvaluation = (params = {}) =>
  api('/api/evaluation?' + new URLSearchParams(params))

// ---------------- 补充实验与算法调试（论文第十章） ----------------
// 分群 / LOO / 负采样 / 显著性 / MMR·EE 消融，耗时较久，按需触发
export const getEvaluationAdvanced = (params = {}) =>
  api('/api/evaluation/advanced?' + new URLSearchParams(params))

// 实验室：默认开关、三路召回并排、相似度热力图、近邻用户、口味画像
export const getDebugOptions = () => api('/api/debug/options')
export const getDebugRecall = (params = {}) =>
  api('/api/debug/recall?' + new URLSearchParams(params))
export const getDebugSimilarity = (userId, k = 8) =>
  api(`/api/debug/similarity?user_id=${userId}&k=${k}`)
export const getDebugNeighbors = (userId, k = 5) =>
  api(`/api/debug/neighbors?user_id=${userId}&k=${k}`)
export const getDebugTaste = (userId) => api(`/api/debug/taste?user_id=${userId}`)

// 曝光日志：推荐卡片真正展示后由前端上报
export const postExposures = (body) =>
  api('/api/behaviors/exposures', { method: 'POST', body: JSON.stringify(body) })

// ---------------- 后端管理系统（/admin，需管理员 token） ----------------
// 管理接口统一在 header 带 Bearer token；401 由调用方自行处理（跳登录）。
async function adminApi(path, opts = {}, token) {
  const res = await fetch(BASE + path, {
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: 'Bearer ' + token } : {}),
    },
    ...opts,
  })
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try { msg = (await res.json()).detail || msg } catch (e) {}
    const err = new Error(msg)
    err.status = res.status
    // 401 = token 失效（换密码、超时、旧版内存 token 重启后失效）。
    // 统一在这里清掉本地登录态并跳登录页，避免每个页面各自处理时
    // 只弹个 toast、表格却静默显示「无数据」，看起来像库里没数据。
    if (res.status === 401) {
      clearAdmin()
      err.unauthorized = true
      const onAdminPage = location.pathname.startsWith('/admin')
        && !location.pathname.startsWith('/admin/login')
      if (onAdminPage) {
        const back = encodeURIComponent(location.pathname + location.search)
        location.replace('/admin/login?redirect=' + back)
      }
    }
    throw err
  }
  return res.json()
}

export const adminLogin = (username, password) =>
  adminApi('/api/admin/login', { method: 'POST', body: JSON.stringify({ username, password }) })

export const adminStats = (token) => adminApi('/api/admin/stats', {}, token)
export const adminUsers = (token, { page = 1, size = 20, keyword = '' } = {}) =>
  adminApi(`/api/admin/users?page=${page}&size=${size}&keyword=${encodeURIComponent(keyword)}`, {}, token)
export const adminUserDetail = (token, userId) => adminApi(`/api/admin/users/${userId}`, {}, token)
export const adminRetrain = (token) => adminApi('/api/admin/retrain', { method: 'POST' }, token)
// 立即触发一次实时同步（过期下架 + 策展真实演出 + 可选 Ticketmaster 国际源）
export const adminSync = (token) => adminApi('/api/admin/sync', { method: 'POST' }, token)

// 管理端演出列表：标准分页结构 {items, total}，支持品类/省市/关键词筛选
export const adminConcerts = (token, { page = 1, size = 20, category = '', province = '', city = '', keyword = '' } = {}) => {
  const p = new URLSearchParams({ page, size, category, province, city, keyword })
  return adminApi('/api/admin/concerts?' + p.toString(), {}, token)
}

// ---- 管理端：演出增删改 ----
// body: { title, artist, category, province, city, venue, start_time, description,
//         ticket_url, poster_url, platform, price_tiers }
export const adminCreateConcert = (token, body) =>
  adminApi('/api/admin/concerts', { method: 'POST', body: JSON.stringify(body) }, token)

export const adminUpdateConcert = (token, id, body) =>
  adminApi('/api/admin/concerts/' + id, { method: 'PUT', body: JSON.stringify(body) }, token)

// 下架（软删除）：置 ended，用户端立即不可见，历史订单仍可追溯
export const adminTakeDownConcert = (token, id) =>
  adminApi('/api/admin/concerts/' + id, { method: 'DELETE' }, token)

// ---- 管理端：订单审核 ----
export const adminOrders = (token, { page = 1, size = 20, status = '', keyword = '' } = {}) => {
  const p = new URLSearchParams({ page, size, status, keyword })
  return adminApi('/api/admin/orders?' + p.toString(), {}, token)
}

// action: confirm（确认已购）/ refund（同意退票）/ reject（驳回退票）
export const adminAuditOrder = (token, id, action, note = '') =>
  adminApi(`/api/admin/orders/${id}/audit`, {
    method: 'POST',
    body: JSON.stringify({ action, note }),
  }, token)

// ---------------- 用户端：购票意向单 ----------------
// 轻量交易：不下单支付，只沉淀意向与售后（见后端 models.Order 的说明）
export const createOrder = (body) =>
  api('/api/orders', { method: 'POST', body: JSON.stringify(body) })

export const getOrders = (userId, status = '') =>
  api(`/api/orders?user_id=${userId}` + (status ? `&status=${status}` : ''))

export const confirmOrder = (id, userId) =>
  api(`/api/orders/${id}/confirm?user_id=${userId}`, { method: 'POST' })

export const cancelOrder = (id, userId) =>
  api(`/api/orders/${id}/cancel?user_id=${userId}`, { method: 'POST' })

export const requestRefund = (id, userId, reason = '') =>
  api(`/api/orders/${id}/refund?user_id=${userId}`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })

// TF-IDF 语义检索：按语义相似度找演出（kw 支持「摇滚」「孟京辉 话剧」这类自然语言）
export const semanticSearch = (kw, k = 30) =>
  api(`/api/search?kw=${encodeURIComponent(kw)}&k=${k}`)
