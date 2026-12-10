// 后端管理系统：管理员 token 的本地持久化（轻量，不进全局响应式 store）。
const KEY = 'cr_admin'

export function getAdminToken() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || 'null')
    return v && v.token ? v : null
  } catch (e) {
    return null
  }
}

export function setAdmin(token, username) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ token, username }))
  } catch (e) {
    /* 隐私模式忽略 */
  }
}

export function clearAdmin() {
  try { localStorage.removeItem(KEY) } catch (e) {}
}

export function isAdmin() {
  return !!getAdminToken()
}
