<template>
  <div style="display: flex; flex-direction: column; gap: 10px;">
    <!-- 机台工位切换条 -->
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
          <span v-if="m.status === 'FAULT'" class="station-dot"></span>
          {{ m.code }} {{ m.machine_type }}
        </button>
      </div>

      <div v-if="selectedMachine" class="sap-toolbar-group">
        <el-button
          :type="selectedMachine.status === 'FAULT' ? 'default' : 'danger'"
          size="small"
          plain
          @click="handleToggleFault(selectedMachine)"
        >
          {{ selectedMachine.status === 'FAULT' ? '修复恢复生产' : '设备报修（模拟故障）' }}
        </el-button>
      </div>
    </div>

    <!-- 工位焦点区：当前在织 + 下一单备料与换款预告 -->
    <div v-if="selectedMachine && taskType === 'MACHINE'" class="pod-focus-grid">
      <div class="pod-card" :class="{ fault: selectedMachine.status === 'FAULT' }">
        <div class="pod-card-title">
          <span>{{ selectedMachine.name }} · 当前工单</span>
          <el-tag :type="selectedMachine.status === 'FAULT' ? 'danger' : statusTagMeta(currentTask?.status || 'ONLINE').type" size="small" effect="plain">
            {{ selectedMachine.status === 'FAULT' ? '设备故障停机' : currentTask ? statusTagMeta(currentTask.status).text : '空闲' }}
          </el-tag>
        </div>

        <template v-if="currentTask">
          <div class="pod-card-order">
            {{ currentTask.order_code }}（OP{{ currentTask.op_index }} {{ currentTask.stage_name }}）
          </div>
          <div class="pod-card-meta">
            款号 {{ currentTask.style_code || '-' }} · 计划 {{ minToClock(currentTask.planned_start) }} ~ {{ minToClock(currentTask.planned_end) }}
          </div>
          <div style="display: flex; gap: 8px; margin-top: 4px;">
            <el-button
              v-if="currentTask.status === 'PENDING' || currentTask.status === 'DELAYED'"
              type="primary"
              size="small"
              :disabled="selectedMachine.status === 'FAULT'"
              @click="doAction(currentTask, 'start')"
            >
              开始生产
            </el-button>
            <el-button
              v-if="currentTask.status === 'RUNNING'"
              type="success"
              size="small"
              @click="doAction(currentTask, 'complete')"
            >
              完工报工
            </el-button>
            <el-button
              v-if="currentTask.status !== 'DONE' && currentTask.status !== 'BLOCKED'"
              size="small"
              @click="doAction(currentTask, 'report_delay')"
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
          <el-table-column prop="task_id" label="单号" width="66" align="center" />
          <el-table-column prop="resource_name" label="机台 / 车辆" min-width="145" />
          <el-table-column label="工单 / 工序与搬运路径" min-width="210">
            <template #default="{ row }">
              <strong>{{ row.order_code }}</strong>
              <span class="sap-meta-text" style="margin-left: 8px;">
                <template v-if="row.task_type === 'AGV'">
                  {{ row.from_loc === 0 ? '上料站 LU' : 'M' + row.from_loc }} -> {{ row.to_loc === 0 ? '上料站 LU' : 'M' + row.to_loc }}
                </template>
                <template v-else>OP{{ row.op_index }} {{ row.stage_name }}</template>
              </span>
            </template>
          </el-table-column>
          <el-table-column label="计划时段" width="125" align="center">
            <template #default="{ row }">{{ minToClock(row.planned_start) }} ~ {{ minToClock(row.planned_end) }}</template>
          </el-table-column>
          <el-table-column label="状态" width="88" align="center">
            <template #default="{ row }">
              <el-tag :type="statusTagMeta(row.status).type" size="small" effect="plain">
                {{ statusTagMeta(row.status).text }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="operator_note" label="备注" min-width="120" show-overflow-tooltip />
          <el-table-column label="操作" width="205" align="center" fixed="right">
            <template #default="{ row }">
              <el-button v-if="row.status === 'PENDING' || row.status === 'DELAYED'" type="primary" link size="small" @click="doAction(row, 'start')">开工</el-button>
              <el-button v-if="row.status === 'RUNNING'" type="success" link size="small" @click="doAction(row, 'complete')">完工</el-button>
              <el-button v-if="row.status !== 'DONE'" type="info" link size="small" @click="doAction(row, 'toggle_lock')">{{ row.locked ? '解锁' : '锁定' }}</el-button>
              <el-button v-if="row.status !== 'DONE' && row.status !== 'BLOCKED'" type="warning" link size="small" @click="doAction(row, 'report_delay')">报异常</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { bumpDataVersion, minToClock, refreshOverview, statusTagMeta, store } from '../store'

const loading = ref(false)
const machines = ref([])
const tasks = ref([])
const selectedMachineId = ref(1)
const taskType = ref('MACHINE')
const statusFilter = ref('')
const orderSearch = ref('')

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

async function fetchMachines() {
  machines.value = (await api.getWorkshop()).machines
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

async function doAction(row, action) {
  let note = ''
  if (action === 'report_delay') {
    try {
      const { value } = await ElMessageBox.prompt('输入异常原因', '上报异常', {
        inputValue: '原料未到，预计延误 20 分钟',
      })
      note = value || '现场上报异常'
    } catch {
      return
    }
  }
  try {
    await api.dispatchAction(row.task_id, action, note)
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
