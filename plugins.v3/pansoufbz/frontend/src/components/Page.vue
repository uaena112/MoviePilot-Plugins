<template>
  <div class="plugin-page pa-4">
    <v-card variant="flat">
      <v-card-item>
        <template #prepend>
          <v-icon color="primary">mdi-magnify</v-icon>
        </template>
        <v-card-title class="text-subtitle-1 font-weight-bold">盘搜订阅入库</v-card-title>
        <template #append>
          <v-chip size="small" :color="latest?.count ? 'success' : 'default'" variant="tonal">
            {{ latest?.count ? `最近搜到 ${latest.count} 条` : '尚未搜索' }}
          </v-chip>
        </template>
      </v-card-item>
      <v-card-text>
        <v-alert type="info" variant="tonal" density="compact" class="mb-3" icon="mdi-compass-outline">
          搜索入口已经放到 MoviePilot 左侧栏 <strong>「盘搜搜索」</strong>：输入片名搜索盘搜返回全部 115 结果，可复制链接、转存到 115 网盘或免转存分享入库。
        </v-alert>
        <div v-if="latest?.keyword" class="text-body-2">
          最近一次搜索：<strong>《{{ latest.keyword }}》</strong>
          <span class="text-medium-emphasis">（{{ latest.finished_at || '-' }}，{{ latest.count || 0 }} 条）</span>
        </div>
        <div v-if="latest?.error" class="text-error text-body-2 mt-2">上次错误：{{ latest.error }}</div>
      </v-card-text>
      <v-card-actions class="px-4 pb-3">
        <v-btn variant="tonal" color="primary" prepend-icon="mdi-refresh" :loading="loading" @click="loadLatest">刷新</v-btn>
        <v-btn variant="text" prepend-icon="mdi-magnify" @click="openSearchPage">打开盘搜搜索</v-btn>
      </v-card-actions>
    </v-card>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: 'PanSouFBZ' },
})

const latest = ref(null)
const loading = ref(false)

function openSearchPage() {
  window.location.hash = `#/plugin-app/${encodeURIComponent(props.pluginId || 'PanSouFBZ')}/main`
}

async function loadLatest() {
  loading.value = true
  try {
    const data = await props.api.get(`plugin/${encodeURIComponent(props.pluginId || 'PanSouFBZ')}/manual_result`, { feedback: 'silent' })
    if (data && typeof data === 'object' && Object.keys(data).length) latest.value = data
  } catch (err) {
    // 暂无结果
  } finally {
    loading.value = false
  }
}

onMounted(loadLatest)
</script>