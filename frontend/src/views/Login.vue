<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { store, setUser, openGuide } from '../store'
import { register, login } from '../api/client'

const router = useRouter()
const mode = ref('login') // 'login' 登录 | 'register' 注册

const username = ref('')
const password = ref('')
const city = ref('')
const error = ref('')
const info = ref('')

function switchMode(m) {
  mode.value = m
  error.value = ''
  info.value = ''
}

async function doLogin() {
  error.value = ''
  info.value = ''
  try {
    const u = await login({ username: username.value, password: password.value })
    setUser(u) // 写入并持久化，刷新页面也保持登录
    openGuide() // 主动登录一律拉起偏好提示（自动体验登录按会话规则）
    info.value = '登录成功，正在进入…'
    setTimeout(() => router.push('/'), 600)
  } catch (e) { error.value = e.message }
}

async function doRegister() {
  error.value = ''
  info.value = ''
  try {
    const u = await register({ username: username.value, password: password.value, city: city.value })
    setUser(u)
    openGuide()
    info.value = '注册成功，正在进入…'
    setTimeout(() => router.push('/'), 600)
  } catch (e) { error.value = e.message }
}

// 体验账号：走真实登录接口拿到准确的账号 id，再持久化保存
async function demoLogin(n) {
  error.value = ''
  const name = 'user_' + String(n - 1).padStart(3, '0')
  try {
    const u = await login({ username: name, password: '123456' })
    setUser(u)
    openGuide()
    info.value = '已以体验账号登录，正在进入…'
    setTimeout(() => router.push('/'), 600)
  } catch (e) {
    error.value = e.message
  }
}
</script>

<template>
  <div class="login">
    <div class="hero">
      <div class="emoji">🎫</div>
      <h2>欢迎来到演票推荐</h2>
      <p>登录后，为你推荐最对胃口的现场演出</p>
    </div>

    <!-- 登录 / 注册 切换 -->
    <div class="tabs">
      <button class="tab" :class="{ active: mode === 'login' }" @click="switchMode('login')">登录</button>
      <button class="tab" :class="{ active: mode === 'register' }" @click="switchMode('register')">注册</button>
    </div>

    <div class="form">
      <input v-model="username" placeholder="用户名 / 昵称" />
      <input v-model="password" type="password" placeholder="密码" />
      <input
        v-if="mode === 'register'"
        v-model="city"
        placeholder="常看演出的城市（选填，用于同城推荐）"
      />

      <button class="btn" v-if="mode === 'login'" @click="doLogin">登录并进入</button>
      <button class="btn" v-else @click="doRegister">注册并进入</button>
    </div>

    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="info" class="ok">{{ info }}</p>

    <p v-if="mode === 'login'" class="tip">
      忘记密码？演示系统可直接选下方体验账号，或切换「注册」换一个新昵称。
    </p>

    <div class="divider"><span>或者</span></div>
    <p class="hint">不想注册？直接选个体验账号进去看看：</p>
    <div class="demo">
      <button v-for="n in 5" :key="n" class="pill" @click="demoLogin(n)">体验账号 {{ n }}</button>
    </div>
  </div>
</template>

<style scoped>
.login { max-width: 440px; margin: 10px auto 0; }
.hero {
  text-align: center; padding: 30px 20px; border-radius: 12px; margin-bottom: 18px;
  background: linear-gradient(120deg, #fff0f3, #ffe3e9);
  border: 1px solid var(--card-border);
}
.hero .emoji { font-size: 52px; }
.hero h2 { margin: 8px 0 4px; font-size: 22px; color: var(--text); }
.hero p { margin: 0; color: var(--muted); font-size: 14px; }

.tabs { display: flex; gap: 8px; margin-bottom: 14px; }
.tab {
  flex: 1; padding: 10px; border-radius: 10px; cursor: pointer; font-size: 14px;
  border: 1px solid var(--card-border); background: #fff; color: #555;
  transition: 0.15s;
}
.tab:hover { border-color: var(--brand); color: var(--brand); }
.tab.active {
  background: var(--brand); border-color: var(--brand); color: #fff; font-weight: 600;
}

.form { display: flex; flex-direction: column; gap: 10px; }
.form input {
  padding: 11px 13px; border-radius: 10px; border: 1px solid var(--card-border);
  background: #fff; color: var(--text); font-size: 14px; outline: none;
}
.form input::placeholder { color: #a0a0ad; }
.form input:focus { border-color: var(--brand); }
.form .btn { margin-top: 4px; }

.err { color: var(--brand); margin-top: 10px; text-align: center; }
.ok { color: #1e8e5a; margin-top: 10px; text-align: center; }
.tip { color: var(--muted); font-size: 12px; margin: 8px 0 0; text-align: center; line-height: 1.5; }

.divider { display: flex; align-items: center; gap: 12px; color: var(--muted); margin: 22px 0 12px; font-size: 13px; }
.divider::before, .divider::after { content: ''; flex: 1; height: 1px; background: var(--card-border); }
.hint { color: var(--muted); font-size: 13px; margin: 0 0 12px; }
.demo { display: flex; gap: 8px; flex-wrap: wrap; }
.pill {
  border: 1px solid var(--card-border); background: #fff; color: #444;
  font-size: 13px; padding: 8px 14px; border-radius: 999px; cursor: pointer; transition: 0.15s;
}
.pill:hover { background: var(--brand-soft); border-color: var(--brand); color: var(--brand); }
</style>
