<template>
  <div ref="chartRef" :style="{ width: '100%', height }"></div>
</template>

<script setup>
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import { store } from '../store'

const props = defineProps({
  solution: { type: Object, default: null },
  height: { type: String, default: '240px' },
})

const chartRef = ref(null)
let chart = null

const profile = computed(() => {
  const sol = props.solution
  if (!sol) return []
  if (Array.isArray(sol.hourly_profile) && sol.hourly_profile.length) {
    return sol.hourly_profile
  }
  // 兼容旧版 SQLite 已存排程：由 op_events 与电价表即时估算逐小时曲线
  const startH = Number(store.overview?.settings?.shift_start_hour ?? 8)
  const factor = Number(store.overview?.settings?.energy_to_kwh ?? 0.02)
  const flatP = Number(store.overview?.settings?.elec_price_rmb ?? 0.85)
  const touOn = Boolean(store.overview?.settings?.tou_enabled ?? true)
  const sched = store.overview?.settings?.tou_schedule || []
  const cmaxH = Math.max(8, Math.ceil(Number(sol.cmax || 0) / 60))
  const buckets = new Map()
  for (const ev of sol.op_events || []) {
    const dur = Math.max(1e-6, Number(ev.processing_time || 0))
    const pwr = Number(ev.processing_energy || 0) / dur
    let cur = startH * 60 + Number(ev.start_time || 0)
    const end = startH * 60 + Number(ev.end_time || 0)
    while (cur < end - 1e-6) {
      const h = Math.floor(cur / 60)
      const nxt = Math.min(end, (h + 1) * 60)
      const kwh = (nxt - cur) * pwr * factor
      buckets.set(h, (buckets.get(h) || 0) + kwh)
      cur = nxt
    }
  }
  const out = []
  for (let h = startH; h < startH + cmaxH; h++) {
    const inDay = h % 24
    const seg = sched.find((s) => inDay >= s.start_hour && inDay < s.end_hour)
    const price = touOn && seg ? Number(seg.price) : flatP
    const pKwh = Number((buckets.get(h) || 0).toFixed(2))
    const dayOff = Math.floor(h / 24)
    const label = dayOff === 0
      ? `${String(inDay).padStart(2, '0')}:00`
      : `+${dayOff}d ${String(inDay).padStart(2, '0')}:00`
    out.push({
      hour_label: label,
      tier_label: seg?.label || '平段',
      price,
      proc_kwh: pKwh,
      idle_kwh: 0,
      agv_kwh: 0,
      total_kwh: pKwh,
      cost_rmb: Number((pKwh * price).toFixed(2)),
    })
  }
  return out
})

function renderChart() {
  if (!chartRef.value) return
  if (!chart) chart = echarts.init(chartRef.value)
  const data = profile.value
  if (!data.length) {
    chart.clear()
    return
  }

  chart.setOption({
    animation: false,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter(params) {
        const idx = params[0]?.dataIndex ?? 0
        const row = data[idx]
        if (!row) return ''
        return [
          `<strong>${row.hour_label}（${row.tier_label} ¥${row.price}/度）</strong>`,
          `加工用电：${row.proc_kwh} 度`,
          `换型/空转：${row.idle_kwh} 度`,
          `AGV 搬运：${row.agv_kwh} 度`,
          `时段合计：${row.total_kwh} 度 · <strong>¥${row.cost_rmb}</strong>`,
        ].join('<br/>')
      },
    },
    legend: {
      top: 0,
      left: 'center',
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { fontSize: 12, color: '#556b82' },
    },
    grid: { left: 48, right: 52, top: 42, bottom: 26 },
    xAxis: {
      type: 'category',
      data: data.map((d) => d.hour_label),
      axisLabel: { fontSize: 11, color: '#556b82' },
      axisLine: { lineStyle: { color: '#d9e0e6' } },
    },
    yAxis: [
      {
        type: 'value',
        name: '度(kWh)',
        nameTextStyle: { fontSize: 11, color: '#556b82' },
        axisLabel: { fontSize: 11, color: '#556b82' },
        splitLine: { lineStyle: { color: '#edf1f5' } },
      },
      {
        type: 'value',
        name: '元/度',
        min: 0,
        max: 1.5,
        nameTextStyle: { fontSize: 11, color: '#8d5318' },
        axisLabel: { fontSize: 11, color: '#8d5318', formatter: '¥{value}' },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '加工用电',
        type: 'bar',
        stack: 'kwh',
        barMaxWidth: 22,
        itemStyle: { color: '#1b6ec2' },
        data: data.map((d) => d.proc_kwh),
      },
      {
        name: '换型/空转',
        type: 'bar',
        stack: 'kwh',
        barMaxWidth: 22,
        itemStyle: { color: '#9eb0c4' },
        data: data.map((d) => d.idle_kwh),
      },
      {
        name: 'AGV 搬运',
        type: 'bar',
        stack: 'kwh',
        barMaxWidth: 22,
        itemStyle: { color: '#2e7d6f' },
        data: data.map((d) => d.agv_kwh),
      },
      {
        name: '分时电价',
        type: 'line',
        yAxisIndex: 1,
        step: 'end',
        symbol: 'none',
        lineStyle: { color: '#b06a27', width: 2 },
        itemStyle: { color: '#b06a27' },
        data: data.map((d) => d.price),
      },
    ],
  })
}

function handleResize() {
  chart?.resize()
}

watch(profile, async () => {
  await nextTick()
  renderChart()
})

onMounted(async () => {
  await nextTick()
  renderChart()
  window.addEventListener('resize', handleResize)
})

onActivated(async () => {
  await nextTick()
  chart?.resize()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  chart?.dispose()
})
</script>
