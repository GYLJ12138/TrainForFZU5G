<template>
  <div class="sap-section-pad">
    <el-tabs v-model="activeSub" @tab-change="onTabChange">
      <el-tab-pane label="多维分析图表" name="charts">
        <template v-if="activeSol">
          <el-row :gutter="12" style="margin-bottom: 12px;">
            <el-col :xs="24" :lg="12">
              <div class="sap-section">
                <div class="sap-section-header">
                  <h2 class="sap-title">车间能耗结构分布（加工 / 空转换型 / AGV 搬运）</h2>
                  <span class="sap-meta-text">总计 {{ activeSol.estimated_kwh }} 度</span>
                </div>
                <div class="sap-section-pad" style="border: none;">
                  <div ref="energyPieRef" style="width: 100%; height: 225px;"></div>
                </div>
              </div>
            </el-col>
            <el-col :xs="24" :lg="12">
              <div class="sap-section">
                <div class="sap-section-header">
                  <h2 class="sap-title">峰谷平分时用电量与电费对比</h2>
                  <span class="sap-meta-text">当班预估 ¥{{ activeSol.estimated_cost_rmb }}</span>
                </div>
                <div class="sap-section-pad" style="border: none;">
                  <div ref="touBarRef" style="width: 100%; height: 225px;"></div>
                </div>
              </div>
            </el-col>
          </el-row>

          <el-row :gutter="12">
            <el-col :xs="24" :lg="12">
              <div class="sap-section">
                <div class="sap-section-header">
                  <h2 class="sap-title">机台工时构成分析（有效加工 / 异款换型 / 空转等待）</h2>
                </div>
                <div class="sap-section-pad" style="border: none;">
                  <div ref="machineStackRef" style="width: 100%; height: 235px;"></div>
                </div>
              </div>
            </el-col>
            <el-col :xs="24" :lg="12">
              <div class="sap-section">
                <div class="sap-section-header">
                  <h2 class="sap-title">AGV 车队搬运效率（重载时长 vs 空驶时长）</h2>
                </div>
                <div class="sap-section-pad" style="border: none;">
                  <div ref="agvBarRef" style="width: 100%; height: 235px;"></div>
                </div>
              </div>
            </el-col>
          </el-row>
        </template>
        <div v-else class="sap-meta-text" style="padding: 48px 0; text-align: center;">
          请先在「排产计划」一键排产并点击「下发车间派工」，此处将自动生成 4 张多维工业分析图表。
        </div>
      </el-tab-pane>

      <el-tab-pane label="派工与甘特图导出" name="exports">
        <div style="display: flex; justify-content: flex-end; gap: 8px; margin-bottom: 12px; flex-wrap: wrap;">
          <a href="/api/mes/export/dispatch-csv" download style="text-decoration: none;">
            <el-button size="small">下载派工单 CSV</el-button>
          </a>
          <a href="/api/mes/export/orders-csv" download style="text-decoration: none;">
            <el-button size="small">下载订单电费 CSV</el-button>
          </a>
          <a v-if="isAdmin" href="/api/mes/backup/db" download style="text-decoration: none;">
            <el-button size="small">备份数据库 (.db)</el-button>
          </a>
          <el-button type="primary" size="small" :loading="exporting" @click="generateGantts">
            生成三类高清甘特图
          </el-button>
        </div>

        <div v-if="exportedFiles.length" class="export-grid">
          <div v-for="(item, idx) in exportedFiles" :key="item.png_url" class="export-card">
            <el-image
              :src="item.png_url + '?t=' + stamp"
              :preview-src-list="previewList"
              :initial-index="idx"
              fit="contain"
              class="export-img"
              preview-teleported
            />
            <div class="export-card-foot">
              <span>{{ item.label }}</span>
              <div style="display: flex; gap: 6px;">
                <a :href="item.png_url" download style="text-decoration: none;"><el-button size="small">PNG</el-button></a>
                <a :href="item.svg_url" download style="text-decoration: none;"><el-button size="small">SVG</el-button></a>
              </div>
            </div>
          </div>
        </div>
        <div v-else class="sap-meta-text" style="padding: 36px 0; text-align: center;">
          点击“生成三类高清甘特图”，导出全车间 / 单机台 / 单工单 300 DPI 图片（PNG 与 SVG）。
        </div>
      </el-tab-pane>

      <el-tab-pane label="质量与良率统计" name="yield">
        <div class="sap-summary-bar" style="margin-bottom: 12px;">
          <div class="sap-summary-cell">
            <div class="sap-summary-label">累计实产</div>
            <div class="sap-summary-value">{{ yieldData.total_actual_meters }} 米</div>
            <div class="sap-summary-sub">已报工 {{ yieldData.reported_tasks_count }} 道工序</div>
          </div>
          <div class="sap-summary-cell">
            <div class="sap-summary-label">累计良品</div>
            <div class="sap-summary-value">{{ yieldData.total_good_meters }} 米</div>
            <div class="sap-summary-sub">综合良率 {{ yieldData.yield_rate_pct !== null ? `${yieldData.yield_rate_pct}%` : '--' }}</div>
          </div>
          <div class="sap-summary-cell">
            <div class="sap-summary-label">累计疵品</div>
            <div class="sap-summary-value" :class="{ warn: yieldData.total_defect_meters > 0 }">
              {{ yieldData.total_defect_meters }} 米
            </div>
            <div class="sap-summary-sub">疵点类别 {{ yieldData.defect_reasons.length }} 项</div>
          </div>
          <div class="sap-summary-cell">
            <div class="sap-summary-label">首要疵点</div>
            <div class="sap-summary-value">
              {{ yieldData.defect_reasons[0]?.reason || '无' }}
            </div>
            <div class="sap-summary-sub">
              {{ yieldData.defect_reasons[0] ? `${yieldData.defect_reasons[0].meters} 米（占比 ${yieldData.defect_reasons[0].share_pct}%）` : '当前暂无疵品记录' }}
            </div>
          </div>
        </div>

        <el-row :gutter="14">
          <el-col :xs="24" :lg="9">
            <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px;">按机台良率汇总</div>
            <el-table :data="yieldData.by_machine" border size="small" empty-text="暂无已完工报工记录">
              <el-table-column prop="machine_name" label="机台" min-width="120" show-overflow-tooltip />
              <el-table-column prop="actual_meters" label="实产(m)" width="78" align="right" />
              <el-table-column prop="defect_meters" label="疵品(m)" width="76" align="right" />
              <el-table-column label="良率" width="76" align="right">
                <template #default="{ row }">{{ row.yield_rate_pct }}%</template>
              </el-table-column>
            </el-table>
          </el-col>
          <el-col :xs="24" :lg="9">
            <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px;">按工单良率汇总</div>
            <el-table :data="yieldData.by_order" border size="small" empty-text="暂无已完工报工记录">
              <el-table-column prop="order_code" label="工单号" min-width="115" show-overflow-tooltip />
              <el-table-column prop="actual_meters" label="实产(m)" width="78" align="right" />
              <el-table-column prop="defect_meters" label="疵品(m)" width="76" align="right" />
              <el-table-column label="良率" width="76" align="right">
                <template #default="{ row }">{{ row.yield_rate_pct }}%</template>
              </el-table-column>
            </el-table>
          </el-col>
          <el-col :xs="24" :lg="6">
            <div style="font-size: 13px; font-weight: 600; margin-bottom: 8px;">疵点原因分布</div>
            <el-table :data="yieldData.defect_reasons" border size="small" empty-text="无疵品记录">
              <el-table-column prop="reason" label="疵点原因" min-width="95" show-overflow-tooltip />
              <el-table-column prop="meters" label="米数" width="66" align="right" />
              <el-table-column label="占比" width="66" align="right">
                <template #default="{ row }">{{ row.share_pct }}%</template>
              </el-table-column>
            </el-table>
          </el-col>
        </el-row>
      </el-tab-pane>

      <el-tab-pane label="车间操作日志" name="logs">
        <el-table :data="store.overview?.recent_logs || []" border size="small">
          <el-table-column prop="created_at" label="时间" width="165" />
          <el-table-column prop="category" label="模块" width="100" align="center" />
          <el-table-column prop="message" label="记录" show-overflow-tooltip />
        </el-table>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { canEditMasterData, energyToKwh, store } from '../store'

const activeSub = ref('charts')
const isAdmin = computed(() => canEditMasterData())
const exporting = ref(false)
const exportedFiles = ref([])
const stamp = ref(Date.now())

const energyPieRef = ref(null)
const touBarRef = ref(null)
const machineStackRef = ref(null)
const agvBarRef = ref(null)
let energyPieChart = null
let touBarChart = null
let machineStackChart = null
let agvBarChart = null

const activeSol = computed(() => store.overview?.published_run?.active_solution || null)
const previewList = computed(() => exportedFiles.value.map((f) => `${f.png_url}?t=${stamp.value}`))
const yieldData = computed(() => (
  store.overview?.yield_summary || {
    reported_tasks_count: 0,
    total_actual_meters: 0,
    total_good_meters: 0,
    total_defect_meters: 0,
    yield_rate_pct: null,
    by_machine: [],
    by_order: [],
    defect_reasons: [],
  }
))

function renderAllCharts() {
  const sol = activeSol.value
  if (!sol || activeSub.value !== 'charts') return

  if (energyPieRef.value) {
    if (!energyPieChart) energyPieChart = echarts.init(energyPieRef.value)
    energyPieChart.setOption({
      animation: false,
      tooltip: { trigger: 'item', formatter: '{b}: {c} 度 ({d}%)' },
      legend: { bottom: 0, textStyle: { fontSize: 12, color: '#556b82' } },
      series: [{
        type: 'pie',
        radius: ['46%', '70%'],
        center: ['50%', '45%'],
        label: { fontSize: 12, formatter: '{b}\n{d}%' },
        data: [
          { name: '加工能耗', value: energyToKwh(sol.pe), itemStyle: { color: '#1b6ec2' } },
          { name: '空转与换型', value: energyToKwh(sol.ie), itemStyle: { color: '#9eb0c4' } },
          { name: 'AGV 搬运', value: energyToKwh(sol.te), itemStyle: { color: '#2e7d6f' } },
        ],
      }],
    })
  }

  if (touBarRef.value) {
    if (!touBarChart) touBarChart = echarts.init(touBarRef.value)
    const tb = sol.tou_breakdown || {}
    const tiers = [
      { key: 'VALLEY', label: '谷段' },
      { key: 'FLAT', label: '平段' },
      { key: 'PEAK', label: '峰段' },
      { key: 'SHARP', label: '尖峰' },
    ]
    touBarChart.setOption({
      animation: false,
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { top: 0, left: 'center', textStyle: { fontSize: 12, color: '#556b82' } },
      grid: { left: 46, right: 48, top: 38, bottom: 26 },
      xAxis: { type: 'category', data: tiers.map((t) => t.label), axisLabel: { color: '#556b82' } },
      yAxis: [
        { type: 'value', name: '度', axisLabel: { fontSize: 11, color: '#556b82' }, splitLine: { lineStyle: { color: '#edf1f5' } } },
        { type: 'value', name: '元', axisLabel: { fontSize: 11, color: '#8d5318', formatter: '¥{value}' }, splitLine: { show: false } },
      ],
      series: [
        { name: '用电量(度)', type: 'bar', barMaxWidth: 26, itemStyle: { color: '#1b6ec2' }, data: tiers.map((t) => tb[t.key]?.kwh ?? 0) },
        { name: '电费(元)', type: 'bar', yAxisIndex: 1, barMaxWidth: 26, itemStyle: { color: '#b06a27' }, data: tiers.map((t) => tb[t.key]?.rmb ?? 0) },
      ],
    })
  }

  if (machineStackRef.value) {
    if (!machineStackChart) machineStackChart = echarts.init(machineStackRef.value)
    const ms = sol.machine_stats || []
    machineStackChart.setOption({
      animation: false,
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { top: 0, left: 'center', textStyle: { fontSize: 12, color: '#556b82' } },
      grid: { left: 46, right: 16, top: 36, bottom: 26 },
      xAxis: { type: 'category', data: ms.map((m) => `M${m.machine_id}`), axisLabel: { color: '#1d2d3e' } },
      yAxis: { type: 'value', name: '分钟', axisLabel: { fontSize: 11, color: '#556b82' }, splitLine: { lineStyle: { color: '#edf1f5' } } },
      series: [
        { name: '有效加工', type: 'bar', stack: 't', barMaxWidth: 24, itemStyle: { color: '#1b6ec2' }, data: ms.map((m) => Math.round(m.processing_time || 0)) },
        { name: '异款换型', type: 'bar', stack: 't', barMaxWidth: 24, itemStyle: { color: '#b06a27' }, data: ms.map((m) => Math.round(m.changeover_time || 0)) },
        { name: '空转等待', type: 'bar', stack: 't', barMaxWidth: 24, itemStyle: { color: '#c5d2e0' }, data: ms.map((m) => Math.round(m.idle_time || 0)) },
      ],
    })
  }

  if (agvBarRef.value) {
    if (!agvBarChart) agvBarChart = echarts.init(agvBarRef.value)
    const agvs = sol.agv_stats || []
    agvBarChart.setOption({
      animation: false,
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { top: 0, left: 'center', textStyle: { fontSize: 12, color: '#556b82' } },
      grid: { left: 46, right: 16, top: 36, bottom: 26 },
      xAxis: { type: 'category', data: agvs.map((a) => a.name || `AGV${a.agv_id}`), axisLabel: { fontSize: 11, color: '#1d2d3e' } },
      yAxis: { type: 'value', name: '分钟', axisLabel: { fontSize: 11, color: '#556b82' }, splitLine: { lineStyle: { color: '#edf1f5' } } },
      series: [
        { name: '重载搬运', type: 'bar', barMaxWidth: 24, itemStyle: { color: '#2e7d6f' }, data: agvs.map((a) => Math.round(a.loaded_time || 0)) },
        { name: '空驶赶赴', type: 'bar', barMaxWidth: 24, itemStyle: { color: '#9eb0c4' }, data: agvs.map((a) => Math.round(a.empty_time || 0)) },
      ],
    })
  }
}

function resizeAll() {
  energyPieChart?.resize()
  touBarChart?.resize()
  machineStackChart?.resize()
  agvBarChart?.resize()
}

async function onTabChange(name) {
  if (name === 'charts') {
    await nextTick()
    renderAllCharts()
    resizeAll()
  }
}

async function generateGantts() {
  exporting.value = true
  try {
    const res = await api.exportGantt300Dpi({})
    exportedFiles.value = res.files || []
    stamp.value = Date.now()
    ElMessage.success('已生成三类 300 DPI 甘特图')
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    exporting.value = false
  }
}

watch(activeSol, async () => {
  await nextTick()
  renderAllCharts()
})

onMounted(async () => {
  await nextTick()
  renderAllCharts()
  window.addEventListener('resize', resizeAll)
})

onActivated(async () => {
  await nextTick()
  renderAllCharts()
  resizeAll()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', resizeAll)
  energyPieChart?.dispose()
  touBarChart?.dispose()
  machineStackChart?.dispose()
  agvBarChart?.dispose()
})
</script>
