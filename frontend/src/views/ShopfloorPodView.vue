<template>
  <div style="display: flex; flex-direction: column; gap: 10px;">
    <!-- 机台工位切换条 + 平板触控开关 -->
    <div class="sap-toolbar">
      <div class="station-pills">
        <button
          type="button"
          class="station-pill"
          :class="{ active: selectedMachineId === 'ALL' }"
          @click="selectMachine('ALL')"
        >
          全部机台
        </button>
        <button
          v-for="m in machines"
          :key="m.machine_id"
          type="button"
          class="station-pill"
          :class="{ active: selectedMachineId === m.machine_id, fault: m.status === 'FAULT' }"
          @click="selectMachine(m.machine_id)"
        >
          <el-icon v-if="m.status === 'FAULT'" :size="13" class="icon-danger"><WarningFilled /></el-icon>
          <MesIcon v-else name="loom" :size="13" class="icon-muted" />
          {{ m.code }} {{ m.machine_type }}
        </button>
      </div>

      <div class="sap-toolbar-group">
        <el-select v-model="shiftName" size="small" style="width: 82px;" @change="saveOperatorCtx">
          <el-option v-for="s in SHIFT_OPTIONS" :key="s" :label="s" :value="s" />
        </el-select>
        <el-select
          v-model="operatorName"
          size="small"
          filterable
          allow-create
          style="width: 122px;"
          placeholder="操作工"
          @change="saveOperatorCtx"
        >
          <el-option v-for="op in OPERATOR_PRESETS" :key="op" :label="op" :value="op" />
        </el-select>
        <el-input
          v-model="scanInput"
          size="small"
          clearable
          placeholder="扫码流转卡 / 输单号回车"
          style="width: 185px;"
          @keyup.enter="handleScanLocate"
        />
        <div class="sap-vrule"></div>
        <el-checkbox
          :model-value="store.touchMode"
          size="small"
          @change="setTouchMode"
        >
          触控模式
        </el-checkbox>
        <div v-if="selectedMachine" class="sap-vrule"></div>
        <el-button
          v-if="selectedMachine"
          :type="selectedMachine.status === 'FAULT' ? 'default' : 'danger'"
          size="small"
          plain
          :icon="WarningFilled"
          class="pod-danger-btn"
          @click="handleToggleFault(selectedMachine)"
        >
          {{ selectedMachine.status === 'FAULT' ? '修复恢复生产' : '设备报修（模拟故障）' }}
        </el-button>
      </div>
    </div>

    <!-- 工位焦点区：大热区防误触操作区 + 下一单备料与换款预告 -->
    <div v-if="selectedMachine && taskType === 'MACHINE'" class="pod-focus-grid">
      <div class="pod-card" :class="{ fault: selectedMachine.status === 'FAULT' }">
        <div class="pod-card-title">
          <span style="display:inline-flex;align-items:center;gap:5px;">
            <MesIcon name="loom" :size="13" :class="selectedMachine.status === 'FAULT' ? 'icon-danger' : 'icon-muted'" />
            {{ selectedMachine.name }} · 当前工单
          </span>
          <el-tag
            :type="selectedMachine.status === 'FAULT' ? 'danger' : statusTagMeta(currentTask?.status || 'ONLINE').type"
            size="small"
            effect="plain"
          >
            {{ selectedMachine.status === 'FAULT' ? '设备故障停机' : currentTask ? statusTagMeta(currentTask.status).text : '空闲' }}
          </el-tag>
        </div>

        <template v-if="currentTask">
          <div class="pod-card-order">
            {{ currentTask.order_code }}（OP{{ currentTask.op_index }} {{ currentTask.stage_name }}）
          </div>
          <div class="pod-card-meta">
            款号 {{ currentTask.style_code || '-' }} · 计划 {{ minToClock(currentTask.planned_start) }} ~ {{ minToClock(currentTask.planned_end) }}
            <template v-if="currentTask.actual_start !== null && currentTask.actual_start !== undefined">
              · 实报开工 {{ minToClock(currentTask.actual_start) }}
              <span :class="['pod-dev-badge', deviationMeta(currentTask).cls]">
                {{ deviationMeta(currentTask).text }}
              </span>
            </template>
          </div>
          <div class="pod-action-row">
            <el-button
              v-if="currentTask.status === 'PENDING' || currentTask.status === 'DELAYED'"
              type="primary"
              :icon="VideoPlay"
              class="pod-main-btn"
              :disabled="selectedMachine.status === 'FAULT'"
              @click="doAction(currentTask, 'start')"
            >
              开始生产
            </el-button>
            <el-button
              v-if="currentTask.status === 'RUNNING'"
              type="success"
              :icon="CircleCheckFilled"
              class="pod-main-btn"
              @click="openCompleteDialog(currentTask)"
            >
              完工报工
            </el-button>
            <el-button
              v-if="currentTask.order_id"
              :icon="Printer"
              class="pod-main-btn"
              @click="openTraveler(currentTask.order_id)"
            >
              打印流转卡
            </el-button>
            <el-button
              v-if="currentTask.status !== 'DONE' && currentTask.status !== 'BLOCKED'"
              :icon="Warning"
              class="pod-main-btn pod-warn-btn"
              @click="openAbnormalDialog(currentTask)"
            >
              上报异常
            </el-button>
          </div>
        </template>
        <div v-else class="pod-card-meta">当前无待开工工单。</div>
      </div>

      <div class="pod-card">
        <div class="pod-card-title">
          <span>下一单备料与换款预告</span>
          <span v-if="nextTask">{{ minToClock(nextTask.planned_start) }} 开工</span>
        </div>

        <template v-if="nextTask">
          <div class="pod-card-order">
            {{ nextTask.order_code }}（OP{{ nextTask.op_index }} {{ nextTask.stage_name }}）
          </div>
          <div class="pod-card-meta">
            款号 {{ nextTask.style_code || '-' }} · 计划 {{ minToClock(nextTask.planned_start) }} ~ {{ minToClock(nextTask.planned_end) }}
          </div>
          <div
            v-if="currentTask && nextTask.style_code && currentTask.style_code && nextTask.style_code !== currentTask.style_code"
            class="pod-notice warn"
          >
            需要异款换轴/换型（{{ currentTask.style_code }} -> {{ nextTask.style_code }}），请提前备纱备轴。
          </div>
          <div v-else class="pod-notice ok">
            同款连续生产，无需换型停台。
          </div>
        </template>
        <div v-else class="pod-card-meta">本班次后续无待排工单。</div>
      </div>
    </div>

    <!-- 派工列表 -->
    <div class="sap-section">
      <div class="sap-section-header">
        <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap;">
          <h2 class="sap-title">{{ selectedMachine ? `${selectedMachine.code} 派工清单` : '全车间派工清单' }}</h2>
          <div class="sap-segmented">
            <button
              type="button"
              class="sap-seg-btn"
              :class="{ active: taskType === 'MACHINE' }"
              @click="switchType('MACHINE')"
            >
              机台派工
            </button>
            <button
              type="button"
              class="sap-seg-btn"
              :class="{ active: taskType === 'AGV' }"
              @click="switchType('AGV')"
            >
              AGV 搬运任务
            </button>
          </div>
          <el-select v-model="statusFilter" size="small" placeholder="状态" clearable style="width: 105px;" @change="fetchTasks">
            <el-option label="待开工" value="PENDING" />
            <el-option label="生产中" value="RUNNING" />
            <el-option label="已完工" value="DONE" />
            <el-option label="阻塞" value="BLOCKED" />
            <el-option label="异常" value="DELAYED" />
          </el-select>
          <el-input v-model="orderSearch" size="small" placeholder="搜索工单号" clearable style="width: 155px;" @input="fetchTasks" />
        </div>
        <el-button size="small" @click="fetchTasks">刷新</el-button>
      </div>

      <div style="padding: 12px 14px;">
        <el-table v-loading="loading" :data="tasks" border size="small">
          <el-table-column prop="task_id" label="单号" width="58" align="center" />
          <el-table-column prop="resource_name" label="机台 / 车辆" width="118" show-overflow-tooltip />
          <el-table-column label="工单 / 工序与搬运路径" min-width="180" show-overflow-tooltip>
            <template #default="{ row }">
              <strong>{{ row.order_code }}</strong>
              <span class="sap-meta-text" style="margin-left: 6px;">
                <template v-if="row.task_type === 'AGV'">
                  {{ row.from_loc === 0 ? 'LU' : 'M' + row.from_loc }} -> {{ row.to_loc === 0 ? 'LU' : 'M' + row.to_loc }}
                </template>
                <template v-else>OP{{ row.op_index }} {{ row.stage_name }}</template>
              </span>
            </template>
          </el-table-column>
          <el-table-column label="计划时段" width="106" align="center">
            <template #default="{ row }">{{ minToClock(row.planned_start) }} ~ {{ minToClock(row.planned_end) }}</template>
          </el-table-column>
          <el-table-column v-if="taskType === 'MACHINE'" label="实报 / 偏差" width="136" align="center">
            <template #default="{ row }">
              <template v-if="row.actual_start !== null && row.actual_start !== undefined">
                <span>
                  {{ minToClock(row.actual_start) }}{{ row.actual_end !== null && row.actual_end !== undefined ? `~${minToClock(row.actual_end)}` : ' 开工' }}
                </span>
                <span :class="['pod-dev-badge', deviationMeta(row).cls]" style="margin-left: 4px;">
                  {{ deviationMeta(row).text }}
                </span>
              </template>
              <span v-else class="sap-meta-text">-</span>
            </template>
          </el-table-column>
          <el-table-column v-if="taskType === 'MACHINE'" label="实产 / 良率" width="102" align="right">
            <template #default="{ row }">
              <template v-if="row.status === 'DONE' && Number(row.actual_meters || 0) > 0">
                <span>{{ Number(row.good_meters || 0).toFixed(0) }}/{{ Number(row.actual_meters || 0).toFixed(0) }}m</span>
                <span
                  v-if="Number(row.defect_meters || 0) > 0"
                  style="color:#aa0808;margin-left:4px;font-size:12px;"
                  :title="row.defect_reason || '疵品'"
                >
                  疵{{ Number(row.defect_meters).toFixed(0) }}
                </span>
              </template>
              <span v-else class="sap-meta-text">-</span>
            </template>
          </el-table-column>
          <el-table-column v-if="taskType === 'MACHINE'" label="班次 / 操作工" width="108" show-overflow-tooltip>
            <template #default="{ row }">
              <span v-if="row.shift_name || row.operator_name">
                {{ [row.shift_name, row.operator_name].filter(Boolean).join('·') }}
              </span>
              <span v-else class="sap-meta-text">-</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="76" align="center">
            <template #default="{ row }">
              <el-tag :type="statusTagMeta(row.status).type" size="small" effect="plain">
                {{ statusTagMeta(row.status).text }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="异常 / 备注" min-width="96" show-overflow-tooltip>
            <template #default="{ row }">
              <el-tag v-if="row.abnormal_code" type="warning" size="small" effect="plain" style="margin-right: 4px;">
                {{ row.abnormal_code }}
              </el-tag>
              <span>{{ row.operator_note || '' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="205" align="center" fixed="right">
            <template #default="{ row }">
              <el-button v-if="row.status === 'PENDING' || row.status === 'DELAYED'" type="primary" link size="small" @click="doAction(row, 'start')">开工</el-button>
              <el-button v-if="row.status === 'RUNNING'" type="success" link size="small" @click="openCompleteDialog(row)">完工</el-button>
              <el-button v-if="row.task_type === 'MACHINE' && row.order_id" type="primary" link size="small" @click="openTraveler(row.order_id)">流转卡</el-button>
              <el-button v-if="row.status !== 'DONE'" type="info" link size="small" @click="doAction(row, 'toggle_lock')">{{ row.locked ? '解锁' : '锁定' }}</el-button>
              <el-button v-if="row.status !== 'DONE' && row.status !== 'BLOCKED'" type="warning" link size="small" @click="openAbnormalDialog(row)">报异常</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <!-- 实产 / 良品 / 疵品完工报工弹窗 -->
    <el-dialog
      v-model="completeOpen"
      title="完工报工（实产与质量计量）"
      width="460px"
      :close-on-click-modal="false"
    >
      <div v-if="completeTask" class="sap-meta-text" style="margin-bottom: 12px;">
        {{ completeTask.resource_name }} · <strong>{{ completeTask.order_code }}</strong> OP{{ completeTask.op_index }}（{{ completeTask.stage_name }}）
      </div>
      <el-form label-position="top" size="small">
        <el-row :gutter="12">
          <el-col :span="8">
            <el-form-item label="实产米数 (m)">
              <el-input-number
                v-model="completeForm.actual_meters"
                :min="0"
                :step="10"
                style="width: 100%;"
                @change="syncGoodFromActual"
              />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="良品米数 (m)">
              <el-input-number
                v-model="completeForm.good_meters"
                :min="0"
                :max="completeForm.actual_meters"
                :step="10"
                style="width: 100%;"
                @change="syncDefectFromGood"
              />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="疵品米数 (m)">
              <el-input-number
                v-model="completeForm.defect_meters"
                :min="0"
                :max="completeForm.actual_meters"
                :step="5"
                style="width: 100%;"
                @change="syncGoodFromDefect"
              />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item v-if="completeForm.defect_meters > 0" label="疵品原因">
          <el-select
            v-model="completeForm.defect_reason"
            filterable
            allow-create
            placeholder="请选择或输入疵品原因"
            style="width: 100%;"
          >
            <el-option v-for="r in DEFECT_REASONS" :key="r" :label="r" :value="r" />
          </el-select>
        </el-form-item>
        <el-form-item label="现场备注（可选）">
          <el-input v-model="completeForm.note" placeholder="如：正常落布，纬密抽检合格" />
        </el-form-item>
        <div class="sap-meta-text">
          当前计算良率：<strong>{{ yieldPctText }}</strong>
        </div>
      </el-form>
      <template #footer>
        <el-button size="small" @click="completeOpen = false">取消</el-button>
        <el-button size="small" type="success" :loading="submittingComplete" @click="submitComplete">
          确认完工报工
        </el-button>
      </template>
    </el-dialog>

    <!-- 标准车间异常上报弹窗 -->
    <el-dialog
      v-model="abnormalOpen"
      title="现场异常 / 停台原因上报"
      width="440px"
      :close-on-click-modal="false"
    >
      <div v-if="abnormalTask" class="sap-meta-text" style="margin-bottom: 10px;">
        {{ abnormalTask.resource_name }} · <strong>{{ abnormalTask.order_code }}</strong> OP{{ abnormalTask.op_index }}（{{ shiftName }} · {{ operatorName }}）
      </div>
      <el-form label-position="top" size="small">
        <el-form-item label="标准异常代码">
          <div style="display: flex; flex-wrap: wrap; gap: 6px;">
            <el-button
              v-for="code in ABNORMAL_CODES"
              :key="code"
              size="small"
              :type="abnormalForm.code === code ? 'warning' : 'default'"
              :plain="abnormalForm.code !== code"
              @click="abnormalForm.code = code"
            >
              {{ code }}
            </el-button>
          </div>
        </el-form-item>
        <el-form-item label="补充说明（可选）">
          <el-input v-model="abnormalForm.note" placeholder="如：3号经轴断头，机修已到场" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button size="small" @click="abnormalOpen = false">取消</el-button>
        <el-button size="small" type="warning" :loading="submittingAbnormal" @click="submitAbnormal">
          确认上报
        </el-button>
      </template>
    </el-dialog>

    <TravelerCardDialog v-model="travelerOpen" :order-id="travelerOrderId" />
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  CircleCheckFilled,
  Printer,
  VideoPlay,
  Warning,
  WarningFilled,
} from '@element-plus/icons-vue'
import { api } from '../api'
import {
  bumpDataVersion,
  minToClock,
  refreshOverview,
  setTouchMode,
  statusTagMeta,
  store,
} from '../store'
import MesIcon from '../components/MesIcon.vue'
import TravelerCardDialog from '../components/TravelerCardDialog.vue'

const DEFECT_REASONS = ['断经', '纬档', '色差', '污渍', '接头不良', '其他']
const SHIFT_OPTIONS = ['早班', '中班', '晚班']
const OPERATOR_PRESETS = ['张伟(W01)', '李娜(W02)', '王强(W03)', '赵敏(W04)']
const ABNORMAL_CODES = ['断经/断纬', '设备电气故障', '待料/缺纱', '工艺调试', '换品种停台', '其他异常']

function defaultShiftByHour() {
  const h = new Date().getHours()
  if (h >= 8 && h < 16) return '早班'
  if (h >= 16) return '中班'
  return '晚班'
}

const shiftName = ref(
  (typeof window !== 'undefined' && window.localStorage.getItem('mes_shift_name')) || defaultShiftByHour()
)
const operatorName = ref(
  (typeof window !== 'undefined' && window.localStorage.getItem('mes_operator_name')) || OPERATOR_PRESETS[0]
)
const scanInput = ref('')

function saveOperatorCtx() {
  if (typeof window === 'undefined') return
  window.localStorage.setItem('mes_shift_name', shiftName.value || '')
  window.localStorage.setItem('mes_operator_name', operatorName.value || '')
}

function deviationMeta(row) {
  const hasEnd = row.actual_end !== null && row.actual_end !== undefined
  const refActual = hasEnd ? Number(row.actual_end) : Number(row.actual_start)
  const refPlan = hasEnd ? Number(row.planned_end) : Number(row.planned_start)
  const diff = Math.round(refActual - refPlan)
  if (Math.abs(diff) <= 5) return { text: '准时', cls: 'is-ok' }
  if (diff > 5) return { text: `晚+${diff}分`, cls: 'is-late' }
  return { text: `早${diff}分`, cls: 'is-early' }
}

const abnormalOpen = ref(false)
const abnormalTask = ref(null)
const submittingAbnormal = ref(false)
const abnormalForm = reactive({
  code: ABNORMAL_CODES[0],
  note: '',
})

const loading = ref(false)
const machines = ref([])
const ordersById = ref(new Map())
const tasks = ref([])
const selectedMachineId = ref(1)
const taskType = ref('MACHINE')
const statusFilter = ref('')
const orderSearch = ref('')

const travelerOpen = ref(false)
const travelerOrderId = ref(null)

const completeOpen = ref(false)
const completeTask = ref(null)
const submittingComplete = ref(false)
const completeForm = reactive({
  actual_meters: 0,
  good_meters: 0,
  defect_meters: 0,
  defect_reason: '',
  note: '',
})

const yieldPctText = computed(() => {
  const a = Number(completeForm.actual_meters || 0)
  if (a <= 0) return '-'
  return `${((Number(completeForm.good_meters || 0) / a) * 100).toFixed(1)}%`
})

const selectedMachine = computed(() =>
  selectedMachineId.value === 'ALL'
    ? null
    : machines.value.find((m) => m.machine_id === selectedMachineId.value) || null
)

const activeMachineQueue = computed(() =>
  tasks.value.filter((t) => t.status !== 'DONE').sort((a, b) => a.planned_start - b.planned_start)
)

const currentTask = computed(
  () => activeMachineQueue.value.find((t) => t.status === 'RUNNING') || activeMachineQueue.value[0] || null
)

const nextTask = computed(() => {
  if (!currentTask.value) return null
  return activeMachineQueue.value.find((t) => t.task_id !== currentTask.value.task_id) || null
})

function syncGoodFromActual() {
  const a = Math.max(0, Number(completeForm.actual_meters || 0))
  const d = Math.min(a, Math.max(0, Number(completeForm.defect_meters || 0)))
  completeForm.defect_meters = d
  completeForm.good_meters = Math.max(0, Number((a - d).toFixed(2)))
}

function syncDefectFromGood() {
  const a = Math.max(0, Number(completeForm.actual_meters || 0))
  const g = Math.min(a, Math.max(0, Number(completeForm.good_meters || 0)))
  completeForm.good_meters = g
  completeForm.defect_meters = Math.max(0, Number((a - g).toFixed(2)))
}

function syncGoodFromDefect() {
  const a = Math.max(0, Number(completeForm.actual_meters || 0))
  const d = Math.min(a, Math.max(0, Number(completeForm.defect_meters || 0)))
  completeForm.defect_meters = d
  completeForm.good_meters = Math.max(0, Number((a - d).toFixed(2)))
}

function openCompleteDialog(row) {
  completeTask.value = row
  const ord = ordersById.value.get(Number(row.order_id))
  const presetMeters = Number(ord?.batch_meters || 0)
  completeForm.actual_meters = presetMeters
  completeForm.good_meters = presetMeters
  completeForm.defect_meters = 0
  completeForm.defect_reason = ''
  completeForm.note = ''
  completeOpen.value = true
}

async function submitComplete() {
  if (!completeTask.value) return
  submittingComplete.value = true
  try {
    await api.dispatchAction(completeTask.value.task_id, 'complete', {
      actual_meters: completeForm.actual_meters,
      good_meters: completeForm.good_meters,
      defect_meters: completeForm.defect_meters,
      defect_reason: completeForm.defect_reason,
      shift_name: shiftName.value,
      operator_name: operatorName.value,
      note: completeForm.note,
    })
    ElMessage.success('完工报工与质量数据已保存')
    completeOpen.value = false
    await Promise.all([fetchTasks(), refreshOverview()])
    bumpDataVersion()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    submittingComplete.value = false
  }
}

function openTraveler(orderId) {
  travelerOrderId.value = Number(orderId)
  travelerOpen.value = true
}

async function fetchMachines() {
  const [ws, ordRes] = await Promise.all([api.getWorkshop(), api.listOrders()])
  machines.value = ws.machines
  ordersById.value = new Map((ordRes.orders || []).map((o) => [Number(o.id), o]))
  if (selectedMachineId.value !== 'ALL' && !machines.value.some((m) => m.machine_id === selectedMachineId.value)) {
    selectedMachineId.value = machines.value[0]?.machine_id ?? 'ALL'
  }
}

async function fetchTasks() {
  loading.value = true
  try {
    const params = {
      task_type: taskType.value,
      status: statusFilter.value,
      order_code: orderSearch.value.trim(),
    }
    if (taskType.value === 'MACHINE' && selectedMachineId.value !== 'ALL') {
      params.resource_id = selectedMachineId.value
    }
    tasks.value = (await api.listDispatch(params)).tasks
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loading.value = false
  }
}

function selectMachine(mid) {
  selectedMachineId.value = mid
  if (taskType.value !== 'MACHINE') taskType.value = 'MACHINE'
  fetchTasks()
}

function switchType(t) {
  taskType.value = t
  fetchTasks()
}

async function handleToggleFault(m) {
  const fault = m.status !== 'FAULT'
  try {
    const res = await api.toggleMachineFault(m.machine_id, fault, fault ? '现场报修停机' : '')
    if (fault) ElMessage.error(`${m.code} 已停机，阻塞 ${res.affected_tasks} 道工序，请回排产页重排`)
    else ElMessage.success(`${m.code} 已恢复上线`)
    await Promise.all([fetchMachines(), fetchTasks(), refreshOverview()])
    bumpDataVersion()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

function openAbnormalDialog(row) {
  abnormalTask.value = row
  abnormalForm.code = row.abnormal_code || ABNORMAL_CODES[0]
  abnormalForm.note = ''
  abnormalOpen.value = true
}

async function submitAbnormal() {
  if (!abnormalTask.value) return
  submittingAbnormal.value = true
  try {
    await api.dispatchAction(abnormalTask.value.task_id, 'report_delay', {
      abnormal_code: abnormalForm.code,
      note: abnormalForm.note || abnormalForm.code,
      shift_name: shiftName.value,
      operator_name: operatorName.value,
    })
    ElMessage.warning(`已上报异常：${abnormalForm.code}`)
    abnormalOpen.value = false
    await Promise.all([fetchTasks(), refreshOverview()])
    bumpDataVersion()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    submittingAbnormal.value = false
  }
}

async function handleScanLocate() {
  const raw = scanInput.value.trim()
  if (!raw) return
  let code = raw
  const match = raw.match(/ORD:([^|\s]+)/i)
  if (match && match[1]) code = match[1].trim()
  try {
    const res = await api.listDispatch({ task_type: 'MACHINE', order_code: code })
    const list = res.tasks || []
    if (!list.length) {
      ElMessage.warning(`未找到工单「${code}」对应的机台派工单`)
      return
    }
    const target = list.find((t) => t.status === 'RUNNING')
      || list.find((t) => t.status !== 'DONE')
      || list[0]
    taskType.value = 'MACHINE'
    selectedMachineId.value = Number(target.resource_id)
    orderSearch.value = target.order_code
    scanInput.value = ''
    await fetchTasks()
    ElMessage.success(`已扫码定位至 ${target.resource_name} · ${target.order_code} OP${target.op_index}`)
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function doAction(row, action) {
  try {
    await api.dispatchAction(row.task_id, action, {
      shift_name: shiftName.value,
      operator_name: operatorName.value,
    })
    ElMessage.success('报工已保存')
    await Promise.all([fetchTasks(), refreshOverview()])
    bumpDataVersion()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

watch(() => store.dataVersion, () => { fetchMachines(); fetchTasks() })
onMounted(async () => { await fetchMachines(); await fetchTasks() })
</script>
