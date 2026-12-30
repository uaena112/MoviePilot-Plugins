<template>
  <v-app>
    <v-app-bar color="primary">
      <v-app-bar-title>盘搜订阅入库 PanSouFBZ</v-app-bar-title>
    </v-app-bar>
    <v-main>
      <v-container>
        <v-tabs v-model="tab" class="mb-4">
          <v-tab value="app">侧栏搜索页</v-tab>
          <v-tab value="config">配置页</v-tab>
          <v-tab value="page">插件详情</v-tab>
        </v-tabs>
        <v-window v-model="tab">
          <v-window-item value="app">
            <AppPage :api="mockApi" plugin-id="PanSouFBZ" nav-key="main" />
          </v-window-item>
          <v-window-item value="config">
            <Config :initial-config="{}" />
          </v-window-item>
          <v-window-item value="page">
            <Page :api="mockApi" plugin-id="PanSouFBZ" />
          </v-window-item>
        </v-window>
      </v-container>
    </v-main>
  </v-app>
</template>

<script setup>
import { ref } from 'vue'
import AppPage from './components/AppPage.vue'
import Config from './components/Config.vue'
import Page from './components/Page.vue'

const tab = ref('app')
const mockApi = {
  get: async () => ({}),
  post: async () => ({}),
}
</script>