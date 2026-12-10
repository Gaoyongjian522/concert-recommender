<script setup>
/**
 * 管理端独立布局（/admin/*）。
 *
 * 与用户端完全分离：用户端是「浏览内容」的宽版式，管理端是「处理事务」的窄侧栏版式。
 * 侧栏只放 5 个入口，用字重和左侧竖线表示当前页，不用图标、不用彩色底块。
 */
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getAdminToken, clearAdmin } from '../admin'

const route = useRoute()
const router = useRouter()

const MENU = [
  { group: '运营', items: [
    { to: '/admin/dashboard', label: '数据统计' },
    { to: '/admin/concerts', label: '演出管理' },
    { to: '/admin/orders', label: '订单管理' },
  ] },
  { group: '用户与算法', items: [
    { to: '/admin/users', label: '用户管理' },
    { to: '/admin/recommend', label: '算法监控' },
    // 算法实验室（三路召回/权重调试）属于内部工具，只从管理端进入。
    // 它是用户端布局的全屏大屏页（路由不在 /admin 下），这里用新标签页打开：
    // 既不会切走当前后台页面导致侧栏消失，答辩时也方便单独投屏。
    { to: '/lab', label: '算法实验室', ext: true },
  ] },
]

const admin = computed(() => getAdminToken())

const isActive = (to) => route.path === to

function logout() {
  clearAdmin()
  router.replace('/admin/login')
}

// 没登录直接踢回登录页，带上回跳地址
onMounted(() => {
  if (!admin.value) router.replace({ path: '/admin/login', query: { redirect: route.fullPath } })
})
</script>

<template>
  <div class="shell">
    <aside class="side">
      <div class="brand">
        <span class="dot"></span>
        演票 <em>管理端</em>
      </div>

      <nav class="menu">
        <template v-for="g in MENU" :key="g.group">
          <div class="group">{{ g.group }}</div>
          <!-- ext 项是新标签页外链，其余是站内路由 -->
          <template v-for="m in g.items" :key="m.to">
            <a v-if="m.ext" :href="m.to" target="_blank" rel="noopener" class="ext">
              {{ m.label }}<i class="out" aria-hidden="true">↗</i>
            </a>
            <router-link v-else :to="m.to" :class="{ on: isActive(m.to) }">
              {{ m.label }}
            </router-link>
          </template>
        </template>
      </nav>

      <div class="foot">
        <div class="who">{{ admin?.username || 'admin' }} · 管理员</div>
        <router-link to="/" class="plain">← 返回用户端</router-link>
        <button class="plain" @click="logout">退出登录</button>
      </div>
    </aside>

    <main class="stage">
      <router-view />
    </main>
  </div>
</template>

<style scoped>
.shell { min-height: 100vh; display: flex; background: #fafafb; }

.side {
  width: 208px; flex: 0 0 208px; background: #fff;
  border-right: 1px solid var(--card-border);
  display: flex; flex-direction: column; padding: 18px 12px 14px;
  position: sticky; top: 0; height: 100vh; box-sizing: border-box;
}
.brand {
  display: flex; align-items: center; gap: 6px;
  font-size: 14.5px; font-weight: 650; padding: 4px 10px 18px;
}
.brand em { font-style: normal; font-weight: 400; color: #9a9aa6; font-size: 12px; }
.dot { width: 6px; height: 6px; border-radius: 2px; background: var(--brand); }

.menu { display: flex; flex-direction: column; gap: 1px; }
.group {
  font-size: 10.5px; letter-spacing: 0.08em; color: #a4a4b0;
  padding: 12px 10px 4px; text-transform: uppercase;
}
.group:first-child { padding-top: 0; }
.menu a {
  display: block; padding: 7px 10px; border-radius: 6px;
  font-size: 13px; color: #55555f; border-left: 2px solid transparent;
}
.menu a:hover { background: #f6f6f8; color: var(--text); }
.menu a.on { color: var(--text); font-weight: 600; background: #f4f4f7; border-left-color: var(--text); }
/* 外链项（算法实验室）：右侧小箭头提示「会跳到新页面」，不做选中态 */
.menu a.ext { display: flex; align-items: center; justify-content: space-between; }
.menu a.ext .out { font-style: normal; font-size: 10.5px; color: #b6b6c0; }
.menu a.ext:hover .out { color: var(--text); }

.foot { margin-top: auto; display: flex; flex-direction: column; gap: 2px; padding-top: 12px; border-top: 1px solid var(--card-border); }
.who { padding: 0 10px 6px; font-size: 11.5px; color: #a4a4b0; }
.plain {
  display: block; width: 100%; text-align: left; border: none; background: none;
  padding: 7px 10px; border-radius: 6px; font-size: 12.5px; color: #8a8a95; cursor: pointer;
}
.plain:hover { background: #f6f6f8; color: var(--text); }

.stage { flex: 1; min-width: 0; padding: 24px 26px 60px; max-width: 1240px; }

@media (max-width: 820px) {
  .shell { flex-direction: column; }
  .side {
    width: 100%; flex: none; height: auto; position: static;
    border-right: none; border-bottom: 1px solid var(--card-border);
    flex-direction: row; align-items: center; gap: 10px; padding: 10px 12px;
  }
  .brand { padding: 0; white-space: nowrap; }
  .menu { flex-direction: row; overflow-x: auto; }
  .group { display: none; }   /* 窄屏取消分组标题，避免把菜单挤成两行 */
  .menu a { white-space: nowrap; border-left: none; border-bottom: 2px solid transparent; }
  .menu a.on { border-left: none; border-bottom-color: var(--text); background: none; }
  .foot { margin: 0 0 0 auto; flex-direction: row; border: none; padding: 0; }
  .foot .plain { white-space: nowrap; }
  .stage { padding: 16px 14px 40px; }
}
</style>
