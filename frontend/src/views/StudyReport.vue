<template>
  <div class="study-report">
    <header class="page-head">
      <div>
        <p class="crumb">沉淀 / 学习报告</p>
        <h1 class="page-title">学习报告 · 周报</h1>
        <p class="page-subtitle">
          近 7 天 · {{ rangeLabel }} · 只回答三件事：推进了什么、卡在哪、复习做完没
        </p>
      </div>
      <div class="head-actions">
        <el-button @click="copyPublic">生成公开报告</el-button>
      </div>
    </header>

    <!-- 四个指标 -->
    <div class="stat-strip">
      <div class="stat-card indigo"><b>{{ overview.mastered_nodes ?? 0 }}</b><span>掌握节点</span></div>
      <div class="stat-card"><b>{{ accuracy }}</b><span>平均正确率</span></div>
      <div class="stat-card ok"><b>{{ reviewRate }}</b><span>复习执行率</span></div>
      <div class="stat-card"><b>{{ pathProgress }}%</b><span>路径完成度</span></div>
    </div>

    <div class="split">
      <div class="stack">
        <!-- 这周的主线 -->
        <section class="card">
          <div class="card-head">
            <h3>这周的主线</h3>
            <span class="tag doing">{{ mainPath?.title || '还没有在读路径' }}</span>
          </div>
          <div class="card-pad">
            <p class="sub">{{ mainStory }}</p>
            <div class="bar" style="margin-top: 12px"><i :style="{ width: pathProgress + '%' }"></i></div>
            <div class="bar-foot">
              <span>路径完成 {{ pathProgress }}%（{{ completedNodes }} / {{ totalNodes }} 个节点）</span>
              <span class="up">{{ masteredDelta }}</span>
            </div>
            <div class="res-note">{{ nextWeekSummary }}</div>
          </div>
        </section>

        <!-- 每日练习量 -->
        <section class="card">
          <div class="card-head">
            <h3>每日练习量</h3>
            <span class="mut">近 7 天 · 共 {{ overview.total_questions || 0 }} 题</span>
          </div>
          <div class="card-pad">
            <div class="report-line">
              <div v-for="d in dailyBars" :key="d.day" class="rl-col">
                <div class="rl-bar"><i :style="{ height: d.h + '%' }"></i></div>
                <span>{{ d.label }}</span>
              </div>
            </div>
          </div>
        </section>

        <!-- 练习明细（第二屏） -->
        <section class="card">
          <div class="card-head">
            <h3>练习明细</h3>
            <span class="mut">{{ dailyLogs.length }} 条</span>
          </div>
          <div class="card-pad">
            <el-empty v-if="!loading && dailyLogs.length === 0" description="这周还没有练习记录" :image-size="56" />
            <table v-else class="log-table">
              <thead>
                <tr><th>时间</th><th>类型</th><th>题数</th><th>答对</th><th>正确率</th><th>用时</th></tr>
              </thead>
              <tbody>
                <tr v-for="l in dailyLogs" :key="l.id">
                  <td>{{ l.studied_at }}</td>
                  <td>{{ logTypeLabel(l.log_type) }}</td>
                  <td>{{ l.total_questions }}</td>
                  <td>{{ l.correct_count }}</td>
                  <td>{{ l.total_questions ? (l.correct_count / l.total_questions * 100).toFixed(0) + '%' : '-' }}</td>
                  <td>{{ formatTime(l.time_spent_sec) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <aside class="rail">
        <section class="card">
          <div class="card-head"><h3>下周做什么</h3></div>
          <div class="card-pad">
            <div class="checklist">
              <div v-for="(a, i) in nextActions" :key="i" class="cl-row" @click="a.go && a.go()">
                <span class="cl-dot">{{ i + 1 }}</span>
                <span>{{ a.label }}</span><em>{{ a.min }}</em>
              </div>
            </div>
            <el-button type="primary" class="wide" style="margin-top: 10px" @click="continueLearning">从这里继续</el-button>
          </div>
        </section>

        <section class="card">
          <div class="card-head"><h3>口径说明</h3></div>
          <div class="card-pad">
            <p class="sub">
              掌握节点 = 掌握度 ≥ 80 的知识点数；平均正确率 = 本周判对题数 ÷ 判题总数；
              复习执行率 = 已按时消化的复习卡 ÷ 复习卡总数；路径完成度按节点掌握数加权。
            </p>
          </div>
        </section>
      </aside>
    </div>

    <AIChatDialog :context="aiContext" :suggestions="aiSuggestions" />
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import request from '../utils/request'
import { ElMessage } from 'element-plus'
import AIChatDialog from '../components/AIChatDialog.vue'

const route = useRoute()
const router = useRouter()
const reportUid = route.params.uid ? String(route.params.uid) : null

const overview = ref({
  period_days: 7, total_questions: 0, correct_count: 0, score_ratio: 0,
  total_time_sec: 0, sessions_count: 0, wrong_total: 0, wrong_unmastered: 0,
  wrong_mastered: 0, active_plans: 0, mastered_nodes: 0,
  review_total: 0, review_due: 0, review_exec_rate: 0, daily: {},
})
const dailyLogs = ref([])
const enrollments = ref([])
const loading = ref(false)

const mainPath = computed(() => {
  const active = enrollments.value.filter(e => e.my_enrollment?.status === 'active')
  return active[0] || enrollments.value[0] || null
})
const completedNodes = computed(() => mainPath.value?.my_enrollment?.completed_count || 0)
const totalNodes = computed(() => mainPath.value?.my_enrollment?.total_count || 0)
const pathProgress = computed(() => totalNodes.value
  ? Math.round(completedNodes.value / totalNodes.value * 100) : 0)
const accuracy = computed(() => overview.value.total_questions
  ? Math.round((overview.value.score_ratio || 0) * 100) + '%' : '—')
const reviewRate = computed(() => overview.value.review_total
  ? Math.round((overview.value.review_exec_rate || 0) * 100) + '%' : '—')
const masteredDelta = computed(() => `掌握节点 ${overview.value.mastered_nodes ?? 0} 个`)

const rangeLabel = computed(() => {
  const end = new Date()
  const start = new Date(); start.setDate(end.getDate() - 6)
  const f = (d) => `${d.getMonth() + 1}月${d.getDate()}日`
  return `${f(start)} – ${f(end)}`
})

const mainStory = computed(() => {
  if (!mainPath.value) return '这周还没有进入任何学习路径：先去路径与图谱选一条，再按节点推进。'
  const p = mainPath.value
  const doing = (p.nodes_count || 0) - completedNodes.value
  return `路径「${p.title}」推进到 ${completedNodes.value} / ${totalNodes.value} 个节点，还有 ${Math.max(0, doing)} 个待学；` +
    (overview.value.wrong_unmastered
      ? `卡点在 ${overview.value.wrong_unmastered} 道未掌握的错题上，已进入复习队列。`
      : '没有积压的错题，节奏正常。')
})

const nextActions = computed(() => {
  const list = []
  if (overview.value.review_due) {
    list.push({ label: `清掉 ${overview.value.review_due} 张到期复习`, min: '约 5 分钟', go: () => router.push('/learning/wrong?review=1') })
  }
  if (mainPath.value) {
    list.push({ label: `推进「${mainPath.value.title}」下一个节点`, min: '约 30 分钟', go: () => router.push('/learning/paths') })
  } else {
    list.push({ label: '选一条学习路径并开始第一个节点', min: '约 10 分钟', go: () => router.push('/learning/paths') })
  }
  list.push({ label: '做一组 6 题练习，保持正确率', min: '约 20 分钟', go: () => router.push('/learning/practice') })
  return list.slice(0, 3)
})
const nextWeekSummary = computed(() => {
  const first = nextActions.value[0]
  const second = nextActions.value[1]
  return `下周建议：先${first ? first.label : '清掉到期复习'}，再${second ? second.label : '推进一个节点'}；练习量维持每天一组即可，不必加量。`
})

const dailyBars = computed(() => {
  const d = overview.value.daily || {}
  const days = []
  const end = new Date()
  let max = 1
  for (let i = 6; i >= 0; i--) {
    const dt = new Date(end); dt.setDate(end.getDate() - i)
    const key = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`
    const v = d[key]?.total || 0
    if (v > max) max = v
    days.push({ day: key, label: key.slice(5), total: v })
  }
  return days.map(x => ({ ...x, h: x.total ? Math.max(8, Math.round(x.total / max * 100)) : 0 }))
})

const aiContext = computed(() => {
  const o = overview.value
  const rate = o.total_questions ? (o.correct_count / o.total_questions * 100).toFixed(1) : null
  return `学生在「学习报告」页查看近 ${o.period_days} 天学情：练习/考试共 ${o.total_questions} 题` +
    (rate ? `，正确率 ${rate}%` : '') + `，掌握节点 ${o.mastered_nodes ?? 0} 个，复习执行率 ${Math.round((o.review_exec_rate || 0) * 100)}%，` +
    `当前路径完成度 ${pathProgress.value}%，未掌握错题 ${o.wrong_unmastered} 道。希望 AI 解读这份周报并给出下周安排建议。`
})
const aiSuggestions = ['帮我解读这周的周报', '下阶段我应该重点提升什么？', '帮我制定下周的学习安排']

const logTypeLabel = (t) => ({ exam: '考试', competition: '竞赛', practice: '练习' }[t] || t)
function formatTime(sec) {
  if (!sec) return '-'
  const h = Math.floor(sec / 3600)
  const m = Math.floor((sec % 3600) / 60)
  return h ? `${h}h ${m}m` : `${m}m`
}
function copyPublic() {
  ElMessage.success('公开报告入口：学习报告页右上「生成公开报告」（他人可见范围由账号设置控制）')
}
function continueLearning() {
  router.push('/learning/today')
}

async function load() {
  loading.value = true
  try {
    const base = reportUid ? `/api/learning/report/${reportUid}` : '/api/learning/report'
    const [ovRes, logsRes] = await Promise.allSettled([
      request.get(`${base}/overview?days=7`),
      request.get(`${base}/daily?days=7`),
    ])
    if (ovRes.status === 'fulfilled') overview.value = { ...overview.value, ...(ovRes.value.data || {}) }
    else console.warn('[学习报告] overview 加载失败', ovRes.reason)
    if (logsRes.status === 'fulfilled') dailyLogs.value = logsRes.value.data || []
    else console.warn('[学习报告] daily 加载失败', logsRes.reason)
  } catch (e) {}
  if (!reportUid) {
    try {
      const res = await request.get('/api/learning/paths/enrollments/mine')
      enrollments.value = res.data || []
    } catch (e) { enrollments.value = [] }
  }
  loading.value = false
}

onMounted(load)
</script>

<style scoped>
.study-report { padding: 20px 0 40px; max-width: 1160px; }

.page-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; padding: 4px 0 18px; flex-wrap: wrap; }
.crumb { font-size: 12px; color: var(--text-muted); margin: 0 0 3px; }
.page-title { font-size: 23px; font-weight: 800; margin: 0; color: var(--text-primary); }
.page-subtitle { font-size: 12.5px; color: var(--text-muted); margin: 4px 0 0; }
.head-actions { display: flex; gap: 9px; padding-top: 8px; }

.stat-strip { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-bottom: 16px; }
.stat-card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 13px; padding: 13px 15px; }
.stat-card b { display: block; font-size: 22px; font-weight: 820; color: var(--text-primary); line-height: 1.25; }
.stat-card span { font-size: 11.5px; color: var(--text-muted); }
.stat-card.indigo b { color: #4f46e5; }
.stat-card.ok b { color: #10b981; }

.split { display: grid; grid-template-columns: minmax(0, 1fr) 336px; gap: 20px; align-items: start; }
.stack { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.rail { display: flex; flex-direction: column; gap: 16px; position: sticky; top: 24px; }

.card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 16px; }
.card-head { display: flex; align-items: center; justify-content: space-between; padding: 14px 18px; border-bottom: 1px solid var(--border-color); }
.card-head h3 { font-size: 14px; font-weight: 750; margin: 0; color: var(--text-primary); }
.card-pad { padding: 16px 18px; }
.sub { color: var(--text-muted); font-size: 12.5px; line-height: 1.65; margin: 0; }
.mut { color: var(--text-muted); font-size: 11.5px; }
.wide { width: 100%; }
.up { color: #059669; font-weight: 700; }
.tag { font-size: 10.5px; font-weight: 650; padding: 2px 7px; border-radius: 5px; background: var(--bg-tertiary); color: var(--text-muted); }
.tag.doing { background: rgba(99, 102, 241, .12); color: #4f46e5; }
.bar { height: 6px; background: var(--bg-tertiary); border-radius: 99px; overflow: hidden; }
.bar > i { display: block; height: 100%; background: linear-gradient(90deg, #6366f1, #8b5cf6); }
.bar-foot { display: flex; justify-content: space-between; margin-top: 6px; font-size: 11.5px; color: var(--text-muted); }
.res-note { margin-top: 14px; background: rgba(99, 102, 241, .08); border-radius: 10px; padding: 12px 14px; font-size: 12px; line-height: 1.65; color: #4338ca; }

.report-line { display: flex; align-items: flex-end; gap: 8px; height: 150px; padding: 4px 4px 0; }
.rl-col { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 6px; height: 100%; }
.rl-bar { flex: 1; width: 100%; max-width: 38px; display: flex; align-items: flex-end; }
.rl-bar i { display: block; width: 100%; border-radius: 6px 6px 2px 2px; background: linear-gradient(180deg, #818cf8, #6366f1); min-height: 4px; }
.rl-col span { font-size: 10px; color: var(--text-muted); }

.log-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.log-table th, .log-table td { text-align: left; padding: 9px 12px; border-bottom: 1px solid var(--border-color); }
.log-table th { color: var(--text-muted); font-weight: 500; font-size: 11px; }
.log-table td { color: var(--text-primary); }

.checklist { display: flex; flex-direction: column; gap: 2px; }
.cl-row { display: flex; align-items: center; gap: 9px; padding: 8px 4px; font-size: 12.5px; color: var(--text-primary); cursor: pointer; border-radius: 8px; }
.cl-row:hover { background: var(--bg-tertiary); }
.cl-dot {
  width: 18px; height: 18px; border-radius: 50%; border: 1.5px solid var(--border-color);
  display: grid; place-items: center; font-size: 9px; color: var(--text-muted); flex: none;
}
.cl-row span:nth-child(2) { flex: 1; min-width: 0; }
.cl-row em { font-style: normal; font-size: 10.5px; color: var(--text-muted); white-space: nowrap; }

@media (max-width: 1180px) { .split { grid-template-columns: minmax(0, 1fr) 300px; } }
@media (max-width: 1060px) {
  .split { grid-template-columns: minmax(0, 1fr); }
  .rail { position: static; flex-direction: row; flex-wrap: wrap; }
  .rail > * { flex: 1 1 300px; }
  .stat-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
