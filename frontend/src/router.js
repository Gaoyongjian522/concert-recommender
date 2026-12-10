import { createRouter, createWebHistory } from 'vue-router'
import Home from './views/Home.vue'
import ConcertDetail from './views/ConcertDetail.vue'
import Hot from './views/Hot.vue'
import Lab from './views/Lab.vue'
import Dimension from './views/Dimension.vue'
import Browse from './views/Browse.vue'
import Login from './views/Login.vue'
import Taste from './views/Taste.vue'
import AnnualReport from './views/AnnualReport.vue'
import Orders from './views/Orders.vue'
import Admin from './views/Admin.vue'
import AdminOrders from './views/AdminOrders.vue'
import AdminLogin from './views/AdminLogin.vue'
import AdminLayout from './layouts/AdminLayout.vue'

/**
 * 路由按「用户端 / 管理端」两大部分组织：
 *   - 用户端：/、/browse、/concert/:id、/dimension、/taste、/orders …（窄内容区 + 顶部导航）
 *   - 管理端：/admin/*（左侧栏布局，独立于用户端，需管理员 token）
 *
 * 管理端的四个内容页共用 Admin.vue，由路由名决定展示哪一块（见 Admin.vue 的 TAB_BY_ROUTE）；
 * 订单管理是独立组件，因为它是新增的业务页面，逻辑与只读看板差别较大。
 */
const routes = [
  { path: '/', name: 'home', component: Home },
  { path: '/concert/:id', name: 'detail', component: ConcertDetail },
  { path: '/hot', name: 'hot', component: Hot },
  { path: '/browse', name: 'browse', component: Browse },
  { path: '/lab', name: 'lab', component: Lab },
  { path: '/dimension', name: 'dimension', component: Dimension },
  { path: '/taste', name: 'taste', component: Taste },
  // 年度报告：沉浸式全屏页，独立于常规内容区（见 App.vue 的 bare 模式）
  { path: '/annual', name: 'annual', component: AnnualReport },
  { path: '/orders', name: 'orders', component: Orders },
  { path: '/login', name: 'login', component: Login },

  // 管理端登录（公开）
  { path: '/admin/login', name: 'admin-login', component: AdminLogin },

  // 管理端主界面：左侧栏 + 内容区
  {
    path: '/admin',
    component: AdminLayout,
    children: [
      { path: '', redirect: '/admin/dashboard' },
      { path: 'dashboard', name: 'admin-dashboard', component: Admin },
      { path: 'concerts', name: 'admin-concerts', component: Admin },
      { path: 'orders', name: 'admin-orders', component: AdminOrders },
      { path: 'users', name: 'admin-users', component: Admin },
      { path: 'recommend', name: 'admin-recommend', component: Admin },
    ],
  },
]

export default createRouter({
  history: createWebHistory(),
  routes,
})
