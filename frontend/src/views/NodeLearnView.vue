<template>
  <div class="node-learn">
    <div v-if="loading" class="empty-tip">加载中...</div>

    <template v-else-if="node">
      <header class="page-head">
        <div>
          <p class="crumb">
            <a @click="goPath">路径与图谱</a><span class="sep">›</span>
            <span>{{ path?.title || '学习路径' }}</span><span class="sep">›</span>
            <span>第 {{ node.order_num }} 节点</span>
          </p>
          <h1 class="page-title">
            {{ node.title }}
            <span class="tag" :class="statusTagClass">{{ statusLabel(progressStatus) }}</span>
          </h1>
          <p class="page-subtitle">
            {{ node.description || '用概念卡建立直觉，再用练习验证掌握度' }}
            · 预计 {{ node.estimated_minutes || 30 }} 分钟
            · 第 {{ node.order_num }} / {{ path?.nodes_count || path?.nodes?.length || 1 }} 步
          </p>
        </div>
        <div class="head-actions">
          <el-button @click="activeTab = 'note'">
            <el-icon><EditPen /></el-icon>&nbsp;写笔记
          </el-button>
          <el-button type="primary" :loading="startingPractice" @click="startNodePractice">
            开始练习 · {{ questions.length || '本节点' }} 题
          </el-button>
        </div>
      </header>

      <div class="split">
        <div class="stack">
          <!-- 节点掌握度摘要 -->
          <section class="card node-summary">
            <div class="node-ring" :style="ringStyle">
              <i>{{ Math.round(mastery) }}<small>%</small></i>
            </div>
            <div class="node-sum-main">
              <b>节点掌握度</b>
              <p class="sub">来自练习判分与错题重做；写笔记、看资料不会改变它</p>
              <div class="node-chips">
                <span v-if="prevNode" class="chip" @click="goNode(prevNode)">前驱 · {{ prevNode.title }}</span>
                <span v-if="nextNode" class="chip" @click="goNode(nextNode)">后继 · {{ nextNode.title }}</span>
                <span v-if="node.knowledge_point_id" class="chip ghost" @click="$router.push('/learning/paths?view=graph')">
                  图谱位置 · 全图
                </span>
              </div>
            </div>
            <div class="node-sum-side">
              <div><div class="mut">资料</div><b>{{ myMaterials.length + resources.length }}</b></div>
              <div><div class="mut">练习</div><b>{{ questions.length }}</b></div>
              <div><div class="mut">错题</div><b>{{ wrongItems.length }}</b></div>
            </div>
          </section>

          <!-- 五页签 -->
          <nav class="tabs">
            <button :class="{ on: activeTab === 'concept' }" @click="activeTab = 'concept'">概念卡<span class="n">{{ conceptCards.length }}</span></button>
            <button :class="{ on: activeTab === 'material' }" @click="activeTab = 'material'">资料<span class="n">{{ myMaterials.length + resources.length }}</span></button>
            <button :class="{ on: activeTab === 'practice' }" @click="activeTab = 'practice'">练习<span class="n">{{ questions.length }}</span></button>
            <button :class="{ on: activeTab === 'wrong' }" @click="activeTab = 'wrong'">错题<span class="n">{{ wrongItems.length }}</span></button>
            <button :class="{ on: activeTab === 'note' }" @click="activeTab = 'note'">笔记</button>
          </nav>

          <!-- 概念卡 -->
          <section v-show="activeTab === 'concept'" class="panel">
            <div class="panel-head">
              <div>
                <h3>概念卡 · {{ conceptCards.length }} 张</h3>
                <p class="sub">先建立直觉，再进资料与练习；翻完算完成今天第一步</p>
              </div>
              <span class="tag">已翻 {{ readCount }} / {{ conceptCards.length }}</span>
            </div>
            <div v-if="conceptCards.length" class="concept-grid">
              <div v-for="(c, i) in conceptCards" :key="i"
                   class="flip" :class="{ flipped: flipped[i] }" @click="flip(i)">
                <div class="face front">
                  <span class="mini-tag">{{ c.kicker }}</span>
                  <h4>{{ c.title }}</h4>
                  <p>{{ c.body }}</p>
                  <span class="flip-hint">点卡片翻面看要点</span>
                </div>
                <div class="face back">
                  <span class="mini-tag">{{ c.kicker }}</span>
                  <h4>{{ c.title }}</h4>
                  <ul>
                    <li v-for="(li, k) in c.list" :key="k">{{ li }}</li>
                  </ul>
                  <span class="flip-hint">我懂了 → 记学习进度（不改掌握度）</span>
                </div>
              </div>
            </div>
            <el-empty v-else :image-size="64" description="这个知识点还没有概念卡">
              <el-button size="small" plain @click="$router.push('/learning/materials')">去资料库生成一页纸</el-button>
            </el-empty>
            <div class="concept-foot">
              <div class="cf-left">
                <span class="cf-dots">
                  <i v-for="(c, i) in conceptCards" :key="i" :class="{ on: readSet[i] }"></i>
                </span>
                <span>翻过的卡片记在本机，不参与掌握度计算</span>
              </div>
              <div class="cf-btns">
                <el-button size="small" @click="markRead">这张我懂了</el-button>
                <el-button size="small" type="primary" @click="activeTab = 'practice'">去练习</el-button>
              </div>
            </div>
          </section>

          <!-- 资料 -->
          <section v-show="activeTab === 'material'" class="panel">
            <div class="panel-head">
              <div>
                <h3>本节点资料 · {{ myMaterials.length + resources.length }} 份</h3>
                <p class="sub">我的资料与外部资源合并成一张表，用来源标签区分</p>
              </div>
              <div class="cf-btns">
                <el-button size="small" @click="$router.push('/learning/materials')">从资料库引用</el-button>
                <el-button size="small" @click="openAddResource"><el-icon><Plus /></el-icon>添加外部资源</el-button>
              </div>
            </div>
            <div class="card table-card">
              <table class="mat-table">
                <thead>
                  <tr><th style="width:42%">资料</th><th>来源</th><th>更新时间</th><th style="text-align:right">操作</th></tr>
                </thead>
                <tbody>
                  <tr v-for="m in myMaterials" :key="'m' + m.id">
                    <td>
                      <div class="mat-name">
                        <span class="mat-ico"><el-icon><Document /></el-icon></span>
                        <div><b>{{ m.title }}</b><span>{{ matKindLabel(m) }}</span></div>
                      </div>
                    </td>
                    <td><span class="tag">{{ m.source === 'ai' ? 'AI 生成' : '我手写' }}</span></td>
                    <td class="mut">{{ (m.updated_at || '').slice(0, 10) }}</td>
                    <td><div class="row-actions"><el-button size="small" @click="openMaterial(m)">打开</el-button></div></td>
                  </tr>
                  <tr v-for="r in resources" :key="'r' + r.id">
                    <td>
                      <div class="mat-name">
                        <span class="mat-ico video"><el-icon><Link /></el-icon></span>
                        <div><b>{{ r.title }}</b><span>{{ resTypeLabel(r.type) }}</span></div>
                      </div>
                    </td>
                    <td><span class="tag">{{ resTypeLabel(r.type) }}</span></td>
                    <td class="mut">—</td>
                    <td>
                      <div class="row-actions">
                        <el-button v-if="r.url && r.type === 'video'" size="small" @click="openVideo(r)">观看</el-button>
                        <el-button v-else-if="r.url" size="small" @click="openUrl(r.url)">打开</el-button>
                        <el-button size="small" type="danger" plain @click="deleteResource(r)">删除</el-button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
              <el-empty v-if="!myMaterials.length && !resources.length" :image-size="60"
                        description="这个节点还没有资料：从资料库引用，或补一条外部视频/外链" />
            </div>
            <p class="hint">资料围绕节点组织：从资料库引用进来，打开与引用次数回流到资料库，作为保留或归档的依据。</p>
          </section>

          <!-- 练习 -->
          <section v-show="activeTab === 'practice'" class="panel">
            <div class="panel-head">
              <div>
                <h3>配套练习 · {{ questions.length }} 题</h3>
                <p class="sub">交卷即判分，答错自动进错题本并排 D+1 复习</p>
              </div>
              <div class="cf-btns">
                <el-button size="small" v-if="node.knowledge_point_id" :loading="quiz.starting" @click="startQuiz">
                  节点小测
                </el-button>
                <el-button type="primary" size="small" @click="startNodePractice">开始练习</el-button>
              </div>
            </div>
            <div v-if="!node.knowledge_point_id" class="card card-pad">
              <p class="sub">本节点未关联知识点，练习将按章节筛题。</p>
            </div>
            <el-empty v-else-if="!questions.length" :image-size="64" description="该知识点暂无关联题目">
              <el-button size="small" type="warning" plain @click="openBind">给该知识点挂题</el-button>
            </el-empty>
            <div v-else class="card table-card">
              <table class="mat-table q-table">
                <thead><tr><th style="width:56px">序号</th><th>题干</th><th style="width:90px">类型</th><th style="width:96px">状态</th></tr></thead>
                <tbody>
                  <tr v-for="(q, i) in questions" :key="q.id">
                    <td><span class="q-no">{{ i + 1 }}</span></td>
                    <td class="q-stem-cell">{{ q.content }}</td>
                    <td><span class="tag">{{ typeLabel(q.type) }}</span></td>
                    <td class="mut">未作答</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="practice-cta">
              <div>
                <b>做完即时批改，不等第二天</b>
                <p class="sub">结果页给出「对错 + 解析 + 掌握度变化 + 复习安排」，错题当场进本。</p>
              </div>
              <el-button type="primary" @click="startNodePractice">开始本节点练习</el-button>
            </div>
          </section>

          <!-- 错题 -->
          <section v-show="activeTab === 'wrong'" class="panel">
            <div class="panel-head">
              <div>
                <h3>本节点错题 · {{ wrongItems.length }}</h3>
                <p class="sub">同一批数据：错题与复习页、节点页两个入口</p>
              </div>
              <el-button size="small" :disabled="!wrongItems.length" @click="redoWrong">重做本节点错题</el-button>
            </div>
            <div v-if="wrongItems.length" class="wrong-list">
              <div v-for="w in wrongItems" :key="w.id" class="wrong-card">
                <div class="wc-top">
                  <span class="tag" :class="w.is_mastered ? 'ok' : 'due'">{{ w.is_mastered ? '已掌握' : '待攻克' }}</span>
                  <span class="tag">{{ sourceLabel(w.source_type) }}</span>
                  <span class="tag">{{ typeLabel(w.question_type) }}</span>
                  <span v-if="w.kps && w.kps.length" class="tag">{{ w.kps[0].name }}</span>
                </div>
                <p class="wc-stem">{{ clip(w.question_content, 120) }}</p>
                <div class="wc-bottom">
                  <span class="mut">上次答错 {{ w.last_wrong_at || '—' }}</span>
                  <el-button size="small" type="primary" plain @click="$router.push('/learning/wrong?review=1')">去复习</el-button>
                </div>
              </div>
            </div>
            <el-empty v-else :image-size="60" description="这个节点还没有错题，继续做练习会更容易暴露薄弱点" />
            <p class="hint">错题留在节点里，而不是只堆在「错题与复习」页：复习时能看到它属于哪条路径的哪一步。</p>
          </section>

          <!-- 笔记 -->
          <section v-show="activeTab === 'note'" class="panel">
            <div class="panel-head">
              <div>
                <h3>我的笔记 · {{ node.title }}</h3>
                <p class="sub">与「学习笔记」工作台是同一篇内容（同一份知识点的总结），不再各存一份</p>
              </div>
              <span class="mut">{{ noteUpdatedAt ? '上次保存：' + noteUpdatedAt : '还没有保存过' }}</span>
            </div>
            <div v-if="node.knowledge_point_id" class="note-layout">
              <div>
                <textarea v-model="noteText" class="note-box" maxlength="5000"
                          placeholder="用自己的话总结：核心概念、易错点、记忆方法…"></textarea>
                <div class="note-actions">
                  <el-button size="small" :loading="polishing" @click="polishNote">AI 润色</el-button>
                  <el-button size="small" type="primary" :loading="savingNote" @click="saveNote">保存笔记</el-button>
                </div>
              </div>
              <div class="note-side">
                <div class="ns-block">
                  <b>关联概念卡</b>
                  <div class="chips">
                    <span v-for="(c, i) in conceptCards" :key="i" class="chip">{{ c.title }}</span>
                  </div>
                </div>
                <div class="ns-block">
                  <b>关联错题</b>
                  <div class="chips">
                    <span v-for="w in wrongItems.slice(0, 3)" :key="w.id" class="chip">{{ clip(w.question_content, 10) }}</span>
                    <span v-if="!wrongItems.length" class="mut">暂无</span>
                  </div>
                </div>
                <div class="ns-block">
                  <b>插入到笔记</b>
                  <div class="chips">
                    <button class="chip ghost" @click="insertSnippet('concept')">概念卡摘要</button>
                    <button class="chip ghost" @click="insertSnippet('wrong')">错题</button>
                    <button class="chip ghost" @click="insertSnippet('material')">资料</button>
                  </div>
                </div>
                <el-button class="wide" size="small" @click="$router.push('/learning/notes')">在笔记工作台打开</el-button>
              </div>
            </div>
            <el-empty v-else :image-size="60" description="本节点未关联知识点，笔记请到「学习笔记」工作台写" />
          </section>
        </div>

        <!-- 右挂载栏 -->
        <aside class="rail">
          <section class="card">
            <div class="card-head">
              <h3>节点进度</h3>
              <span class="tag doing">第 {{ node.order_num }} / {{ path?.nodes_count || '—' }} 步</span>
            </div>
            <div class="checklist">
              <div class="cl-row" :class="{ done: readCount >= conceptCards.length && conceptCards.length }">
                <span class="cl-dot">{{ readCount >= conceptCards.length && conceptCards.length ? '✓' : '1' }}</span>
                <span>概念卡</span><em>{{ readCount }} / {{ conceptCards.length }}</em>
              </div>
              <div class="cl-row" :class="{ done: progressStatus === 'mastered' }">
                <span class="cl-dot">{{ progressStatus === 'mastered' ? '✓' : '2' }}</span>
                <span>配套练习</span><em>{{ progressStatus === 'mastered' ? '已达成' : `${questions.length} 题可练` }}</em>
              </div>
              <div class="cl-row" :class="{ done: wrongItems.length === 0 }">
                <span class="cl-dot">{{ wrongItems.length === 0 ? '✓' : '3' }}</span>
                <span>错题</span><em>{{ wrongItems.length }} 张</em>
              </div>
              <div class="cl-row" :class="{ done: !!noteUpdatedAt }">
                <span class="cl-dot">{{ noteUpdatedAt ? '✓' : '4' }}</span>
                <span>节点笔记</span><em>{{ noteUpdatedAt ? '已保存' : '未写' }}</em>
              </div>
            </div>
            <div class="card-pad">
              <el-button type="primary" class="wide" :loading="startingPractice" @click="startNodePractice">继续 · 开始练习</el-button>
            </div>
          </section>

          <section class="card">
            <div class="card-head">
              <h3>图谱位置</h3>
              <el-button size="small" text type="primary" @click="$router.push('/learning/paths?view=graph')">全图</el-button>
            </div>
            <div class="graph-pos">
              <div v-if="prevNode" class="gp-node" @click="goNode(prevNode)">
                <span class="gp-lbl">前驱</span><b>{{ prevNode.title }}</b>
              </div>
              <div class="gp-node cur">
                <span class="gp-lbl">当前</span><b>{{ node.title }}</b>
              </div>
              <div v-if="nextNode" class="gp-node" @click="goNode(nextNode)">
                <span class="gp-lbl">后继</span><b>{{ nextNode.title }}</b>
              </div>
            </div>
            <p class="sub gp-hint">点节点切到该节点页；路径与图谱是同一份知识点。</p>
          </section>

          <section class="card">
            <div class="card-head">
              <h3>本节点错题</h3>
              <span class="tag" :class="wrongItems.length ? 'due' : ''">{{ wrongItems.length }} 张</span>
            </div>
            <div class="rail-wrong">
              <div v-for="w in wrongItems.slice(0, 2)" :key="w.id" class="rw-row">
                <p>{{ clip(w.question_content, 26) }}</p>
              </div>
              <p v-if="!wrongItems.length" class="sub">还没有错题</p>
            </div>
            <div class="card-pad">
              <el-button class="wide" size="small" @click="$router.push('/learning/wrong?review=1')">去复习</el-button>
            </div>
          </section>

          <section v-if="enrollmentId" class="card">
            <div class="card-head"><h3>节点状态</h3></div>
            <div class="card-pad">
              <el-button v-if="progressStatus !== 'mastered'" size="small" class="wide" type="success" plain
                         @click="updateProgress('mastered')">标记已掌握</el-button>
              <el-tag v-else type="success" size="large" style="width: 100%">已掌握 ✓</el-tag>
              <p class="hint">掌握度以判分为准，「标记已掌握」只改路径进度。</p>
            </div>
          </section>
        </aside>
      </div>

      <!-- 视频播放对话框 -->
      <el-dialog v-model="videoDlg" :title="currentVideo?.title || '视频资源'" width="760px" destroy-on-close>
        <video v-if="currentVideo?.url" :src="currentVideo.url" controls autoplay class="video-player"></video>
        <div v-if="currentVideo?.url" class="video-fallback">
          无法播放？<a :href="currentVideo.url" target="_blank" rel="noopener">在新窗口打开</a>
        </div>
      </el-dialog>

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
              {{ quiz.result.passed ? '🎉 通过！本节点已自动标记为已掌握' : '未达 80% 通过线，可复习后再考一次' }}
            </div>
          </div>
          <div class="qz-foot">
            <el-button @click="quiz.visible = false">关闭</el-button>
            <el-button type="primary" @click="retakeQuiz">再考一次</el-button>
          </div>
        </template>
      </el-dialog>

      <el-dialog v-model="resDlg" title="添加学习资源" width="520px">
        <el-form :model="resForm" label-width="80px">
          <el-form-item label="标题" required>
            <el-input v-model="resForm.title" maxlength="120" placeholder="资源标题" />
          </el-form-item>
          <el-form-item label="类型">
            <el-select v-model="resForm.type" style="width: 100%">
              <el-option label="文本讲解" value="text" />
              <el-option label="视频" value="video" />
              <el-option label="练习" value="exercise" />
              <el-option label="外部链接" value="external_link" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="resForm.type === 'text'" label="内容">
            <el-input v-model="resForm.content" type="textarea" :rows="5" placeholder="文本讲解内容" />
          </el-form-item>
          <el-form-item v-if="resForm.type !== 'text'" label="链接">
            <el-input v-model="resForm.url" placeholder="https://..." />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="resDlg = false">取消</el-button>
          <el-button type="primary" :loading="savingRes" @click="addResource">添加</el-button>
        </template>
      </el-dialog>
    </template>

    <el-empty v-else :description="emptyReason || '节点信息加载失败'" :image-size="90">
      <el-button type="primary" plain @click="$router.push('/learning/paths')">去路径与图谱</el-button>
      <el-button plain @click="$router.push('/learning/today')">回今日学习</el-button>
    </el-empty>

    <KpQuestionBindDialog ref="bindRef" :major-id="path?.major_id" @bound="loadQuestions" />
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Link, EditPen, Document } from '@element-plus/icons-vue'
import request from '../utils/request'
import KpQuestionBindDialog from '../components/KpQuestionBindDialog.vue'
import { difficultyLabel, typeLabel, hasOptions } from '../utils/enums'

const route = useRoute()
const router = useRouter()

const nodeId = Number(route.params.nodeId)
const pathId = ref(Number(route.query.path || 0))
const emptyReason = ref('')

const path = ref(null)
const node = ref(null)
const loading = ref(true)
const resources = ref([])
const myMaterials = ref([])
const questions = ref([])
const wrongItems = ref([])
const activeTab = ref('concept')
const resDlg = ref(false)
const savingRes = ref(false)
const resForm = ref({ title: '', type: 'text', content: '', url: '' })
const videoDlg = ref(false)
const currentVideo = ref(null)
const startingPractice = ref(false)

const enrollmentId = computed(() => path.value?.my_enrollment?.id ?? null)
const nodeIndex = computed(() => (path.value?.nodes || []).findIndex(n => n.id === nodeId))
const prevNode = computed(() => nodeIndex.value > 0 ? path.value.nodes[nodeIndex.value - 1] : null)
const nextNode = computed(() => {
  const list = path.value?.nodes || []
  return nodeIndex.value >= 0 && nodeIndex.value < list.length - 1 ? list[nodeIndex.value + 1] : null
})
const progressStatus = computed(() => (path.value?.nodes || []).find(n => n.id === nodeId)?.progress_status || null)
const mastery = computed(() => {
  const m = (path.value?.nodes || []).find(n => n.id === nodeId)?.mastery_shown
  return m == null ? 0 : m
})
const ringStyle = computed(() => ({
  background: `conic-gradient(var(--primary-500) ${Math.round(mastery.value)}%, var(--bg-tertiary) 0)`,
}))
const statusLabel = (s) => ({ not_started: '未开始', in_progress: '学习中', mastered: '已掌握', skipped: '已跳过' }[s] || '未开始')
const statusTagClass = computed(() => ({
  mastered: 'ok', in_progress: 'doing', skipped: '',
}[progressStatus.value] || ''))
const sourceLabel = (t) => ({ exam: '考试', competition: '竞赛', pk: 'PK', practice: '练习', homework: '作业' }[t] || t)
function clip(text, n = 60) {
  if (!text) return '—'
  return text.length > n ? text.slice(0, n) + '…' : text
}

// ── 概念卡：描述 + 文本资料 + 本节点错题 组成三张卡；没有数据就如实空态 ──
const flipped = reactive({})
const readSet = reactive({})
const readCount = computed(() => Object.values(readSet).filter(Boolean).length)
const conceptCards = computed(() => {
  const cards = []
  cards.push({
    kicker: '定义',
    title: node.value?.title || '本节点',
    body: node.value?.description || `${node.value?.title || '这个知识点'}的核心概念还没有写进知识点描述，先从资料卡片看起。`,
    list: [
      `难度：${difficultyLabel(node.value?.difficulty) || '未标注'}`,
      `预计学习 ${node.value?.estimated_minutes || 30} 分钟`,
      '翻完概念卡只记学习进度，掌握度仍以练习判分为准',
    ],
  })
  const textRes = resources.value.filter(r => r.type === 'text' && r.content)
  if (textRes.length) {
    cards.push({
      kicker: '应用',
      title: textRes[0].title,
      body: clip(textRes[0].content, 140),
      list: textRes.slice(0, 3).map(r => r.title),
    })
  }
  if (wrongItems.value.length) {
    cards.push({
      kicker: '易错',
      title: '这个节点最容易错在哪',
      body: '下面这些题都是你这个节点答错过的，翻面看出题点。',
      list: wrongItems.value.slice(0, 3).map(w => clip(w.question_content, 34)),
    })
  }
  return cards
})
function flip(i) {
  flipped[i] = !flipped[i]
  readSet[i] = true
}
function markRead() {
  conceptCards.value.forEach((c, i) => { readSet[i] = true })
  ElMessage.success('已记为本轮翻完，不影响掌握度')
}
function insertSnippet(kind) {
  if (kind === 'concept') noteText.value += `\n\n【概念摘要】${conceptCards.value.map(c => c.title).join(' / ')}`
  if (kind === 'wrong') noteText.value += `\n\n【错题】${wrongItems.value.slice(0, 3).map(w => clip(w.question_content, 30)).join('；') || '暂无'}`
  if (kind === 'material') noteText.value += `\n\n【资料】${myMaterials.value.map(m => m.title).join(' / ') || '暂无'}`
  ElMessage.success('已插入到笔记草稿，记得保存')
}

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
  if (currentQuizQ.value?.type === 'single_choice') quiz.draft = label
  else {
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
    await request.post(`/api/learning/quizzes/${quiz.attemptId}/answer`, { question_id: q.id, student_answer: quiz.draft.trim() })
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
      if (res.data.passed) loadPath()
    } catch (e) { /* 拦截器已提示 */ }
  }
  quiz.saving = false
}
const retakeQuiz = () => { startQuiz() }

// ── 数据加载 ───────────────────────────────────────────────
const loadPath = async () => {
  try {
    const res = await request.get(`/api/learning/paths/${pathId.value}`)
    path.value = res.data
    node.value = (res.data.nodes || []).find(n => n.id === nodeId)
    if (!node.value) {
      ElMessage.error('节点不存在或不属于该路径')
      emptyReason.value = `节点 #${nodeId} 不在路径《${res.data.title || pathId.value}》里，可能已被删除或属于另一条路径`
      loading.value = false
      return
    }
    await Promise.all([loadResources(), loadMyMaterials(), loadQuestions(), loadWrong()])
  } catch (e) {
    emptyReason.value = '路径信息加载失败，请重试或回路径页重新进入'
  }
  loading.value = false
}

// 缺 ?path= 时按「当前节点 → 唯一在读路径 → 逐条比对节点」自愈，命中后把参数补回 URL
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
  if (!hit) {
    for (const p of active.slice(0, 10)) {
      try {
        const res = await request.get(`/api/learning/paths/${p.id}`)
        if ((res.data?.nodes || []).some(n => n.id === nodeId)) { hit = p; break }
      } catch (e) { /* 单条路径拉不到不影响其余反查 */ }
    }
  }
  if (!hit) {
    emptyReason.value = list.length
      ? `有 ${list.length} 条学习路径，无法确定节点 #${nodeId} 属于哪一条，请从路径里进入`
      : '你还没有加入任何学习路径，先去路径页挑一条'
    return false
  }
  pathId.value = hit.id
  const query = { path: String(hit.id) }
  if (route.query.focus) query.focus = route.query.focus
  router.replace({ path: `/learning/node/${nodeId}`, query })
  return true
}

const loadResources = async () => {
  if (!node.value) return
  try {
    const params = node.value.knowledge_point_id
      ? { knowledge_point_id: node.value.knowledge_point_id }
      : { chapter_id: node.value.chapter_id }
    const res = await request.get('/api/learning/resources', { params })
    resources.value = res.data || []
  } catch (e) { resources.value = [] }
}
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
  if (!node.value?.knowledge_point_id) { questions.value = []; return }
  try {
    const res = await request.get(`/api/learning/knowledge-points/${node.value.knowledge_point_id}/questions`)
    questions.value = res.data || []
  } catch (e) { questions.value = [] }
}

// 本节点错题：错题接口没有知识点过滤参数，取最近 50 条后按 kps 命中本节点知识点
const loadWrong = async () => {
  const kpId = node.value?.knowledge_point_id
  if (!kpId) { wrongItems.value = []; return }
  try {
    const res = await request.get('/api/learning/wrong-records', { params: { per_page: 50 } })
    wrongItems.value = (res.data.items || []).filter(w => (w.kps || []).some(k => k.id === kpId))
  } catch (e) { wrongItems.value = [] }
}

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

const openVideo = (r) => { currentVideo.value = r; videoDlg.value = true }
const openUrl = (url) => window.open(url, '_blank')

const startNodePractice = async () => {
  if (!node.value) return
  const payload = { count: 10, title: `节点练习 · ${node.value.title}` }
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

const redoWrong = async () => {
  const qids = wrongItems.value.filter(w => !w.is_mastered).map(w => w.question_id)
  if (!qids.length) { ElMessage.info('这个节点没有待攻克的错题'); return }
  try {
    const res = await request.post('/api/learning/practice/start', {
      question_ids: qids, title: `错题重做 · ${node.value.title}`,
    })
    router.push(`/learning/practice/${res.data.session_id}`)
  } catch (e) { /* 拦截器已提示 */ }
}

const openAddResource = () => { resForm.value = { title: '', type: 'text', content: '', url: '' }; resDlg.value = true }
const addResource = async () => {
  if (!resForm.value.title.trim()) { ElMessage.warning('请填写资源标题'); return }
  savingRes.value = true
  try {
    await request.post('/api/learning/resources', {
      ...resForm.value,
      knowledge_point_id: node.value.knowledge_point_id,
      chapter_id: node.value.knowledge_point_id ? null : node.value.chapter_id,
    })
    ElMessage.success('资源已添加')
    resDlg.value = false
    loadResources()
  } catch (e) { /* 拦截器已提示 */ }
  savingRes.value = false
}
const deleteResource = async (r) => {
  try {
    await ElMessageBox.confirm(`确定删除资源「${r.title}」？`, '删除资源', { type: 'warning' })
  } catch { return }
  try {
    await request.delete(`/api/learning/resources/${r.id}`)
    ElMessage.success('已删除')
    loadResources()
  } catch (e) { /* 拦截器已提示 */ }
}

const resTypeLabel = (t) => ({ text: '文本讲解', video: '视频', exercise: '练习', external_link: '外部链接' }[t] || t)
const goPath = () => router.push('/learning/paths')
const goNode = (n) => {
  if (!n) return
  router.push({ path: `/learning/node/${n.id}`, query: { path: String(pathId.value) } })
}

onMounted(async () => {
  if (!await resolvePathId()) {
    loading.value = false
    return
  }
  loadPath()
})
</script>

<style scoped>
.node-learn { padding: 20px 0 40px; max-width: 1160px; }

.page-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; padding: 4px 0 18px; flex-wrap: wrap; }
.crumb { font-size: 12px; color: var(--text-muted); margin: 0 0 3px; display: flex; align-items: center; gap: 6px; }
.crumb a { color: #4f46e5; cursor: pointer; font-weight: 600; }
.sep { color: var(--border-color); }
.page-title { font-size: 23px; font-weight: 800; margin: 0; color: var(--text-primary); display: flex; align-items: center; gap: 8px; }
.page-subtitle { font-size: 12.5px; color: var(--text-muted); margin: 4px 0 0; }
.head-actions { display: flex; align-items: center; gap: 9px; flex: none; padding-top: 8px; }

.split { display: grid; grid-template-columns: minmax(0, 1fr) 336px; gap: 20px; align-items: start; }
.stack { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.rail { display: flex; flex-direction: column; gap: 16px; position: sticky; top: 24px; }

.card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 16px; }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 14px 18px; border-bottom: 1px solid var(--border-color); flex-wrap: wrap; }
.card-head h3 { font-size: 14px; font-weight: 750; margin: 0; color: var(--text-primary); }
.card-pad { padding: 14px 18px; }
.sub { color: var(--text-muted); font-size: 12.5px; line-height: 1.6; margin: 0; }
.mut { color: var(--text-muted); font-size: 11.5px; }
.hint { color: var(--text-muted); font-size: 11.5px; line-height: 1.6; margin: 10px 2px 0; }
.wide { width: 100%; }
.empty-tip { text-align: center; color: var(--text-muted); padding: 40px 0; }
.tag { font-size: 10.5px; font-weight: 650; padding: 2px 7px; border-radius: 5px; background: var(--bg-tertiary); color: var(--text-muted); white-space: nowrap; }
.tag.ok { background: rgba(16, 185, 129, .12); color: #059669; }
.tag.doing { background: rgba(99, 102, 241, .12); color: #4f46e5; }
.tag.due { background: rgba(239, 68, 68, .1); color: #dc2626; }
.mini-tag { display: inline-flex; font-size: 10.5px; font-weight: 700; color: #4f46e5; background: rgba(99, 102, 241, .1); padding: 3px 7px; border-radius: 6px; }
.bar { height: 6px; background: var(--bg-tertiary); border-radius: 99px; overflow: hidden; }
.bar > i { display: block; height: 100%; background: linear-gradient(90deg, #6366f1, #8b5cf6); }

/* 摘要 */
.node-summary { display: flex; align-items: center; gap: 22px; padding: 18px 22px; }
.node-ring { width: 76px; height: 76px; border-radius: 50%; flex: none; display: grid; place-items: center; }
.node-ring i {
  width: 60px; height: 60px; border-radius: 50%; background: var(--bg-card);
  display: grid; place-items: center; font-style: normal; font-size: 17px; font-weight: 800; color: #4f46e5;
}
.node-ring small { font-size: 10px; }
.node-sum-main { flex: 1; min-width: 0; }
.node-sum-main b { font-size: 14px; color: var(--text-primary); }
.node-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 9px; }
.chip {
  font-size: 11px; padding: 3px 8px; border-radius: 6px; background: var(--bg-tertiary);
  color: var(--text-primary); border: 1px solid var(--border-color); cursor: pointer;
}
.chip.ghost { border-style: dashed; background: transparent; color: var(--text-muted); }
.node-sum-side { display: flex; gap: 18px; flex: none; text-align: center; }
.node-sum-side b { font-size: 14px; color: var(--text-primary); }

/* tabs */
.tabs {
  display: flex; gap: 4px; padding: 5px; background: var(--bg-card);
  border: 1px solid var(--border-color); border-radius: 12px; overflow-x: auto;
}
.tabs button {
  flex: none; padding: 8px 15px; border-radius: 8px; border: none; background: none;
  font-size: 12.5px; font-weight: 650; color: var(--text-muted); cursor: pointer;
}
.tabs button:hover { background: var(--bg-tertiary); }
.tabs button.on { background: #6366f1; color: #fff; box-shadow: 0 5px 14px rgba(99, 102, 241, .22); }
.tabs button .n { font-size: 10px; opacity: .72; margin-left: 4px; }

.panel { min-width: 0; }
.panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 10px; flex-wrap: wrap; }
.panel-head h3 { font-size: 13.5px; font-weight: 750; margin: 0; color: var(--text-primary); }
.cf-btns { display: flex; gap: 8px; align-items: center; }

/* 概念卡翻面 */
.concept-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
.flip { position: relative; height: 246px; transform-style: preserve-3d; transition: transform .5s cubic-bezier(.4, .2, .2, 1); cursor: pointer; }
.flip.flipped { transform: rotateY(180deg); }
.face {
  position: absolute; inset: 0; backface-visibility: hidden; border-radius: 15px; padding: 16px;
  display: flex; flex-direction: column; background: var(--bg-card); border: 1px solid var(--border-color);
}
.face.back { transform: rotateY(180deg); }
.face h4 { font-size: 15px; font-weight: 800; margin: 10px 0 7px; color: var(--text-primary); line-height: 1.4; }
.face p { font-size: 12.5px; color: var(--text-muted); line-height: 1.65; margin: 0; }
.face ul { display: flex; flex-direction: column; gap: 7px; margin: 4px 0 0; padding: 0; list-style: none; }
.face li { position: relative; padding-left: 14px; font-size: 11.5px; color: var(--text-muted); line-height: 1.5; }
.face li::before { content: ""; position: absolute; left: 1px; top: 6px; width: 4px; height: 4px; border-radius: 50%; background: #6366f1; }
.flip-hint { margin-top: auto; font-size: 10.5px; color: var(--text-muted); }
.concept-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-top: 14px;
  padding: 12px 16px; background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 12px;
  flex-wrap: wrap;
}
.cf-left { display: flex; align-items: center; gap: 10px; font-size: 12px; color: var(--text-muted); }
.cf-dots { display: flex; gap: 4px; }
.cf-dots i { width: 7px; height: 7px; border-radius: 50%; background: var(--border-color); }
.cf-dots i.on { background: #6366f1; }
.cf-btns { display: flex; gap: 8px; }

/* 资料 / 练习表 */
.table-card { overflow: hidden; }
.mat-table { width: 100%; border-collapse: collapse; }
.mat-table th {
  font-size: 10.5px; font-weight: 700; letter-spacing: .06em; color: var(--text-muted);
  text-align: left; padding: 10px 14px; border-bottom: 1px solid var(--border-color); background: var(--bg-tertiary);
}
.mat-table td { padding: 11px 14px; border-bottom: 1px solid var(--border-color); font-size: 12.5px; vertical-align: middle; color: var(--text-primary); }
.mat-table tr:last-child td { border-bottom: none; }
.mat-name { display: flex; align-items: center; gap: 10px; min-width: 0; }
.mat-ico {
  width: 32px; height: 32px; border-radius: 9px; display: grid; place-items: center; flex: none;
  background: rgba(99, 102, 241, .1); color: #4f46e5;
}
.mat-ico.video { background: rgba(225, 29, 72, .1); color: #e11d48; }
.mat-name b { display: block; font-size: 12.5px; font-weight: 650; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.mat-name span { font-size: 10.5px; color: var(--text-muted); }
.row-actions { display: flex; gap: 6px; justify-content: flex-end; }
.q-no { display: inline-grid; place-items: center; width: 22px; height: 22px; border-radius: 6px; background: var(--bg-tertiary); font-size: 10.5px; font-weight: 700; color: var(--text-primary); }
.q-stem-cell { max-width: 520px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: var(--text-muted); }
.practice-cta {
  display: flex; align-items: center; gap: 16px; margin-top: 12px; padding: 14px 18px;
  background: linear-gradient(120deg, rgba(99, 102, 241, .08), transparent);
  border: 1px solid var(--border-color); border-radius: 14px;
}
.practice-cta > div { flex: 1; }
.practice-cta b { font-size: 13px; color: var(--text-primary); }

/* 错题 */
.wrong-list { display: flex; flex-direction: column; gap: 10px; }
.wrong-card { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 12px; padding: 13px 15px; }
.wc-top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 7px; }
.wc-stem { font-size: 12.5px; color: var(--text-primary); line-height: 1.55; margin: 0; }
.wc-bottom { display: flex; align-items: center; justify-content: space-between; margin-top: 9px; }

/* 笔记 */
.note-layout { display: grid; grid-template-columns: minmax(0, 1fr) 250px; gap: 14px; }
.note-box {
  width: 100%; min-height: 300px; border: 1px solid var(--border-color); border-radius: 12px;
  padding: 14px 16px; font: inherit; font-size: 13px; line-height: 1.8; color: var(--text-primary);
  background: var(--bg-tertiary); resize: vertical; outline: none;
}
.note-box:focus { border-color: #c7c9f8; background: var(--bg-card); box-shadow: 0 0 0 3px rgba(99, 102, 241, .08); }
.note-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 10px; }
.note-side { display: flex; flex-direction: column; gap: 10px; }
.ns-block { background: var(--bg-tertiary); border: 1px solid var(--border-color); border-radius: 11px; padding: 11px 12px; }
.ns-block b { display: block; font-size: 11px; color: var(--text-muted); margin-bottom: 6px; }
.ns-block .chips { display: flex; flex-wrap: wrap; gap: 5px; }
.ns-block button.chip { cursor: pointer; }

/* 右栏 */
.checklist { display: flex; flex-direction: column; gap: 2px; padding: 10px 12px 4px; }
.cl-row { display: flex; align-items: center; gap: 9px; padding: 7px 4px; font-size: 12.5px; color: var(--text-primary); }
.cl-dot {
  width: 18px; height: 18px; border-radius: 50%; border: 1.5px solid var(--border-color);
  display: grid; place-items: center; font-size: 9px; color: var(--text-muted); flex: none;
}
.cl-row.done .cl-dot { background: #10b981; border-color: #10b981; color: #fff; }
.cl-row span:nth-child(2) { flex: 1; }
.cl-row em { font-style: normal; font-size: 10.5px; color: var(--text-muted); }
.graph-pos { padding: 12px 16px 0; display: flex; flex-direction: column; gap: 6px; }
.gp-node {
  display: flex; align-items: center; gap: 8px; padding: 7px 10px; border-radius: 9px;
  background: var(--bg-tertiary); cursor: pointer; font-size: 12.5px; color: var(--text-primary);
}
.gp-node.cur { background: rgba(99, 102, 241, .12); color: #4f46e5; font-weight: 700; cursor: default; }
.gp-lbl { font-size: 10.5px; color: var(--text-muted); width: 30px; flex: none; }
.gp-hint { padding: 8px 16px 14px; }
.rail-wrong { padding: 4px 16px 0; }
.rw-row { padding: 7px 0; border-bottom: 1px solid var(--border-color); }
.rw-row:last-child { border-bottom: none; }
.rw-row p { margin: 0; font-size: 12px; color: var(--text-muted); }

.qz-head { display: flex; gap: 10px; align-items: center; font-size: 13px; color: var(--text-muted); margin-bottom: 10px; }
.qz-content { font-size: 15px; line-height: 1.7; color: var(--text-primary); margin-bottom: 16px; white-space: pre-wrap; }
.qz-options { display: flex; flex-direction: column; gap: 8px; }
.qz-option { display: flex; gap: 10px; padding: 10px 14px; border: 1px solid var(--border-color); border-radius: 9px; cursor: pointer; font-size: 14px; color: var(--text-primary); }
.qz-option.selected { background: rgba(245, 158, 11, .1); border-color: #f59e0b; }
.qz-option .opt-label { font-weight: 600; color: var(--text-muted); }
.qz-foot { display: flex; justify-content: space-between; margin-top: 18px; }
.qz-result { text-align: center; padding: 26px 0 10px; }
.qz-result .qz-score { font-size: 44px; font-weight: 800; }
.qz-result.pass .qz-score { color: #10b981; }
.qz-result.fail .qz-score { color: #ef4444; }
.qz-result .qz-stat { font-size: 14px; color: var(--text-muted); margin-top: 6px; }
.qz-result .qz-verdict { font-size: 15px; color: var(--text-primary); margin-top: 12px; }
.video-player { width: 100%; max-height: 480px; border-radius: 10px; background: #000; }
.video-fallback { font-size: 13px; color: var(--text-muted); margin-top: 10px; text-align: center; }
.video-fallback a { color: #06b6d4; }

@media (max-width: 1180px) { .split { grid-template-columns: minmax(0, 1fr) 300px; } }
@media (max-width: 1060px) {
  .split { grid-template-columns: minmax(0, 1fr); }
  .rail { position: static; flex-direction: row; flex-wrap: wrap; }
  .rail > * { flex: 1 1 300px; }
  .concept-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
