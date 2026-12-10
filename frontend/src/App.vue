<script setup>
/**
 * 全局骨架：顶栏 + 路由出口 + 轻提示 + 偏好引导。
 *
 * 设计取向（Linear / 备忘录式）：导航只保留主流程 5 项，其余入口收进头像菜单；
 * 不使用 emoji 图标与彩色强调，靠字重、间距和 1px 分隔线建立层级。
 */
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { store, clearUser } from './store'
import PreferenceGuide from './components/PreferenceGuide.vue'

const router = useRouter()
const route = useRoute()
const kw = ref('')
const menuOpen = ref(false)
const meRef = ref(null)

// 管理端有独立布局（左侧栏），不叠加用户端顶栏与内容边距
const isAdmin = computed(() => route.path.startsWith('/admin'))
// 年度报告是沉浸式全屏页：不要顶栏、不要内容边距，整屏交给报告自己
const isReport = computed(() => route.path.startsWith('/annual'))
const bare = computed(() => isAdmin.value || isReport.value)

// 顶部搜索：回车直达「全部演出」并带上关键词
function goSearch() {
  const k = kw.value.trim()
  if (!k) return
  router.push({ path: '/browse', query: { kw: k } })
  kw.value = ''
}

// 头像菜单：点击页面其他地方自动收起
function onDocClick(e) {
  if (meRef.value && !meRef.value.contains(e.target)) menuOpen.value = false
}
onMounted(() => document.addEventListener('click', onDocClick))
onBeforeUnmount(() => document.removeEventListener('click', onDocClick))

function logout() {
  clearUser()
  menuOpen.value = false
  router.push('/login')
}
</script>

<template>
  <div class="app">
    <header v-if="!bare" class="nav">
      <div class="nav-inner">
        <router-link to="/" class="logo">演票<i class="logo-dot"></i></router-link>

        <nav class="links">
          <router-link to="/" exact-active-class="on">首页</router-link>
          <router-link to="/browse">全部演出</router-link>
          <router-link to="/hot">热门</router-link>
          <router-link to="/taste">口味画像</router-link>
          <router-link to="/orders">我的订单</router-link>
        </nav>

        <div class="search">
          <svg class="ico" viewBox="0 0 16 16" aria-hidden="true">
            <circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" stroke-width="1.4" />
            <path d="M10.5 10.5 L14 14" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
          </svg>
          <input v-model="kw" @keyup.enter="goSearch" type="text" placeholder="搜索演出或艺人" />
        </div>

        <div ref="meRef" class="me">
          <button class="me-btn" :class="{ open: menuOpen }" @click="menuOpen = !menuOpen">
            {{ store.userId ? store.username : '登录' }}
            <svg class="caret" viewBox="0 0 10 6" aria-hidden="true">
              <path d="M1 1 L5 5 L9 1" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
            </svg>
          </button>

          <!-- 次级入口：不放主流程里，避免导航平铺成 7 项 -->
          <div v-if="menuOpen" class="menu">
            <router-link to="/annual" @click="menuOpen = false">我的年度报告</router-link>
            <router-link to="/lab" @click="menuOpen = false">算法实验室</router-link>
            <router-link to="/admin/dashboard" @click="menuOpen = false">管理端</router-link>
            <template v-if="store.userId">
              <span class="sep"></span>
              <button @click="logout">退出登录</button>
            </template>
          </div>
        </div>
      </div>
    </header>

    <main class="content" :class="{ bare }">
      <!-- 管理端是工具型界面：不做页面转场，切换即到位；用户端保留淡入淡出 -->
      <router-view v-if="isAdmin" />
      <router-view v-else v-slot="{ Component }">
        <transition name="page" mode="out-in">
          <component :is="Component" />
        </transition>
      </router-view>
    </main>

    <!-- 全局操作轻提示：收藏 / 评分 / 购票后的即时反馈 -->
    <transition name="toast">
      <div v-if="store.toast" class="toast">{{ store.toast }}</div>
    </transition>

    <!-- 登录后的推荐偏好提示：仅用户端，管理端不弹 -->
    <PreferenceGuide v-if="!bare && store.guideOpen" />
  </div>
</template>

<style scoped>
.nav {
  position: sticky; top: 0; z-index: 50;
  background: rgba(255, 255, 255, 0.92);
  backdrop-filter: saturate(1.6) blur(8px);
  border-bottom: 1px solid var(--card-border);
}
.nav-inner {
  max-width: 1180px; margin: 0 auto; height: 56px;
  display: flex; align-items: center; gap: 26px; padding: 0 20px;
}
.logo {
  display: flex; align-items: center; gap: 5px;
  font-weight: 650; font-size: 16px; letter-spacing: 0.2px; color: var(--text);
  white-space: nowrap;
}
.logo-dot { width: 6px; height: 6px; border-radius: 2px; background: var(--brand); transition: transform 0.15s; }
.logo:hover .logo-dot { transform: scale(1.25); }

.links { display: flex; gap: 20px; }
.links a {
  color: #5a5a66; font-weight: 450; font-size: 13.5px; padding: 4px 0;
  transition: color 0.15s; white-space: nowrap;
}
.links a:hover { color: var(--text); }
.links a.on,
.links a.router-link-exact-active { color: var(--text); font-weight: 550; }

/* 搜索：无边框，只有一根底线，聚焦时变深 */
.search {
  margin-left: auto; display: flex; align-items: center; gap: 7px;
  width: 200px; padding: 5px 2px;
  border-bottom: 1px solid transparent; transition: border-color 0.15s;
}
.search:focus-within { border-bottom-color: #d8d8e0; }
.ico { width: 14px; height: 14px; color: #a0a0ac; flex: 0 0 auto; }
.search input {
  border: none; background: transparent; outline: none; flex: 1; min-width: 0;
  font-size: 13px; color: var(--text);
}
.search input::placeholder { color: #a8a8b4; }

.me { position: relative; flex: 0 0 auto; }
.me-btn {
  display: flex; align-items: center; gap: 5px;
  border: 1px solid var(--card-border); background: #fff; color: #3a3a44;
  font-size: 13px; font-weight: 500; padding: 6px 10px; border-radius: 7px; cursor: pointer;
  max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.me-btn:hover, .me-btn.open { border-color: #d6d6de; color: var(--text); }
.caret { width: 9px; height: 6px; color: #9a9aa6; flex: 0 0 auto; }

.menu {
  position: absolute; right: 0; top: calc(100% + 8px); min-width: 148px;
  background: #fff; border: 1px solid var(--card-border); border-radius: 10px;
  box-shadow: 0 16px 40px rgba(20, 20, 30, 0.12); padding: 5px; z-index: 60;
}
.menu a, .menu button {
  display: block; width: 100%; text-align: left;
  padding: 8px 10px; border: none; background: none; border-radius: 6px;
  font-size: 13px; color: #4a4a55; cursor: pointer;
}
.menu a:hover, .menu button:hover { background: #f5f5f8; color: var(--text); }
.sep { display: block; height: 1px; background: var(--card-border); margin: 5px 4px; }

.content { max-width: 1180px; margin: 0 auto; padding: 26px 20px 64px; }
/* 管理端自带侧栏布局，内容区不再加宽度上限与内边距 */
.content.bare { max-width: none; padding: 0; }

/* 底部居中的轻提示 */
.toast {
  position: fixed; left: 50%; bottom: 42px; transform: translateX(-50%);
  background: rgba(26, 26, 26, 0.92); color: #fff;
  padding: 11px 22px; border-radius: 999px; font-size: 13.5px; font-weight: 500;
  box-shadow: 0 12px 34px rgba(0, 0, 0, 0.2);
  z-index: 999; pointer-events: none; white-space: nowrap;
}
.toast-enter-active, .toast-leave-active { transition: opacity 0.25s ease, transform 0.25s ease; }
.toast-enter-from, .toast-leave-to { opacity: 0; transform: translate(-50%, 14px); }

/* 窄屏：收起搜索框，导航保持 5 项 */
@media (max-width: 900px) {
  .search { display: none; }
  .links { gap: 14px; }
  .links a { font-size: 13px; }
}
@media (max-width: 700px) {
  .nav-inner {
    gap: 12px; padding: 0 12px;
    overflow-x: auto; scrollbar-width: none; -ms-overflow-style: none;
  }
  .nav-inner::-webkit-scrollbar { display: none; }
  .links { gap: 13px; flex: 0 0 auto; }
  .logo { flex: 0 0 auto; }
  .content { padding: 18px 14px 48px; }
}
</style>
