<template>
  <div class="today-study">
    <header class="page-head">
      <div>
        <p class="crumb">{{ data.date }}<span v-if="weekday"> · {{ weekday }}</span></p>
        <h1 class="page-title">今日学习</h1>
        <p class="page-subtitle">每天一小步：翻卡 → 练习 → 复习，闭环一大步</p>
      </div>
      <div class="head-actions">
        <div class="streak-badge" :class="{ hot: data.streak_days >= 7 }">
          <span class="flame">🔥</span>
          <span>连续 <b>{{ data.streak_days }}</b> 天</span>
        </div>
        <el-button @click="focusDrawer = !focusDrawer">
          <el-icon><Timer /></el-icon>&nbsp;{{ focusDrawer ? '收起专注' : '开始专注' }}
        </el-button>
      </div>
    </header>

    <div class="split">
      <!-- ══════ 左主区：今日卡 → 继续学习 → 本周主线 ══════ -->
      <div class="stack">
        <section class="hero">
          <div class="hero-left">
            <span class="hero-kicker">今日学习卡</span>
            <h2 v-if="continueNode">
              {{ continueNode.title }}
              <br><span>{{ continueNode.order_num ? `第 ${continueNode.order_num} / ${nodes.length} 步` : '今日第一步' }}</span>
            </h2>
            <h2 v-else>今天还没有安排<br><span>去路径里挑一个节点开始</span></h2>
            <p class="hero-meta">
              <template v-if="continueNode">
                预计 {{ continueNode.estimated_minutes || 30 }} 分钟 · 还剩 {{ remainingThings }} 件小事
              </template>
              <template v-else>选定一条路径后，这里会直接给出今天该学什么</template>
            </p>
            <div class="hero-progress">
              <div class="bar"><i :style="{ width: todayProgress + '%' }"></i></div>
              <span>今日 {{ todayDone }} / {{ todayTotal }} · {{ todayProgress }}%</span>
            </div>
            <div class="hero-actions">
              <el-button v-if="continueNode" class="btn-white" @click="openNode(continueNode)">
                继续今日学习<el-icon><ArrowRight /></el-icon>
              </el-button>
              <el-button v-else class="btn-white" @click="$router.push('/learning/paths')">去选路径</el-button>
              <el-button class="btn-ghost" @click="$router.push('/learning/paths')">看路径</el-button>
            </div>
          </div>
          <div class="hero-right">
            <p class="hr-title">今天的三件小事</p>
            <div v-for="(t, i) in threeThings" :key="i" class="hr-row" :class="{ done: t.done }">
              <span class="hr-dot">{{ t.done ? '✓' : i + 1 }}</span>
              <span class="hr-label">{{ t.label }}</span>
              <span class="hr-min">{{ t.done ? '已完成' : t.min }}</span>
            </div>
          </div>
        </section>

        <section v-if="continueNode" class="card cont-card" @click="openNode(continueNode)">
          <div class="cont-ring" :style="ringStyle(continueMastery)">
            <i>{{ Math.round(continueMastery) }}%</i>
          </div>
          <div class="cont-main">
            <div class="ct-top">
              <span class="mini-tag">继续学习</span>
              <span class="mut">{{ dateLabel }}</span>
            </div>
            <h3>{{ continueNode.title }}</h3>
            <p class="sub">
              路径「{{ pathDetail?.title || '—' }}」· 第 {{ continueNode.order_num }} 站
              <template v-if="continueNode.material_count"> · 已有 {{ continueNode.material_count }} 份资料</template>
            </p>
            <div class="bar"><i :style="{ width: continueMastery + '%' }"></i></div>
          </div>
          <div class="cont-side">
            <div class="mut">节点掌握度</div>
            <b>{{ Math.round(continueMastery) }}%</b>
            <div class="go">继续 →</div>
          </div>
        </section>

        <section class="card">
          <div class="card-head">
            <div>
              <h3>本周主线 · {{ pathDetail?.title || '还没有在读路径' }}</h3>
              <p class="sub">一条内容，两种走法：路径看顺序，图谱看关联</p>
            </div>
            <div class="seg">
              <button :class="{ on: homeView === 'path' }" @click="homeView = 'path'">路径视图</button>
              <button :class="{ on: homeView === 'graph' }" @click="homeView = 'graph'; ensureGraph()">图谱视图</button>
            </div>
          </div>
          <div v-if="homeView === 'path'" class="card-pad">
            <div v-if="nodes.length" class="mini-flow">
              <div v-for="n in nodes" :key="n.id" class="mf-step" :class="nodeStateClass(n)" @click="openNode(n)">
                <div class="mf-dot">{{ n.progress_status === 'mastered' ? '✓' : n.order_num }}</div>
                <div class="mf-name">{{ n.title }}</div>
                <div class="mf-state">{{ nodeStateText(n) }}</div>
                <div class="mf-bar"><i :style="{ width: Math.round(n.mastery_shown || 0) + '%' }"></i></div>
                <div class="mf-sub">
                  <span v-if="n.material_count">资料 {{ n.material_count }}</span>
                  <span v-else>{{ n.estimated_minutes || 30 }}′</span>
                </div>
              </div>
            </div>
            <el-empty v-else :image-size="56" description="还没有在读路径，先去选一条">
              <el-button size="small" type="primary" plain @click="$router.push('/learning/paths')">去路径页</el-button>
            </el-empty>
            <p class="hint">路径回答「先学什么」，图谱回答「和什么有关」；点任意节点都进入同一个节点页。</p>
            <div v-if="nodes.length" class="main-foot">
              <div class="mf-stat"><b>{{ nodes.length }}</b><span>节点</span></div>
              <div class="mf-stat"><b>{{ pathStats.mastered }}</b><span>已掌握</span></div>
              <div class="mf-stat"><b>{{ pathStats.doing }}</b><span>学习中</span></div>
              <div class="mf-stat"><b>{{ pathStats.progress }}%</b><span>完成度</span></div>
              <el-button v-if="continueNode" size="small" type="primary" plain @click="openNode(continueNode)">
                进入节点 →
              </el-button>
            </div>
          </div>
          <div v-else class="card-pad graph-pad">
            <KnowledgeGraph
              v-if="graphReady && graph.nodes.length"
              :nodes="graph.nodes" :edges="graph.edges" :mastery="true" height="300px"
              @node-tap="onGraphTap"
            />
            <el-empty v-else :image-size="56" :description="graphLoading ? '图谱加载中…' : '这条路径还没有知识点关系，先按路径顺序学'">
              <el-button size="small" plain @click="$router.push('/learning/paths')">去路径页</el-button>
            </el-empty>
            <p class="hint">同一份知识点，两种视图共享掌握度与练习；切换只换看法，不换内容。</p>
          </div>
        </section>

        <!-- 专注 / 打卡 / 心情：不在首屏并列，点「开始专注」展开 -->
        <section v-if="focusDrawer" class="card">
          <div class="card-head">
            <h3>专注与今日状态</h3>
            <span class="mut">今日已专注 {{ Math.floor(focus.todaySec / 60) }} 分钟</span>
          </div>
          <div class="card-pad">
            <div class="week-strip">
              <div v-for="d in weekCells" :key="d.date" class="day-cell" :class="{ checked: d.checked, today: d.isToday }">
                <span class="day-week">{{ d.weekLabel }}</span>
                <span class="day-mark">{{ d.checked ? '✓' : '·' }}</span>
                <span class="day-min">{{ d.checked ? (d.info.minutes || 0) + '分' : '' }}</span>
              </div>
            </div>

            <div class="focus-row">
              <template v-if="!focus.running">
                <el-radio-group v-model="focus.mode" size="small">
                  <el-radio-button value="pomodoro">番茄钟</el-radio-button>
                  <el-radio-button value="stopwatch">正计时</el-radio-button>
                </el-radio-group>
                <span v-for="m in (focus.mode === 'pomodoro' ? [15, 25, 45, 60] : [60])"
                      :key="m" :class="['plan-chip', { on: focus.plannedMin === m }]"
                      @click="focus.plannedMin = m">{{ m }} 分钟</span>
                <el-input v-model="focus.topic" size="small" placeholder="专注主题（可选）" maxlength="200" clearable style="width: 200px" />
                <el-button type="primary" size="small" @click="startFocus">开始专注</el-button>
              </template>
              <template v-else>
                <span class="focus-clock">{{ fmtClock(focus.mode === 'pomodoro' ? focus.remain : focus.elapsed) }}</span>
                <span class="mut">{{ focus.topic || '专注学习中' }}</span>
                <el-button type="success" size="small" @click="finishFocus(false)">完成</el-button>
                <el-button type="danger" plain size="small" @click="finishFocus(true)">放弃</el-button>
              </template>
              <el-button size="small" text type="primary" @click="focus.showStats = !focus.showStats">近 14 天 →</el-button>
            </div>
            <div v-if="focus.showStats" class="focus-stats">
              <div v-for="d in focus.stats" :key="d.day" class="fs-cell" :title="`${d.day}：${d.minutes} 分钟`">
                <div class="fs-bar" :style="{ height: statBarH(d) + 'px' }"></div>
                <span class="fs-day">{{ d.day.slice(8) }}</span>
              </div>
              <div v-if="!focus.stats.length" class="fs-empty">暂无专注记录，开始第一个番茄吧</div>
            </div>

            <div class="mood-row">
              <span v-for="m in MOODS" :key="m.key" class="mood-chip" :class="{ on: feel.mood === m.key }"
                    @click="feel.mood = feel.mood === m.key ? '' : m.key">
                <span class="mood-emoji">{{ m.emoji }}</span>
                <span class="mood-label">{{ m.label }}</span>
              </span>
              <el-input v-model="feel.content" size="small" maxlength="300" placeholder="一句话记录今天的学习状态（可选）" />
              <el-button size="small" type="primary" plain :loading="feel.saving"
                         :disabled="!feel.mood && !feel.content.trim()" @click="saveFeel">记录</el-button>
            </div>
          </div>
        </section>
      </div>

      <!-- ══════ 右 rail：到期复习 / 今日安排 / 本周概览 ══════ -->
      <!-- 三张卡都按「有内容就给内容、没内容就给动作」写：不允许只留一句提示或空白 -->
      <aside class="rail">
        <!-- 到期复习：直接列出待复习题目本身（题干 + 第几轮 + 来源），空则给两个可点动作与排队数 -->
        <section class="card">
          <div class="card-head">
            <h3>到期复习</h3>
            <span class="tag" :class="data.due_review_count ? 'due' : 'ok'">
              {{ data.due_review_count ? `今天 ${data.due_review_count} 张` : '今天已清空' }}
            </span>
          </div>
          <div class="card-pad tight">
            <div v-if="dueList.length" class="due-list">
              <div v-for="(r, i) in dueList" :key="r.review_id" class="due-row" @click="goReview">
                <span class="due-idx">{{ i + 1 }}</span>
                <p class="due-text">{{ clip(r.question?.content, 22) }}</p>
                <span class="due-stage" :title="`第 ${(r.repetitions || 0) + 1} 轮 · ${r.source_type === 'wrong' ? '错题' : '防遗忘'}`">
                  D+{{ r.interval_days || 1 }}
                </span>
              </div>
            </div>

            <div v-else class="due-empty">
              <div class="de-row">
                <span class="de-ico">✓</span>
                <div>
                  <b>今天的卡都复习完了</b>
                  <span v-if="queueCount">牌库里还有 {{ queueCount }} 张在排队，按 D+1/3/7/15 陆续到期</span>
                  <span v-else>先做几道练习，错的题会自动排进复习</span>
                </div>
              </div>
              <div class="de-actions">
                <el-button size="small" @click="$router.push('/learning/practice')">做 6 题巩固</el-button>
                <el-button size="small" @click="$router.push('/learning/wrong')">看错题本</el-button>
              </div>
            </div>

            <el-button v-if="data.due_review_count" type="primary" class="wide" style="margin-top: 8px" @click="goReview">
              开始复习 · {{ data.due_review_count }} 张 · 约 {{ Math.max(1, Math.ceil(data.due_review_count * 1.2)) }} 分钟
            </el-button>
            <p class="hint">答对 1→3→7→15 天，答错回到明天。</p>
          </div>
        </section>

        <!-- 今日安排：一份清单同时放「自己建的任务」和「系统按状态推的行动」，每行都能直接点进去 -->
        <section class="card">
          <div class="card-head">
            <h3>今日安排</h3>
            <span class="mut">{{ todayDone }} / {{ todayTotal }} 已完成</span>
          </div>
          <div class="card-pad tight">
            <div class="todo-list">
              <div v-for="t in data.daily_tasks.slice(0, 2)" :key="t.id" class="todo-row" :class="{ done: t.status === 'done' }">
                <el-checkbox :model-value="t.status === 'done'" @change="toggleTask(t)" />
                <span class="tr-label">{{ t.title }}</span>
                <el-icon class="task-del" @click="removeTask(t)"><Delete /></el-icon>
              </div>
              <div v-for="a in nextActions" :key="a.no" class="todo-row action" :class="{ muted: a.disabled }"
                   @click="!a.disabled && a.go()">
                <span class="nr-no" :class="a.tone">{{ a.no }}</span>
                <span class="tr-label">{{ a.label }}</span>
                <span class="tr-meta">{{ a.short }}</span>
                <span class="nr-go">{{ a.disabled ? '—' : '→' }}</span>
              </div>
            </div>

            <div class="task-foot">
              <el-button size="small" text type="primary" @click="taskInputOpen = !taskInputOpen">
                {{ taskInputOpen ? '收起' : '+ 自建任务' }}
              </el-button>
              <el-button size="small" text :loading="suggestLoading" @click="openSuggest">AI 建议</el-button>
              <el-button v-if="data.todo_total" size="small" text @click="$router.push('/learning/plan')">
                计划待办 {{ data.todo_total }} →
              </el-button>
            </div>
            <el-input v-if="taskInputOpen" v-model="newTaskTitle" size="small" autofocus
                      placeholder="加一条今日任务，回车确认" maxlength="200" clearable
                      style="margin-top: 8px" @keyup.enter="addTask" />
          </div>
        </section>

        <!-- 本周概览：7 天题量柱 + 三个同源指标 + 路径完成度 -->
        <section class="card">
          <div class="card-head">
            <h3>本周概览</h3>
            <el-button size="small" text type="primary" @click="$router.push('/learning/report')">完整报告 →</el-button>
          </div>
          <div class="card-pad tight">
            <div class="chart-head">
              <span>每日练习量 · {{ weekRangeLabel }}</span>
              <span class="mut">{{ weekTotalQuestions }} 题 / {{ weekMinutes }} 分钟</span>
            </div>
            <div v-if="weekTotalQuestions" class="week-chart">
              <div v-for="d in weekChart" :key="d.day" class="wc-col" :class="{ today: d.isToday }">
                <span class="wc-val">{{ d.total || '' }}</span>
                <div class="wc-track"><i :style="{ height: d.h + '%' }"></i></div>
                <span class="wc-day">{{ d.label }}</span>
              </div>
            </div>
            <div v-else class="week-empty">
              <p class="sub">本周还没有练习记录，趋势图暂时是空的。</p>
              <el-button size="small" type="primary" plain @click="$router.push('/learning/practice')">去做一组 6 题</el-button>
            </div>

            <div class="metric-row">
              <div class="metric"><b>{{ week.masteredNodes }}</b><span>掌握节点</span></div>
              <div class="metric"><b>{{ week.accuracy }}</b><span>平均正确率</span></div>
              <div class="metric"><b>{{ week.reviewRate }}</b><span>复习执行率</span></div>
            </div>
            <div class="bar" style="margin-top: 10px"><i :style="{ width: week.pathProgress + '%' }"></i></div>
            <div class="bar-foot">
              <span>路径完成 {{ week.pathProgress }}%</span>
              <span class="up">{{ week.completedCount }} / {{ week.totalCount }} 节点</span>
            </div>
          </div>
        </section>
      </aside>
    </div>

    <!-- AI 学习建议弹窗 -->
    <el-dialog v-model="suggestVisible" title="AI 学习建议" width="520px">
      <p v-if="suggest.source === 'ai'" class="suggest-tip">以下建议由 AI 根据你当前学习状态生成，勾选后加入今日任务：</p>
      <p v-else class="suggest-tip">AI 服务暂不可用，以下为根据学习状态自动整理的建议：</p>
      <el-checkbox-group v-model="suggest.picked">
        <div v-for="(s, i) in suggest.list" :key="i" class="suggest-item">
          <el-checkbox :value="s">{{ s }}</el-checkbox>
        </div>
      </el-checkbox-group>
      <template #footer>
        <el-button @click="suggestVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!suggest.picked.length" :loading="adoptLoading" @click="adoptSuggestions">
          采纳 {{ suggest.picked.length }} 条
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Timer, ArrowRight, Delete } from '@element-plus/icons-vue'
import request from '../utils/request'
import KnowledgeGraph from '../components/KnowledgeGraph.vue'

const router = useRouter()

const data = ref({
  date: '', streak_days: 0, checked_in_today: false, today_minutes: 0,
  week_days: {}, todo_tasks: [], daily_tasks: [], due_reviews: [],
  due_review_count: 0, next_node: null, active_plans: 0, todo_total: 0,
})

const pathDetail = ref(null)      // 在读路径详情（节点流、当前节点掌握度）
const enrollments = ref([])       // 我的在读路径（本周概览的掌握节点 / 路径完成度）
const overview = ref(null)        // 近 7 天正确率与复习执行率
const graph = reactive({ nodes: [], edges: [] })
const graphLoading = ref(false)
const graphReady = ref(false)
const homeView = ref('path')
const focusDrawer = ref(false)

const nodes = computed(() => pathDetail.value?.nodes || [])
// 到期队列走 /reviews/due：today 里只给题干，这里能拿到第几轮与间隔，右侧列表才说得清「为什么今天到期」
const dueList = ref([])
const queueCount = computed(() => Math.max(0, (overview.value?.review_total || 0) - (overview.value?.review_due || 0)))

const continueNode = computed(() => {
  const target = pathDetail.value?.my_enrollment?.current_node_id || data.value.next_node?.node_id
  return nodes.value.find(n => n.id === target) || nodes.value.find(n => n.progress_status !== 'mastered') || null
})
const continueMastery = computed(() => Math.round(continueNode.value?.mastery_shown || 0))

// 主线卡的底部小结：和路径页右栏同口径（已掌握 / 学习中 / 完成度）
const pathStats = computed(() => {
  const list = nodes.value
  const mastered = list.filter(n => n.progress_status === 'mastered').length
  const doing = list.filter(n => n.progress_status === 'in_progress').length
  return { mastered, doing, progress: list.length ? Math.round(mastered / list.length * 100) : 0 }
})

const weekday = computed(() => {
  if (!data.value.date) return ''
  const d = new Date(data.value.date + 'T00:00:00')
  return ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()]
})
const dateLabel = computed(() => (data.value.date || '').slice(5).replace('-', ' / ') + ' 更新')

// 今日三件小事：概念卡 / 配套练习 / 到期复习（与右栏、报告同口径）
const threeThings = computed(() => {
  const node = continueNode.value
  const mastered = node?.progress_status === 'mastered'
  return [
    { label: node ? `翻完「${node.title}」概念卡` : '先选一个知识点', done: mastered, min: '15 分钟' },
    { label: node ? `做「${node.title}」配套练习` : '配套练习', done: false, min: '20 分钟' },
    { label: `到期复习 ${data.value.due_review_count} 张`, done: !data.value.due_review_count, min: '4 分钟' },
  ]
})
const remainingThings = computed(() => threeThings.value.filter(t => !t.done).length)

// 今日进度：优先按每日任务完成度，其次按三件小事
const todayTotal = computed(() => data.value.daily_tasks.length || threeThings.value.length)
const todayDone = computed(() => data.value.daily_tasks.length
  ? data.value.daily_tasks.filter(t => t.status === 'done').length
  : threeThings.value.filter(t => t.done).length)
const todayProgress = computed(() => todayTotal.value ? Math.round(todayDone.value / todayTotal.value * 100) : 0)

// 本周概览
// 掌握节点直接取周报同源字段（overview.mastered_nodes，按知识点掌握度算），
// 不要再用路径 completed_count 凑——同一个「掌握节点」在两页显示不同数字最容易被追问。
const week = computed(() => {
  const active = enrollments.value.filter(e => e.my_enrollment?.status === 'active')
  const totalCount = active.reduce((acc, e) => acc + (e.my_enrollment?.total_count || 0), 0)
  const completedCount = active.reduce((acc, e) => acc + (e.my_enrollment?.completed_count || 0), 0)
  return {
    masteredNodes: overview.value?.mastered_nodes ?? 0,
    completedCount,
    totalCount,
    accuracy: overview.value ? Math.round((overview.value.score_ratio || 0) * 100) + '%' : '—',
    reviewRate: overview.value ? Math.round((overview.value.review_exec_rate || 0) * 100) + '%' : '—',
    pathProgress: totalCount ? Math.round(completedCount / totalCount * 100) : 0,
  }
})
const weekRangeLabel = computed(() => {
  if (!data.value.date) return ''
  const end = new Date(data.value.date + 'T00:00:00')
  const start = new Date(end); start.setDate(end.getDate() - 6)
  const f = (d) => `${d.getMonth() + 1}月${d.getDate()}日`
  return `${f(start)} – ${f(end)}`
})

// 近 7 天题量柱：数据来自 /report/overview 的 daily（{day: {total, correct, time_sec}}），
// 没练习的日子留空柱而不是瞎补数，趋势要能看出真实的「断档」
const weekChart = computed(() => {
  const daily = overview.value?.daily || {}
  const end = new Date(data.value.date ? data.value.date + 'T00:00:00' : Date.now())
  const cells = []
  for (let i = 6; i >= 0; i--) {
    const dt = new Date(end); dt.setDate(end.getDate() - i)
    const key = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`
    cells.push({ day: key, label: key.slice(8), total: daily[key]?.total || 0, isToday: i === 0 })
  }
  const max = Math.max(1, ...cells.map(c => c.total))
  return cells.map(c => ({ ...c, h: c.total ? Math.max(10, Math.round(c.total / max * 100)) : 0 }))
})
const weekTotalQuestions = computed(() => overview.value?.total_questions || 0)
const weekMinutes = computed(() => Math.round((overview.value?.total_time_sec || 0) / 60))

// 「接下来做什么」：三条都来自真实状态，点了就直达，不在右栏放纯文案。
// 已有同名/同类的自建任务时跳过该条，避免「任务」和「建议」两行说同一件事。
const ACTION_KEY = {
  concept: /概念卡|翻完|看资料/,
  practice: /练习|刷题|做题/,
  review: /复习|到期/,
}
const nextActions = computed(() => {
  const node = continueNode.value
  const due = data.value.due_review_count || 0
  const taskTitles = (data.value.daily_tasks || []).map(t => t.title || '')
  // 概念卡这一步是节点相关的，只有任务里点名了同一个节点才算被覆盖；
  // 练习 / 复习是泛动作，任务里出现同义词就跳过，避免同一件事占两行。
  const covered = (key) => taskTitles.some(t => ACTION_KEY[key].test(t) &&
    (key !== 'concept' || (node && t.includes(node.title))))
  const list = []
  if (!covered('concept')) {
    if (node) {
      list.push({
        no: 1, tone: 'indigo',
        label: `翻完「${node.title}」概念卡`,
        short: '15′',
        meta: `约 15 分钟 · 第 ${node.order_num} 步`,
        go: () => openNode(node),
      })
    } else {
      list.push({
        no: 1, tone: 'indigo', label: '选一个知识点开始学', short: '10′',
        meta: '还没有在读节点 · 约 10 分钟', go: () => router.push('/learning/paths'),
      })
    }
  }
  if (!covered('practice')) {
    list.push({
      no: 2, tone: 'cyan', label: '做一组 6 题练习', short: '20′',
      meta: '约 20 分钟 · 交卷即判分',
      go: () => router.push('/learning/practice'),
    })
  }
  if (!covered('review')) {
    list.push(due
      ? {
        no: 3, tone: 'red', label: `清掉 ${due} 张到期复习`, short: `${Math.max(1, Math.ceil(due * 1.2))}′`,
        meta: '自评决定下次间隔',
        go: () => goReview(),
      }
      : {
        no: 3, tone: 'gray', label: '今天没有到期卡', short: '', disabled: true,
        meta: '做好练习会自动排队，明天再见', go: () => {},
      })
  }
  // 编号重新排，避免出现「1、3」这种跳号
  return list.map((a, i) => ({ ...a, no: i + 1 }))
})
const taskInputOpen = ref(false)

// ── 打卡日历条（随专注面板展开，不再占首屏）───────────────
const WEEK_CN = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']
const weekCells = computed(() => {
  const end = data.value.date ? new Date(data.value.date + 'T00:00:00') : new Date()
  const cells = []
  for (let i = 6; i >= 0; i--) {
    const d = new Date(end); d.setDate(end.getDate() - i)
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    const info = data.value.week_days[iso] || {}
    cells.push({ date: iso, weekLabel: WEEK_CN[d.getDay()], checked: !!data.value.week_days[iso], info, isToday: i === 0 })
  }
  return cells
})

async function load() {
  try {
    const res = await request.get('/api/learning/today')
    data.value = res.data
    focus.todaySec = res.data.focus_today_sec || 0
    if (res.data.running_focus && !focus.running) restoreFocus(res.data.running_focus)
    if (res.data.today_mood && !feel.mood) feel.mood = res.data.today_mood
    if (res.data.today_note && !feel.content) feel.content = res.data.today_note
    await Promise.all([loadPathContext(), loadDueQueue()])
  } catch (e) { /* 拦截器已提示 */ }
}

async function loadDueQueue() {
  try {
    const res = await request.get('/api/learning/reviews/due')
    dueList.value = (res.data.items || []).slice(0, 3)
  } catch (e) { dueList.value = [] }
}

async function loadPathContext() {
  // 在读路径：先拿全部 enrollment，再取「今日卡」对应的那条路径详情
  try {
    const res = await request.get('/api/learning/paths/enrollments/mine')
    enrollments.value = res.data || []
  } catch (e) { enrollments.value = [] }
  const active = enrollments.value.filter(e => e.my_enrollment?.status === 'active')
  const pathId = data.value.next_node?.path_id || active[0]?.id
  if (!pathId) { pathDetail.value = null; return }
  try {
    const res = await request.get(`/api/learning/paths/${pathId}`)
    pathDetail.value = res.data
  } catch (e) { pathDetail.value = null }
}

async function loadOverview() {
  try {
    const res = await request.get('/api/learning/report/overview', { params: { days: 7 } })
    overview.value = res.data
  } catch (e) { overview.value = null }
}

// ── 图谱（同一份知识点，另一种视图）─────────────────────────
async function ensureGraph() {
  if (graphReady.value || graphLoading.value) return
  const pathId = pathDetail.value?.id
  if (!pathId) return
  graphLoading.value = true
  try {
    const res = await request.get('/api/learning/knowledge-graph', { params: { path_id: pathId, mine: 1 } })
    graph.nodes = res.data.nodes || []
    graph.edges = res.data.edges || []
    graphReady.value = true
  } catch (e) { graph.nodes = []; graph.edges = [] }
  graphLoading.value = false
}

function nodeStateClass(n) {
  if (n.progress_status === 'mastered') return 'done'
  if (n.id === continueNode.value?.id) return 'doing'
  return ''
}
function nodeStateText(n) {
  if (n.progress_status === 'mastered') return '已掌握'
  if (n.id === continueNode.value?.id) return `学习中 · ${Math.round(n.mastery_shown || 0)}%`
  return n.progress_status === 'in_progress' ? '学习中' : '未开始'
}
function ringStyle(v) {
  return { background: `conic-gradient(var(--primary-500) ${v}%, var(--bg-tertiary) 0)` }
}
function openNode(n) {
  if (!n) return
  router.push({ path: `/learning/node/${n.id}`, query: { path: String(pathDetail.value?.id || '') } })
}
function onGraphTap(e) {
  const kpId = e?.id ?? e
  const node = nodes.value.find(n => n.knowledge_point_id === Number(kpId))
  if (node) openNode(node)
  else ElMessage.info('这个知识点还没有被排进当前路径')
}
function goReview() { router.push('/learning/wrong?review=1') }
function clip(text, n = 34) {
  if (!text) return '（题目已删除）'
  return text.length > n ? text.slice(0, n) + '…' : text
}

onMounted(() => { load(); loadOverview() })

// ── 专注计时 ────────────────────────────────────────────────
const focus = reactive({
  mode: 'pomodoro', plannedMin: 25, topic: '',
  running: false, id: null, elapsed: 0, remain: 0,
  todaySec: 0, showStats: false, stats: [], timer: null,
})

function fmtClock(sec) {
  sec = Math.max(0, Math.round(sec || 0))
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60
  const pad = (n) => String(n).padStart(2, '0')
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`
}
function statBarH(d) {
  const max = Math.max(1, ...focus.stats.map(x => x.minutes))
  return 6 + Math.round((d.minutes || 0) / max * 30)
}
function startTicker() {
  stopTicker()
  focus.timer = setInterval(() => {
    focus.elapsed += 1
    if (focus.mode === 'pomodoro') {
      focus.remain -= 1
      if (focus.remain <= 0) finishFocus(false, true)
    }
  }, 1000)
}
function stopTicker() {
  if (focus.timer) { clearInterval(focus.timer); focus.timer = null }
}
function restoreFocus(rf) {
  focus.running = true
  focus.id = rf.id
  focus.mode = rf.mode
  focus.plannedMin = rf.planned_min
  focus.topic = rf.topic || ''
  focus.elapsed = rf.elapsed_sec || 0
  focus.remain = Math.max(0, (rf.planned_min || 25) * 60 - (rf.elapsed_sec || 0))
  startTicker()
}
async function startFocus() {
  try {
    const res = await request.post('/api/learning/focus/sessions', {
      mode: focus.mode, planned_min: focus.plannedMin, topic: focus.topic.trim() || null,
    })
    restoreFocus({ ...res.data.session, elapsed_sec: 0 })
    focus.remain = res.data.session.planned_min * 60
  } catch (e) { /* ignore */ }
}
async function finishFocus(abandoned, autoDone = false) {
  stopTicker()
  const id = focus.id
  focus.running = false
  focus.id = null
  try {
    const res = await request.post(`/api/learning/focus/sessions/${id}/finish`, { abandoned })
    const min = res.data.checkin_minutes || 0
    if (autoDone) ElMessage.success(`番茄完成 🎉 已计入今日打卡 ${min} 分钟`)
    else if (!abandoned) ElMessage.success(min ? `已专注 ${min} 分钟，计入今日打卡` : '专注不足 1 分钟，未计入打卡')
    else ElMessage.info('已放弃本次专注')
  } catch (e) { /* ignore */ }
  await load()
}
async function loadFocusStats() {
  try {
    const res = await request.get('/api/learning/focus/stats', { params: { days: 14 } })
    focus.stats = res.data.per_day || []
  } catch (e) { /* ignore */ }
}
watch(() => focus.showStats, (v) => { if (v && !focus.stats.length) loadFocusStats() })

// ── 打卡心情与总结 ──────────────────────────────────────────
const MOODS = [
  { key: 'happy', emoji: '😄', label: '充实' },
  { key: 'calm', emoji: '🙂', label: '平静' },
  { key: 'tired', emoji: '😪', label: '疲惫' },
  { key: 'frustrated', emoji: '😣', label: '受挫' },
]
const feel = reactive({ mood: '', content: '', saving: false })

async function saveFeel() {
  feel.saving = true
  try {
    await request.post('/api/learning/checkin-feel', { mood: feel.mood || null, content: feel.content.trim() || null })
    ElMessage.success('已记录今日心情')
    data.value.today_mood = feel.mood
    data.value.today_note = feel.content.trim()
  } catch (e) { /* ignore */ }
  feel.saving = false
}

// ── 每日任务：自建 + AI 建议采纳 ────────────────────────────
const newTaskTitle = ref('')
const addingTask = ref(false)

async function addTask() {
  const title = newTaskTitle.value.trim()
  if (!title) return
  addingTask.value = true
  try {
    await request.post('/api/learning/daily-tasks', { title })
    newTaskTitle.value = ''
    await load()
  } catch (e) { /* ignore */ }
  addingTask.value = false
}
async function toggleTask(t) {
  try {
    await request.post(`/api/learning/daily-tasks/${t.id}/toggle`)
    await load()
  } catch (e) { /* ignore */ }
}
async function removeTask(t) {
  try {
    await request.delete(`/api/learning/daily-tasks/${t.id}`)
    await load()
  } catch (e) { /* ignore */ }
}

const suggestVisible = ref(false)
const suggestLoading = ref(false)
const adoptLoading = ref(false)
const suggest = reactive({ list: [], picked: [], source: 'ai', basis: '' })

async function openSuggest() {
  suggestLoading.value = true
  try {
    const res = await request.post('/api/learning/daily-tasks/ai-suggest')
    suggest.list = res.data.suggestions || []
    suggest.picked = [...suggest.list]
    suggest.source = res.data.source
    suggest.basis = res.data.basis || ''
    suggestVisible.value = true
  } catch (e) { /* ignore */ }
  suggestLoading.value = false
}
async function adoptSuggestions() {
  adoptLoading.value = true
  try {
    const res = await request.post('/api/learning/daily-tasks/batch', { items: suggest.picked })
    ElMessage.success(`已采纳 ${res.data.added} 条建议`)
    suggestVisible.value = false
    await load()
  } catch (e) { /* ignore */ }
  adoptLoading.value = false
}

</script>

<style scoped>
.today-study { padding: 20px 0 40px; max-width: 1160px; }

.page-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; padding: 4px 0 18px; }
.crumb { font-size: 12px; color: var(--text-muted); margin: 0 0 3px; }
.page-title { font-size: 23px; font-weight: 800; letter-spacing: -.015em; margin: 0; color: var(--text-primary); }
.page-subtitle { font-size: 12.5px; color: var(--text-muted); margin: 4px 0 0; }
.head-actions { display: flex; align-items: center; gap: 9px; flex: none; padding-top: 8px; }

.streak-badge {
  display: flex; align-items: center; gap: 6px; padding: 6px 12px;
  background: var(--bg-card); border: 1px solid var(--border-color);
  border-radius: 999px; font-size: 12.5px; color: var(--text-primary);
}
.streak-badge.hot { border-color: rgba(245, 158, 11, 0.5); }
.streak-badge b { color: #f59e0b; }

/* 两栏高度：右栏内容按自然高度排，左栏主线卡用真实数据（节点掌握度条 + 小结）撑住，
   不再用 align-items: stretch 硬拉——硬拉会把空白塞进某一张卡里，看起来更空 */
.split { display: grid; grid-template-columns: minmax(0, 1fr) 336px; gap: 20px; align-items: start; }
.stack { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.rail { display: flex; flex-direction: column; gap: 16px; }

.card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 16px; }
.card-head {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 14px 18px; border-bottom: 1px solid var(--border-color); flex-wrap: wrap;
}
.card-head h3 { font-size: 14px; font-weight: 750; margin: 0; color: var(--text-primary); }
.card-pad { padding: 16px 18px; }
.card-pad.tight { padding: 12px 16px 16px; }
.sub { color: var(--text-muted); font-size: 12.5px; line-height: 1.6; margin: 0; }
.mut { color: var(--text-muted); font-size: 12px; }
.hint { color: var(--text-muted); font-size: 11.5px; line-height: 1.6; margin: 10px 0 0; }
.pad { padding: 8px 0; }
.up { color: #059669; font-weight: 700; }
.bar { height: 6px; background: var(--bg-tertiary); border-radius: 99px; overflow: hidden; }
.bar > i { display: block; height: 100%; border-radius: 99px; background: linear-gradient(90deg, #6366f1, #8b5cf6); }
.wide { width: 100%; }
.soft { background: rgba(99, 102, 241, 0.08); color: #4f46e5; border-color: transparent; }

/* hero */
.hero {
  position: relative; overflow: hidden; border-radius: 20px; padding: 22px 24px; color: #fff;
  background: linear-gradient(120deg, #6366f1 0%, #7459f6 55%, #8b5cf6 100%);
  box-shadow: 0 14px 34px rgba(99, 102, 241, 0.24);
  display: grid; grid-template-columns: minmax(0, 1fr) 258px; gap: 22px;
}
.hero::after {
  content: ""; position: absolute; width: 300px; height: 300px; border-radius: 50%;
  right: -110px; top: -150px; background: radial-gradient(circle, rgba(255, 255, 255, .3), transparent 65%);
}
.hero-left { position: relative; min-width: 0; }
.hero-kicker {
  display: inline-flex; align-items: center; gap: 6px; font-size: 11px; font-weight: 700;
  letter-spacing: .1em; background: rgba(255, 255, 255, .18); padding: 4px 10px; border-radius: 999px;
}
.hero h2 { font-size: 26px; font-weight: 800; line-height: 1.28; letter-spacing: -.02em; margin: 12px 0 6px; }
.hero h2 span { font-weight: 650; font-size: 17px; color: #eae6ff; }
.hero-meta { font-size: 12.5px; color: rgba(255, 255, 255, .82); margin: 0; }
.hero-progress { display: flex; align-items: center; gap: 12px; margin-top: 16px; max-width: 420px; }
.hero-progress .bar { flex: 1; background: rgba(255, 255, 255, .24); }
.hero-progress .bar > i { background: #fff; }
.hero-progress span { font-size: 11px; color: rgba(255, 255, 255, .85); white-space: nowrap; }
.hero-actions { display: flex; gap: 9px; margin-top: 16px; }
.hero-actions .btn-white { background: #fff; color: #4f46e5; border-color: #fff; font-weight: 700; }
.hero-actions .btn-ghost { background: rgba(255, 255, 255, .14); color: #fff; border: 1px solid rgba(255, 255, 255, .4); }
.hero-right {
  position: relative; background: rgba(255, 255, 255, .13); border: 1px solid rgba(255, 255, 255, .2);
  border-radius: 14px; padding: 13px 15px; align-self: center;
}
.hr-title { font-size: 11px; font-weight: 700; letter-spacing: .08em; color: rgba(255, 255, 255, .78); margin: 0 0 8px; }
.hr-row { display: flex; align-items: center; gap: 9px; padding: 5px 0; font-size: 12.5px; }
.hr-row .hr-dot {
  width: 18px; height: 18px; border-radius: 50%; border: 1.5px solid rgba(255, 255, 255, .55);
  display: grid; place-items: center; flex: none; font-size: 9px;
}
.hr-row.done .hr-dot { background: #fff; border-color: #fff; color: #4f46e5; }
.hr-label { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hr-min { font-size: 11px; color: rgba(255, 255, 255, .72); white-space: nowrap; }

/* 继续学习 */
.cont-card { display: flex; align-items: center; gap: 18px; padding: 16px 18px; cursor: pointer; transition: border-color .2s, box-shadow .2s; }
.cont-card:hover { border-color: #c7cbf5; box-shadow: 0 10px 26px rgba(99, 102, 241, 0.12); }
.cont-ring {
  width: 54px; height: 54px; border-radius: 50%; flex: none; display: grid; place-items: center;
}
.cont-ring i {
  width: 42px; height: 42px; border-radius: 50%; background: var(--bg-card);
  display: grid; place-items: center; font-style: normal; font-size: 12px; font-weight: 800; color: var(--primary-500);
}
.cont-main { min-width: 0; flex: 1; }
.ct-top { display: flex; align-items: center; gap: 8px; }
.cont-main h3 { font-size: 15.5px; font-weight: 750; margin: 3px 0 0; color: var(--text-primary); }
.cont-main .sub { margin-top: 3px; }
.cont-main .bar { margin-top: 9px; max-width: 520px; }
.mini-tag {
  display: inline-flex; align-items: center; font-size: 10.5px; font-weight: 700;
  color: #4f46e5; background: rgba(99, 102, 241, .1); padding: 3px 7px; border-radius: 6px;
}
.cont-side { text-align: right; flex: none; padding-left: 8px; }
.cont-side b { font-size: 15px; color: var(--text-primary); }
.cont-side .go { color: #4f46e5; font-size: 12px; font-weight: 700; margin-top: 8px; }

/* seg */
.seg { display: inline-flex; background: var(--bg-tertiary); border-radius: 9px; padding: 3px; gap: 2px; }
.seg button { border: none; background: none; border-radius: 7px; padding: 6px 13px; font-size: 12.5px; font-weight: 650; color: var(--text-muted); cursor: pointer; }
.seg button.on { background: var(--bg-card); color: #4f46e5; box-shadow: 0 1px 4px rgba(27, 30, 45, .1); }

/* mini flow */
.mini-flow { display: flex; align-items: flex-start; padding: 4px 2px 0; }
.mf-step { flex: 1; position: relative; text-align: center; min-width: 0; cursor: pointer; }
.mf-step::after { content: ""; position: absolute; top: 13px; left: calc(50% + 15px); right: calc(-50% + 15px); height: 2px; background: var(--border-color); }
.mf-step:last-child::after { display: none; }
.mf-dot {
  width: 28px; height: 28px; border-radius: 50%; margin: 0 auto 6px; display: grid; place-items: center;
  font-size: 11px; font-weight: 800; background: var(--bg-card); border: 2px solid var(--border-color);
  color: var(--text-muted); position: relative; z-index: 1;
}
.mf-step.done .mf-dot { background: #10b981; border-color: #10b981; color: #fff; }
.mf-step.doing .mf-dot { background: #6366f1; border-color: #6366f1; color: #fff; box-shadow: 0 0 0 4px rgba(99, 102, 241, .13); }
.mf-name {
  font-size: 12px; font-weight: 600; color: var(--text-primary);
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden; line-height: 1.4; height: 34px; padding: 0 2px;
}
.mf-step.doing .mf-name { color: #4f46e5; font-weight: 700; }
.mf-state { font-size: 10.5px; color: var(--text-muted); margin-top: 1px; }
.mf-sub { font-size: 9.5px; color: var(--text-muted); opacity: .8; margin-top: 3px; display: flex; justify-content: center; gap: 6px; }
.mf-bar { height: 3px; border-radius: 99px; background: var(--bg-tertiary); margin: 4px auto 0; max-width: 72px; overflow: hidden; }
.mf-bar i { display: block; height: 100%; border-radius: 99px; background: #6366f1; opacity: .75; }
.mf-step.done .mf-bar i { background: #10b981; }
.main-foot {
  display: flex; align-items: center; gap: 16px; margin-top: 14px; padding-top: 12px;
  border-top: 1px dashed var(--border-color); flex-wrap: wrap;
}
.mf-stat b { display: block; font-size: 14px; font-weight: 800; color: var(--text-primary); line-height: 1.3; }
.mf-stat span { font-size: 10px; color: var(--text-muted); }
.main-foot .el-button { margin-left: auto; }
.graph-pad { padding-top: 6px; }

/* 右栏 */
.tag { font-size: 10.5px; font-weight: 650; padding: 2px 7px; border-radius: 5px; background: var(--bg-tertiary); color: var(--text-muted); white-space: nowrap; }
.tag.due { background: rgba(239, 68, 68, .1); color: #dc2626; }
.tag.ok { background: rgba(16, 185, 129, .12); color: #059669; }

/* 到期复习：单行题干 + 右侧间隔标签，一屏能看全队列 */
.due-list { display: flex; flex-direction: column; }
.due-row {
  display: flex; align-items: center; gap: 8px; padding: 7px 2px;
  border-bottom: 1px solid var(--border-color); cursor: pointer;
}
.due-row:hover { background: var(--bg-tertiary); }
.due-row:last-child { border-bottom: none; }
.due-idx {
  width: 18px; height: 18px; border-radius: 5px; background: rgba(99, 102, 241, .1); color: #4f46e5;
  font-size: 10px; font-weight: 800; display: grid; place-items: center; flex: none;
}
.due-text { flex: 1; min-width: 0; margin: 0; font-size: 12px; line-height: 1.45; color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.due-stage {
  flex: none; font-size: 10px; font-weight: 700; color: #b91c1c; background: rgba(239, 68, 68, .1);
  padding: 2px 6px; border-radius: 5px; font-variant-numeric: tabular-nums;
}
.due-empty { padding: 2px 0 4px; }
.de-row { display: flex; align-items: flex-start; gap: 9px; }
.de-ico {
  width: 26px; height: 26px; border-radius: 50%; background: rgba(16, 185, 129, .14); color: #059669;
  display: grid; place-items: center; font-size: 12px; font-weight: 800; flex: none;
}
.de-row b { display: block; font-size: 12.5px; color: var(--text-primary); }
.de-row span { display: block; font-size: 11px; color: var(--text-muted); line-height: 1.5; margin-top: 2px; }
.de-actions { display: flex; gap: 8px; margin-top: 10px; }
.de-actions .el-button { flex: 1; margin-left: 0; }

/* 今日安排：三条可执行动作 */
/* 今日安排：一份清单，任务行带勾选框，行动行带编号与箭头 */
.todo-list { display: flex; flex-direction: column; gap: 2px; }
.todo-row {
  display: flex; align-items: center; gap: 7px; padding: 5px 4px; border-radius: 8px;
  font-size: 12px; min-width: 0;
}
.todo-row.action { cursor: pointer; border: 1px solid var(--border-color); }
.todo-row.action:hover { border-color: #c7cbf5; background: rgba(99, 102, 241, .05); }
.todo-row.muted { opacity: .6; cursor: default; }
.todo-row.muted:hover { border-color: var(--border-color); background: none; }
.todo-row.done .tr-label { text-decoration: line-through; color: var(--text-muted); }
.tr-label { flex: 1; min-width: 0; color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tr-meta { flex: none; font-size: 10px; color: var(--text-muted); font-variant-numeric: tabular-nums; }
.nr-no {
  width: 18px; height: 18px; border-radius: 5px; flex: none; display: grid; place-items: center;
  font-size: 10px; font-weight: 800; color: #fff; background: #6366f1;
}
.nr-no.cyan { background: #06b6d4; }
.nr-no.red { background: #ef4444; }
.nr-no.gray { background: var(--border-color); color: var(--text-muted); }
.nr-go { color: #4f46e5; font-size: 12px; font-weight: 700; flex: none; }
.todo-row.muted .nr-go { color: var(--text-muted); }
.task-del { color: var(--text-muted); cursor: pointer; opacity: 0; }
.todo-row:hover .task-del { opacity: 1; }
.task-foot { display: flex; align-items: center; gap: 2px; margin-top: 6px; flex-wrap: wrap; }
.task-foot .el-button { margin-left: 0; padding: 2px 6px; }

/* 本周概览：7 天题量柱 */
.chart-head { display: flex; justify-content: space-between; align-items: baseline; font-size: 11px; color: var(--text-muted); }
.week-chart { display: flex; align-items: flex-end; gap: 5px; height: 84px; margin: 6px 0 10px; }
.wc-col { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 3px; height: 100%; justify-content: flex-end; }
.wc-val { font-size: 9.5px; color: var(--text-muted); height: 12px; }
.wc-track { flex: 1; width: 100%; max-width: 26px; display: flex; align-items: flex-end; }
.wc-track i {
  display: block; width: 100%; border-radius: 5px 5px 2px 2px;
  background: linear-gradient(180deg, #818cf8, #6366f1); min-height: 3px;
}
.wc-col.today .wc-track i { background: linear-gradient(180deg, #34d399, #10b981); }
.wc-col.today .wc-day { color: #059669; font-weight: 700; }
.wc-day { font-size: 9.5px; color: var(--text-muted); }
.week-empty { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; justify-content: center; padding: 8px 0 12px; }

.metric-row { display: flex; gap: 8px; }
.metric { flex: 1; background: var(--bg-tertiary); border-radius: 10px; padding: 8px 9px; }
.metric b { display: block; font-size: 16px; font-weight: 800; color: var(--text-primary); line-height: 1.3; }
.metric span { font-size: 10px; color: var(--text-muted); }
.bar-foot { display: flex; justify-content: space-between; margin-top: 6px; font-size: 11px; color: var(--text-muted); }

/* 专注面板 */
.week-strip { display: flex; gap: 8px; padding-bottom: 12px; }
.day-cell { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 3px; padding: 8px 4px; border-radius: 10px; background: var(--bg-tertiary); }
.day-cell.checked { background: rgba(16, 185, 129, .12); }
.day-cell.today { outline: 2px solid var(--primary-500); outline-offset: -2px; }
.day-week { font-size: 11px; color: var(--text-muted); }
.day-mark { font-size: 15px; font-weight: 700; color: var(--text-primary); line-height: 1.1; }
.day-cell.checked .day-mark { color: #10b981; }
.day-min { font-size: 10px; color: var(--text-muted); height: 13px; }
.focus-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.plan-chip { font-size: 12px; padding: 4px 12px; border-radius: 999px; cursor: pointer; border: 1px solid var(--border-color); color: var(--text-muted); }
.plan-chip.on { border-color: #06b6d4; color: #0891b2; background: rgba(6, 182, 212, .08); font-weight: 600; }
.focus-clock { font-size: 26px; font-weight: 700; letter-spacing: 1px; color: var(--text-primary); font-variant-numeric: tabular-nums; }
.focus-stats { display: flex; align-items: flex-end; gap: 5px; margin-top: 12px; height: 48px; }
.fs-cell { display: flex; flex-direction: column; align-items: center; gap: 2px; flex: 1; justify-content: flex-end; }
.fs-bar { width: 100%; max-width: 18px; border-radius: 3px; background: linear-gradient(180deg, #06b6d4, #3b82f6); opacity: .75; }
.fs-day { font-size: 9px; color: var(--text-muted); }
.fs-empty { font-size: 12px; color: var(--text-muted); width: 100%; text-align: center; }
.mood-row { display: flex; align-items: center; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
.mood-chip { display: flex; align-items: center; gap: 4px; padding: 5px 10px; border-radius: 999px; border: 1px solid var(--border-color); cursor: pointer; background: var(--bg-tertiary); }
.mood-chip.on { border-color: #f59e0b; background: rgba(245, 158, 11, .1); }
.mood-emoji { font-size: 14px; }
.mood-label { font-size: 11px; color: var(--text-muted); }

.suggest-tip { font-size: 13px; color: var(--text-muted); margin: 0 0 10px; }
.suggest-item { padding: 6px 4px; border-radius: 8px; }
.suggest-item:hover { background: var(--bg-tertiary); }

@media (max-width: 1180px) {
  .split { grid-template-columns: minmax(0, 1fr) 300px; }
}
@media (max-width: 1060px) {
  .split { grid-template-columns: minmax(0, 1fr); }
  .rail { flex-direction: row; flex-wrap: wrap; }
  .rail > * { flex: 1 1 300px; }
  .hero { grid-template-columns: 1fr; }
}
</style>
