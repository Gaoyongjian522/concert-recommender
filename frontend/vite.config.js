import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 前端开发服务器运行在 5173，后端 API 在 8000。
// host: true 让同局域网的其他设备（手机/笔记本）也能通过本机 IP 访问；
// proxy 把 /api 转发到后端，前端用相对路径调用即可，免去写死后端地址。
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    host: true,
    // 允许任意主机访问（含 cpolar 等内网穿透随机子域名）；仅开发演示用
    allowedHosts: true,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
