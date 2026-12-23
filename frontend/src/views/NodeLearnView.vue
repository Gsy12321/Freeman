<template>
  <div class="node-learn">
    <div class="top-bar">
      <el-button text @click="goBack">
        <el-icon><ArrowLeft /></el-icon> 返回路径
      </el-button>
    </div>

    <div v-if="loading" class="empty-tip">加载中...</div>
    <template v-else-if="node">
      <!-- 节点信息头 -->
      <div class="node-header">
        <div class="header-main">
          <h1 class="node-title">{{ node.title }}</h1>
          <p v-if="node.description" class="node-desc">{{ node.description }}</p>
          <div class="node-meta">
            <el-tag size="small" effect="plain">第 {{ node.order_num }} 步</el-tag>
            <el-tag v-if="node.difficulty" size="small">{{ diffLabel(node.difficulty) }}</el-tag>
            <span>预计 {{ node.estimated_minutes || 30 }} 分钟</span>
            <span v-if="progressStatus" :class="statusClass">{{ statusLabel(progressStatus) }}</span>
          </div>
        </div>

        <div class="learn-actions">
          <template v-if="enrollmentId">
            <el-button
              v-if="progressStatus !== 'mastered' && progressStatus !== 'in_progress'"
              type="primary" plain @click="updateProgress('in_progress')"
            >开始学习</el-button>
            <el-button
              v-if="progressStatus !== 'mastered'"
              type="success" @click="updateProgress('mastered')"
            >标记已掌握</el-button>
            <el-tag v-else type="success" size="large">已掌握 ✓</el-tag>
          </template>
          <el-button v-else type="primary" @click="goPathEnroll">加入路径后可跟踪进度</el-button>
        </div>
      </div>

      <div class="content-grid">
        <!-- 学习资料：v8.18 起只认 StudyMaterial（旧 learning_resource 与节点页空列表已下线） -->
        <div ref="resPanelEl" class="panel" :class="{ 'res-focus': resFocused }">
          <div class="panel-head">
            <h2>学习资料</h2>
            <!-- v8.18：旧「添加资源」入口随 learning_resource 下线，补资料统一回资料库（含附件/外链） -->
            <el-button size="small" text type="primary" @click="$router.push('/learning/materials')">
              资料库
            </el-button>
          </div>

          <div v-if="myMaterials.length" class="mat-list">
            <div class="res-zone-label">我的学习资料</div>
            <div v-for="m in myMaterials" :key="'m' + m.id" class="resource-item mat-item" @click="openMaterial(m)">
              <div class="resource-icon mat"><el-icon :size="18"><Document /></el-icon></div>
              <div class="resource-body">
                <span class="resource-title">{{ m.title }}</span>
                <span class="resource-type">{{ matKindLabel(m) }} · {{ m.source === 'ai' ? 'AI 生成' : '手写' }}</span>
              </div>
              <el-button size="small" text type="primary" @click.stop="openMaterial(m)">打开 →</el-button>
            </div>
          </div>
          <div v-else-if="node.knowledge_point_id" class="mat-empty">
            此知识点还没有你的学习资料
            <el-button size="small" text type="primary" @click="$router.push('/learning/materials')">去资料库生成 →</el-button>
          </div>
          <el-empty v-else description="本节点未关联知识点，暂无学习资料" :image-size="70" />
        </div>

        <!-- 配套题目 -->
        <div class="panel">
          <div class="panel-head">
            <h2>配套题目</h2>
            <div class="head-btns">
              <el-button
                size="small" type="warning" plain
                v-if="node.knowledge_point_id"
                :loading="quiz.starting" @click="startQuiz"
              >
                <el-icon><AlarmClock /></el-icon> 节点小测
              </el-button>
              <el-button
                size="small" type="primary" plain
                :loading="startingPractice" @click="startNodePractice"
              >
                <el-icon><VideoPlay /></el-icon> 开始本节点练习
              </el-button>
            </div>
          </div>
          <!-- v7.55 两种「没题」要分开说：节点压根没关联知识点（练习退章节筛题，能用），
               以及知识点存在但 question_knowledge_point 里没行（practice/start 必回 404，
               和 v7.54「我的知识点」同根因）——后者就地给挂题入口，挂完就能开练 -->
          <el-empty v-if="!node.knowledge_point_id" description="本节点未关联知识点，练习将按章节筛题" :image-size="70" />
          <el-empty v-else-if="questions.length === 0" description="该知识点暂无关联题目" :image-size="70">
            <el-button size="small" type="warning" plain @click="openBind">给该知识点挂题</el-button>
          </el-empty>
          <div v-else class="question-list">
            <div v-for="(q, i) in questions" :key="q.id" class="question-item">
              <span class="q-index">{{ i + 1 }}</span>
              <div class="q-body">
                <span class="q-type">{{ typeLabel(q.type) }}</span>
                <span class="q-content">{{ q.content }}</span>
              </div>
            </div>
          </div>
          <div class="panel-hint">「节点小测」限时自测：达到 80% 自动标记本节点已掌握；「练习」可边看答案边做</div>
        </div>
      </div>

      <!-- 配套代码笔记本 -->
      <div v-if="node.notebook_id" class="panel notebook-panel">
        <div class="panel-head">
          <h2>配套代码笔记本</h2>
          <el-button size="small" type="primary" @click="openNotebook">
            打开 Notebook →
          </el-button>
        </div>
        <div class="notebook-info">
          <el-icon :size="18" class="notebook-icon"><EditPen /></el-icon>
          <span class="notebook-title">{{ node.notebook_title || '代码笔记本' }}</span>
          <span class="notebook-hint">跟着节点示例边学边跑代码</span>
        </div>
      </div>

      <!-- 我的笔记（按知识点一篇总结） -->
      <div v-if="node.knowledge_point_id" class="panel note-panel">
        <div class="panel-head">
          <h2>我的笔记</h2>
          <div class="head-btns">
            <el-button size="small" type="primary" plain :loading="polishing" @click="polishNote">
              <el-icon><MagicStick /></el-icon> AI 润色提炼
            </el-button>
            <el-button size="small" type="primary" :loading="savingNote" @click="saveNote">保存笔记</el-button>
          </div>
        </div>
        <el-input v-model="noteText" type="textarea" :rows="5" maxlength="5000" show-word-limit
                  placeholder="用自己的话总结这个知识点：核心概念、易错点、记忆方法…（保存后可在「我的知识库」查看）" />
        <div v-if="noteUpdatedAt" class="note-updated">上次保存：{{ noteUpdatedAt }}</div>
      </div>

      <!-- 节点小测弹窗 -->
      <el-dialog v-model="quiz.visible" title="节点小测" width="640px" :close-on-click-modal="false" destroy-on-close>
        <template v-if="quiz.step === 'quiz' && quiz.questions.length">
          <div class="qz-head">
            <span>第 {{ quiz.idx + 1 }} / {{ quiz.questions.length }} 题</span>
            <el-tag size="small">{{ typeLabel(quizCurrent.type) }}</el-tag>
          </div>
          <div class="qz-content">{{ quizCurrent.content }}</div>
          <div v-if="isChoice(quizCurrent.type)" class="qz-options">
            <div v-for="(opt, i) in (quizCurrent.options || [])" :key="i"
                 :class="['qz-option', { selected: isPicked(i) }]" @click="pick(i)">
              <span class="opt-label">{{ String.fromCharCode(65 + i) }}</span>
              <span>{{ opt }}</span>
            </div>
          </div>
          <div v-else-if="quizCurrent.type === 'true_false'" class="qz-options">
            <div v-for="lab in ['A', 'B']" :key="lab" :class="['qz-option', { selected: quiz.draft === lab }]" @click="quiz.draft = lab">
              <span class="opt-label">{{ lab }}</span><span>{{ lab === 'A' ? '正确' : '错误' }}</span>
            </div>
          </div>
          <el-input v-else v-model="quiz.draft" type="textarea" :rows="3" placeholder="请输入答案" />
          <div class="qz-foot">
            <el-button :disabled="quiz.idx === 0" @click="prevQuestion">上一题</el-button>
            <el-button v-if="quiz.idx < quiz.questions.length - 1" type="primary"
                       :disabled="!quiz.draft.trim()" :loading="quiz.saving" @click="nextQuestion">下一题</el-button>
            <el-button v-else type="success" :disabled="!quiz.draft.trim()" :loading="quiz.saving" @click="finishQuiz">交卷</el-button>
          </div>
        </template>

        <template v-else-if="quiz.step === 'result'">
          <div class="qz-result" :class="quiz.result.passed ? 'pass' : 'fail'">
            <div class="qz-score">{{ Math.round((quiz.result.score_ratio || 0) * 100) }} 分</div>
            <div class="qz-stat">答对 {{ quiz.result.correct_count }} / {{ quiz.result.total }} 题</div>
            <div class="qz-verdict">
              {{ quiz.result.passed
                 ? '🎉 通过！本节点已自动标记为已掌握'
                 : '未达 80% 通过线，可复习后再考一次' }}
            </div>
          </div>
          <div class="qz-foot">
            <el-button @click="quiz.visible = false">关闭</el-button>
            <el-button type="primary" @click="retakeQuiz">再考一次</el-button>
          </div>
        </template>
      </el-dialog>
    </template>

    <!-- v7.57 兜底空态：原先只有 `v-if=loading` / `v-else-if=node` 两档，一旦缺路径参数或
         节点不在路径里就整页白屏（只弹一句 toast，页面上没有一个可点的出路） -->
    <el-empty v-else :description="emptyReason || '节点信息加载失败'" :image-size="90">
      <el-button type="primary" plain @click="$router.push('/learning/paths')">去学习路径</el-button>
      <el-button plain @click="$router.push('/learning/today')">回今日学习</el-button>
    </el-empty>

    <!-- v7.55 挂题面板与「我的知识点」、知识图谱共用同一组件 -->
    <KpQuestionBindDialog ref="bindRef" :major-id="path?.major_id" @bound="loadQuestions" />
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowLeft, VideoPlay, EditPen, Document, AlarmClock, MagicStick } from '@element-plus/icons-vue'
import request from '../utils/request'
import KpQuestionBindDialog from '../components/KpQuestionBindDialog.vue'

const route = useRoute()
const router = useRouter()

const nodeId = Number(route.params.nodeId)
// v7.57：`pathId` 原先只认 `?path=` 且是常量，而「今日学习」的继续学习 CTA 根本没带这个参数
// （后端 `/learning/today` 的 `next_node` 早就下发了 `path_id`，前端没用），导致点进去必报
// 「缺少路径参数」并白屏。现改成可自愈的 ref：缺失时按 nodeId 反查在读路径，并把 `?path=` 补回 URL。
const pathId = ref(Number(route.query.path || 0))
const emptyReason = ref('')

const path = ref(null)
const node = ref(null)
const loading = ref(true)
const myMaterials = ref([])   // v7.43 A1：本人挂在此知识点上的 StudyMaterial（v8.18 起为唯一资料源）
const questions = ref([])
const startingPractice = ref(false)

const enrollmentId = computed(() => path.value?.my_enrollment?.id ?? null)

// ── 我的笔记 ───────────────────────────────────────────────
const noteText = ref('')
const noteUpdatedAt = ref('')
const savingNote = ref(false)
const polishing = ref(false)

const loadNote = async () => {
  const kpId = node.value?.knowledge_point_id
  if (!kpId) return
  try {
    const res = await request.get('/api/learning/kp-notes', { params: { knowledge_point_id: kpId } })
    noteText.value = res.data.content || ''
    noteUpdatedAt.value = res.data.updated_at || ''
  } catch (e) { /* ignore */ }
}
watch(node, loadNote)

const saveNote = async () => {
  if (!node.value?.knowledge_point_id) return
  savingNote.value = true
  try {
    const res = await request.put(`/api/learning/kp-notes/${node.value.knowledge_point_id}`, { content: noteText.value })
    noteUpdatedAt.value = res.data.updated_at || ''
    ElMessage.success('笔记已保存')
  } catch (e) { /* 拦截器已提示 */ }
  savingNote.value = false
}

const polishNote = async () => {
  if (!noteText.value.trim()) { ElMessage.warning('请先输入笔记内容'); return }
  polishing.value = true
  try {
    const res = await request.post(`/api/learning/kp-notes/${node.value.knowledge_point_id}/ai-polish`, { content: noteText.value })
    noteText.value = res.data.polished
    ElMessage.success('已用 AI 润色结果替换草稿，确认后请保存')
  } catch (e) { /* 拦截器已提示 */ }
  polishing.value = false
}

// ── 节点小测 ───────────────────────────────────────────────
const quiz = reactive({
  visible: false, starting: false, saving: false,
  step: 'quiz', attemptId: null, questions: [], idx: 0, draft: '',
  picked: {}, result: {},
})

const currentQuizQ = computed(() => quiz.questions[quiz.idx])
const quizCurrent = computed(() => quiz.questions[quiz.idx] || {})

const isChoice = hasOptions
const isPicked = (i) => (quiz.draft || '').includes(String.fromCharCode(65 + i))
const pick = (i) => {
  const label = String.fromCharCode(65 + i)
  if (currentQuizQ.value?.type === 'single_choice') {
    quiz.draft = label
  } else {
    const set = new Set((quiz.draft || '').split('').filter(Boolean))
    set.has(label) ? set.delete(label) : set.add(label)
    quiz.draft = Array.from(set).sort().join('')
  }
}

const startQuiz = async () => {
  quiz.starting = true
  try {
    const res = await request.post('/api/learning/quizzes/start', { node_id: nodeId })
    quiz.attemptId = res.data.attempt_id
    quiz.questions = res.data.questions || []
    quiz.idx = 0
    quiz.draft = ''
    quiz.picked = {}
    quiz.step = 'quiz'
    quiz.visible = true
  } catch (e) { /* 题量不足等 409 提示由拦截器弹出 */ }
  quiz.starting = false
}

const saveCurrentAnswer = async () => {
  const q = currentQuizQ.value
  if (!q?.id) return false
  try {
    await request.post(`/api/learning/quizzes/${quiz.attemptId}/answer`, {
      question_id: q.id, student_answer: quiz.draft.trim(),
    })
    quiz.picked[q.id] = quiz.draft.trim()
    return true
  } catch (e) { return false }
}

const prevQuestion = async () => {
  await saveCurrentAnswer()
  if (quiz.idx > 0) {
    quiz.idx -= 1
    quiz.draft = quiz.picked[quizCurrent.value.id] || ''
  }
}

const nextQuestion = async () => {
  quiz.saving = true
  const ok = await saveCurrentAnswer()
  quiz.saving = false
  if (!ok) return
  quiz.idx += 1
  quiz.draft = quiz.picked[quizCurrent.value.id] || ''
}

const finishQuiz = async () => {
  quiz.saving = true
  const ok = await saveCurrentAnswer()
  if (ok) {
    try {
      const res = await request.post(`/api/learning/quizzes/${quiz.attemptId}/submit`)
      quiz.result = res.data
      quiz.step = 'result'
      if (res.data.passed) loadPath()  // 通过后节点状态已自动置掌握，刷新页面
    } catch (e) { /* 拦截器已提示 */ }
  }
  quiz.saving = false
}

const retakeQuiz = () => { startQuiz() }
const progressStatus = computed(() => {
  const found = path.value?.nodes?.find(n => n.id === nodeId)
  return found?.progress_status || null
})
const statusClass = computed(() => ({
  mastered: 'status-mastered', in_progress: 'status-doing', skipped: 'status-skip',
}[progressStatus.value] || ''))

const loadPath = async () => {
  try {
    const res = await request.get(`/api/learning/paths/${pathId.value}`)
    path.value = res.data
    node.value = (res.data.nodes || []).find(n => n.id === nodeId)
    if (!node.value) {
      ElMessage.error('节点不存在或不属于该路径')
      // 顺手修一个次生 bug：旧写法在这里 `return` 就跳出了函数末尾的 `loading.value = false`，
      // 页面永远停在「加载中...」而不是落到空态引导
      emptyReason.value = `节点 #${nodeId} 不在路径《${res.data.title || pathId.value}》里，可能已被删除或属于另一条路径`
      loading.value = false
      return
    }
    await Promise.all([loadMyMaterials(), loadQuestions()])
    focusFromQuery()
  } catch (e) {
    emptyReason.value = '路径信息加载失败，请重试或回路径列表重新进入'
  }
  loading.value = false
}

// 缺 `?path=` 时的自愈：先看哪条路径的「当前节点」正是要点开的这个（今日学习 CTA 的语义来源），
// 再退到「唯一一条在读路径」，最后逐条比对在读路径的节点表；都命中不了才走空态引导。
const resolvePathId = async () => {
  if (pathId.value) return true
  let list = []
  try {
    const res = await request.get('/api/learning/paths/enrollments/mine')
    list = res.data || []
  } catch (e) {
    emptyReason.value = '无法定位该节点所属的学习路径'
    return false
  }
  const active = list.filter(p => p.my_enrollment?.status === 'active')
  let hit = list.find(p => p.my_enrollment?.current_node_id === nodeId)
    || (active.length === 1 ? active[0] : null)
  // 多条在读路径时，「当前节点」反查会漏掉路径里的非当前节点（比如手输 /learning/node/2）。
  // 这里逐条拉一次节点表比对，把「无法确定」压缩到真的不属于任何在读路径的情况；
  // 上限 10 条、命中即停，避免在读路径很多时反查变成一堆并发请求。
  if (!hit) {
    for (const p of active.slice(0, 10)) {
      try {
        const res = await request.get(`/api/learning/paths/${p.id}`)
        if ((res.data?.nodes || []).some(n => n.id === nodeId)) {
          hit = p
          break
        }
      } catch (e) { /* 单条路径拉不到不影响其余反查 */ }
    }
  }
  if (!hit) {
    emptyReason.value = list.length
      ? `有 ${list.length} 条学习路径，无法确定节点 #${nodeId} 属于哪一条，请从路径里进入`
      : '你还没有加入任何学习路径，先去路径列表挑一条'
    return false
  }
  pathId.value = hit.id
  // 补回 URL：刷新/分享不再依赖这次反查
  const query = { path: String(hit.id) }
  if (route.query.focus) query.focus = route.query.focus
  router.replace({ path: `/learning/node/${nodeId}`, query })
  return true
}

// v7.43 A4：路径详情页带 ?focus=materials 进来时，滚动定位并短暂高亮资料区
const resPanelEl = ref(null)
const resFocused = ref(false)
function focusFromQuery() {
  if (route.query.focus !== 'materials') return
  nextTick(() => {
    resPanelEl.value?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    resFocused.value = true
    setTimeout(() => { resFocused.value = false }, 5000)
  })
}

// v7.43 方案 A1：真资料在 study_material（旧 learning_resource 全库 0 行，节点页因此永远空）。
// v8.18：旧资源表/接口已整体下线，本页资料只走资料库列表端点，只列本人 active 资料。
// 复用资料库列表端点新增的 knowledge_point_id 过滤。
// v7.45：形态中文名改取资料行的 kind_name（后端 material_kind_name 单一来源），
// 原本地表与后端全名不一致，已删
const matKindLabel = (m) => m.kind_name || m.kind

const loadMyMaterials = async () => {
  const kpId = node.value?.knowledge_point_id
  if (!kpId) { myMaterials.value = []; return }
  try {
    const res = await request.get('/api/learning/materials', { params: { knowledge_point_id: kpId } })
    myMaterials.value = res.data.items || []
  } catch (e) { myMaterials.value = [] }
}

const openMaterial = (m) => router.push(`/learning/materials?material=${m.id}`)

const loadQuestions = async () => {
  if (!node.value?.knowledge_point_id) {
    questions.value = []
    return
  }
  try {
    const res = await request.get(`/api/learning/knowledge-points/${node.value.knowledge_point_id}/questions`)
    questions.value = res.data || []
  } catch (e) { questions.value = [] }
}

// v7.55 就地挂题：面板内部已报「已挂 N 道题」，这里只靠 @bound=loadQuestions 重拉题集，
// 把「暂无关联题目」空态自动切回题目列表，不再叠第二条 toast
const bindRef = ref(null)
const openBind = () => { if (node.value) bindRef.value?.open(node.value) }

const updateProgress = async (status) => {
  if (!enrollmentId.value) return
  try {
    await request.post(`/api/learning/enrollments/${enrollmentId.value}/nodes/${nodeId}/progress`, { status })
    ElMessage.success(status === 'mastered' ? '太棒了，已标记掌握！' : '已开始学习')
    loadPath()
  } catch (e) { /* 拦截器已提示 */ }
}

const goPathEnroll = () => router.push(`/learning/paths/${pathId.value}`)

const openNotebook = () => {
  if (node.value?.notebook_id) router.push(`/learning/notebook?open=${node.value.notebook_id}`)
}

const startNodePractice = async () => {
  if (!node.value) return
  const payload = { count: 10, title: `节点练习 · ${node.value.title}` }
  // v7.55 先看知识点有没有挂上题再决定走哪条筛题路：KP 存在但零题时后端会直接 404，
  // 不再盲发请求，而是就地弹挂题面板（chapter_id 兜底只在真没 KP 时才轮到）
  const kpLinked = node.value.knowledge_point_id && questions.value.length
  if (kpLinked) {
    payload.knowledge_point_id = node.value.knowledge_point_id
    payload.count = Math.min(10, questions.value.length)
  } else if (node.value.chapter_id) {
    payload.chapter_id = node.value.chapter_id
  } else if (node.value.knowledge_point_id) {
    openBind()
    return
  } else {
    ElMessage.warning('该节点未关联知识点或章节，无法出题')
    return
  }
  startingPractice.value = true
  try {
    const res = await request.post('/api/learning/practice/start', payload)
    router.push(`/learning/practice/${res.data.session_id}`)
  } catch (e) { /* 拦截器已提示 */ }
  startingPractice.value = false
}

const goBack = () => {
  if (pathId.value) router.push(`/learning/paths/${pathId.value}`)
  else router.push('/learning/paths')
}

// v4.6.1 枚举收敛：题型/难度单一来源 frontend/src/utils/enums.js（简称统一为全称）
import { difficultyLabel, typeLabel, hasOptions } from '../utils/enums'
const diffLabel = difficultyLabel
const statusLabel = (s) => ({
  not_started: '未开始', in_progress: '学习中', mastered: '已掌握', skipped: '已跳过',
}[s] || s)

onMounted(async () => {
  if (!await resolvePathId()) {
    loading.value = false
    return
  }
  loadPath()
})
</script>

<style scoped>
.node-learn {
  padding: 20px;
  max-width: 1100px;
}

.top-bar {
  margin-bottom: 12px;
}

.node-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  padding: 22px 24px;
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 16px;
  margin-bottom: 20px;
  flex-wrap: wrap;
}

.node-title {
  font-size: 22px;
  font-weight: 700;
  margin: 0 0 8px;
  color: var(--text-primary);
}

.node-desc {
  font-size: 14px;
  color: var(--text-muted);
  margin: 0 0 10px;
  line-height: 1.6;
}

.node-meta {
  display: flex;
  gap: 12px;
  align-items: center;
  font-size: 12px;
  color: var(--text-muted);
  flex-wrap: wrap;
}

.status-mastered { color: #10b981; font-weight: 600; }
.status-doing { color: #06b6d4; font-weight: 600; }
.status-skip { color: #f59e0b; }

.learn-actions {
  display: flex;
  gap: 8px;
  align-items: center;
}

.content-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 18px;
}

.panel {
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 14px;
  padding: 18px 20px;
}

.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 14px;
}

.panel-head h2 {
  font-size: 16px;
  font-weight: 600;
  margin: 0;
  color: var(--text-primary);
}

.panel-hint {
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px dashed var(--border-color);
}

.resource-item {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--border-color);
  border-radius: 10px;
}

.resource-icon {
  width: 34px;
  height: 34px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
  flex-shrink: 0;
  background: linear-gradient(135deg, #06b6d4 0%, #0891b2 100%);
}

/* v7.43 A1：我的学习资料区 */
.panel.res-focus { border-color: #06b6d4; box-shadow: 0 0 0 3px rgba(6, 182, 212, 0.18); transition: all 0.3s; }
.res-zone-label { font-size: 12px; font-weight: 600; color: var(--text-muted); margin: 2px 0; }
.resource-icon.mat { background: linear-gradient(135deg, #8b5cf6 0%, #6366f1 100%); }
.resource-item.mat-item { cursor: pointer; transition: border-color 0.2s, background 0.2s; }
.resource-item.mat-item:hover { border-color: rgba(6, 182, 212, 0.45); background: rgba(6, 182, 212, 0.05); }
.mat-empty { font-size: 12.5px; color: var(--text-muted); display: flex; align-items: center; gap: 4px; flex-wrap: wrap; padding: 2px 0; }

.resource-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.resource-title {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
}

.resource-type {
  font-size: 12px;
  color: var(--text-muted);
}

.question-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.question-item {
  display: flex;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--border-color);
  border-radius: 10px;
}

.q-index {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: rgba(6, 182, 212, 0.12);
  color: #06b6d4;
  font-size: 12px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.q-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.q-type {
  font-size: 11px;
  color: var(--text-muted);
}

.q-content {
  font-size: 13px;
  color: var(--text-primary);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.empty-tip {
  text-align: center;
  color: var(--text-muted);
  padding: 40px 0;
}

.head-btns {
  display: flex;
  gap: 8px;
  align-items: center;
}

.note-panel {
  margin-top: 18px;
}

.notebook-panel {
  margin-top: 18px;
}

.notebook-info {
  display: flex;
  align-items: center;
  gap: 10px;
}

.notebook-icon {
  color: #06b6d4;
}

.notebook-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

.notebook-hint {
  font-size: 12px;
  color: var(--text-muted);
}

.note-updated {
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 8px;
}

.qz-head {
  display: flex;
  gap: 10px;
  align-items: center;
  font-size: 13px;
  color: var(--text-muted);
  margin-bottom: 10px;
}

.qz-content {
  font-size: 15px;
  line-height: 1.7;
  color: var(--text-primary);
  margin-bottom: 16px;
  white-space: pre-wrap;
}

.qz-options {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.qz-option {
  display: flex;
  gap: 10px;
  padding: 10px 14px;
  border: 1px solid var(--border-color);
  border-radius: 9px;
  cursor: pointer;
  transition: all 0.2s;
  font-size: 14px;
  color: var(--text-primary);
}

.qz-option:hover { border-color: #f59e0b; }
.qz-option.selected { background: rgba(245, 158, 11, 0.1); border-color: #f59e0b; }
.qz-option .opt-label { font-weight: 600; color: var(--text-muted); }

.qz-foot {
  display: flex;
  justify-content: space-between;
  margin-top: 18px;
}

.qz-foot > :first-child { margin-right: auto; }
.qz-foot .el-button + .el-button { margin-left: 8px; }

.qz-result {
  text-align: center;
  padding: 26px 0 10px;
}

.qz-result .qz-score { font-size: 44px; font-weight: 800; }
.qz-result.pass .qz-score { color: #10b981; }
.qz-result.fail .qz-score { color: #ef4444; }
.qz-result .qz-stat { font-size: 14px; color: var(--text-muted); margin-top: 6px; }
.qz-result .qz-verdict { font-size: 15px; color: var(--text-primary); margin-top: 12px; }

@media (max-width: 900px) {
  .content-grid {
    grid-template-columns: 1fr;
  }
}
</style>
