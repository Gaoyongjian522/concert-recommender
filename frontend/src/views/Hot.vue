<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { store } from '../store'
import { recommend } from '../api/client'
import ConcertCard from '../components/ConcertCard.vue'
import SectionBanner from '../components/SectionBanner.vue'

const router = useRouter()
const items = ref([])
const error = ref('')

async function load() {
  error.value = ''
  try {
    const r = await recommend({ user_id: store.userId || 0, scene: 'coldstart', k: 12 })
    items.value = r.items
  } catch (e) { error.value = e.message }
}
onMounted(load)

// 收藏/评分/购票均由卡片内部完成，这里只负责打开详情
function open(id) { router.push('/concert/' + id) }
</script>

<template>
  <div>
    <SectionBanner title="热门" />
    <p v-if="error" class="err">{{ error }}</p>
    <div v-else class="card-grid">
      <ConcertCard
        v-for="(it, i) in items"
        :key="it.concert_id"
        :concert="it"
        :reason="it.reason"
        :rank="i + 1"
        @open="open"
      />
    </div>
  </div>
</template>

<style scoped>
.lead { color: var(--muted); margin: 14px 4px 0; font-size: 14px; }
.err { color: var(--brand); margin-top: 12px; }
</style>
