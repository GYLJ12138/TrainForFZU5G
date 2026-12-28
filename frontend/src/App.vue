<template>
  <div class="sap-shell" :class="{ 'is-touch-mode': store.touchMode }">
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
            v-for="ws in navWorkspaces"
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
          v-if="store.alerts.needs_reschedule && store.role !== 'operator'"
          type="button"
          class="sap-alarm-link"
          @click="navigateTo('sequencer', 'risk')"
        >
          <el-icon :size="13"><WarningFilled /></el-icon>
          异常提醒 ({{ store.alerts.reasons?.length || 1 }})
        </button>
        <el-button
          v-if="store.role !== 'operator'"
          size="small"
          :icon="Plus"
          @click="store.showRushDialog = true"
        >
          紧急插单
        </el-button>
        <el-button size="small" text :icon="Cellphone" title="平板扫码入口" @click="openLanDialog">
          平板
        </el-button>
        <el-button size="small" text :icon="FullScreen" @click="store.showBigscreen = true">
          大屏
        </el-button>
        <el-button
          v-if="showEngineEntry"
          size="small"
          text
          :type="store.activeView === 'engine' ? 'primary' : ''"
          @click="navigateTo('engine')"
        >
          算法引擎
        </el-button>

        <el-dropdown trigger="click" @command="handleRoleChange">
          <el-button size="small" text class="sap-role-btn">
            <span class="sap-role-avatar" :style="{ background: currentRoleMeta.bg }">
              {{ currentRoleMeta.short }}
            </span>
            <span>{{ currentRoleMeta.label }}</span>
            <span class="sap-role-code">{{ currentRoleMeta.code }}</span>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item
                v-for="r in ROLES"
                :key="r.key"
                :command="r.key"
                :disabled="store.role === r.key"
              >
                <span class="sap-role-avatar sm" :style="{ background: r.bg }">{{ r.short }}</span>
                <span>{{ r.label }}（{{ r.code }}）{{ store.role === r.key ? '· 当前' : '' }}</span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>

        <el-button size="small" text :icon="Refresh" title="刷新" @click="handleRefresh" />
      </div>
    </header>

    <!-- 副导航面包屑条（类似 FrePPLe / SAP Fiori 双层顶栏，层次清晰） -->
    <div class="sap-subbar">
      <div class="sap-breadcrumb">
        <button type="button" class="sap-bc-link" @click="navigateTo(store.role === 'operator' ? 'pod' : 'cockpit')">
          首页
        </button>
        <span class="sap-bc-sep">▸</span>
        <span class="sap-bc-cur">{{ currentWorkspaceLabel }}</span>
      </div>
      <div class="sap-subbar-right">
        <span v-if="store.overview?.settings?.active_preset" class="sap-subbar-pill">
          场景：{{ store.overview.settings.active_preset }}
        </span>
        <span v-if="store.overview?.published_run" class="sap-subbar-pill">
          已发布批次：{{ store.overview.published_run.run_id }}
        </span>
        <span class="sap-subbar-pill">
          {{ store.overview?.settings?.plant_name || '纺织智能制造车间' }}
        </span>
      </div>
    </div>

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

    <el-dialog v-model="store.showLanDialog" title="现场平板扫码进入工位端" width="420px">
      <div v-loading="lanLoading" class="lan-dialog-body">
        <div v-if="lanQrSvg" class="lan-qr-box" v-html="lanQrSvg"></div>
        <div class="lan-url-text">{{ lanUrl }}</div>
        <div class="sap-meta-text" style="text-align: center; line-height: 1.6;">
          使用同一局域网平板扫码即可直达「车间工位（触控模式）」。<br />
          启动局域网服务命令：<code>python scripts/run_dashboard.py --lan</code>
        </div>
      </div>
      <template #footer>
        <el-button size="small" @click="copyLanUrl">复制地址</el-button>
        <el-button size="small" type="primary" @click="store.showLanDialog = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import QRCode from 'qrcode'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Cellphone, FullScreen, Plus, Refresh, WarningFilled } from '@element-plus/icons-vue'
import { api } from './api'
import {
  ROLES,
  bumpDataVersion,
  canAccessEngine,
  navigateTo,
  refreshOverview,
  setRole,
  store,
  visibleWorkspaces,
} from './store'
import OrderFormDialog from './components/OrderFormDialog.vue'
import BigscreenOverlay from './components/BigscreenOverlay.vue'
import CockpitView from './views/CockpitView.vue'
import SequencerView from './views/SequencerView.vue'
import OrdersView from './views/OrdersView.vue'
import ShopfloorPodView from './views/ShopfloorPodView.vue'
import ResourcesView from './views/ResourcesView.vue'
import ReportsView from './views/ReportsView.vue'
import EngineLabView from './views/EngineLabView.vue'

const VIEW_MAP = {
  cockpit: CockpitView,
  sequencer: SequencerView,
  orders: OrdersView,
  pod: ShopfloorPodView,
  resources: ResourcesView,
  reports: ReportsView,
  engine: EngineLabView,
}

const navWorkspaces = computed(() => visibleWorkspaces())
const showEngineEntry = computed(() => canAccessEngine())
const currentRoleMeta = computed(
  () => ROLES.find((r) => r.key === store.role) || ROLES[0]
)
const currentWorkspaceLabel = computed(() => {
  if (store.activeView === 'engine') return '算法引擎'
  return navWorkspaces.value.find((w) => w.key === store.activeView)?.label || '车间总览'
})
const currentViewComponent = computed(() => VIEW_MAP[store.activeView] || CockpitView)

const lanLoading = ref(false)
const lanUrl = ref('')
const lanQrSvg = ref('')

const ADMIN_PIN = '1234'

async function handleRoleChange(role) {
  if (role === 'admin' && store.role !== 'admin') {
    try {
      const { value } = await ElMessageBox.prompt(
        '切换至系统管理员视图需输入 4 位口令（演示默认：1234）',
        '管理员身份校验',
        {
          inputType: 'password',
          inputPlaceholder: '请输入 4 位口令',
          confirmButtonText: '确认切换',
          cancelButtonText: '取消',
        }
      )
      if ((value || '').trim() !== ADMIN_PIN) {
        ElMessage.error('管理员口令不正确')
        return
      }
    } catch {
      return
    }
  }
  setRole(role)
  const label = ROLES.find((r) => r.key === role)?.label || role
  ElMessage.success(`已切换为「${label}」视图`)
}

async function openLanDialog() {
  store.showLanDialog = true
  lanLoading.value = true
  try {
    const info = await api.getNetworkInfo()
    const port = window.location.port || '8050'
    lanUrl.value = `http://${info.lan_ip}:${port}/?role=operator&touch=1`
    lanQrSvg.value = await QRCode.toString(lanUrl.value, {
      type: 'svg',
      margin: 1,
      width: 156,
      color: { dark: '#1d2d3e', light: '#ffffff' },
    })
  } catch (e) {
    ElMessage.error(`获取局域网地址失败：${e.message}`)
  } finally {
    lanLoading.value = false
  }
}

async function copyLanUrl() {
  try {
    await navigator.clipboard.writeText(lanUrl.value)
    ElMessage.success('已复制平板访问地址')
  } catch {
    ElMessage.info(lanUrl.value)
  }
}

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
