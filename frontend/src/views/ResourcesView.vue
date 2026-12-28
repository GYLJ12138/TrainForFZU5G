<template>
  <div class="sap-section-pad">
    <div v-if="!isAdmin" class="sap-readonly-bar">
      当前角色为「排产员」（主数据只读）：可查阅机台参数、电价表与换型规则；如需新增/修改设备或备份数据库，请切换至「系统管理员」。
    </div>
    <el-tabs v-model="activeSub">
      <el-tab-pane label="机台台账" name="machines">
        <div v-if="isAdmin" style="display: flex; justify-content: flex-end; margin-bottom: 10px;">
          <el-button type="primary" size="small" @click="openMachineDialog(null)">新增机台</el-button>
        </div>
        <el-table :data="machines" border size="small">
          <el-table-column prop="code" label="编号" width="75" align="center" />
          <el-table-column prop="name" label="设备名称" min-width="180" />
          <el-table-column prop="machine_type" label="类型" width="130" />
          <el-table-column prop="zone" label="分区" width="110" />
          <el-table-column prop="idle_power" label="空转功率 (kW)" width="115" align="right" />
          <el-table-column prop="changeover_time" label="换型工时 (min)" width="120" align="right" />
          <el-table-column label="状态" width="90" align="center">
            <template #default="{ row }">
              <el-tag :type="statusTagMeta(row.status).type" size="small" effect="plain">
                {{ statusTagMeta(row.status).text }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column v-if="isAdmin" label="操作" width="120" align="center">
            <template #default="{ row }">
              <el-button type="primary" link size="small" @click="openMachineDialog(row)">编辑</el-button>
              <el-button type="danger" link size="small" @click="handleDeleteMachine(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="AGV 与电价参数" name="agv_settings">
        <el-row :gutter="24">
          <el-col :xs="24" :lg="13">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
              <h2 class="sap-title">AGV 车队</h2>
              <el-button v-if="isAdmin" size="small" @click="agvOpen = true">新增 AGV</el-button>
            </div>
            <el-table :data="agvs" border size="small">
              <el-table-column prop="agv_id" label="ID" width="55" align="center" />
              <el-table-column prop="name" label="名称" min-width="160" />
              <el-table-column prop="load_power" label="负载 (kW)" width="90" align="right" />
              <el-table-column prop="idle_power" label="空驶 (kW)" width="90" align="right" />
              <el-table-column label="状态" width="85" align="center">
                <template #default="{ row }">
                  <el-tag :type="statusTagMeta(row.status).type" size="small" effect="plain">
                    {{ statusTagMeta(row.status).text }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column v-if="isAdmin" label="操作" width="80" align="center">
                <template #default="{ row }">
                  <el-button type="primary" link size="small" @click="toggleAgv(row)">
                    {{ row.status === 'ONLINE' ? '充电' : '上线' }}
                  </el-button>
                </template>
              </el-table-column>
            </el-table>
          </el-col>

          <el-col :xs="24" :lg="11">
            <h2 class="sap-title" style="margin-bottom: 12px;">车间与峰谷电价参数</h2>
            <el-form :model="sForm" :disabled="!isAdmin" label-width="135px" size="small">
              <el-form-item label="车间名称"><el-input v-model="sForm.plant_name" /></el-form-item>
              <el-form-item label="开班时刻 (时)">
                <el-input-number v-model="sForm.shift_start_hour" :min="0" :max="23" />
              </el-form-item>
              <el-form-item label="均价兜底 (元/度)">
                <el-input-number v-model="sForm.elec_price_rmb" :min="0.01" :step="0.05" :precision="2" />
              </el-form-item>
              <el-form-item label="折算 (度/单位)">
                <el-input-number v-model="sForm.energy_to_kwh" :min="0.001" :step="0.005" :precision="3" />
              </el-form-item>
              <el-form-item label="色系梯度换型">
                <el-switch v-model="sForm.use_changeover" active-text="启用" inactive-text="关闭" />
              </el-form-item>
              <el-form-item label="峰谷分时电价">
                <el-switch v-model="sForm.tou_enabled" active-text="启用" inactive-text="按均价" />
              </el-form-item>
            </el-form>

            <el-table v-if="sForm.tou_enabled" :data="sForm.tou_schedule" border size="small" style="margin-bottom: 10px;">
              <el-table-column label="时段 (h)" width="105" align="center">
                <template #default="{ row }">{{ String(row.start_hour).padStart(2, '0') }}:00–{{ String(row.end_hour).padStart(2, '0') }}:00</template>
              </el-table-column>
              <el-table-column prop="label" label="档位" width="75" align="center" />
              <el-table-column label="单价 (元/度)" align="center">
                <template #default="{ row }">
                  <el-input-number v-model="row.price" :disabled="!isAdmin" size="small" :min="0.05" :step="0.05" :precision="2" style="width: 115px;" />
                </template>
              </el-table-column>
            </el-table>

            <div v-if="isAdmin" style="display: flex; gap: 8px; flex-wrap: wrap;">
              <el-button type="primary" size="small" :loading="savingSettings" @click="saveSettings">
                保存参数与电价表
              </el-button>
              <a href="/api/mes/backup/db" download style="text-decoration: none;">
                <el-button size="small">备份数据库 (.db)</el-button>
              </a>
            </div>
          </el-col>
        </el-row>
      </el-tab-pane>

      <el-tab-pane label="色系换型规则" name="changeover">
        <el-row :gutter="16">
          <el-col :xs="24" :lg="11">
            <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px;">染整色系梯度换型系数矩阵（前道色系 → 后道色系）</div>
            <el-table :data="changeoverRules" border size="small">
              <el-table-column prop="from_label" label="前道 \ 后道" width="96" align="center">
                <template #default="{ row }"><strong>{{ row.from_label }}</strong></template>
              </el-table-column>
              <el-table-column
                v-for="idx in [0, 1, 2]"
                :key="idx"
                :label="['浅色', '中色', '深色'][idx]"
                align="center"
              >
                <template #default="{ row }">
                  <div style="font-weight: 600;">{{ row.cells[idx]?.multiplier }}×</div>
                  <div class="sap-meta-text" style="font-size: 11px;">{{ row.cells[idx]?.rule_label }}</div>
                </template>
              </el-table-column>
            </el-table>
          </el-col>
          <el-col :xs="24" :lg="13">
            <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px;">各机台换型实际工时（分钟）</div>
            <el-table :data="machines" border size="small">
              <el-table-column prop="name" label="机台" min-width="145" />
              <el-table-column prop="changeover_time" label="基准换型" width="85" align="right">
                <template #default="{ row }">{{ row.changeover_time }} 分</template>
              </el-table-column>
              <el-table-column label="浅→深 (0.8×)" width="102" align="right">
                <template #default="{ row }">{{ (row.changeover_time * 0.8).toFixed(1) }} 分</template>
              </el-table-column>
              <el-table-column label="深→浅洗缸 (1.5×)" width="122" align="right">
                <template #default="{ row }">
                  <span style="color: #aa0808; font-weight: 600;">{{ (row.changeover_time * 1.5).toFixed(1) }} 分</span>
                </template>
              </el-table-column>
            </el-table>
          </el-col>
        </el-row>
      </el-tab-pane>

      <el-tab-pane label="运输耗时矩阵" name="matrix">
        <el-table :data="matrixRows" border size="small">
          <el-table-column prop="label" label="起点 \ 终点" width="100" fixed align="center">
            <template #default="{ row }"><strong>{{ row.label }}</strong></template>
          </el-table-column>
          <el-table-column
            v-for="(_, colIdx) in matrixSize"
            :key="colIdx"
            :label="colIdx === 0 ? 'LU' : `M${colIdx}`"
            align="center"
            min-width="64"
          >
            <template #default="{ row }">{{ row.values[colIdx] }}</template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="machineOpen" :title="editingMachine ? '编辑机台' : '新增机台'" width="480px" :close-on-click-modal="false">
      <el-form :model="mForm" label-width="105px" size="small">
        <el-form-item label="设备名称"><el-input v-model="mForm.name" /></el-form-item>
        <el-form-item label="类型"><el-input v-model="mForm.machine_type" /></el-form-item>
        <el-form-item label="分区"><el-input v-model="mForm.zone" /></el-form-item>
        <el-form-item label="空转功率(kW)"><el-input-number v-model="mForm.idle_power" :min="0.1" :step="0.1" /></el-form-item>
        <el-form-item label="换型工时(min)"><el-input-number v-model="mForm.changeover_time" :min="0" :step="0.5" /></el-form-item>
        <el-form-item label="状态">
          <el-select v-model="mForm.status" style="width: 100%;">
            <el-option label="在线" value="ONLINE" />
            <el-option label="维保" value="MAINTENANCE" />
            <el-option label="故障" value="FAULT" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button size="small" @click="machineOpen = false">取消</el-button>
        <el-button size="small" type="primary" @click="saveMachine">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="agvOpen" title="新增 AGV" width="420px" :close-on-click-modal="false">
      <el-form :model="aForm" label-width="105px" size="small">
        <el-form-item label="名称"><el-input v-model="aForm.name" /></el-form-item>
        <el-form-item label="负载功率(kW)"><el-input-number v-model="aForm.load_power" :min="0.2" :step="0.1" /></el-form-item>
        <el-form-item label="空驶功率(kW)"><el-input-number v-model="aForm.idle_power" :min="0.1" :step="0.1" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button size="small" @click="agvOpen = false">取消</el-button>
        <el-button size="small" type="primary" @click="saveAgv">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { bumpDataVersion, canEditMasterData, refreshOverview, statusTagMeta, store } from '../store'

const activeSub = ref('machines')
const isAdmin = computed(() => canEditMasterData())
const machines = ref([])
const agvs = ref([])
const matrix = ref([])
const changeoverRules = ref([])
const savingSettings = ref(false)
const machineOpen = ref(false)
const editingMachine = ref(null)
const agvOpen = ref(false)

const mForm = reactive({ name: '', machine_type: '喷气织机', zone: '织造区', idle_power: 1.2, changeover_time: 6.0, status: 'ONLINE' })
const aForm = reactive({ name: '', load_power: 2.0, idle_power: 1.0 })
const sForm = reactive({
  plant_name: '',
  shift_start_hour: 8,
  elec_price_rmb: 0.85,
  energy_to_kwh: 0.02,
  use_changeover: true,
  tou_enabled: true,
  tou_schedule: [],
})

const matrixSize = computed(() => matrix.value.length)
const matrixRows = computed(() => matrix.value.map((row, i) => ({ label: i === 0 ? 'LU' : `M${i}`, values: row })))

async function fetchWorkshop() {
  const ws = await api.getWorkshop()
  machines.value = ws.machines
  agvs.value = ws.agvs
  matrix.value = ws.transit_matrix || []
  changeoverRules.value = ws.changeover_rules || []
  Object.assign(sForm, {
    plant_name: ws.settings.plant_name,
    shift_start_hour: ws.settings.shift_start_hour ?? 8,
    elec_price_rmb: ws.settings.elec_price_rmb,
    energy_to_kwh: ws.settings.energy_to_kwh,
    use_changeover: Boolean(ws.settings.use_changeover),
    tou_enabled: Boolean(ws.settings.tou_enabled ?? true),
    tou_schedule: JSON.parse(JSON.stringify(ws.settings.tou_schedule || [])),
  })
}

function openMachineDialog(row) {
  editingMachine.value = row
  if (row) Object.assign(mForm, { name: row.name, machine_type: row.machine_type, zone: row.zone, idle_power: row.idle_power, changeover_time: row.changeover_time, status: row.status })
  else Object.assign(mForm, { name: '', machine_type: '喷气织机', zone: '织造区', idle_power: 1.2, changeover_time: 6.0, status: 'ONLINE' })
  machineOpen.value = true
}

async function saveMachine() {
  try {
    if (editingMachine.value) await api.updateMachine(editingMachine.value.machine_id, { ...mForm })
    else await api.createMachine({ ...mForm })
    machineOpen.value = false
    ElMessage.success('已保存机台')
    await Promise.all([fetchWorkshop(), refreshOverview()])
    bumpDataVersion()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function handleDeleteMachine(row) {
  try {
    await ElMessageBox.confirm(`确认删除机台 ${row.name}？`, '删除机台', { type: 'warning' })
    await api.deleteMachine(row.machine_id)
    ElMessage.success('已删除机台')
    await Promise.all([fetchWorkshop(), refreshOverview()])
    bumpDataVersion()
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(e.message || '删除失败')
  }
}

async function saveAgv() {
  try {
    await api.createAgv({ ...aForm })
    agvOpen.value = false
    ElMessage.success('已添加 AGV')
    await Promise.all([fetchWorkshop(), refreshOverview()])
    bumpDataVersion()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function toggleAgv(row) {
  try {
    await api.updateAgv(row.agv_id, { status: row.status === 'ONLINE' ? 'CHARGING' : 'ONLINE' })
    await Promise.all([fetchWorkshop(), refreshOverview()])
    bumpDataVersion()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function saveSettings() {
  savingSettings.value = true
  try {
    await api.updateSettings({ ...sForm })
    ElMessage.success('已保存参数')
    await refreshOverview()
    bumpDataVersion()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    savingSettings.value = false
  }
}

watch(() => store.dataVersion, fetchWorkshop)
onMounted(fetchWorkshop)
</script>
