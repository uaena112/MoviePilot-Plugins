<template>
  <div class="pansou-search-page pa-4 pa-md-6">
    <div class="d-flex flex-wrap align-center justify-space-between mb-4 ga-3">
      <div>
        <div class="text-h5 font-weight-bold">
          <v-icon color="primary" class="mr-2">mdi-magnify</v-icon>盘搜搜索
        </div>
        <div class="text-body-2 text-medium-emphasis mt-1">
          手动搜索盘搜 115 分享，或直接调用 FBZ 资源源（HDHive 缺集补缺）；结果可复制、免转存分享入库或转存到网盘。
        </div>
      </div>
      <v-chip v-if="state?.count" color="primary" variant="tonal" size="small">
        {{ state.count }} 条结果
      </v-chip>
    </div>

    <v-card variant="flat" rounded="lg" class="pa-3 pa-md-4 mb-4 search-card">
      <div class="d-flex flex-column flex-md-row ga-3 align-stretch align-md-center">
        <v-btn-toggle
          v-model="searchSource"
          mandatory
          divided
          variant="outlined"
          color="primary"
          class="source-toggle"
        >
          <v-btn value="pansou" prepend-icon="mdi-cloud-search-outline">盘搜 115</v-btn>
          <v-btn value="fbz" prepend-icon="mdi-database-search-outline">FBZ 资源源</v-btn>
        </v-btn-toggle>
        <v-text-field
          v-model="keyword"
          label="片名 / 关键词"
          placeholder="例如：庆余年 第二季、沙丘 2024"
          variant="outlined"
          density="comfortable"
          hide-details
          clearable
          autofocus
          class="flex-grow-1"
          :disabled="searching"
          @keyup.enter="doSearch"
        />
        <v-btn
          color="primary"
          size="large"
          rounded="lg"
          height="48"
          :loading="searching"
          :disabled="searching"
          prepend-icon="mdi-magnify"
          @click="doSearch"
        >
          搜索
        </v-btn>
      </div>
    </v-card>

    <v-alert
      v-if="state && state.source !== 'fbz' && state.cloud115Configured === false"
      type="info"
      variant="tonal"
      density="compact"
      class="mb-4"
      icon="mdi-cloud-alert"
    >
      还没有配置 115 Cookie / 转存目录，点「转存到 115 网盘」会失败；可在搜索时切到「FBZ 资源源」，或在插件设置的「115 网盘原生转存」里填写 Cookie。
    </v-alert>

    <v-alert
      v-if="searchSource === 'fbz' && state && state.fbzSourceConfigured === false"
      type="warning"
      variant="tonal"
      density="compact"
      class="mb-4"
      icon="mdi-database-alert-outline"
    >
      还没有配置 FBZ 地址 / API Token，FBZ 资源源搜索和入库需要先在插件设置里填写。
    </v-alert>

    <v-alert v-if="errorMessage" type="error" variant="tonal" class="mb-4" closable @click:close="errorMessage = ''">
      {{ errorMessage }}
    </v-alert>

    <div v-if="state && (state.keyword || state.finished_at)" class="d-flex flex-wrap align-center ga-2 mb-3 text-caption text-medium-emphasis">
      <template v-if="state.keyword">
        <v-chip size="x-small" variant="tonal" prepend-icon="mdi-format-quote-close">《{{ state.keyword }}》</v-chip>
      </template>
      <template v-if="state.finished_at">
        <span>{{ state.finished_at }}</span>
      </template>
      <template v-if="state.duration_seconds">
        <span>· 耗时 {{ state.duration_seconds }} 秒</span>
      </template>
      <v-btn
        v-if="state.keyword"
        size="small"
        variant="text"
        prepend-icon="mdi-refresh"
        :loading="searching"
        @click="searchWith(state.keyword)"
      >
        重搜
      </v-btn>
    </div>

    <v-skeleton-loader v-if="searching" type="list-item-three-line@4" class="mb-4" />

    <template v-else>
      <v-alert
        v-if="!state || !state.keyword"
        type="info"
        variant="tonal"
        border="start"
        class="mb-4"
      >
        输入片名或关键词点搜索：盘搜模式返回 115 分享链接，FBZ 资源源模式会先匹配 TMDB 条目再返回可入库资源。
      </v-alert>

      <v-alert
        v-else-if="state.error"
        type="error"
        variant="tonal"
        class="mb-4"
      >
        搜索失败：{{ state.error }}
      </v-alert>

      <v-alert
        v-else-if="!items.length"
        type="warning"
        variant="tonal"
        class="mb-4"
      >
        《{{ state.keyword }}》没有搜到可用资源，换个关键词或稍后再试。
      </v-alert>

      <div v-else class="result-list">
        <v-card
          v-for="(item, index) in items"
          :key="item.slug || item.shareCode || index"
          variant="outlined"
          rounded="lg"
          class="mb-3 result-item"
          :class="{ 'is-invalid': item.kind === 'fbz' && item.validateStatus === 'invalid' }"
        >
          <v-card-text class="pb-2">
            <div class="d-flex align-start ga-2">
              <v-chip size="x-small" color="primary" variant="flat" class="mt-1">{{ index + 1 }}</v-chip>
              <div class="flex-grow-1 min-width-0">
                <div class="text-subtitle-1 font-weight-medium text-wrap">{{ item.note || item.title || item.shareCode || '未命名资源' }}</div>
                <div class="d-flex flex-wrap align-center ga-2 mt-2">
                  <template v-if="item.kind === 'fbz'">
                    <v-chip v-if="item.panLabel" size="x-small" color="primary" variant="tonal">{{ item.panLabel }}</v-chip>
                    <v-chip v-if="item.pointsLabel" size="x-small" color="secondary" variant="tonal">{{ item.pointsLabel }}</v-chip>
                    <v-chip v-if="item.shareSize" size="x-small" variant="outlined">{{ item.shareSize }}</v-chip>
                    <v-chip v-if="item.validateStatus === 'invalid'" size="x-small" color="error" variant="tonal">已失效</v-chip>
                    <v-chip v-else-if="item.validateStatus === 'valid'" size="x-small" color="success" variant="tonal">有效</v-chip>
                    <v-chip v-if="item.supportedByFbz === false" size="x-small" color="warning" variant="tonal">FBZ 不支持</v-chip>
                    <span v-if="item.matchedTitle" class="text-caption text-medium-emphasis">{{ item.matchedTitle }} · {{ item.mediaType === 'tv' ? '剧集' : '电影' }}</span>
                  </template>
                  <template v-else>
                    <v-chip v-if="item.password" size="x-small" color="secondary" variant="tonal">
                      提取码 {{ item.password }}
                    </v-chip>
                    <v-chip v-if="item.shareCode" size="x-small" variant="outlined">115 · {{ item.shareCode }}</v-chip>
                    <span v-if="item.datetime" class="text-caption text-medium-emphasis">{{ item.datetime }}</span>
                  </template>
                </div>
                <div v-if="item.kind === 'fbz' && item.tags?.length" class="d-flex flex-wrap ga-1 mt-2">
                  <v-chip v-for="(tag, ti) in item.tags" :key="ti" size="x-small" variant="tonal">
                    {{ typeof tag === 'object' ? (tag.label || '') : tag }}
                  </v-chip>
                </div>
                <div v-if="item.remark" class="text-caption text-medium-emphasis mt-2">{{ item.remark }}</div>
                <div class="link-box mt-2">
                  <span class="link-text">{{ item.kind === 'fbz' ? (item.copyText || item.url || item.slug) : item.url }}</span>
                </div>
              </div>
            </div>
          </v-card-text>
          <v-card-actions class="pt-0 px-4 pb-3 flex-wrap ga-2">
            <v-btn
              size="small"
              variant="tonal"
              color="primary"
              prepend-icon="mdi-content-copy"
              @click="copyLink(item)"
            >
              {{ item.kind === 'fbz' && !item.url ? '复制资源信息' : '复制链接' }}
            </v-btn>
            <v-btn
              size="small"
              variant="flat"
              color="primary"
              prepend-icon="mdi-cloud-upload-outline"
              :loading="isPushing(index, 'transfer')"
              :disabled="isPushing(index, 'transfer') || isPushing(index, 'share') || item.supportedByFbz === false"
              @click="pushShare(item, index, 'transfer')"
            >
              {{ item.kind === 'fbz' ? '转存到云盘' : '转存到 115 网盘' }}
            </v-btn>
            <v-btn
              size="small"
              variant="outlined"
              color="secondary"
              prepend-icon="mdi-link-variant-plus"
              :loading="isPushing(index, 'share')"
              :disabled="isPushing(index, 'transfer') || isPushing(index, 'share') || item.supportedByFbz === false"
              @click="pushShare(item, index, 'share')"
            >
              免转存分享入库
            </v-btn>
            <template v-if="pushResults[index]">
              <v-chip
                size="small"
                :color="pushResults[index].ok ? 'success' : 'error'"
                variant="tonal"
                :prepend-icon="pushResults[index].ok ? 'mdi-check-circle' : 'mdi-alert-circle'"
              >
                {{ pushResults[index].message }}
              </v-chip>
            </template>
          </v-card-actions>
        </v-card>
      </div>
    </template>

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="2200" location="bottom">
      {{ snackbar.text }}
    </v-snackbar>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: 'PanSouFBZ' },
  navKey: { type: String, default: 'main' },
})

const keyword = ref('')
const searchSource = ref('pansou')
const searching = ref(false)
const errorMessage = ref('')
const state = ref(null)
const pushing = reactive({})
const pushResults = reactive({})
const snackbar = reactive({ show: false, text: '', color: 'success' })

const items = computed(() => (Array.isArray(state.value?.items) ? state.value.items : []))

function basePath() {
  return `plugin/${encodeURIComponent(props.pluginId || 'PanSouFBZ')}`
}

function toast(text, color = 'success') {
  snackbar.text = text
  snackbar.color = color
  snackbar.show = true
}

async function loadLatest() {
  try {
    const data = await props.api.get(`${basePath()}/manual_result`, { feedback: 'silent' })
    if (data && typeof data === 'object' && Object.keys(data).length) {
      state.value = data
      if (!keyword.value && data.keyword) keyword.value = data.keyword
      if (data.source || data.defaultSource) searchSource.value = data.source || data.defaultSource
    }
  } catch (err) {
    // 首次使用还没有结果文件，静默忽略
  }
}

async function doSearch() {
  const kw = String(keyword.value || '').trim()
  if (!kw) {
    errorMessage.value = '请先输入片名或关键词'
    return
  }
  await searchWith(kw)
}

async function searchWith(kw) {
  const text = String(kw || '').trim()
  if (!text || searching.value) return
  keyword.value = text
  searching.value = true
  errorMessage.value = ''
  pushResults && Object.keys(pushResults).forEach(k => delete pushResults[k])
  try {
    const data = await props.api.post(`${basePath()}/manual_search`, null, {
      params: { keyword: text, source: searchSource.value },
      feedback: 'silent',
      timeout: 180000,
    })
    state.value = data || {}
    const src = data?.source || searchSource.value
    const unit = src === 'fbz' ? '条 FBZ 资源' : '条 115 分享'
    toast(`《${text}》搜到 ${Number(data?.count || 0)} ${unit}`)
  } catch (err) {
    errorMessage.value = err?.message ? String(err.message) : String(err)
  } finally {
    searching.value = false
  }
}

async function copyText(text) {
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch (err) {
    // HTTP 局域网下 Clipboard API 不可用，走兜底
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', 'readonly')
    ta.style.position = 'fixed'
    ta.style.top = '-1000px'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch (err) {
    return false
  }
}

async function copyLink(item) {
  const text = item.kind === 'fbz' ? (item.url || item.copyText || item.title || '') : (item.url || '')
  const ok = await copyText(text)
  const label = item.kind === 'fbz' && !item.url ? '资源信息' : '分享链接'
  toast(ok ? `${label}已复制` : '复制失败，请长按内容手动复制', ok ? 'success' : 'warning')
}

function pushKey(index) {
  return String(index)
}

function isPushing(index, mode) {
  return pushing[`${index}:${mode}`] === true
}

async function pushShare(item, index, mode) {
  const key = pushKey(index)
  const flag = `${index}:${mode}`
  if (pushing[flag]) return
  pushing[flag] = true
  try {
    const params = {
      url: item.url || '',
      password: item.password || '',
      note: item.note || '',
      mode,
      source: item.kind === 'fbz' ? 'fbz' : 'pansou',
    }
    if (item.kind === 'fbz') {
      Object.assign(params, {
        provider_id: item.providerId || '',
        slug: item.slug || '',
        pan_type: item.panType || '',
        media_type: item.mediaType || '',
        tmdb_id: item.tmdbId || '',
        series_id: item.seriesId ?? '',
        resource_title: item.title || '',
        expected_points: item.effectivePoints || 0,
        title: item.title || '',
        subfolder_name: item.title || '',
      })
    }
    const data = await props.api.post(`${basePath()}/push`, null, {
      params,
      feedback: 'silent',
      timeout: 190000,
    })
    const message = data?.message || (mode === 'transfer' ? '已提交转存' : '已推送到 FBZ')
    pushResults[key] = { ok: true, message }
    toast(message)
  } catch (err) {
    const message = err?.message ? String(err.message) : String(err)
    pushResults[key] = { ok: false, message }
    toast(message, 'error')
  } finally {
    pushing[flag] = false
  }
}

onMounted(loadLatest)
</script>

<style scoped>
.source-toggle {
  height: 48px;
  flex-shrink: 0;
}
.source-toggle :deep(.v-btn) {
  height: 48px;
}
.is-invalid {
  opacity: 0.65;
}
.search-card {
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}
.result-item {
  transition: box-shadow 0.15s ease;
}
.result-item:hover {
  box-shadow: 0 3px 12px rgba(0, 0, 0, 0.08);
}
.min-width-0 {
  min-width: 0;
}
.link-box {
  background: rgba(var(--v-theme-primary), 0.06);
  border: 1px solid rgba(var(--v-theme-primary), 0.16);
  border-radius: 8px;
  padding: 8px 10px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.5;
  word-break: break-all;
  user-select: all;
}
.link-text {
  user-select: all;
}
</style>