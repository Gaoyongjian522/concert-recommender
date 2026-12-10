<script setup>
import { ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { adminLogin } from '../api/client'
import { setAdmin } from '../admin'
import { showToast } from '../store'

const router = useRouter()
const route = useRoute()
const username = ref('')
const password = ref('')
const loading = ref(false)

async function onSubmit() {
  if (!username.value || !password.value) {
    showToast('请输入账号和密码')
    return
  }
  loading.value = true
  try {
    const data = await adminLogin(username.value.trim(), password.value)
    setAdmin(data.token, data.username)
    showToast('登录成功')
    // 优先回跳 redirect，否则进入管理主界面
    router.replace(route.query.redirect || '/admin/dashboard')
  } catch (e) {
    showToast('登录失败：' + (e.message || ''))
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-wrap">
    <div class="card">
      <div class="brand">管理端</div>
      <p class="sub">演唱会门票个性化推荐系统</p>
      <form @submit.prevent="onSubmit">
        <label>管理员账号</label>
        <input v-model="username" type="text" placeholder="admin" autocomplete="username" />
        <label>密码</label>
        <input v-model="password" type="password" placeholder="••••••" autocomplete="current-password" />
        <button type="submit" :disabled="loading">{{ loading ? '登录中…' : '登 录' }}</button>
      </form>
      <p class="hint">默认账号 admin / admin123（改 .env 的 ADMIN_USERNAME / ADMIN_PASSWORD 可换）</p>
    </div>
  </div>
</template>

<style scoped>
.login-wrap {
  min-height: 70vh; display: flex; align-items: center; justify-content: center;
}
.card {
  width: 360px; background: #fff; border: 1px solid var(--card-border);
  border-radius: 14px; padding: 30px 28px; box-shadow: 0 12px 34px rgba(0,0,0,0.08);
}
.brand { font-size: 22px; font-weight: 800; color: var(--text); }
.sub { color: var(--muted); margin: 6px 0 22px; font-size: 13px; }
label { display: block; font-size: 13px; color: var(--muted); margin: 14px 0 6px; }
input {
  width: 100%; padding: 11px 13px; border-radius: 10px; border: 1px solid var(--card-border);
  background: #f7f7fa; color: var(--text); font-size: 14px; outline: none;
}
input:focus { border-color: var(--brand); background: #fff; }
input::placeholder { color: #a0a0ad; }
button {
  width: 100%; margin-top: 22px; padding: 12px; border: none; border-radius: 10px; cursor: pointer;
  background: var(--brand); color: #fff;
  font-weight: 700; font-size: 15px; transition: background 0.15s;
}
button:hover:not(:disabled) { background: var(--brand-dark); }
button:disabled { opacity: 0.6; cursor: default; }
.hint { color: var(--muted); font-size: 12px; margin-top: 16px; text-align: center; }
</style>
