<template>
  <div class="sap-section-pad">
    <el-tabs v-model="activeSub">
      <el-tab-pane label="派工与甘特图导出" name="exports">
        <div style="display: flex; justify-content: flex-end; gap: 8px; margin-bottom: 12px; flex-wrap: wrap;">
          <a href="/api/mes/export/dispatch-csv" download style="text-decoration: none;">
            <el-button size="small">下载派工单 CSV</el-button>
          </a>
          <a href="/api/mes/export/orders-csv" download style="text-decoration: none;">
            <el-button size="small">下载订单电费 CSV</el-button>
          </a>
          <a href="/api/mes/backup/db" download style="text-decoration: none;">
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
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { store } from '../store'

const activeSub = ref('exports')
const exporting = ref(false)
const exportedFiles = ref([])
const stamp = ref(Date.now())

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
</script>
