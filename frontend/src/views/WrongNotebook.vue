<template>
  <div class="wrong-page">
    <header class="page-head">
      <div>
        <p class="crumb">练习 / 错题与复习</p>
        <h1 class="page-title">错题与间隔复习</h1>
        <p class="page-subtitle">答错进本 → 到期复习 → 答对拉长间隔：D+1 → D+3 → D+7 → D+15</p>
      </div>
      <div class="head-actions">
        <el-button @click="showFilter = !showFilter">
          <el-icon><Filter /></el-icon>&nbsp;筛选
        </el-button>
        <el-button type="primary" :disabled="!dueTotal" @click="startReview">开始今日复习</el-button>
      </div>
    </header>

    <div class="stat-strip">
      <div class="stat-card"><b>{{ total }}</b><span>错题总数</span></div>
      <div class="stat-card bad"><b>{{ unmastered }}</b><span>本页待攻克</span></div>
      <div class="stat-card indigo"><b>{{ dueTotal }}</b><span>今天到期</span></div>
      <div class="stat-card ok"><b>{{ mastered }}</b><span>本页已掌握</span></div>
    </div>

    <!-- 复习舞台：唯一入口，队列走完自动回列表。
         ReviewTray 自身用 review.active 控制显示，所以这里只能 v-show 不能 v-if，
         否则组件被卸载就没人再发 active-change，舞台永远打不开。 -->
    <div v-show="trayActive" class="review-stage">
      <div class="stage-head">
        <h3>今日复习 · {{ dueTotal }} 张</h3>
        <el-button size="small" @click="quitReview">结束复习</el-button>
      </div>
      <ReviewTray ref="trayRef" term="复习" @finished="onReviewFinished" @active-change="v => trayActive = v" />
    </div>

    <div class="split">
      <div class="stack">
        <div v-if="showFilter" class="filter-bar">
          <el-input v-model="searchKey" placeholder="搜索题干 / 知识点" clearable style="width: 220px"
                    :prefix-icon="Search" @keyup.enter="refresh" @clear="refresh" />
          <el-select v-model="filterMastered" placeholder="全部状态" clearable style="width: 130px">
            <el-option label="待攻克" value="false" />
            <el-option label="已掌握" value="true" />
          </el-select>
          <el-select v-model="filterSource" placeholder="全部来源" clearable style="width: 130px">
            <el-option label="考试" value="exam" />
            <el-option label="竞赛" value="competition" />
            <el-option label="PK对战" value="pk" />
            <el-option label="练习" value="practice" />
            <el-option label="作业" value="homework" />
          </el-select>
          <el-button type="primary" @click="refresh">刷新</el-button>
          <el-button :disabled="!records.length" @click="startPractice">重做全部错题</el-button>
        </div>

        <div class="panel-head">
          <div>
            <h3>错题本 · {{ total }}</h3>
            <p class="sub">同一批数据：错题本、节点页「错题」页签、到期复习三处共享</p>
          </div>
          <span class="mut">第 {{ page }} 页</span>
        </div>

        <el-empty v-if="!loading && records.length === 0" description="还没有错题，继续加油！" />

        <div v-for="rec in records" :key="rec.id" class="wrong-card" @contextmenu.prevent="wrongMenu($event, rec)">
          <div class="wc-top">
            <span class="tag" :class="rec.is_mastered ? 'ok' : 'due'">{{ rec.is_mastered ? '已掌握' : '待攻克' }}</span>
            <span class="tag">{{ sourceLabel(rec.source_type) }}</span>
            <span class="tag">{{ typeLabel(rec.question_type) }}</span>
            <span v-for="k in (rec.kps || [])" :key="'kp' + k.id" class="tag kp" @click="goLearnKp(k)">
              {{ k.name }} ›
            </span>
            <span class="wc-count">错 {{ rec.wrong_count }} 次</span>
          </div>

          <p class="wc-stem"><RichContent :content="rec.question_content || ''" /></p>

          <div v-if="rec.options && rec.question_type !== 'fill_blank' && rec.question_type !== 'essay'" class="options">
            <div v-for="(opt, i) in rec.options" :key="i"
                 :class="['option-item', { correct: rec.correct_answer && isCorrectOption(rec, i), wrong: rec.wrong_answer && isWrongOption(rec, i) }]">
              <span class="option-label">{{ optionLabel(i) }}</span>
              <span class="option-text">{{ opt }}</span>
            </div>
          </div>
          <div v-else class="text-answers">
            <div class="answer-row wrong"><span class="answer-label">你的作答：</span>{{ rec.wrong_answer || '（空）' }}</div>
            <div class="answer-row correct">
              <span class="answer-label">正确答案：</span>
              <span v-if="rec.answer_hidden">暂不可见（该来源仍可重答）</span>
              <span v-else>{{ rec.correct_answer }}</span>
            </div>
          </div>

          <div v-if="rec.ai_analysis" class="ai-box">
            <div class="ai-head">AI 错因归因<span v-if="rec.ai_analyzed_at" class="mut">{{ rec.ai_analyzed_at }}</span></div>
            <div class="ai-text">{{ rec.ai_analysis }}</div>
          </div>

          <div class="wc-bottom">
            <span class="mut">上次答错：{{ rec.last_wrong_at }}</span>
            <div class="actions">
              <el-button size="small" @click="toggleMastered(rec)">{{ rec.is_mastered ? '取消掌握' : '标记已掌握' }}</el-button>
              <el-button size="small" :loading="analyzingId === rec.id" :disabled="!!rec.answer_hidden" @click="analyzeWrong(rec)">
                {{ rec.ai_analysis ? '重新归因' : 'AI 归因' }}
              </el-button>
              <el-button size="small" type="primary" plain @click="openAsk(rec)">AI 答疑</el-button>
              <el-button size="small" type="success" plain :loading="askingCommunityId === rec.id" @click="askCommunity(rec)">社区求助</el-button>
              <el-button size="small" type="danger" plain @click="removeRecord(rec)">移除</el-button>
            </div>
          </div>
        </div>

        <div v-if="total > perPage" class="pagination">
          <el-pagination v-model:current-page="page" :page-size="perPage" :total="total"
                         layout="prev, pager, next" @current-change="load" />
        </div>
      </div>

      <aside class="rail">
        <section class="card">
          <div class="card-head">
            <h3>今日复习</h3>
            <span class="tag" :class="dueTotal ? 'due' : ''">{{ dueTotal }} 张到期</span>
          </div>
          <div class="card-pad">
            <div v-if="duePreview.length">
              <div v-for="(d, i) in duePreview" :key="d.review_id" class="due-row">
                <span class="due-idx">{{ i + 1 }}</span>
                <p>{{ clip(d.question?.content, 26) }}</p>
              </div>
            </div>
            <p v-else class="sub">今天没有到期复习，去节点页做几道练习吧。</p>
            <el-button type="primary" class="wide" :disabled="!dueTotal" @click="startReview">开始复习</el-button>
            <p class="hint">先自己想一遍再翻答案；判分结果决定下次什么时候再见。</p>
          </div>
        </section>

        <section class="card">
          <div class="card-head"><h3>间隔规则</h3></div>
          <div class="card-pad">
            <div class="rule-row"><span class="rr-dot"></span>第一次答对 → 1 天后再见</div>
            <div class="rule-row"><span class="rr-dot"></span>连续答对 → 3 / 7 / 15 天</div>
            <div class="rule-row"><span class="rr-dot bad"></span>答错 → 明天再来（D+1）</div>
            <div class="rule-row"><span class="rr-dot ok"></span>连续答对达 5 次 → 退休</div>
          </div>
        </section>

        <section class="card">
          <div class="card-head"><h3>口径说明</h3></div>
          <div class="card-pad">
            <p class="sub">错题来自考试 / 竞赛 / PK / 练习 / 作业；复习答对会回写节点掌握度，并把这道错题标记为已掌握。</p>
          </div>
        </section>
      </aside>
    </div>

    <!-- AI 答疑弹窗 -->
    <el-dialog v-model="aiDialogVisible" :title="aiCurrent ? 'AI 答疑 - ' + (aiCurrent.question_content || '').slice(0, 30) : 'AI 答疑'" width="600px" top="8vh">
      <div v-if="aiCurrent" class="ai-question">
        <div class="ai-q-label">你的错误作答：</div>
        <div class="ai-q-text">{{ aiCurrent.wrong_answer || '（空）' }}</div>
        <div class="ai-q-label" style="margin-top:8px">正确答案：</div>
        <div class="ai-q-text">{{ aiCurrent.correct_answer }}</div>
      </div>
      <div class="ai-doubt">
        <el-input v-model="userDoubt" type="textarea" :rows="2" maxlength="500" show-word-limit
                  placeholder="卡在哪一步？写下来 AI 会针对这点回答（可留空）" />
        <el-button size="small" type="primary" :loading="aiLoading" @click="askAI(false)">获取解析</el-button>
      </div>
      <div v-if="aiLoading" class="ai-loading">AI 正在分析...</div>
      <div v-else class="ai-result">
        <div v-if="aiCached" class="ai-cached">{{ aiCached }}</div>
        <div v-if="aiResult" class="ai-answer">{{ aiResult }}</div>
        <div v-else class="ai-empty">还没有解析，写下你的疑问再点「获取解析」</div>
      </div>
      <template #footer>
        <el-button v-if="aiResult" size="small" :loading="aiLoading" @click="askAI(true)">重新生成</el-button>
        <el-button @click="aiDialogVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <AIChatDialog :context="aiContext" :suggestions="aiSuggestions" />
  </div>
</template>

<script setup>
import { ref, computed, onMounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import request from '../utils/request'
import { errTip } from '../utils/errs'
import { ElMessage, ElMessageBox } from 'element-plus'
import { openMenu } from '../utils/contextMenu'
import { Search, Filter } from '@element-plus/icons-vue'
import AIChatDialog from '../components/AIChatDialog.vue'
import RichContent from '../components/RichContent.vue'
import ReviewTray from '../components/ReviewTray.vue'
import { typeLabel } from '../utils/enums'

const route = useRoute()
const router = useRouter()

const records = ref([])
const total = ref(0)
const page = ref(1)
const perPage = 20
const loading = ref(false)
const searchKey = ref('')
const filterMastered = ref('')
const filterSource = ref('')
const showFilter = ref(false)

const unmastered = computed(() => records.value.filter(r => !r.is_mastered).length)
const mastered = computed(() => records.value.filter(r => r.is_mastered).length)

// 到期复习：页内唯一入口，数量与今日学习页同一接口
const trayRef = ref(null)
const trayActive = ref(false)
const dueTotal = ref(0)
const duePreview = ref([])

const aiContext = computed(() => {
  const kn = {}
  records.value.forEach(r => {
    if (!r.is_mastered && r.knowledge) {
      String(r.knowledge).split(/[,，]/).forEach(k => {
        const key = k.trim()
        if (key) kn[key] = (kn[key] || 0) + 1
      })
    }
  })
  const topK = Object.entries(kn).sort((a, b) => b[1] - a[1]).slice(0, 5).map(([k, c]) => `${k}(${c}题)`).join('、')
  return `学生在「错题与复习」页，共 ${total.value} 道错题，当前页未掌握 ${unmastered.value} 道、已掌握 ${mastered.value} 道，` +
    `今天到期复习 ${dueTotal.value} 张` + (topK ? `，高频知识点：${topK}` : '') +
    '。希望 AI 帮忙分析错因、总结薄弱点并给出补救建议。'
})
const aiSuggestions = ['帮我分析这些错题的常见错因', '我的薄弱知识点怎么针对性补强？', '错题本应该怎么高效复盘？']

async function load() {
  loading.value = true
  try {
    const params = { page: page.value, per_page: perPage }
    if (searchKey.value.trim()) params.q = searchKey.value.trim()
    if (filterMastered.value !== '') params.is_mastered = filterMastered.value
    if (filterSource.value) params.source_type = filterSource.value
    const res = await request.get('/api/learning/wrong-records', { params })
    records.value = res.data.items
    total.value = res.data.total
  } catch (e) { /* 无数据时静默 */ }
  loading.value = false
}

async function loadDue() {
  try {
    const res = await request.get('/api/learning/reviews/due')
    dueTotal.value = res.data.total || 0
    duePreview.value = (res.data.items || []).slice(0, 3)
  } catch (e) { dueTotal.value = 0; duePreview.value = [] }
}

function refresh() { page.value = 1; load() }

const sourceLabel = (t) => ({ exam: '考试', competition: '竞赛', pk: 'PK对战', practice: '练习', homework: '作业' }[t] || t)
function optionLabel(i) { return String.fromCharCode(65 + i) }
function isCorrectOption(rec, i) { return (rec.correct_answer || '').toUpperCase().includes(optionLabel(i)) }
function isWrongOption(rec, i) { return (rec.wrong_answer || '').toUpperCase().includes(optionLabel(i)) }
function clip(text, n = 40) {
  if (!text) return '（题目已删除）'
  return text.length > n ? text.slice(0, n) + '…' : text
}

// ── 复习 ────────────────────────────────────────────────────
async function startReview() {
  await nextTick()
  const ok = await trayRef.value?.start(null)
  if (!ok) { await loadDue(); ElMessage.info('今天没有到期复习') }
}
async function quitReview() {
  trayActive.value = false
  await Promise.all([load(), loadDue()])
}
async function onReviewFinished() {
  await Promise.all([load(), loadDue()])
}

// ── 错题操作 ────────────────────────────────────────────────
const askingCommunityId = ref(0)
async function askCommunity(rec) {
  askingCommunityId.value = rec.id
  try {
    const res = await request.post('/api/community/ask-from-wrong-record', { wrong_record_id: rec.id })
    const post = res.data || {}
    ElMessage.success('已发布社区求助帖')
    if (post.id) router.push(`/community/${post.id}`)
  } catch (e) { /* request 拦截器已提示 */ } finally {
    askingCommunityId.value = 0
  }
}
async function toggleMastered(rec) {
  try {
    await request.post(`/api/learning/wrong-records/${rec.id}/master`, { mastered: !rec.is_mastered })
    rec.is_mastered = !rec.is_mastered
    rec.mastered_at = new Date().toISOString()
  } catch (e) { /* ignore */ }
}
async function removeRecord(rec) {
  await ElMessageBox.confirm('确定从错题本移除？', '确认')
  try {
    await request.delete(`/api/learning/wrong-records/${rec.id}`)
    ElMessage.success('已移除')
    load()
  } catch (e) { /* ignore */ }
}
async function startPractice() {
  try {
    const listRes = await request.get('/api/learning/wrong-records', { params: { is_mastered: 'false', per_page: 50 } })
    const qids = (listRes.data.items || []).map(i => i.question_id)
    if (!qids.length) { ElMessage.info('没有待攻克的错题，先去自由练习吧'); return }
    const res = await request.post('/api/learning/practice/start', {
      question_ids: qids,
      title: `错题重做 ${new Date().toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })}`,
    })
    router.push(`/learning/practice/${res.data.session_id}`)
  } catch (e) { /* 错误已由拦截器处理 */ }
}
function goLearnKp(k) {
  // 我的知识点已并入路径页：进图谱视图定位薄弱知识点
  router.push(`/learning/paths?view=graph&kp=${k.id}`)
}

function wrongMenu(e, rec) {
  const items = [
    { label: rec.is_mastered ? '取消掌握' : '标记已掌握', icon: 'Select', onClick: () => toggleMastered(rec) },
    { label: rec.ai_analysis ? '重新归因' : 'AI 归因', icon: 'MagicStick', disabled: !!rec.answer_hidden, onClick: () => analyzeWrong(rec) },
    { label: 'AI 答疑', icon: 'ChatDotRound', divided: true, onClick: () => openAsk(rec) },
    { label: '社区求助', icon: 'User', onClick: () => askCommunity(rec) },
  ]
  if (rec.kps && rec.kps.length) items.push({ label: '去学知识点', icon: 'Reading', onClick: () => goLearnKp(rec.kps[0]) })
  items.push({ label: '移除', icon: 'Delete', danger: true, divided: true, onClick: () => removeRecord(rec) })
  openMenu(e, items)
}

const analyzingId = ref(0)
async function analyzeWrong(rec) {
  analyzingId.value = rec.id
  try {
    const res = await request.post(`/api/learning/wrong-records/${rec.id}/analyze`)
    rec.ai_analysis = res.data.analysis
    rec.ai_analyzed_at = res.data.ai_analyzed_at
    if (res.data.source === 'rule') ElMessage.info('AI 服务暂不可用，已生成规则化建议')
    else ElMessage.success('错因归因已生成')
  } catch (e) { /* 拦截器已提示 */ }
  analyzingId.value = 0
}

// AI 答疑
const aiDialogVisible = ref(false)
const aiLoading = ref(false)
const aiResult = ref('')
const aiCurrent = ref(null)
const userDoubt = ref('')
const aiCached = ref('')

function openAsk(rec) {
  aiCurrent.value = rec
  aiResult.value = ''
  aiCached.value = ''
  userDoubt.value = ''
  aiDialogVisible.value = true
}
async function askAI(refresh2) {
  const rec = aiCurrent.value
  if (!rec || aiLoading.value) return
  aiLoading.value = true
  aiResult.value = ''
  aiCached.value = ''
  try {
    const res = await request.post('/api/learning/ask', {
      question_id: rec.question_id,
      student_answer: rec.wrong_answer || '',
      doubt: userDoubt.value.trim(),
      refresh: !!refresh2,
    })
    aiResult.value = res.data.analysis || 'AI 这次没给出可用解析，可点「重新生成」再试一次'
    if (res.data.cached) aiCached.value = res.data.message || '已回用七天内同样的提问'
  } catch (e) {
    aiResult.value = errTip(e)
  }
  aiLoading.value = false
}

onMounted(async () => {
  await Promise.all([load(), loadDue()])
  if (route.query.review === '1' && dueTotal.value) {
    showFilter.value = false
    await startReview()
  }
})
</script>

<style scoped>
.wrong-page { padding: 20px 0 40px; max-width: 1160px; }

.page-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; padding: 4px 0 18px; }
.crumb { font-size: 12px; color: var(--text-muted); margin: 0 0 3px; }
.page-title { font-size: 23px; font-weight: 800; margin: 0; color: var(--text-primary); }
.page-subtitle { font-size: 12.5px; color: var(--text-muted); margin: 4px 0 0; }
.head-actions { display: flex; align-items: center; gap: 9px; flex: none; padding-top: 8px; }

.stat-strip { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-bottom: 16px; }
.stat-card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 13px; padding: 13px 15px; }
.stat-card b { display: block; font-size: 22px; font-weight: 820; color: var(--text-primary); line-height: 1.25; }
.stat-card span { font-size: 11.5px; color: var(--text-muted); }
.stat-card.indigo b { color: #4f46e5; }
.stat-card.ok b { color: #10b981; }
.stat-card.bad b { color: #dc2626; }

.split { display: grid; grid-template-columns: minmax(0, 1fr) 336px; gap: 20px; align-items: start; }
.stack { min-width: 0; display: flex; flex-direction: column; gap: 10px; }
.rail { display: flex; flex-direction: column; gap: 16px; position: sticky; top: 24px; }

.card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 16px; }
.card-head { display: flex; align-items: center; justify-content: space-between; padding: 14px 18px; border-bottom: 1px solid var(--border-color); }
.card-head h3 { font-size: 14px; font-weight: 750; margin: 0; color: var(--text-primary); }
.card-pad { padding: 14px 16px; }
.sub { color: var(--text-muted); font-size: 12.5px; line-height: 1.6; margin: 0; }
.mut { color: var(--text-muted); font-size: 11.5px; }
.hint { color: var(--text-muted); font-size: 11.5px; line-height: 1.6; margin: 10px 0 0; }
.wide { width: 100%; }

.panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin: 6px 0 4px; }
.panel-head h3 { font-size: 13.5px; font-weight: 750; margin: 0; color: var(--text-primary); }

.filter-bar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding: 12px 14px; background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 12px; }

.tag { font-size: 10.5px; font-weight: 650; padding: 2px 7px; border-radius: 5px; background: var(--bg-tertiary); color: var(--text-muted); white-space: nowrap; }
.tag.ok { background: rgba(16, 185, 129, .12); color: #059669; }
.tag.due { background: rgba(239, 68, 68, .1); color: #dc2626; }
.tag.kp { color: #0891b2; border: 1px solid rgba(6, 182, 212, .4); background: transparent; cursor: pointer; }

.wrong-card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 12px; padding: 14px 16px; margin-bottom: 10px; }
.wc-top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 8px; }
.wc-count { margin-left: auto; font-size: 11px; color: var(--text-muted); }
.wc-stem { font-size: 12.5px; color: var(--text-primary); line-height: 1.6; margin: 0 0 10px; }
.options { display: flex; flex-direction: column; gap: 9px; margin-bottom: 10px; }
.option-item {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 8px 12px; border: 1px solid var(--border-color); border-radius: 9px; font-size: 12.5px; color: var(--text-primary);
}
.option-label { font-weight: 600; color: var(--text-muted); min-width: 18px; }
.option-item.correct { border-color: #6ee7b7; background: rgba(16, 185, 129, .1); }
.option-item.wrong { border-color: #fca5a5; background: rgba(239, 68, 68, .08); }
.answer-row { padding: 7px 12px; border-radius: 9px; font-size: 12.5px; margin-bottom: 6px; }
.answer-row.wrong { background: rgba(239, 68, 68, .06); color: #b91c1c; }
.answer-row.correct { background: rgba(16, 185, 129, .08); color: #047857; }
.ai-box { background: rgba(6, 182, 212, .06); border-radius: 10px; padding: 10px 12px; margin: 10px 0; }
.ai-head { font-size: 11.5px; font-weight: 700; color: #0891b2; display: flex; justify-content: space-between; }
.ai-text { font-size: 12.5px; color: var(--text-primary); line-height: 1.7; margin-top: 5px; white-space: pre-wrap; }
.wc-bottom { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-top: 10px; }
.actions { display: flex; gap: 6px; flex-wrap: wrap; }
.pagination { display: flex; justify-content: center; margin-top: 8px; }

/* 复习舞台 */
.review-stage { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 16px; padding: 18px 20px; margin-bottom: 16px; }
.stage-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.stage-head h3 { font-size: 14px; font-weight: 750; margin: 0; color: var(--text-primary); }

/* 右栏 */
.due-row { display: flex; align-items: center; gap: 9px; padding: 7px 0; border-bottom: 1px solid var(--border-color); }
.due-row:last-child { border-bottom: none; }
.due-idx { width: 20px; height: 20px; border-radius: 6px; background: rgba(99, 102, 241, .1); color: #4f46e5; font-size: 10.5px; font-weight: 800; display: grid; place-items: center; flex: none; }
.due-row p { flex: 1; min-width: 0; margin: 0; font-size: 12px; color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.rule-row { display: flex; align-items: center; gap: 9px; font-size: 12px; color: var(--text-primary); padding: 5px 0; }
.rr-dot { width: 6px; height: 6px; border-radius: 50%; background: #6366f1; flex: none; }
.rr-dot.bad { background: #ef4444; }
.rr-dot.ok { background: #10b981; }

.ai-question { background: var(--bg-tertiary); border-radius: 10px; padding: 12px 14px; margin-bottom: 12px; font-size: 13px; }
.ai-q-label { color: var(--text-muted); font-size: 12px; margin-bottom: 4px; }
.ai-q-text { color: var(--text-primary); white-space: pre-wrap; line-height: 1.5; }
.ai-doubt { display: flex; gap: 10px; align-items: flex-start; margin-bottom: 12px; }
.ai-doubt :deep(.el-textarea) { flex: 1; }
.ai-loading { text-align: center; color: var(--text-muted); font-size: 13px; padding: 20px; }
.ai-result { font-size: 13px; line-height: 1.7; color: var(--text-primary); white-space: pre-wrap; }
.ai-empty { color: var(--text-muted); text-align: center; padding: 16px; }
.ai-cached { background: var(--bg-tertiary); border-radius: 8px; padding: 8px 12px; margin-bottom: 10px; font-size: 12px; color: var(--text-muted); }

@media (max-width: 1180px) { .split { grid-template-columns: minmax(0, 1fr) 300px; } }
@media (max-width: 1060px) {
  .split { grid-template-columns: minmax(0, 1fr); }
  .rail { position: static; flex-direction: row; flex-wrap: wrap; }
  .rail > * { flex: 1 1 300px; }
  .stat-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
