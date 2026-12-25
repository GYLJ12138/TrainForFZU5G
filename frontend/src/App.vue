<template>
  <div class="sap-shell">
    <header class="sap-shellbar">
      <div class="sap-shell-left">
        <div class="sap-brand">
          <svg width="18" height="18" viewBox="0 0 18 18" fill="none" aria-hidden="true">
            <rect width="18" height="18" rx="2" fill="#0070F2" />
            <rect x="4" y="5" width="7" height="2" fill="#FFFFFF" />
            <rect x="4" y="8" width="10" height="2" fill="#FFFFFF" />
            <rect x="4" y="11" width="5" height="2" fill="#FFFFFF" />
          </svg>
          <span>纺织智能排产系统</span>
        </div>

        <nav class="sap-nav" aria-label="主导航">
          <button
            v-for="ws in WORKSPACES"
            :key="ws.key"
            type="button"
            class="sap-nav-item"
            :class="{ active: store.activeView === ws.key }"
            @click="navigateTo(ws.key)"
          >
            {{ ws.label }}
            <span
              v-if="ws.key === 'pod' && (store.alerts.fault_machines?.length || 0) > 0"
              class="sap-nav-count"
            >
              ({{ store.alerts.fault_machines.length }})
            </span>
          </button>
        </nav>
      </div>

      <div class="sap-shell-right">
        <button
          v-if="store.alerts.needs_reschedule"
          type="button"
          class="sap-alarm-link"
          @click="navigateTo('sequencer', 'risk')"
        >
          异常提醒 ({{ store.alerts.reasons?.length || 1 }})
        </button>
        <span class="sap-meta-text">{{ store.overview?.settings?.active_preset || '' }}</span>
        <el-button size="small" @click="store.showRushDialog = true">紧急插单</el-button>
        <el-button size="small" text @click="store.showBigscreen = true">大屏</el-button>
        <el-button
          size="small"
          text
          :type="store.activeView === 'engine' ? 'primary' : ''"
          @click="navigateTo('engine')"
        >
          算法引擎
        </el-button>
        <el-button size="small" text :icon="Refresh" title="刷新" @click="handleRefresh" />
      </div>
    </header>

    <main class="sap-main">
      <KeepAlive>
        <component :is="currentViewComponent" />
      </KeepAlive>
    </main>

    <OrderFormDialog
      v-model="store.showRushDialog"
      :is-rush="true"
      @saved="handleRushSaved"
    />

    <BigscreenOverlay v-if="store.showBigscreen" @close="store.showBigscreen = false" />
  </div>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { WORKSPACES, bumpDataVersion, navigateTo, refreshOverview, store } from './store'
import OrderFormDialog from './components/OrderFormDialog.vue'
import BigscreenOverlay from './components/BigscreenOverlay.vue'
import SequencerView from './views/SequencerView.vue'
import OrdersView from './views/OrdersView.vue'
import ShopfloorPodView from './views/ShopfloorPodView.vue'
import ResourcesView from './views/ResourcesView.vue'
import ReportsView from './views/ReportsView.vue'
import EngineLabView from './views/EngineLabView.vue'

const VIEW_MAP = {
  sequencer: SequencerView,
  orders: OrdersView,
  pod: ShopfloorPodView,
  resources: ResourcesView,
  reports: ReportsView,
  engine: EngineLabView,
}

const currentViewComponent = computed(() => VIEW_MAP[store.activeView] || SequencerView)

async function handleRefresh() {
  try {
    await refreshOverview()
    bumpDataVersion()
    ElMessage.success('已同步最新数据')
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function handleRushSaved() {
  await refreshOverview()
  bumpDataVersion()
}

onMounted(async () => {
  try {
    await refreshOverview()
  } catch (e) {
    ElMessage.error(`初始化失败：${e.message}`)
  }
})
</script>
