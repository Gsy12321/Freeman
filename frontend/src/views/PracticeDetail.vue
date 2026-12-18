<template>
  <div class="practice-detail">
    <div v-if="!session && !loading" class="empty">
      <el-empty description="练习不存在或已结束" />
      <el-button @click="$router.push('/learning/practice')">返回练习首页</el-button>
    </div>

    <template v-else-if="session">
      <header class="page-head">
        <div>
          <p class="crumb">
            <a @click="$router.push('/learning/today')">今日学习</a><span class="sep">›</span>
            <a @click="$router.push('/learning/practice')">自由练习</a><span class="sep">›</span>
            <span>{{ session.title }}</span>
          </p>
          <h1 class="page-title">{{ session.title }}</h1>
          <p class="page-subtitle">
            {{ session.questions_count }} 题 · 第 {{ currentIdx + 1 }} / {{ questions.length }} 题 ·
            {{ session.status === 'completed' ? '已完成' : '提交即判分，答错自动进错题本' }}
          </p>
        </div>
        <div class="head-actions">
          <el-tag v-if="session.status !== 'completed'" type="info" effect="plain" class="timer">{{ elapsedLabel }}</el-tag>
          <el-button v-if="session.status !== 'completed'" type="primary" @click="submitAll">完成练习</el-button>
          <el-button @click="$router.push('/learning/practice')">退出练习</el-button>
        </div>
      </header>

      <!-- ══════ 答题态：左题卡 + 右答题卡 ══════ -->
      <div v-if="session.status !== 'completed'" class="drill-wrap">
        <div class="stack">
          <div class="flow-bar">
            <i v-for="(_, idx) in questions" :key="idx"
               :class="{ done: isAnswered(idx), now: idx === currentIdx }"></i>
          </div>

          <div v-if="currentQ" class="q-card">
            <div class="q-top">
              <span class="pill">第 {{ currentIdx + 1 }} 题</span>
              <span class="tag">{{ typeLabel(currentQ.type) }}</span>
              <span v-if="currentQ.knowledge" class="tag">{{ currentQ.knowledge }}</span>
            </div>
            <div class="q-stem"><RichContent :content="currentQ.content || ''" /></div>

            <!-- 客观题 -->
            <div v-if="isChoiceType(currentQ.type)" class="opts">
              <div v-if="!currentQ.options || !currentQ.options.length" class="q-no-options">
                该题选项数据缺失，请用「上一题/下一题」跳过，或向教师反馈补录
              </div>
              <template v-else>
                <div v-for="(opt, i) in currentQ.options" :key="i"
                     class="opt"
                     :class="optionClass(i)"
                     @click="selectOption(i)">
                  <span class="oi">{{ optionLabel(i) }}</span>
                  <span class="opt-text"><RichContent :content="String(opt ?? '')" /></span>
                </div>
              </template>
            </div>

            <!-- 判断题 -->
            <div v-else-if="currentQ.type === 'true_false'" class="opts">
              <div v-for="lab in ['A', 'B']" :key="lab"
                   class="opt" :class="optionClass(lab === 'A' ? 0 : 1)" @click="selectOption(lab === 'A' ? 0 : 1)">
                <span class="oi">{{ lab }}</span>
                <span class="opt-text">{{ lab === 'A' ? '正确' : '错误' }}</span>
              </div>
            </div>

            <!-- 填空/简答/编程 -->
            <div v-else class="q-text">
              <el-input v-model="currentAnswer" type="textarea" :rows="4" placeholder="请输入你的答案" />
            </div>

            <!-- 判分反馈与解析 -->
            <template v-if="currentResult">
              <div class="fb" :class="feedbackClass">
                <span>{{ feedbackIcon }}</span>
                <span>{{ feedbackText }}</span>
                <span v-if="currentResult.oj" class="fb-oj">
                  OJ：{{ currentResult.oj.verdict }}（通过 {{ currentResult.oj.passed }}/{{ currentResult.oj.total }} 用例）
                </span>
              </div>
              <div v-if="!currentResult.is_correct" class="answer-line">
                正确答案：<RichContent :content="String(currentResult.correct_answer ?? '')" />
              </div>
              <div v-if="currentResult.analysis" class="analysis">
                <b>解析</b>
                <RichContent :content="currentResult.analysis || ''" />
              </div>
            </template>

            <div class="q-actions">
              <el-button :disabled="currentIdx === 0" @click="goTo(currentIdx - 1)">上一题</el-button>
              <el-button v-if="!currentResult" type="primary" :disabled="!currentAnswer" :loading="submitting"
                         @click="submitCurrent">提交此题 · 立即判分</el-button>
              <el-button v-else type="primary" :disabled="currentIdx >= questions.length - 1"
                         @click="goTo(currentIdx + 1)">下一题</el-button>
              <el-button v-if="currentResult" text @click="retryCurrent">重答本题</el-button>
            </div>
          </div>
        </div>

        <aside class="rail">
          <div class="card">
            <div class="card-head">
              <h3>答题卡</h3>
              <span class="mut">{{ answeredCount }} / {{ questions.length }}</span>
            </div>
            <div class="card-pad">
              <div class="palette">
                <div v-for="(_, idx) in questions" :key="idx"
                     class="jp-no"
                     :class="paletteClass(idx)"
                     @click="goTo(idx)">{{ idx + 1 }}</div>
              </div>
              <div class="legend-row">
                <span><i class="ok"></i>答对</span>
                <span><i class="bad"></i>答错</span>
                <span><i class="now"></i>当前</span>
                <span><i></i>未答</span>
              </div>
            </div>
          </div>
          <div class="card card-pad">
            <b class="rule-title">判分规则</b>
            <p class="sub">提交即判分，不攒卷；答错当场进错题本，明天（D+1）第一次复习，连续答对后间隔拉长到 3 天、7 天、15 天。</p>
          </div>
        </aside>
      </div>

      <!-- ══════ 已完成：结果页 ══════ -->
      <div v-else class="result-wrap">
        <div class="result-card">
          <div class="result-top">
            <div>
              <div class="score">{{ scorePct }}<span>分</span></div>
              <p class="sub">正确率 {{ correctRate }}</p>
            </div>
            <div class="rt-meta">
              <p class="sub">{{ session.title }} · 用时 {{ formatTime(session.total_time_sec) }}</p>
              <div class="res-stats">
                <div class="res-stat"><b>{{ session.correct_count }}</b><span>答对</span></div>
                <div class="res-stat"><b>{{ wrongCount }}</b><span>答错（已进错题本）</span></div>
                <div class="res-stat"><b>{{ unansweredCount }}</b><span>未答</span></div>
              </div>
            </div>
          </div>
          <div class="res-list">
            <div v-for="(ans, idx) in session.answers" :key="idx" class="res-item">
              <span class="st" :class="ans.is_correct === true ? 'ok' : (ans.is_correct === false ? 'bad' : 'skip')">
                {{ ans.is_correct === true ? '✓' : (ans.is_correct === false ? '✗' : '·') }}
              </span>
              <p>{{ clip(ans.question_content, 60) }}</p>
              <span class="mut">{{ ans.analysis ? '有解析' : '' }}</span>
            </div>
          </div>
          <div class="res-note">
            本次练习已经回写节点掌握度；答错的题已进入间隔复习队列，明天会自动出现在「到期复习」里。
          </div>
          <div class="res-actions">
            <el-button type="primary" @click="$router.push('/learning/wrong?review=1')">现在去复习错题</el-button>
            <el-button @click="$router.push('/learning/wrong')">看错题本</el-button>
            <el-button @click="$router.push('/learning/report')">看本周报告</el-button>
          </div>
        </div>

        <div class="result-detail">
          <div v-for="(ans, idx) in session.answers" :key="'d' + idx" class="detail-card">
            <div class="res-header">
              <span class="q-no">{{ idx + 1 }}</span>
              <span class="tag" :class="ans.is_correct === true ? 'ok' : (ans.is_correct === false ? 'due' : '')">
                {{ ans.is_correct === true ? '答对' : (ans.is_correct === false ? '答错' : '待批改') }}
              </span>
            </div>
            <div class="res-q"><RichContent :content="ans.question_content || ''" /></div>
            <div class="res-row">你的作答：{{ ans.student_answer || '（空）' }}</div>
            <div class="res-row correct">正确答案：<RichContent :content="String(ans.correct_answer ?? '')" /></div>
            <div v-if="ans.analysis" class="analysis">
              <b>解析</b>
              <RichContent :content="ans.analysis || ''" />
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import request from '../utils/request'
import RichContent from '../components/RichContent.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { typeLabel, hasOptions } from '../utils/enums'

const route = useRoute()
const router = useRouter()

const sessionId = computed(() => route.params.sessionId)
const session = ref(null)
const questions = ref([])
const answers = ref({})   // { idx: { student_answer, is_correct, detail } }
const currentIdx = ref(0)
const currentAnswer = ref('')
const loading = ref(true)
const submitting = ref(false)

const currentQ = computed(() => questions.value[currentIdx.value])
const currentResult = computed(() => answers.value[currentIdx.value]?.detail || null)

const isChoiceType = (t) => hasOptions(t)
const optionLabel = (i) => String.fromCharCode(65 + i)
function isAnswered(idx) {
  return !!(answers.value[idx] && String(answers.value[idx].student_answer || '').trim())
}
const answeredCount = computed(() => Object.keys(answers.value).filter(k => isAnswered(Number(k))).length)

const wrongCount = computed(() => (session.value?.answers || []).filter(a => a.is_correct === false).length)
const unansweredCount = computed(() => (session.value?.answers || []).filter(a =>
  !String(a.student_answer || '').trim() && a.is_correct == null).length)
const scorePct = computed(() => session.value?.score_ratio != null
  ? Math.round(session.value.score_ratio * 100) : 0)
const correctRate = computed(() => {
  const total = (session.value?.answers || []).filter(a => a.is_correct != null).length
  return total ? Math.round((session.value.correct_count || 0) / total * 100) + '%' : '—'
})

// ── 计时（本次做题用时，提交时一并上报）──────────────
const startedAt = Date.now()
const elapsed = ref(0)
let timer = null
const elapsedLabel = computed(() => {
  const s = Math.floor(elapsed.value / 60)
  return `已用 ${s} 分钟`
})
onMounted(() => { timer = setInterval(() => { elapsed.value = Math.floor((Date.now() - startedAt) / 1000) }, 1000) })
onUnmounted(() => { if (timer) clearInterval(timer) })

function optionClass(i) {
  if (!currentResult.value) return { selected: isOptionSelected(i) }
  const label = optionLabel(i)
  const correct = String(currentResult.value.correct_answer || '').toUpperCase().includes(label)
  return { ok: correct, bad: !correct && isOptionSelected(i), lock: true }
}
function isOptionSelected(i) {
  return (currentAnswer.value || '').includes(optionLabel(i))
}
function selectOption(i) {
  if (currentResult.value) return
  const label = optionLabel(i)
  if (currentQ.value.type === 'single_choice') {
    currentAnswer.value = label
  } else if (currentQ.value.type === 'multiple_choice') {
    const set = new Set((currentAnswer.value || '').split('').filter(Boolean))
    set.has(label) ? set.delete(label) : set.add(label)
    currentAnswer.value = Array.from(set).sort().join('')
  } else {
    currentAnswer.value = label
  }
}
function paletteClass(idx) {
  if (idx === currentIdx.value) return 'now'
  const a = answers.value[idx]
  if (!a || !String(a.student_answer || '').trim()) return ''
  if (a.is_correct === true) return 'ok'
  if (a.is_correct === false) return 'bad'
  return 'done'
}

const feedbackClass = computed(() => {
  const r = currentResult.value
  if (!r) return ''
  if (r.oj) return r.oj.verdict === 'AC' ? 'ok' : 'bad'
  if (r.is_correct === true) return 'ok'
  if (r.is_correct === false) return 'bad'
  return 'info'
})
const feedbackIcon = computed(() => {
  const r = currentResult.value
  if (!r) return ''
  return (r.is_correct === true || r.oj?.verdict === 'AC') ? '✓' : (r.is_correct === false ? '✗' : '·')
})
const feedbackText = computed(() => {
  const r = currentResult.value
  if (!r) return ''
  if (r.oj) return r.oj.verdict === 'AC' ? 'OJ 通过' : 'OJ 未通过'
  if (r.is_correct === true) return '答对了'
  if (r.is_correct === false) return '答错了，已进错题本并排 D+1 复习'
  return '已提交，待人工批改'
})

function goTo(idx) {
  if (idx < 0 || idx >= questions.value.length) return
  currentIdx.value = idx
  currentAnswer.value = answers.value[idx]?.student_answer || ''
}

function retryCurrent() {
  const idx = currentIdx.value
  const prev = answers.value[idx]
  answers.value[idx] = { student_answer: prev?.student_answer || '', is_correct: prev?.is_correct, detail: null }
  currentAnswer.value = prev?.student_answer || ''
}

async function submitCurrent() {
  if (!currentQ.value) return
  const student_answer = (currentAnswer.value || '').trim()
  const idx = currentIdx.value
  submitting.value = true
  try {
    const res = await request.post(`/api/learning/practice/${sessionId.value}/answer`, {
      question_id: currentQ.value.id,
      student_answer,
      time_spent_sec: Math.max(0, Math.floor(elapsed.value / Math.max(1, currentIdx.value + 1))),
    })
    answers.value[idx] = { student_answer, is_correct: res.data.is_correct, detail: res.data }
  } catch (e) { /* 拦截器已提示 */ }
  submitting.value = false
}

async function submitAll() {
  try {
    await ElMessageBox.confirm(`确认完成练习？已答 ${answeredCount.value}/${questions.value.length} 题`, '完成练习')
    const res = await request.post(`/api/learning/practice/${sessionId.value}/submit`)
    ElMessage.success(`练习完成！正确率 ${(res.data.score_ratio * 100).toFixed(1)}%`)
    await loadDetail()
  } catch (e) { /* 用户取消或请求错误 */ }
}

function formatTime(sec) {
  if (!sec) return '-'
  const m = Math.floor(sec / 60); const s = sec % 60
  return `${m}分${s}秒`
}
function clip(text, n = 60) {
  if (!text) return '—'
  return text.length > n ? text.slice(0, n) + '…' : text
}

async function loadDetail() {
  loading.value = true
  try {
    const res = await request.get(`/api/learning/practice/${sessionId.value}`)
    session.value = res.data
    if (res.data.questions && res.data.questions.length) questions.value = res.data.questions
    if (res.data.answers) {
      // 会话详情会带回全部题的作答行（未作答的是 null 占位），只有真正判过分/写过答案的才算「已作答」，
      // 否则首屏就会误显示「已提交，待人工批改」并把提交按钮换成下一题
      res.data.answers.forEach((a, i) => {
        const attempted = a.is_correct !== null || String(a.student_answer || '').trim() !== ''
        answers.value[i] = {
          student_answer: a.student_answer,
          is_correct: a.is_correct,
          detail: attempted ? a : null,
        }
      })
      currentAnswer.value = answers.value[0]?.student_answer || ''
    }
  } catch (e) {}
  loading.value = false
}

onMounted(loadDetail)
</script>

<style scoped>
.practice-detail { padding: 20px 0 40px; max-width: 1160px; }
.empty { text-align: center; padding: 80px 0; }

.page-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; padding: 4px 0 18px; flex-wrap: wrap; }
.crumb { font-size: 12px; color: var(--text-muted); margin: 0 0 3px; display: flex; align-items: center; gap: 6px; }
.crumb a { color: #4f46e5; cursor: pointer; font-weight: 600; }
.sep { color: var(--border-color); }
.page-title { font-size: 22px; font-weight: 800; margin: 0; color: var(--text-primary); }
.page-subtitle { font-size: 12.5px; color: var(--text-muted); margin: 4px 0 0; }
.head-actions { display: flex; align-items: center; gap: 9px; flex: none; padding-top: 8px; }
.timer { font-variant-numeric: tabular-nums; }

.drill-wrap { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 20px; align-items: start; }
.stack { min-width: 0; }
.rail { display: flex; flex-direction: column; gap: 12px; position: sticky; top: 24px; }

.card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 16px; }
.card-head { display: flex; align-items: center; justify-content: space-between; padding: 12px 16px; border-bottom: 1px solid var(--border-color); }
.card-head h3 { font-size: 13.5px; font-weight: 750; margin: 0; color: var(--text-primary); }
.card-pad { padding: 14px 16px; }
.mut { color: var(--text-muted); font-size: 11.5px; }
.sub { color: var(--text-muted); font-size: 12px; line-height: 1.6; margin: 0; }
.rule-title { font-size: 12.5px; color: var(--text-primary); }
.tag { font-size: 10.5px; font-weight: 650; padding: 2px 7px; border-radius: 5px; background: var(--bg-tertiary); color: var(--text-muted); }
.tag.ok { background: rgba(16, 185, 129, .12); color: #059669; }
.tag.due { background: rgba(239, 68, 68, .1); color: #dc2626; }

.flow-bar { display: flex; gap: 5px; margin-bottom: 14px; }
.flow-bar i { flex: 1; height: 4px; border-radius: 99px; background: var(--border-color); }
.flow-bar i.done { background: #6366f1; }
.flow-bar i.now { background: #a5a7f3; }

.q-card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 18px; padding: 22px 24px; }
.q-top { display: flex; align-items: center; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }
.pill { font-size: 10.5px; font-weight: 700; padding: 3px 8px; border-radius: 6px; background: rgba(99, 102, 241, .1); color: #4f46e5; }
.q-stem { font-size: 16px; font-weight: 600; line-height: 1.65; color: var(--text-primary); max-width: 760px; }

.opts { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 18px; max-width: 760px; }
.opt {
  display: flex; align-items: flex-start; gap: 10px; border: 1.5px solid var(--border-color);
  border-radius: 11px; padding: 12px 14px; background: var(--bg-card); font-size: 13px;
  line-height: 1.55; transition: all .16s; cursor: pointer; color: var(--text-primary);
}
.opt:hover { border-color: #cfd3ee; }
.opt .oi {
  width: 20px; height: 20px; border-radius: 50%; border: 1.5px solid var(--border-color);
  display: grid; place-items: center; font-size: 10.5px; font-weight: 700; flex: none; margin-top: 1px;
  color: var(--text-muted);
}
.opt.sel, .opt.selected { border-color: #6366f1; background: rgba(99, 102, 241, .08); }
.opt.selected .oi { background: #6366f1; border-color: #6366f1; color: #fff; }
.opt.ok { border-color: #6ee7b7; background: rgba(16, 185, 129, .1); }
.opt.ok .oi { background: #10b981; border-color: #10b981; color: #fff; }
.opt.bad { border-color: #fca5a5; background: rgba(239, 68, 68, .08); }
.opt.bad .oi { background: #ef4444; border-color: #ef4444; color: #fff; }
.opt.lock { cursor: default; }
.q-no-options { padding: 14px 16px; border: 1px dashed var(--border-color); border-radius: 10px; font-size: 13px; color: var(--text-muted); grid-column: 1 / -1; }

.fb { display: flex; align-items: center; gap: 7px; border-radius: 10px; padding: 10px 12px; font-size: 12.5px; font-weight: 650; margin-top: 18px; max-width: 760px; flex-wrap: wrap; }
.fb.ok { background: rgba(16, 185, 129, .1); color: #047857; }
.fb.bad { background: rgba(239, 68, 68, .08); color: #b91c1c; }
.fb.info { background: var(--bg-tertiary); color: var(--text-muted); }
.fb-oj { font-weight: 500; }
.answer-line { margin-top: 10px; font-size: 12.5px; color: var(--text-primary); max-width: 760px; }
.analysis {
  margin-top: 10px; background: var(--bg-tertiary); border: 1px dashed var(--border-color);
  border-radius: 11px; padding: 13px 15px; font-size: 12.5px; line-height: 1.75;
  color: var(--text-muted); max-width: 760px;
}
.analysis b { color: #4f46e5; font-size: 11px; display: block; margin-bottom: 4px; letter-spacing: .06em; }
.q-actions { display: flex; align-items: center; gap: 10px; margin-top: 18px; }
.q-text { margin-top: 16px; max-width: 760px; }

.palette { display: grid; grid-template-columns: repeat(6, 1fr); gap: 6px; }
.jp-no {
  width: 100%; aspect-ratio: 1; border-radius: 6px; background: var(--bg-tertiary); color: var(--text-muted);
  font-size: 11px; font-weight: 700; display: grid; place-items: center; cursor: pointer;
}
.jp-no.ok { background: rgba(16, 185, 129, .14); color: #059669; }
.jp-no.bad { background: rgba(239, 68, 68, .12); color: #dc2626; }
.jp-no.done { background: rgba(99, 102, 241, .12); color: #4f46e5; }
.jp-no.now { background: #6366f1; color: #fff; }
.legend-row { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 12px; font-size: 10.5px; color: var(--text-muted); }
.legend-row i { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 4px; background: var(--bg-tertiary); vertical-align: 1px; }
.legend-row i.ok { background: #10b981; }
.legend-row i.bad { background: #ef4444; }
.legend-row i.now { background: #6366f1; }

/* 结果页 */
.result-wrap { display: flex; flex-direction: column; gap: 16px; }
.result-card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 18px; padding: 24px; }
.result-top { display: flex; align-items: center; gap: 26px; padding-bottom: 18px; border-bottom: 1px solid var(--border-color); }
.score { font-size: 46px; font-weight: 850; letter-spacing: -.03em; color: #4f46e5; line-height: 1.05; }
.score span { font-size: 17px; color: var(--text-muted); font-weight: 700; margin-left: 2px; }
.rt-meta { flex: 1; }
.res-stats { display: flex; gap: 10px; margin-top: 12px; }
.res-stat { flex: 1; background: var(--bg-tertiary); border-radius: 11px; padding: 10px 12px; }
.res-stat b { display: block; font-size: 15px; font-weight: 800; color: var(--text-primary); }
.res-stat span { font-size: 10.5px; color: var(--text-muted); }
.res-list { margin-top: 14px; }
.res-item { display: flex; align-items: center; gap: 10px; padding: 8px 0; font-size: 12.5px; border-bottom: 1px solid var(--border-color); }
.res-item:last-child { border-bottom: none; }
.res-item .st { width: 20px; height: 20px; border-radius: 50%; display: grid; place-items: center; flex: none; font-size: 10px; color: #fff; }
.res-item .st.ok { background: #10b981; }
.res-item .st.bad { background: #ef4444; }
.res-item .st.skip { background: var(--border-color); color: var(--text-muted); }
.res-item p { flex: 1; min-width: 0; margin: 0; color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.res-note { margin-top: 14px; background: rgba(99, 102, 241, .08); border-radius: 10px; padding: 12px 14px; font-size: 12px; line-height: 1.65; color: #4338ca; }
.res-actions { display: flex; gap: 9px; margin-top: 16px; flex-wrap: wrap; }

.result-detail { display: flex; flex-direction: column; gap: 10px; }
.detail-card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 12px; padding: 16px 18px; }
.res-header { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.q-no { display: inline-grid; place-items: center; width: 22px; height: 22px; border-radius: 6px; background: var(--bg-tertiary); font-size: 10.5px; font-weight: 700; color: var(--text-primary); }
.res-q { font-size: 13.5px; line-height: 1.6; color: var(--text-primary); margin-bottom: 8px; }
.res-row { font-size: 12.5px; color: var(--text-muted); margin-bottom: 4px; }
.res-row.correct { color: var(--text-primary); }

@media (max-width: 1060px) {
  .drill-wrap { grid-template-columns: minmax(0, 1fr); }
  .rail { position: static; flex-direction: row; flex-wrap: wrap; }
  .rail > * { flex: 1 1 260px; }
  .opts { grid-template-columns: 1fr; }
}
</style>
