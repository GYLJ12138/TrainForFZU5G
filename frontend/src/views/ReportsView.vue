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
