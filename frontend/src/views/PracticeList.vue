<template>
  <div class="practice-list">
    <header class="page-head">
      <div>
        <p class="crumb">练习 / 自由练习</p>
        <h1 class="page-title">自由练习</h1>
        <p class="page-subtitle">练习不是孤立的：从当前节点、到期复习或薄弱点一键开练，交卷即回写掌握度</p>
      </div>
      <div class="head-actions">
        <el-button @click="showFilter = !showFilter">{{ showFilter ? '收起筛选' : '自定义练习' }}</el-button>
      </div>
    </header>

    <!-- 三个一键入口 -->
    <div class="quick-grid">
      <div class="quick-card" @click="startNodePractice">
        <div class="qc-ico">◎</div>
        <div class="qc-main">
          <b>练当前节点</b>
          <p class="sub">{{ today.next_node ? `「${today.next_node.title}」· 约 6 题` : '还没有在读节点，先去路径页' }}</p>
        </div>
        <span class="qc-go">开始 →</span>
      </div>
      <div class="quick-card" @click="$router.push('/learning/wrong?review=1')">
        <div class="qc-ico due">↻</div>
        <div class="qc-main">
          <b>今日到期复习</b>
          <p class="sub">{{ today.due_review_count || 0 }} 张到期 · 约 {{ Math.max(1, today.due_review_count || 0) }} 分钟</p>
        </div>
        <span class="qc-go">去复习 →</span>
      </div>
      <div class="quick-card" :class="{ disabled: !weak.length }" @click="startWeakPractice">
        <div class="qc-ico weak">▲</div>
        <div class="qc-main">
          <b>薄弱知识点</b>
          <p class="sub">{{ weak.length ? `${weak.length} 道推荐题 · 掌握度偏低` : '暂无推荐，先积累练习数据' }}</p>
        </div>
        <span class="qc-go">去补弱 →</span>
      </div>
    </div>

    <!-- 自定义筛选 -->
    <div v-if="showFilter" class="filter-panel">
      <div class="filter-row">
        <label>专业</label>
        <el-select v-model="filter.major_id" placeholder="全部" clearable style="width: 170px" @change="loadCourses">
          <el-option v-for="m in majors" :key="m.id" :label="m.name" :value="m.id" />
        </el-select>
        <label>课程</label>
        <el-select v-model="filter.course_id" placeholder="全部" clearable style="width: 170px" @change="loadChapters">
          <el-option v-for="c in courses" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <label>章节</label>
        <el-select v-model="filter.chapter_id" placeholder="全部" clearable style="width: 170px">
          <el-option v-for="c in chapters" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
      </div>
      <div class="filter-row">
        <label>题数</label>
        <el-input-number v-model="filter.count" :min="1" :max="50" :step="5" />
        <label>练习名称</label>
        <el-input v-model="filter.title" placeholder="可选" style="width: 200px" />
        <el-button type="primary" @click="startPractice">开始练习</el-button>
        <span class="mut">按专业/课程/章节筛选，随时练习</span>
      </div>
    </div>

    <!-- 最近练习 -->
    <section class="card">
      <div class="card-head">
        <h3>最近练习</h3>
        <span class="mut">{{ history.length }} 次</span>
      </div>
      <div class="card-pad">
        <el-empty v-if="!loading && history.length === 0" description="还没有练习记录，从上面的一键入口开始吧" :image-size="60" />
        <div v-for="s in history" :key="s.id" class="history-row" @click="goDetail(s.id)">
          <span class="h-title">{{ s.title }}</span>
          <span class="tag" :class="s.status === 'completed' ? 'ok' : 'doing'">
            {{ s.status === 'completed' ? '已完成' : '进行中' }}
          </span>
          <span class="mut">{{ s.questions_count }} 题</span>
          <span class="mut" v-if="s.status === 'completed' && s.score_ratio != null">
            正确率 {{ (s.score_ratio * 100).toFixed(0) }}%
          </span>
          <span class="mut">{{ formatTime(s.total_time_sec) }}</span>
          <span class="h-time">{{ (s.start_time || '').slice(5, 16) }}</span>
        </div>
      </div>
    </section>

    <AIChatDialog :context="aiContext" :suggestions="aiSuggestions" />
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import request from '../utils/request'
import { ElMessage } from 'element-plus'
import AIChatDialog from '../components/AIChatDialog.vue'

const router = useRouter()
const filter = ref({ major_id: null, course_id: null, chapter_id: null, count: 10, title: '' })
const majors = ref([])
const courses = ref([])
const chapters = ref([])
const history = ref([])
const loading = ref(false)
const showFilter = ref(false)
const today = ref({ next_node: null, due_review_count: 0 })
const currentNode = ref(null)
const weak = ref([])

const aiContext = computed(() => {
  const done = history.value.filter(s => s.status === 'completed')
  const avgRate = done.length
    ? (done.reduce((acc, s) => acc + (s.score_ratio || 0), 0) / done.length * 100).toFixed(1)
    : null
  return `学生在「自由练习」页准备练习${filter.value.count}道题，最近练习 ${history.value.length} 次` +
    (avgRate ? `，平均正确率 ${avgRate}%` : '') +
    `，当前到期复习 ${today.value.due_review_count || 0} 张，薄弱点推荐 ${weak.value.length} 道。` +
    '希望获得刷题策略和薄弱项建议。'
})
const aiSuggestions = ['怎么安排每天的刷题量？', '正确率低应该怎么提升？', '刷题和错题复盘哪个更重要？']

async function loadMajors() {
  try { const res = await request.get('/api/majors'); majors.value = res.data || [] } catch (e) {}
}
async function loadCourses() {
  if (!filter.value.major_id) { courses.value = []; return }
  try {
    const res = await request.get('/api/courses', { params: { major_id: filter.value.major_id } })
    courses.value = res.data || []
  } catch (e) {}
  filter.value.course_id = null
  chapters.value = []
}
async function loadChapters() {
  if (!filter.value.course_id) { chapters.value = []; return }
  try {
    const res = await request.get('/api/chapters', { params: { course_id: filter.value.course_id } })
    chapters.value = res.data || []
  } catch (e) {}
  filter.value.chapter_id = null
}

async function loadHistory() {
  loading.value = true
  try {
    const res = await request.get('/api/learning/practice/history')
    history.value = res.data || []
  } catch (e) {}
  loading.value = false
}

async function loadToday() {
  try {
    const res = await request.get('/api/learning/today')
    today.value = res.data || {}
    weak.value = res.data?.weak_recommendations || []
    const nn = res.data?.next_node
    if (nn?.path_id) {
      const detail = await request.get(`/api/learning/paths/${nn.path_id}`)
      currentNode.value = (detail.data?.nodes || []).find(n => n.id === nn.node_id) || null
    }
  } catch (e) {}
}

async function startPractice() {
  try {
    const res = await request.post('/api/learning/practice/start', filter.value)
    router.push(`/learning/practice/${res.data.session_id}`)
  } catch (e) { /* 错误已由拦截器处理 */ }
}

// 一键：当前节点练习（优先按知识点筛题，退到章节）
async function startNodePractice() {
  const n = today.value.next_node
  if (!n) { ElMessage.info('还没有在读节点，先去路径与图谱选一条路径'); return }
  const kp = currentNode.value?.knowledge_point_id
  const chapter = currentNode.value?.chapter_id
  if (!kp && !chapter) { ElMessage.info('这个节点还没有绑定知识点或章节，无法出题'); return }
  try {
    const res = await request.post('/api/learning/practice/start', {
      knowledge_point_id: kp || undefined,
      chapter_id: kp ? undefined : chapter,
      count: 6,
      title: `节点练习 · ${n.title}`,
    })
    router.push(`/learning/practice/${res.data.session_id}`)
  } catch (e) { /* 拦截器已提示 */ }
}

// 一键：薄弱知识点（后端推荐的是已有题，按题号直接组卷）
async function startWeakPractice() {
  if (!weak.value.length) { ElMessage.info('暂无薄弱点推荐，先做几组练习积累数据'); return }
  try {
    const res = await request.post('/api/learning/practice/start', {
      question_ids: weak.value.map(w => w.question_id),
      title: '薄弱知识点专项',
    })
    router.push(`/learning/practice/${res.data.session_id}`)
  } catch (e) { /* 拦截器已提示 */ }
}

function goDetail(id) { router.push(`/learning/practice/${id}`) }
function formatTime(sec) {
  if (!sec) return ''
  const m = Math.floor(sec / 60); const s = sec % 60
  return `${m}分${s}秒`
}

onMounted(() => { loadMajors(); loadHistory(); loadToday() })
</script>

<style scoped>
.practice-list { padding: 20px 0 40px; max-width: 1000px; }

.page-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; padding: 4px 0 18px; }
.crumb { font-size: 12px; color: var(--text-muted); margin: 0 0 3px; }
.page-title { font-size: 23px; font-weight: 800; margin: 0; color: var(--text-primary); }
.page-subtitle { font-size: 12.5px; color: var(--text-muted); margin: 4px 0 0; }
.head-actions { display: flex; gap: 9px; padding-top: 8px; }

.sub { color: var(--text-muted); font-size: 12px; margin: 2px 0 0; line-height: 1.5; }
.mut { color: var(--text-muted); font-size: 11.5px; }

.quick-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin-bottom: 18px; }
.quick-card {
  display: flex; align-items: center; gap: 12px; padding: 16px;
  background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 14px;
  cursor: pointer; transition: all .2s;
}
.quick-card:hover { border-color: #c7cbf5; box-shadow: 0 10px 24px rgba(99, 102, 241, .1); transform: translateY(-2px); }
.quick-card.disabled { opacity: .65; }
.qc-ico {
  width: 40px; height: 40px; border-radius: 11px; flex: none; display: grid; place-items: center;
  background: rgba(99, 102, 241, .12); color: #4f46e5; font-size: 17px; font-weight: 700;
}
.qc-ico.due { background: rgba(239, 68, 68, .1); color: #dc2626; }
.qc-ico.weak { background: rgba(245, 158, 11, .12); color: #b45309; }
.qc-main { flex: 1; min-width: 0; }
.qc-main b { font-size: 13.5px; color: var(--text-primary); }
.qc-go { font-size: 11.5px; font-weight: 700; color: #4f46e5; white-space: nowrap; }

.filter-panel { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 14px; padding: 16px 18px; margin-bottom: 18px; }
.filter-row { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin-bottom: 10px; }
.filter-row:last-child { margin-bottom: 0; }
.filter-row label { font-size: 12.5px; color: var(--text-muted); min-width: 44px; }

.card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 16px; }
.card-head { display: flex; align-items: center; justify-content: space-between; padding: 14px 18px; border-bottom: 1px solid var(--border-color); }
.card-head h3 { font-size: 14px; font-weight: 750; margin: 0; color: var(--text-primary); }
.card-pad { padding: 10px 14px 14px; }

.history-row {
  display: flex; align-items: center; gap: 12px; padding: 10px 6px;
  border-bottom: 1px solid var(--border-color); cursor: pointer; font-size: 12.5px;
}
.history-row:last-child { border-bottom: none; }
.history-row:hover { background: var(--bg-tertiary); }
.h-title { flex: 1; min-width: 0; font-weight: 600; color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.h-time { color: var(--text-muted); font-size: 11px; }
.tag { font-size: 10.5px; font-weight: 650; padding: 2px 7px; border-radius: 5px; background: var(--bg-tertiary); color: var(--text-muted); white-space: nowrap; }
.tag.ok { background: rgba(16, 185, 129, .12); color: #059669; }
.tag.doing { background: rgba(245, 158, 11, .12); color: #b45309; }

@media (max-width: 1060px) { .quick-grid { grid-template-columns: 1fr; } }
</style>
