<template>
  <div class="paths-page">
    <header class="page-head">
      <div>
        <p class="crumb">学习 / 路径与图谱</p>
        <h1 class="page-title">{{ detail?.title || '路径与图谱' }}</h1>
        <p class="page-subtitle">
          <template v-if="detail">
            {{ detail.nodes_count }} 个节点 · 已掌握 {{ stats.mastered }} · 学习中 {{ stats.doing }}
            <template v-if="detail.major_name"> · {{ detail.major_name }}</template>
          </template>
          <template v-else>一条内容，两种走法：路径看顺序，图谱看关联</template>
        </p>
      </div>
      <div class="head-actions">
        <el-select v-if="myPaths.length" v-model="selectedId" size="default" style="width: 190px" @change="onPathChange">
          <el-option v-for="p in myPaths" :key="p.id" :label="p.title" :value="p.id" />
        </el-select>
        <div class="seg">
          <button :class="{ on: view === 'path' }" @click="setView('path')">路径视图</button>
          <button :class="{ on: view === 'graph' }" @click="setView('graph')">图谱视图</button>
        </div>
        <el-button @click="$router.push('/learning/repository')">规划仓</el-button>
        <el-button type="primary" @click="openCreateDlg">新建路径</el-button>
      </div>
    </header>

    <div v-if="loading" class="empty-tip">加载中...</div>
    <el-empty v-else-if="!detail" description="还没有学习路径，先挑一条或自己建一条">
      <el-button type="primary" @click="$router.push('/learning/repository')">去规划仓选模板</el-button>
      <el-button @click="showBrowse = true; loadBrowse()">浏览公开路径</el-button>
    </el-empty>

    <template v-else>
      <div class="split">
        <!-- ══════ 左主区：路径时间线 / 图谱 ══════ -->
        <div class="stack">
          <div v-if="view === 'path'" class="timeline">
            <div v-for="(n, idx) in detail.nodes" :key="n.id"
                 :id="`path-node-${n.id}`"
                 class="tl-item" :class="[nodeState(n), { cur: n.id === currentNodeId, focus: n.id === focusNodeId }]"
                 @click="goNode(n)">
              <span class="tl-dot">{{ n.progress_status === 'mastered' ? '✓' : (idx + 1) }}</span>
              <div class="tl-main">
                <div class="tl-top">
                  <b>{{ n.title }}</b>
                  <span class="tag" :class="stateTagClass(n)">{{ stateLabel(n) }}</span>
                  <span v-if="n.role === 'elective'" class="tag">选修</span>
                  <span v-else-if="n.role === 'review'" class="tag warn">复习</span>
                </div>
                <div class="tl-sub">{{ n.description || `预计 ${n.estimated_minutes || 30} 分钟` }}</div>
                <div v-if="n.mastery_shown" class="bar tl-bar"><i :style="{ width: Math.round(n.mastery_shown) + '%' }"></i></div>
                <div class="tl-metrics">
                  <span>资料 <b>{{ n.material_count || 0 }}</b></span>
                  <span>预计 <b>{{ n.estimated_minutes || 30 }} 分钟</b></span>
                  <span>掌握度 <b>{{ Math.round(n.mastery_shown || 0) }}%</b></span>
                </div>
              </div>
              <div class="tl-side">
                <el-button v-if="n.id === currentNodeId" type="primary" size="small"
                           @click.stop="goNode(n)">继续</el-button>
                <span v-else class="chev">›</span>
              </div>
            </div>
            <el-empty v-if="!detail.nodes.length" :description="detail.is_creator ? '还没有学习节点，点右上「新建路径」或到规划仓套模板' : '创建者还没有添加学习节点'" />
            <p class="hint">路径回答「先学什么」：节点按顺序排，点任意节点进入同一个知识点节点页；图谱视图只换看法，不换内容。</p>
          </div>

          <div v-else>
            <div class="card graph-card">
              <KnowledgeGraph
                v-if="graph.nodes.length"
                :nodes="graph.nodes" :edges="graph.edges" :mastery="true" height="460px"
                @node-tap="onGraphTap"
              />
              <el-empty v-else :image-size="64" :description="graphLoading ? '图谱加载中…' : '这条路径的知识点还没有建立关联边'">
                <el-button size="small" plain @click="setView('path')">回到路径视图</el-button>
              </el-empty>
              <div class="legend">
                <span><i style="background:#10b981"></i>已掌握</span>
                <span><i style="background:#f59e0b"></i>学习中</span>
                <span><i style="background:#ef4444"></i>生疏</span>
                <span><i style="background:#94a3b8"></i>未开始</span>
              </div>
            </div>
            <p class="hint">图谱只换看法，不换内容：节点颜色来自掌握度，点击节点仍是同一个节点页，练习与错题也挂在这个节点上。</p>
          </div>

          <!-- 其他可加入的路径 -->
          <div class="card browse-card">
            <div class="card-head">
              <h3>其他可加入的路径</h3>
              <el-button size="small" text type="primary" @click="toggleBrowse">
                {{ showBrowse ? '收起' : '展开' }}
              </el-button>
            </div>
            <div v-if="showBrowse" class="card-pad">
              <div class="browse-filter">
                <el-select v-model="filterMajorId" placeholder="全部专业" clearable size="small" style="width: 170px" @change="loadBrowse">
                  <el-option v-for="m in majors" :key="m.id" :label="m.name" :value="m.id" />
                </el-select>
                <el-select v-model="filterStatus" placeholder="全部状态" clearable size="small" style="width: 120px" @change="loadBrowse">
                  <el-option label="草稿" value="draft" />
                  <el-option label="已发布" value="published" />
                  <el-option label="已归档" value="archived" />
                </el-select>
                <span class="mut">共 {{ browsePaths.length }} 条</span>
              </div>
              <div class="path-grid">
                <div v-for="p in browsePaths" :key="p.id" class="path-card" @click="goDetail(p)">
                  <div class="card-top">
                    <span class="path-title">{{ p.title }}</span>
                    <span class="tag">{{ statusLabel(p.status) }}</span>
                  </div>
                  <p class="path-desc">{{ p.description || '暂无简介' }}</p>
                  <div class="path-meta">
                    <span>{{ p.major_name || '未关联专业' }}</span>
                    <span>{{ p.nodes_count }} 个节点</span>
                    <span>约 {{ formatMinutes(p.total_minutes) }}</span>
                  </div>
                  <div class="card-footer">
                    <span class="creator">{{ p.creator_name || '-' }}</span>
                    <el-button v-if="!p.my_enrollment" type="primary" size="small" @click.stop="enroll(p)">加入学习</el-button>
                    <el-button v-else size="small" @click.stop="goDetail(p)">查看</el-button>
                  </div>
                </div>
              </div>
              <el-empty v-if="!browsePaths.length" :image-size="52" description="没有匹配的路径" />
            </div>
          </div>
        </div>

        <!-- ══════ 右 rail：当前节点 + 路径统计 ══════ -->
        <aside class="rail">
          <div class="card">
            <div class="card-head">
              <h3>当前节点</h3>
              <span class="tag doing">{{ currentIdx + 1 }} / {{ detail.nodes_count }}</span>
            </div>
            <div class="card-pad">
              <div v-if="currentNode" class="rail-node" @click="goNode(currentNode)">
                <div class="rn-ico">◎</div>
                <div>
                  <b>{{ currentNode.title }}</b>
                  <span>掌握度 {{ Math.round(currentNode.mastery_shown || 0) }}%</span>
                </div>
              </div>
              <p v-else class="sub">这条路径的节点都学完了 🎉</p>
              <div class="checklist">
                <div class="cl-row" :class="{ done: currentNode?.progress_status === 'mastered' }">
                  <span class="cl-dot">{{ currentNode?.progress_status === 'mastered' ? '✓' : '1' }}</span>
                  <span>节点状态</span><em>{{ currentNode ? stateLabel(currentNode) : '—' }}</em>
                </div>
                <div class="cl-row">
                  <span class="cl-dot">2</span><span>本节点资料</span><em>{{ currentNode?.material_count || 0 }} 份</em>
                </div>
                <div class="cl-row">
                  <span class="cl-dot">3</span><span>预计用时</span><em>{{ currentNode?.estimated_minutes || 30 }} 分钟</em>
                </div>
              </div>
              <el-button v-if="currentNode" type="primary" class="wide" @click="goNode(currentNode)">继续这个节点</el-button>
            </div>
          </div>

          <div class="card">
            <div class="card-head"><h3>路径统计</h3></div>
            <div class="card-pad">
              <div class="metric-row">
                <div class="metric"><b>{{ stats.mastered }}</b><span>已掌握</span></div>
                <div class="metric"><b>{{ stats.doing }}</b><span>学习中</span></div>
                <div class="metric"><b>{{ stats.todo }}</b><span>未开始</span></div>
              </div>
              <div class="bar" style="margin-top: 12px"><i :style="{ width: stats.progress + '%' }"></i></div>
              <p class="sub" style="margin-top: 6px">
                路径完成 {{ stats.progress }}% · 共 {{ detail.nodes_count }} 个节点
              </p>
            </div>
          </div>

          <div v-if="detail.learning_goal" class="card">
            <div class="card-head"><h3>这条路径的目标</h3></div>
            <div class="card-pad"><p class="sub goal">{{ detail.learning_goal }}</p></div>
          </div>
        </aside>
      </div>
    </template>

    <!-- 新建学习路径对话框 -->
    <el-dialog v-model="createDlg" title="新建我的学习路径" width="560px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="所属专业" required>
          <el-select v-model="form.major_id" placeholder="选择专业" style="width: 100%">
            <el-option v-for="m in majors" :key="m.id" :label="m.name" :value="m.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="路径标题" required>
          <el-input v-model="form.title" placeholder="如：软件工程入门路线" maxlength="100" />
        </el-form-item>
        <el-form-item label="学习目标">
          <el-input v-model="form.learning_goal" type="textarea" :rows="2"
                    placeholder="学完后希望达到什么程度，如：能独立完成一个 Web 小项目" />
        </el-form-item>
        <el-form-item label="计划周期">
          <el-date-picker v-model="form.date_range" type="daterange" value-format="YYYY-MM-DD"
                          range-separator="至" start-placeholder="开始日期" end-placeholder="目标完成日期"
                          style="width: 100%" />
        </el-form-item>
        <el-form-item label="简介">
          <el-input v-model="form.description" type="textarea" :rows="2" placeholder="这条路径包含哪些内容（可留空）" />
        </el-form-item>
        <el-form-item label="目标学时">
          <el-input-number v-model="form.target_hours" :min="1" :max="999" />
        </el-form-item>
        <el-form-item label="难度">
          <el-select v-model="form.difficulty" style="width: 100%">
            <el-option label="简单" value="easy" />
            <el-option label="中等" value="medium" />
            <el-option label="困难" value="hard" />
          </el-select>
        </el-form-item>
      </el-form>
      <div class="form-hint">这是你给自己规划的学习路径，创建后即可添加节点开始学习</div>
      <template #footer>
        <el-button @click="createDlg = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="createPath">创建并开始</el-button>
      </template>
    </el-dialog>

    <AIChatDialog :context="aiContext" :suggestions="aiSuggestions" />
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import request from '../utils/request'
import KnowledgeGraph from '../components/KnowledgeGraph.vue'
import AIChatDialog from '../components/AIChatDialog.vue'

const route = useRoute()
const router = useRouter()

const loading = ref(true)
const detail = ref(null)
const myPaths = ref([])
const selectedId = ref(null)
const view = ref(route.query.view === 'graph' ? 'graph' : 'path')

const graph = reactive({ nodes: [], edges: [] })
const graphLoading = ref(false)

const majors = ref([])
const browsePaths = ref([])
const showBrowse = ref(false)
const filterMajorId = ref(null)
const filterStatus = ref(null)

const createDlg = ref(false)
const creating = ref(false)
const emptyForm = () => ({
  major_id: null, title: '', description: '', learning_goal: '',
  target_hours: 20, difficulty: 'medium', date_range: [],
})
const form = ref(emptyForm())

const nodes = computed(() => detail.value?.nodes || [])
const currentNodeId = computed(() => detail.value?.my_enrollment?.current_node_id
  || nodes.value.find(n => n.progress_status !== 'mastered')?.id || null)
const currentNode = computed(() => nodes.value.find(n => n.id === currentNodeId.value) || null)
const currentIdx = computed(() => Math.max(0, nodes.value.findIndex(n => n.id === currentNodeId.value)))

const stats = computed(() => {
  const mastered = nodes.value.filter(n => n.progress_status === 'mastered').length
  const doing = nodes.value.filter(n => n.progress_status === 'in_progress').length
  const todo = Math.max(0, nodes.value.length - mastered - doing)
  return {
    mastered, doing, todo,
    progress: nodes.value.length ? Math.round(mastered / nodes.value.length * 100) : 0,
  }
})

function nodeState(n) {
  return n.progress_status === 'mastered' ? 'done' : (n.id === currentNodeId.value ? 'doing' : '')
}
function stateLabel(n) {
  return { mastered: '已掌握', in_progress: '学习中', skipped: '已跳过' }[n.progress_status]
    || (n.id === currentNodeId.value ? '下一步' : '未开始')
}
function stateTagClass(n) {
  return n.progress_status === 'mastered' ? 'ok' : (n.id === currentNodeId.value ? 'doing' : '')
}

// ── 视图切换：写回 URL，刷新/分享保持同一视图 ──
function setView(v) {
  view.value = v
  router.replace({ path: '/learning/paths', query: { ...route.query, view: v === 'graph' ? 'graph' : undefined } })
  if (v === 'graph') loadGraph()
}
watch(() => route.query.view, (v) => {
  const next = v === 'graph' ? 'graph' : 'path'
  if (next !== view.value) {
    view.value = next
    if (next === 'graph') loadGraph()
  }
})
watch(() => route.query.path, () => { if (route.query.path) selectPath(Number(route.query.path)) })

async function loadMyPaths() {
  try {
    const res = await request.get('/api/learning/paths/enrollments/mine')
    myPaths.value = res.data || []
  } catch (e) { myPaths.value = [] }
}

async function loadDetail(id) {
  loading.value = true
  try {
    const res = await request.get(`/api/learning/paths/${id}`)
    detail.value = res.data
    selectedId.value = res.data.id
    applyKpFocus()
  } catch (e) { detail.value = null }
  loading.value = false
}

// 资料库 / 学习计划 / 错题本里的「知识点」深链会带 ?kp=<知识点id>：
// 我的知识点页已并入本页，这里把它落到对应节点并短暂高亮，避免旧链接变成「跳到路径页但不知道看哪」。
const focusNodeId = ref(null)
function applyKpFocus() {
  const kpId = Number(route.query.kp || 0)
  if (!kpId || !detail.value) return
  const hit = (detail.value.nodes || []).find(n => n.knowledge_point_id === kpId)
  if (!hit) return
  focusNodeId.value = hit.id
  setTimeout(() => {
    document.getElementById(`path-node-${hit.id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }, 200)
  setTimeout(() => { focusNodeId.value = null }, 3200)
}

async function selectPath(id) {
  if (!id || id === detail.value?.id) return
  await loadDetail(id)
  graph.nodes = []; graph.edges = []
  if (view.value === 'graph') loadGraph()
}

function onPathChange(id) {
  router.replace({ path: '/learning/paths', query: { ...route.query, path: String(id) } })
  selectPath(id)
}

async function loadGraph() {
  if (!detail.value?.id) return
  graphLoading.value = true
  try {
    const res = await request.get('/api/learning/knowledge-graph', { params: { path_id: detail.value.id, mine: 1 } })
    graph.nodes = res.data.nodes || []
    graph.edges = res.data.edges || []
  } catch (e) { graph.nodes = []; graph.edges = [] }
  graphLoading.value = false
}

function goNode(n) {
  if (!n) return
  router.push({ path: `/learning/node/${n.id}`, query: { path: String(detail.value?.id || '') } })
}
function onGraphTap(e) {
  const kpId = Number(e?.id ?? e)
  const hit = nodes.value.find(n => n.knowledge_point_id === kpId)
  if (hit) goNode(hit)
  else ElMessage.info('这个知识点还没有被排进当前路径')
}

// ── 浏览其他路径 ──────────────────────────────────────────────
async function toggleBrowse() {
  showBrowse.value = !showBrowse.value
  if (showBrowse.value && !browsePaths.value.length) await loadBrowse()
}
async function loadBrowse() {
  try {
    const params = {}
    if (filterMajorId.value) params.major_id = filterMajorId.value
    if (filterStatus.value) params.status = filterStatus.value
    const res = await request.get('/api/learning/paths', { params })
    browsePaths.value = res.data || []
  } catch (e) { browsePaths.value = [] }
}
async function enroll(p) {
  try {
    await request.post(`/api/learning/paths/${p.id}/enrollments`)
    ElMessage.success('加入成功，开始学习吧')
    await Promise.all([loadMyPaths(), loadBrowse()])
    router.replace({ path: '/learning/paths', query: { ...route.query, path: String(p.id) } })
    await selectPath(p.id)
  } catch (e) { /* 拦截器已提示 */ }
}
function goDetail(p) {
  router.push({ path: `/learning/paths/${p.id}` })
}

// ── 新建路径 ────────────────────────────────────────────────
function openCreateDlg() {
  form.value = emptyForm()
  createDlg.value = true
}
async function createPath() {
  if (!form.value.major_id || !form.value.title.trim()) {
    ElMessage.warning('请选择专业并填写标题')
    return
  }
  creating.value = true
  try {
    const payload = {
      ...form.value,
      start_date: form.value.date_range?.[0] || null,
      target_end_date: form.value.date_range?.[1] || null,
    }
    delete payload.date_range
    const res = await request.post('/api/learning/paths', payload)
    ElMessage.success('创建成功，已加入我的学习路径')
    createDlg.value = false
    router.push(`/learning/paths/${res.data.id}`)
  } catch (e) { /* 拦截器已提示 */ }
  creating.value = false
}

const statusLabel = (s) => ({ draft: '草稿', published: '已发布', archived: '已归档' }[s] || s)
const formatMinutes = (min) => {
  if (!min) return '0 分钟'
  if (min < 60) return `${min} 分钟`
  return `${Math.round(min / 60 * 10) / 10} 小时`
}

const aiContext = computed(() => {
  if (!detail.value) return '学习者正在「路径与图谱」页，还没有选定学习路径，正在考虑选哪条路径、如何安排学习顺序。'
  return `学习者正在「路径与图谱」页查看路径「${detail.value.title}」，共 ${detail.value.nodes_count} 个节点，` +
    `已掌握 ${stats.value.mastered} 个、学习中 ${stats.value.doing} 个。正在考虑学习顺序与推进节奏。`
})
const aiSuggestions = ['路径学习应该按什么节奏推进？', '如何判断这个节点学透了？', '给我一些坚持学完路径的建议']

onMounted(async () => {
  await Promise.all([
    loadMyPaths(),
    (async () => {
      try {
        const res = await request.get('/api/majors')
        majors.value = res.data || []
      } catch (e) { /* 静默 */ }
    })(),
  ])
  const qid = Number(route.query.path || 0)
  const active = myPaths.value.find(p => p.my_enrollment?.status === 'active') || myPaths.value[0]
  const target = qid || active?.id || 0
  if (target) await loadDetail(target)
  else loading.value = false
  if (view.value === 'graph') loadGraph()
})
</script>

<style scoped>
.paths-page { padding: 20px 0 40px; max-width: 1160px; }

.page-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; padding: 4px 0 18px; flex-wrap: wrap; }
.crumb { font-size: 12px; color: var(--text-muted); margin: 0 0 3px; }
.page-title { font-size: 23px; font-weight: 800; letter-spacing: -.015em; margin: 0; color: var(--text-primary); }
.page-subtitle { font-size: 12.5px; color: var(--text-muted); margin: 4px 0 0; }
.head-actions { display: flex; align-items: center; gap: 9px; flex: none; padding-top: 8px; flex-wrap: wrap; }

.seg { display: inline-flex; background: var(--bg-tertiary); border-radius: 9px; padding: 3px; gap: 2px; }
.seg button { border: none; background: none; border-radius: 7px; padding: 7px 15px; font-size: 13px; font-weight: 650; color: var(--text-muted); cursor: pointer; }
.seg button.on { background: var(--bg-card); color: #4f46e5; box-shadow: 0 1px 4px rgba(27, 30, 45, .1); }

.split { display: grid; grid-template-columns: minmax(0, 1fr) 336px; gap: 20px; align-items: start; }
.stack { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.rail { display: flex; flex-direction: column; gap: 16px; position: sticky; top: 24px; }

.card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 16px; }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 14px 18px; border-bottom: 1px solid var(--border-color); }
.card-head h3 { font-size: 14px; font-weight: 750; margin: 0; color: var(--text-primary); }
.card-pad { padding: 16px 18px; }
.sub { color: var(--text-muted); font-size: 12.5px; line-height: 1.6; margin: 0; }
.hint { color: var(--text-muted); font-size: 11.5px; line-height: 1.6; margin: 12px 2px 0; }
.mut { color: var(--text-muted); font-size: 12px; }
.wide { width: 100%; }
.empty-tip { text-align: center; color: var(--text-muted); padding: 40px 0; }

.tag { font-size: 10.5px; font-weight: 650; padding: 2px 7px; border-radius: 5px; background: var(--bg-tertiary); color: var(--text-muted); white-space: nowrap; }
.tag.ok { background: rgba(16, 185, 129, .12); color: #059669; }
.tag.doing { background: rgba(99, 102, 241, .12); color: #4f46e5; }
.tag.warn { background: rgba(245, 158, 11, .12); color: #b45309; }
.bar { height: 6px; background: var(--bg-tertiary); border-radius: 99px; overflow: hidden; }
.bar > i { display: block; height: 100%; border-radius: 99px; background: linear-gradient(90deg, #6366f1, #8b5cf6); }

/* 时间线 */
.timeline { position: relative; padding-left: 34px; }
.timeline::before { content: ""; position: absolute; left: 13px; top: 22px; bottom: 22px; width: 2px; background: linear-gradient(var(--border-color), transparent); }
.tl-item {
  position: relative; display: flex; align-items: center; gap: 16px; padding: 15px 18px; margin-bottom: 10px;
  background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 14px;
  cursor: pointer; transition: border-color .18s, box-shadow .18s;
}
.tl-item:hover { border-color: #c7cbf5; box-shadow: 0 10px 24px rgba(99, 102, 241, .1); }
.tl-item.cur { border-color: #c7c9f8; box-shadow: 0 8px 26px rgba(99, 102, 241, .12); }
.tl-item.focus { border-color: #06b6d4; box-shadow: 0 0 0 3px rgba(6, 182, 212, .22); }
.tl-dot {
  position: absolute; left: -34px; top: 50%; transform: translateY(-50%); width: 28px; height: 28px;
  border-radius: 50%; display: grid; place-items: center; background: var(--bg-card);
  border: 2px solid var(--border-color); color: var(--text-muted); font-size: 11.5px; font-weight: 800;
}
.tl-item.done .tl-dot { background: #10b981; border-color: #10b981; color: #fff; }
.tl-item.doing .tl-dot { background: #6366f1; border-color: #6366f1; color: #fff; box-shadow: 0 0 0 4px rgba(99, 102, 241, .13); }
.tl-main { flex: 1; min-width: 0; }
.tl-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.tl-top b { font-size: 14.5px; font-weight: 700; color: var(--text-primary); }
.tl-sub { font-size: 12px; color: var(--text-muted); margin-top: 2px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tl-bar { max-width: 420px; margin-top: 8px; }
.tl-metrics { display: flex; gap: 14px; margin-top: 7px; font-size: 11px; color: var(--text-muted); }
.tl-metrics b { color: var(--text-primary); font-weight: 700; }
.tl-side { flex: none; }
.tl-side .chev { color: var(--text-muted); font-size: 18px; }

/* 图谱 */
.graph-card { overflow: hidden; }
.legend { display: flex; flex-wrap: wrap; gap: 16px; padding: 10px 16px 14px; font-size: 11.5px; color: var(--text-muted); }
.legend i { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; vertical-align: 1px; }

/* 右栏 */
.rail-node { display: flex; align-items: center; gap: 11px; padding-bottom: 10px; cursor: pointer; }
.rn-ico {
  width: 36px; height: 36px; border-radius: 10px; background: rgba(99, 102, 241, .1); color: #4f46e5;
  display: grid; place-items: center; flex: none; font-size: 16px;
}
.rail-node b { display: block; font-size: 13px; font-weight: 700; color: var(--text-primary); }
.rail-node span { font-size: 11px; color: var(--text-muted); }
.checklist { display: flex; flex-direction: column; gap: 2px; padding: 4px 0 10px; }
.cl-row { display: flex; align-items: center; gap: 9px; padding: 7px 4px; border-radius: 8px; font-size: 12.5px; color: var(--text-primary); }
.cl-row .cl-dot {
  width: 18px; height: 18px; border-radius: 50%; border: 1.5px solid var(--border-color);
  display: grid; place-items: center; font-size: 9px; color: var(--text-muted); flex: none;
}
.cl-row.done .cl-dot { background: #10b981; border-color: #10b981; color: #fff; }
.cl-row span:nth-child(2) { flex: 1; }
.cl-row em { font-style: normal; font-size: 10.5px; color: var(--text-muted); }
.metric-row { display: flex; gap: 8px; }
.metric { flex: 1; background: var(--bg-tertiary); border-radius: 10px; padding: 9px 10px; }
.metric b { display: block; font-size: 17px; font-weight: 800; color: var(--text-primary); line-height: 1.3; }
.metric span { font-size: 10.5px; color: var(--text-muted); }
.goal { white-space: pre-wrap; }

/* 浏览其他路径 */
.browse-filter { display: flex; align-items: center; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
.path-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 14px; }
.path-card {
  background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 12px;
  padding: 16px; cursor: pointer; transition: all .2s; display: flex; flex-direction: column; gap: 8px;
}
.path-card:hover { transform: translateY(-2px); box-shadow: 0 10px 24px rgba(0, 0, 0, .08); border-color: #c7cbf5; }
.card-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.path-title { font-size: 14.5px; font-weight: 650; color: var(--text-primary); }
.path-desc { font-size: 12.5px; color: var(--text-muted); margin: 0; line-height: 1.6; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.path-meta { display: flex; gap: 12px; font-size: 11.5px; color: var(--text-muted); flex-wrap: wrap; }
.card-footer { display: flex; justify-content: space-between; align-items: center; margin-top: auto; }
.creator { font-size: 11.5px; color: var(--text-muted); }
.form-hint { font-size: 12px; color: var(--text-muted); margin-top: -4px; }

@media (max-width: 1180px) { .split { grid-template-columns: minmax(0, 1fr) 300px; } }
@media (max-width: 1060px) {
  .split { grid-template-columns: minmax(0, 1fr); }
  .rail { position: static; flex-direction: row; flex-wrap: wrap; }
  .rail > * { flex: 1 1 300px; }
}
</style>
