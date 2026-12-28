<template>
  <div class="sap-section-pad">
    <div class="sap-toolbar" style="border: none; padding: 0 0 12px 0;">
      <div class="sap-toolbar-group">
        <template v-if="editableOrders">
          <el-button type="primary" size="small" :icon="Plus" @click="openCreate">新建工单</el-button>
          <el-button size="small" @click="openRush">紧急插单</el-button>
          <el-button size="small" :icon="Upload" @click="csvOpen = true">导入 CSV</el-button>
          <div class="sap-vrule"></div>
        </template>
        <el-input v-model="keyword" size="small" placeholder="搜索工单号 / 面料" clearable style="width: 175px;" />
        <el-select v-model="statusFilter" size="small" placeholder="状态" clearable style="width: 105px;">
          <el-option label="待排产" value="DRAFT" />
          <el-option label="已排产" value="SCHEDULED" />
          <el-option label="执行中" value="IN_PROGRESS" />
          <el-option label="已完工" value="COMPLETED" />
        </el-select>
        <el-select v-model="priorityFilter" size="small" placeholder="优先级" clearable style="width: 105px;">
          <el-option label="常规" value="NORMAL" />
          <el-option label="加急" value="URGENT" />
          <el-option label="特急" value="VIP" />
        </el-select>
      </div>

      <div v-if="editableOrders" class="sap-toolbar-group">
        <el-select v-model="presetName" size="small" style="width: 225px;">
          <el-option label="TX01 小批量快反（6单 / 6机）" value="TX01_小批量快反" />
          <el-option label="TX02 多款式混产（8单 / 7机）" value="TX02_多款式混产" />
          <el-option label="TX03 染整高能耗（10单 / 8机）" value="TX03_染整高能耗" />
          <el-option label="TX04 旺季急单压期（12单 / 8机）" value="TX04_旺季急单压期" />
          <el-option label="TX05 全工序大规模（15单 / 10机）" value="TX05_全工序大规模" />
        </el-select>
        <el-button size="small" :loading="loadingPreset" @click="handleLoadPreset">载入场景</el-button>
      </div>
    </div>

    <el-table v-loading="loading" :data="filteredOrders" border size="small">
      <el-table-column prop="order_code" label="工单编号" min-width="165">
        <template #default="{ row }">
          <strong>{{ row.order_code }}</strong>
          <el-tag v-if="row.is_rush" type="danger" size="small" style="margin-left: 6px;">插单</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="style_code" label="款号" width="130" />
      <el-table-column prop="fabric_name" label="面料" min-width="140" />
      <el-table-column prop="batch_meters" label="批量 (米)" width="95" align="right" />
      <el-table-column prop="op_count" label="工序" width="75" align="center" />
      <el-table-column label="计划交期" width="120" align="right">
        <template #default="{ row }">
          <span :title="`距开班 ${row.due_date} 分钟`">{{ minToClock(row.due_date, true) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="优先级" width="90" align="center">
        <template #default="{ row }">
          <el-tag :type="statusTagMeta(row.priority).type" size="small" effect="plain">
            <span style="display:inline-flex;align-items:center;gap:3px;">
              <el-icon v-if="row.priority === 'URGENT' || row.priority === 'VIP'" :size="11"><Top /></el-icon>
              {{ statusTagMeta(row.priority).text }}
            </span>
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="色系" width="84" align="center">
        <template #default="{ row }">
          <span style="display: inline-flex; align-items: center; gap: 5px; font-size: 12px;">
            <MesIcon name="swatch" :size="13" :color-group="row.color_group" />
            {{ colorGroupMeta(row.color_group).text }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="物料齐套" width="108" align="center">
        <template #default="{ row }">
          <el-tag :type="materialTagMeta(row.material_status).type" size="small" effect="plain">
            <span style="display:inline-flex;align-items:center;gap:3px;">
              <el-icon v-if="row.material_status === 'READY'" :size="12"><CircleCheckFilled /></el-icon>
              <el-icon v-else-if="row.material_status === 'SHORTAGE'" :size="12"><CircleCloseFilled /></el-icon>
              <el-icon v-else :size="12"><Warning /></el-icon>
              {{ materialTagMeta(row.material_status).text }}
            </span>
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="90" align="center">
        <template #default="{ row }">
          <el-tag :type="statusTagMeta(row.status).type" size="small" effect="plain">
            {{ statusTagMeta(row.status).text }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" :width="editableOrders ? 290 : 135" align="center" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="editableOrders"
            :type="row.material_status === 'SHORTAGE' ? 'success' : 'warning'"
            link
            size="small"
            @click="toggleMaterial(row)"
          >
            {{ row.material_status === 'SHORTAGE' ? '确认齐套' : '标记缺料' }}
          </el-button>
          <el-button type="primary" link size="small" @click="openTraveler(row)">
            <span style="display:inline-flex;align-items:center;gap:3px;">
              <MesIcon name="qr" :size="12" />
              流转卡
            </span>
          </el-button>
          <el-button type="primary" link size="small" @click="openOpsDrawer(row)">工艺</el-button>
          <el-button v-if="editableOrders" type="primary" link size="small" @click="openEdit(row)">编辑</el-button>
          <el-button v-if="editableOrders" type="danger" link size="small" @click="handleDelete(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <OrderFormDialog v-model="dialogOpen" :is-rush="dialogRush" :order="editingOrder" @saved="reloadAll" />
    <TravelerCardDialog v-model="travelerOpen" :order-id="travelerOrderId" />

    <el-dialog v-model="csvOpen" title="导入 CSV 工单" width="600px" :close-on-click-modal="false">
      <div class="sap-meta-text" style="margin-bottom: 8px;">
        表头：<code>order_code,style_code,fabric_name,batch_meters,due_date,priority,num_ops</code>
      </div>
      <div style="margin-bottom: 8px;">
        <el-button size="small" @click="fillSampleCsv">填入示例</el-button>
      </div>
      <el-input v-model="csvText" type="textarea" :rows="8" />
      <template #footer>
        <el-button size="small" @click="csvOpen = false">取消</el-button>
        <el-button size="small" type="primary" :loading="importingCsv" @click="handleImportCsv">导入</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="opsDrawerOpen" :title="`${drawerOrder?.order_code || ''} 工艺路线`" size="540px">
      <el-table :data="drawerOrder?.operations || []" border size="small">
        <el-table-column prop="op_index" label="工序" width="65" align="center" />
        <el-table-column prop="stage_name" label="阶段" width="110" />
        <el-table-column label="候选机台（时长 / 功率）">
          <template #default="{ row }">
            <span
              v-for="opt in row.options"
              :key="opt.machine_id"
              style="display: inline-block; margin: 2px 10px 2px 0; font-size: 12px;"
            >
              M{{ opt.machine_id }}：{{ opt.processing_time }}m / {{ opt.processing_power }}kW
            </span>
          </template>
        </el-table-column>
      </el-table>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  CircleCheckFilled,
  CircleCloseFilled,
  Plus,
  Top,
  Upload,
  Warning,
} from '@element-plus/icons-vue'
import { api } from '../api'
import { bumpDataVersion, canManageOrders, colorGroupMeta, materialTagMeta, minToClock, refreshOverview, statusTagMeta, store } from '../store'
import OrderFormDialog from '../components/OrderFormDialog.vue'
import TravelerCardDialog from '../components/TravelerCardDialog.vue'
import MesIcon from '../components/MesIcon.vue'

const loading = ref(false)
const loadingPreset = ref(false)
const orders = ref([])
const keyword = ref('')
const statusFilter = ref('')
const priorityFilter = ref('')
const presetName = ref('TX03_染整高能耗')

const dialogOpen = ref(false)
const dialogRush = ref(false)
const editingOrder = ref(null)

const csvOpen = ref(false)
const csvText = ref('')
const importingCsv = ref(false)

const opsDrawerOpen = ref(false)
const drawerOrder = ref(null)

const travelerOpen = ref(false)
const travelerOrderId = ref(null)
const editableOrders = computed(() => canManageOrders())

const filteredOrders = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return orders.value.filter((o) => {
    if (statusFilter.value && o.status !== statusFilter.value) return false
    if (priorityFilter.value && o.priority !== priorityFilter.value) return false
    if (kw && !`${o.order_code} ${o.style_code} ${o.fabric_name}`.toLowerCase().includes(kw)) return false
    return true
  })
})

async function fetchOrders() {
  loading.value = true
  try {
    orders.value = (await api.listOrders()).orders
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
}

async function reloadAll() {
  await Promise.all([fetchOrders(), refreshOverview()])
  bumpDataVersion()
}

function openCreate() { editingOrder.value = null; dialogRush.value = false; dialogOpen.value = true }
function openRush() { editingOrder.value = null; dialogRush.value = true; dialogOpen.value = true }
function openEdit(row) { editingOrder.value = row; dialogRush.value = Boolean(row.is_rush); dialogOpen.value = true }
function openOpsDrawer(row) { drawerOrder.value = row; opsDrawerOpen.value = true }
function openTraveler(row) { travelerOrderId.value = row.id; travelerOpen.value = true }

async function toggleMaterial(row) {
  if (row.material_status === 'SHORTAGE') {
    try {
      await api.setOrderMaterial(row.id, 'READY', '')
      ElMessage.success(`${row.order_code} 已确认物料齐套`)
      await reloadAll()
    } catch (e) {
      ElMessage.error(e.message)
    }
    return
  }
  try {
    const { value } = await ElMessageBox.prompt('请输入缺料说明', '标记缺料（将拦截开工并跳过排产）', {
      inputValue: '经纱批次待到货',
      confirmButtonText: '确认缺料',
      cancelButtonText: '取消',
    })
    await api.setOrderMaterial(row.id, 'SHORTAGE', value || '缺料待补')
    ElMessage.warning(`${row.order_code} 已标记缺料`)
    await reloadAll()
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(e.message || '操作失败')
  }
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(`确认删除工单 ${row.order_code}？`, '删除工单', { type: 'warning' })
    await api.deleteOrder(row.id)
    ElMessage.success(`已删除 ${row.order_code}`)
    await reloadAll()
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(e.message || '删除失败')
  }
}

function fillSampleCsv() {
  csvText.value = [
    'order_code,style_code,fabric_name,batch_meters,due_date,priority,num_ops',
    'CSV-TX-01,COT-TWL-91,精梳棉斜纹布,500,320,NORMAL,4',
    'CSV-TX-02,MOD-KNT-92,弹力莫代尔针织,350,240,URGENT,3',
  ].join('\n')
}

async function handleImportCsv() {
  importingCsv.value = true
  try {
    const res = await api.importOrdersCsv(csvText.value)
    ElMessage.success(`已导入 ${res.created_count} 条工单`)
    csvOpen.value = false
    await reloadAll()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    importingCsv.value = false
  }
}

async function handleLoadPreset() {
  try {
    await ElMessageBox.confirm(`载入 ${presetName.value} 将重置当前机台、工单与派工数据，继续？`, '载入场景', { type: 'warning' })
    loadingPreset.value = true
    await api.loadPreset(presetName.value)
    ElMessage.success(`已载入 ${presetName.value}`)
    await reloadAll()
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(e.message || '载入失败')
  } finally {
    loadingPreset.value = false
  }
}

watch(() => store.dataVersion, fetchOrders)
onMounted(fetchOrders)
</script>
