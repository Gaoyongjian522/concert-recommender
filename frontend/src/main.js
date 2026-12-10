import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import './style.css'
import { initStore } from './store'

const app = createApp(App)

// 全局点击波纹特效：任何带 v-ripple 的元素点击时产生水波纹
app.directive('ripple', {
  mounted(el) {
    const style = getComputedStyle(el)
    if (style.position === 'static') el.style.position = 'relative'
    el.style.overflow = 'hidden'
    el.addEventListener('pointerdown', (e) => {
      const rect = el.getBoundingClientRect()
      const size = Math.max(rect.width, rect.height)
      const span = document.createElement('span')
      span.className = 'ripple-wave'
      span.style.width = span.style.height = size + 'px'
      span.style.left = (e.clientX - rect.left - size / 2) + 'px'
      span.style.top = (e.clientY - rect.top - size / 2) + 'px'
      el.appendChild(span)
      span.addEventListener('animationend', () => span.remove())
    })
  },
})

app.use(router)

// 先确保已有一个可用账号（自动登录体验账号），再挂载页面。
// 这样各页面一进来就能拿到 userId，不会因「未登录」而空白或按钮失效。
initStore().finally(() => {
  app.mount('#app')
})
