<template>
  <div class="sap-section-pad">
    <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px;">
      <h2 class="sap-title">算法引擎诊断与基准验证</h2>
      <el-button size="small" @click="navigateTo('sequencer')">返回排产计划</el-button>
    </div>

    <el-tabs v-model="activeSub" @tab-change="onTabChange">
      <!-- Tab 1: 多算法求解与 Pareto 前沿（答辩核验底牌） -->
      <el-tab-pane label="多算法求解与 Pareto 前沿" name="pareto">
        <div class="sap-toolbar" style="margin-bottom: 12px;">
          <div class="sap-toolbar-group">
            <el-select v-model="algorithm" size="small" style="width: 145px;">
              <el-option label="ILMPEA" value="ILMPEA" />
              <el-option label="MPEA-VNS" value="MPEA-VNS" />
              <el-option label="MPEA-S" value="MPEA-S" />
              <el-option label="MPEA" value="MPEA" />
              <el-option label="NSGA-II" value="NSGA-II" />
              <el-option label="MOEA/D" value="MOEA/D" />
            </el-select>
            <el-select v-model="budgetSec" size="small" style="width: 82px;">
              <el-option label="3 秒" :value="3" />
              <el-option label="6 秒" :value="6" />
              <el-option label="12 秒" :value="12" />
              <el-option label="20 秒" :value="20" />
            </el-select>
            <el-input-number v-model="seed" size="small" :min="1" :max="99999" controls-position="right" style="width: 82px;" />
            <el-button type="primary" size="small" :loading="solving" @click="runDiagnostic">运行求解</el-button>
          </div>
          <el-select v-model="selectedRunId" size="small" placeholder="历史批次" style="width: 210px;" @change="loadRun">
            <el-option v-for="r in runs" :key="r.run_id" :label="`${r.run_id} · ${r.algorithm}`" :value="r.run_id" />
          </el-select>
        </div>

        <el-row v-if="activeRun?.solutions?.length" :gutter="16">
          <el-col :xs="24" :lg="13">
            <div ref="paretoRef" style="height: 290px; width: 100%;"></div>
          </el-col>
          <el-col :xs="24" :lg="11">
            <el-descriptions :column="2" border size="small">
              <el-descriptions-item label="算法">{{ activeRun.algorithm }}</el-descriptions-item>
              <el-descriptions-item label="求解耗时">{{ activeSol.runtime_sec }} s</el-descriptions-item>
              <el-descriptions-item label="Cmax">{{ activeSol.cmax }}</el-descriptions-item>
              <el-descriptions-item label="TEC">{{ activeSol.tec }}</el-descriptions-item>
              <el-descriptions-item label="加工能耗 PE">{{ activeSol.pe }}</el-descriptions-item>
              <el-descriptions-item label="空转能耗 IE">{{ activeSol.ie }}</el-descriptions-item>
              <el-descriptions-item label="搬运能耗 TE">{{ activeSol.te }}</el-descriptions-item>
              <el-descriptions-item label="行为克隆耗时">{{ activeSol.il_train_sec }} s</el-descriptions-item>
              <el-descriptions-item label="进化代数">{{ activeSol.generations }}</el-descriptions-item>
              <el-descriptions-item label="前沿代表解数">{{ activeRun.solutions.length }}</el-descriptions-item>
            </el-descriptions>
          </el-col>
        </el-row>
        <div v-else class="sap-meta-text" style="padding: 30px 0; text-align: center;">
          暂无已完成的求解记录。
        </div>
      </el-tab-pane>

      <!-- Tab 2: 23 算例 × 6 算法基准验真 -->
      <el-tab-pane label="23 算例 × 6 算法基准验证" name="benchmark">
        <div v-if="anovaText" class="sap-meta-text" style="margin-bottom: 10px;">
          {{ anovaText }}
        </div>

        <el-table v-loading="loadingBench" :data="metricRows" border size="small" style="margin-bottom: 12px;">
          <el-table-column prop="algorithm" label="算法" min-width="145">
            <template #default="{ row }"><strong>{{ row.algorithm }}</strong></template>
          </el-table-column>
          <el-table-column prop="GD" label="GD（↓）" align="right" />
          <el-table-column prop="IGD" label="IGD（↓）" align="right" />
          <el-table-column prop="HV" label="HV（↑）" align="right" />
          <el-table-column prop="hv_p_vs_ilmpea" label="HV 配对 t 检验 p（vs ILMPEA）" align="right" />
        </el-table>

        <el-row :gutter="10">
          <el-col v-for="(fig, idx) in figures" :key="fig.name" :xs="24" :sm="12" :md="8" style="margin-bottom: 10px;">
            <div class="export-card">
              <el-image
                :src="fig.png_url"
                :preview-src-list="figUrls"
                :initial-index="idx"
                fit="contain"
                class="export-img"
                style="height: 165px;"
                preview-teleported
              />
              <div class="export-card-foot">
                <span class="sap-meta-text" style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
                  {{ fig.name }}
                </span>
                <a :href="fig.png_url" target="_blank" style="text-decoration: none;">
                  <el-button size="small" link type="primary">原图</el-button>
                </a>
              </div>
            </div>
          </el-col>
        </el-row>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import * as echarts from 'echarts'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { bumpDataVersion, navigateTo } from '../store'

const activeSub = ref('pareto')
const algorithm = ref('ILMPEA')
const budgetSec = ref(6)
const seed = ref(42)
const solving = ref(false)
const runs = ref([])
const selectedRunId = ref('')
const activeRun = ref(null)
const selectedIdx = ref(0)

const loadingBench = ref(false)
const metricRows = ref([])
const anovaText = ref('')
const figures = ref([])

const paretoRef = ref(null)
let paretoChart = null
let pollTimer = null

const activeSol = computed(() => activeRun.value?.solutions?.[selectedIdx.value] || null)
const figUrls = computed(() => figures.value.map((f) => f.png_url))

function renderPareto() {
  if (!paretoRef.value || !activeRun.value?.solutions?.length) return
  if (!paretoChart) {
    paretoChart = echarts.init(paretoRef.value)
    paretoChart.on('click', (p) => {
      if (typeof p.dataIndex === 'number') {
        selectedIdx.value = p.dataIndex
        renderPareto()
      }
    })
  }
  const sols = activeRun.value.solutions
  paretoChart.setOption({
    tooltip: {
      trigger: 'item',
      backgroundColor: '#1d2d3e',
      borderWidth: 0,
      textStyle: { color: '#fff', fontSize: 12 },
      formatter: (p) => `Cmax：${p.value[0]}<br/>TEC：${p.value[1]}`,
    },
    grid: { left: 66, right: 20, top: 28, bottom: 42 },
    xAxis: {
      type: 'value',
      name: 'Cmax',
      nameLocation: 'middle',
      nameGap: 26,
      scale: true,
      axisLabel: { color: '#556b82', fontSize: 12 },
      splitLine: { lineStyle: { type: 'dashed', color: '#eaecef' } },
    },
    yAxis: {
      type: 'value',
      name: 'TEC',
      scale: true,
      axisLabel: { color: '#556b82', fontSize: 12 },
      splitLine: { lineStyle: { type: 'dashed', color: '#eaecef' } },
    },
    series: [
      {
        type: 'line',
        data: sols.map((s) => [s.cmax, s.tec]),
        lineStyle: { color: '#99c4f7', width: 1.5 },
        showSymbol: false,
        silent: true,
      },
      {
        type: 'scatter',
        cursor: 'pointer',
        data: sols.map((s, i) => ({
          value: [s.cmax, s.tec],
          symbolSize: i === selectedIdx.value ? 12 : 8,
          itemStyle: { color: i === selectedIdx.value ? '#aa0808' : '#0070f2' },
        })),
      },
    ],
  })
}

async function loadRuns() {
  const res = await api.listSchedules(20)
  runs.value = res.runs
  if (!activeRun.value && runs.value.length) {
    const pick = runs.value.find((r) => r.status === 'DONE')
    if (pick) await loadRun(pick.run_id)
  }
}

async function loadRun(runId) {
  if (!runId) return
  activeRun.value = await api.getSchedule(runId)
  selectedRunId.value = runId
  selectedIdx.value = activeRun.value.selected_idx || 0
  await nextTick()
  renderPareto()
}

async function runDiagnostic() {
  solving.value = true
  try {
    const res = await api.runSchedule({
      algorithm: algorithm.value,
      budget_sec: budgetSec.value,
      seed: seed.value,
      respect_locked: true,
      trigger_reason: '算法引擎诊断对比',
    })
    if (pollTimer) clearInterval(pollTimer)
    pollTimer = setInterval(async () => {
      const r = await api.getSchedule(res.run_id)
      if (r.status === 'DONE') {
        clearInterval(pollTimer)
        pollTimer = null
        solving.value = false
        activeRun.value = r
        selectedRunId.value = r.run_id
        selectedIdx.value = r.selected_idx || 0
        await loadRuns()
        bumpDataVersion()
        await nextTick()
        renderPareto()
        ElMessage.success(`${r.algorithm} 求解完成`)
      } else if (r.status === 'FAILED') {
        clearInterval(pollTimer)
        pollTimer = null
        solving.value = false
        ElMessage.error(r.message)
      }
    }, 450)
  } catch (e) {
    solving.value = false
    ElMessage.error(e.message)
  }
}

async function loadBenchmark() {
  loadingBench.value = true
  try {
    const [summary, dash] = await Promise.all([api.getBenchmarkSummary(), api.getDashboardData()])
    const st = summary.statistical_tests || {}
    const hvPairs = st.HV?.paired_ttest_p || {}
    metricRows.value = Object.entries(summary.mean_metrics || {}).map(([algo, m]) => {
      let pStr = algo === 'ILMPEA' ? '基准对照' : '-'
      const key = `ILMPEA vs ${algo}`
      if (algo !== 'ILMPEA' && hvPairs[key] !== undefined) {
        const pv = Number(hvPairs[key])
        pStr = pv < 0.001 ? pv.toExponential(2) : pv.toFixed(4)
      }
      return {
        algorithm: algo,
        GD: Number(m.GD).toFixed(4),
        IGD: Number(m.IGD).toFixed(4),
        HV: Number(m.HV).toFixed(4),
        hv_p_vs_ilmpea: pStr,
      }
    })
    const gdP = st.GD?.anova_p ?? st.GD?.p_value
    const igdP = st.IGD?.anova_p ?? st.IGD?.p_value
    const hvP = st.HV?.anova_p ?? st.HV?.p_value
    if (gdP !== undefined && igdP !== undefined && hvP !== undefined) {
      anovaText.value = `23 算例 × 6 算法单因素 ANOVA：GD p=${Number(gdP).toExponential(2)}，IGD p=${Number(igdP).toExponential(2)}，HV p=${Number(hvP).toExponential(2)}`
    }
    figures.value = (dash.figures || []).slice(0, 9)
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loadingBench.value = false
  }
}

function onTabChange(name) {
  if (name === 'pareto') nextTick(() => paretoChart?.resize())
}

onMounted(async () => { await Promise.all([loadRuns(), loadBenchmark()]) })
onBeforeUnmount(() => { if (pollTimer) clearInterval(pollTimer); paretoChart?.dispose() })
</script>
