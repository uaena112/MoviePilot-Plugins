<template>
  <div class="plugin-config">
    <v-card variant="flat">
      <v-card-item>
        <template #prepend>
          <v-icon color="primary">mdi-cog-outline</v-icon>
        </template>
        <v-card-title class="text-subtitle-1 font-weight-bold">盘搜订阅入库 · 插件配置</v-card-title>
      </v-card-item>
      <v-card-text class="overflow-y-auto config-body">
        <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mb-3">{{ error }}</v-alert>

        <v-form ref="form" @submit.prevent="saveConfig">
          <div class="section-title">基本设置</div>
          <v-row dense>
            <v-col cols="12" md="4">
              <v-switch v-model="config.enabled" label="启用插件" color="primary" hide-details inset />
            </v-col>
            <v-col cols="12" md="4">
              <v-switch v-model="config.notify" label="完成后发送通知" color="primary" hide-details inset />
            </v-col>
            <v-col cols="12" md="4">
              <v-switch v-model="config.onlyonce" label="保存后立即搜索一次" color="primary" hide-details inset />
            </v-col>
            <v-col cols="12" md="6">
              <v-text-field
                v-model="config.cron_search"
                label="定时搜索入库"
                placeholder="0 */6 * * *"
                variant="outlined"
                density="compact"
                hint="5 位 cron 表达式，留空不定时"
                persistent-hint
              />
            </v-col>
            <v-col cols="12" md="6">
              <v-text-field
                v-model="config.cron_check"
                label="定时失效巡检"
                placeholder="*/10 * * * *"
                variant="outlined"
                density="compact"
                hint="读取 FBZ 挂载状态，失效自动重搜换链，留空不定时"
                persistent-hint
              />
            </v-col>
          </v-row>

          <div class="section-title">搜索与自动入库</div>
          <v-row dense>
            <v-col cols="12" md="4">
              <v-select
                v-model="config.search_source"
                label="默认搜索来源"
                :items="searchSources"
                item-title="title"
                item-value="value"
                variant="outlined"
                density="compact"
                hint="手动搜索页可临时切换；自动订阅搜索沿用此来源"
                persistent-hint
              />
            </v-col>
            <v-col cols="12" md="4">
              <v-select
                v-model="config.auto_delivery"
                label="自动入库方式"
                :items="autoDeliveries"
                item-title="title"
                item-value="value"
                variant="outlined"
                density="compact"
                hint="盘搜来源：转存用 115 Cookie；FBZ 来源：调用 FBZ 资源补全转存"
                persistent-hint
              />
            </v-col>
            <v-col cols="12" md="4">
              <v-text-field
                v-model="config.fbz_source_provider"
                label="FBZ 资源源插件 ID（可选）"
                variant="outlined"
                density="compact"
                placeholder="community.source.hdhive"
                hint="留空自动选择 FBZ 里第一个可用资源补全插件"
                persistent-hint
              />
            </v-col>
            <v-col cols="12" md="4">
              <v-text-field
                v-model="config.fbz_account"
                label="FBZ 云盘账号（可选）"
                variant="outlined"
                density="compact"
                placeholder="v1:账号ID 或留空自动选择"
                hint="对应 FBZ 缺集与订阅里绑定的保存账号；转存和免转存会各自匹配"
                persistent-hint
              />
            </v-col>
            <v-col cols="12" md="4">
              <v-text-field
                v-model="config.fbz_library_id"
                label="FBZ 目标媒体库 ID（可选）"
                variant="outlined"
                density="compact"
                placeholder="留空按电影/剧集自动匹配"
                persistent-hint
              />
            </v-col>
            <v-col cols="12" md="4">
              <v-text-field
                v-model="config.fbz_target_dir_id"
                label="FBZ 目标目录 ID"
                variant="outlined"
                density="compact"
                placeholder="0"
                hint="FBZ 账号里的保存目录 ID，0 表示根目录"
                persistent-hint
              />
            </v-col>
          </v-row>

          <div class="section-title">盘搜（PanSou）</div>
          <v-row dense>
            <v-col cols="12" md="8">
              <v-text-field
                v-model="config.pansou_url"
                label="盘搜地址"
                variant="outlined"
                density="compact"
                hint="可填多个，逗号分隔；留空用内置社区实例（建议自建）"
                persistent-hint
              />
            </v-col>
            <v-col cols="12" md="4">
              <v-text-field
                v-model="config.pansou_token"
                label="盘搜访问令牌"
                variant="outlined"
                density="compact"
                :type="showToken ? 'text' : 'password'"
                :append-inner-icon="showToken ? 'mdi-eye-off' : 'mdi-eye'"
                hint="自建实例未开鉴权时留空"
                persistent-hint
                @click:append-inner="showToken = !showToken"
              />
            </v-col>
            <v-col cols="12" md="6">
              <v-text-field
                v-model="config.pansou_proxy"
                label="盘搜代理"
                variant="outlined"
                density="compact"
                hint="可选，如 http://192.168.1.2:7890"
                persistent-hint
              />
            </v-col>
            <v-col cols="12" md="3">
              <v-text-field v-model.number="config.pansou_timeout" label="单请求超时（秒）" type="number" variant="outlined" density="compact" hide-details />
            </v-col>
            <v-col cols="12" md="3">
              <v-text-field v-model.number="config.max_candidates" label="每个订阅试几个候选" type="number" variant="outlined" density="compact" hide-details />
            </v-col>
            <v-col cols="12" md="6">
              <v-combobox
                v-model="config.pansou_channels"
                label="指定频道"
                multiple
                chips
                clearable
                variant="outlined"
                density="compact"
                hint="留空用盘搜默认频道；输入后回车"
                persistent-hint
              />
            </v-col>
            <v-col cols="12" md="6">
              <v-combobox
                v-model="config.pansou_plugins"
                label="指定插件源"
                multiple
                chips
                clearable
                variant="outlined"
                density="compact"
                hint="留空用盘搜全部插件源"
                persistent-hint
              />
            </v-col>
          </v-row>

          <div class="section-title">FBZ（115 分享入库）</div>
          <v-row dense>
            <v-col cols="12" md="6">
              <v-text-field
                v-model="config.fbz_url"
                label="FBZ 地址"
                variant="outlined"
                density="compact"
                hint="例如 http://192.168.10.8:8888，不要带路径"
                persistent-hint
              />
            </v-col>
            <v-col cols="12" md="6">
              <v-text-field
                v-model="config.fbz_token"
                label="FBZ API Token"
                variant="outlined"
                density="compact"
                :type="showFbzToken ? 'text' : 'password'"
                :append-inner-icon="showFbzToken ? 'mdi-eye-off' : 'mdi-eye'"
                hint="后台「通用与系统 → API 令牌」生成，需要 admin 权限"
                persistent-hint
                @click:append-inner="showFbzToken = !showFbzToken"
              />
            </v-col>
            <v-col cols="12" md="3">
              <v-select
                v-model="config.fbz_library_type"
                label="入库库类型"
                :items="libraryTypes"
                item-title="title"
                item-value="value"
                variant="outlined"
                density="compact"
                hide-details
              />
            </v-col>
            <v-col cols="12" md="3">
              <v-select
                v-model="config.fbz_nfo_source"
                label="NFO 来源"
                :items="nfoSources"
                item-title="title"
                item-value="value"
                variant="outlined"
                density="compact"
                hide-details
              />
            </v-col>
            <v-col cols="12" md="3">
              <v-select
                v-model="config.fbz_import_policy"
                label="重复策略"
                :items="importPolicies"
                item-title="title"
                item-value="value"
                variant="outlined"
                density="compact"
                hide-details
              />
            </v-col>
            <v-col cols="12" md="3">
              <v-text-field v-model.number="config.max_items" label="每轮最多处理订阅数" type="number" variant="outlined" density="compact" hide-details />
            </v-col>
            <v-col cols="12" md="3">
              <v-switch v-model="config.fbz_is_adult" label="标记为成人内容" color="primary" hide-details inset />
            </v-col>
            <v-col cols="12" md="3">
              <v-switch v-model="config.fbz_auto_probe" label="入库后探测媒体信息" color="primary" hide-details inset />
            </v-col>
            <v-col cols="12" md="3">
              <v-switch v-model="config.replace_expired" label="分享失效自动换新链接" color="primary" hide-details inset />
            </v-col>
            <v-col cols="12" md="3">
              <v-switch v-model="config.use_sub_rule" label="套用订阅的包含/排除/分辨率规则" color="primary" hide-details inset />
            </v-col>
          </v-row>

          <div class="section-title">115 网盘原生转存（手动推送时使用）</div>
          <v-row dense>
            <v-col cols="12" md="8">
              <v-text-field
                v-model="config.cloud115_cookie"
                label="115 Cookie"
                variant="outlined"
                density="compact"
                :type="showCookie ? 'text' : 'password'"
                :append-inner-icon="showCookie ? 'mdi-eye-off' : 'mdi-eye'"
                hint="需要包含 UID、CID、SEID 的 115 网页 Cookie；用于把分享转存进自己的 115 网盘"
                persistent-hint
                autocomplete="off"
                @click:append-inner="showCookie = !showCookie"
              />
            </v-col>
            <v-col cols="12" md="4">
              <v-text-field
                v-model="config.cloud115_target_cid"
                label="转存目标目录 ID"
                variant="outlined"
                density="compact"
                placeholder="0"
                hint="115 目标文件夹的 cid，0 表示根目录"
                persistent-hint
              />
            </v-col>
          </v-row>

          <div class="section-title">匹配策略</div>
          <v-row dense>
            <v-col cols="12" md="4">
              <v-switch v-model="config.match_strict" label="严格匹配（年份/季不符即淘汰）" color="primary" hide-details inset />
            </v-col>
            <v-col cols="12" md="4">
              <v-switch v-model="config.include_season" label="搜索关键词带季标记（如 S02）" color="primary" hide-details inset />
            </v-col>
            <v-col cols="12" md="4">
              <v-text-field v-model.number="config.min_score" label="最低分线" type="number" variant="outlined" density="compact" hint="标题命中得 4 分，越高越优先" persistent-hint />
            </v-col>
          </v-row>
        </v-form>
      </v-card-text>
      <v-divider />
      <v-card-actions class="px-4 py-3">
        <v-btn variant="text" @click="emit('close')">关闭</v-btn>
        <v-spacer />
        <v-btn variant="tonal" color="primary" prepend-icon="mdi-refresh" @click="resetForm">恢复默认</v-btn>
        <v-btn color="primary" prepend-icon="mdi-content-save-outline" :loading="saving" @click="saveConfig">保存</v-btn>
      </v-card-actions>
    </v-card>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'

const props = defineProps({
  initialConfig: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['save', 'close'])

const defaults = {
  enabled: false,
  notify: true,
  onlyonce: false,
  cron_search: '0 */6 * * *',
  cron_check: '*/10 * * * *',
  pansou_url: '',
  pansou_proxy: '',
  pansou_token: '',
  pansou_channels: [],
  pansou_plugins: [],
  pansou_timeout: 20,
  max_candidates: 3,
  max_items: 20,
  manual_keyword: '',
  search_source: 'pansou',
  auto_delivery: 'share',
  fbz_source_provider: '',
  fbz_account: '',
  fbz_library_id: '',
  fbz_target_dir_id: '0',
  fbz_url: '',
  fbz_token: '',
  fbz_library_type: 'mixed',
  fbz_nfo_source: 'cloud',
  fbz_import_policy: 'keep_best',
  fbz_is_adult: false,
  fbz_auto_probe: true,
  cloud115_cookie: '',
  cloud115_target_cid: '0',
  match_strict: true,
  include_season: true,
  use_sub_rule: true,
  min_score: 4,
  replace_expired: true,
}

const config = reactive({ ...defaults })
const form = ref(null)
const error = ref('')
const saving = ref(false)
const showToken = ref(false)
const showFbzToken = ref(false)
const showCookie = ref(false)

const searchSources = [
  { title: '盘搜 PanSou（115 分享链接）', value: 'pansou' },
  { title: 'FBZ 资源源（HDHive 缺集补缺）', value: 'fbz' },
]
const autoDeliveries = [
  { title: '免转存分享入库', value: 'share' },
  { title: '自动转存到网盘', value: 'transfer' },
]
const libraryTypes = [
  { title: '混合（mixed）', value: 'mixed' },
  { title: '电影（movie）', value: 'movie' },
  { title: '剧集（tv）', value: 'tv' },
]
const nfoSources = [
  { title: '云盘内（cloud）', value: 'cloud' },
  { title: '本地（local）', value: 'local' },
  { title: '不取（none）', value: 'none' },
]
const importPolicies = [
  { title: '保留最佳（keep_best）', value: 'keep_best' },
  { title: '跳过重复（skip_duplicate）', value: 'skip_duplicate' },
  { title: '覆盖（overwrite）', value: 'overwrite' },
]

function applyConfig(source) {
  Object.keys(defaults).forEach(key => {
    if (source && key in source && source[key] !== null && source[key] !== undefined) {
      if (Array.isArray(defaults[key])) {
        config[key] = Array.isArray(source[key]) ? [...source[key]] : []
      } else {
        config[key] = source[key]
      }
    }
  })
  if (!config.cloud115_target_cid) config.cloud115_target_cid = '0'
  if (!config.fbz_target_dir_id) config.fbz_target_dir_id = '0'
  if (!config.search_source) config.search_source = 'pansou'
  if (!config.auto_delivery) config.auto_delivery = 'share'
}

onMounted(() => applyConfig(props.initialConfig))

function resetForm() {
  applyConfig(defaults)
  error.value = ''
}

function saveConfig() {
  if (!config.fbz_url && !config.cloud115_cookie) {
    // 允许仅配置其一，后端各功能会分别提示；这里不再阻断
  }
  saving.value = true
  error.value = ''
  try {
    const payload = { ...config }
    // 数字字段保持数字
    for (const key of ['pansou_timeout', 'max_candidates', 'max_items', 'min_score']) {
      const num = Number(payload[key])
      if (Number.isFinite(num)) payload[key] = num
    }
    emit('save', payload)
  } catch (err) {
    error.value = err?.message || '保存失败'
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.config-body {
  max-height: 68vh;
}
.section-title {
  font-size: 14px;
  font-weight: 700;
  margin: 18px 0 8px;
  color: rgb(var(--v-theme-primary));
}
.config-body :deep(.v-row) {
  row-gap: 4px;
}
</style>