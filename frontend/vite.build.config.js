import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

/**
 * 生产构建专用配置（npm run build:web）。
 *
 * 与开发配置的区别：
 * 1. publicDir: false —— public 下只有 164MB 海报，构建时复制毫无必要；
 *    改由后端直接托管 frontend/public/posters，海报只有一份，构建只需几秒。
 * 2. outDir: dist-web —— 与历史遗留的 dist 隔离，避免清空旧目录。
 *
 * 产物：dist-web/index.html + dist-web/assets/*，由 backend/app/main.py 单端口托管。
 */
export default defineConfig({
  plugins: [vue()],
  publicDir: false,
  build: {
    outDir: 'dist-web',
    emptyOutDir: true,
    assetsDir: 'assets',
    chunkSizeWarningLimit: 1200,
  },
})
