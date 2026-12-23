<template>
  <div class="agent-page">
    <!-- 页头：默认 Agent 概览 + 暂存额度 -->
    <div class="page-head">
      <div class="head-left">
        <h2 class="head-title"><el-icon><MagicStick /></el-icon> Agent 工作台</h2>
        <span v-if="activeAgent" class="head-sub">
          当前 Agent：{{ activeAgent.name }}
          <el-tag size="small" :type="activeAgent.scope === 'teaching' ? 'warning' : 'success'">
            {{ activeAgent.scope === 'teaching' ? '教学视角' : '学习视角' }}
          </el-tag>
        </span>
      </div>
      <div class="head-right">
        <span v-if="status.limits" class="head-quota">
          暂存 {{ status.counts?.draft || 0 }}/{{ status.limits.max_draft }} ·
          Agent {{ activeCount }}/{{ status.limits.max_agents }}
          <template v-if="status.quota">
            · AI {{ status.quota.unlimited ? '不限' : `${status.quota.remaining} 次` }}
          </template>
          <!-- v8.12 P0-1：建议额度也上页头，和对话额度并排（此前只有对话那一套） -->
          <template v-if="suggest.quota">
            · 建议 {{ suggest.quota.used_today }}/{{ suggest.quota.daily_limit }}
          </template>
        </span>
        <el-button size="small" text @click="goBack">← 返回上一页</el-button>
        <el-button size="small" @click="loadAll" :loading="loadingAll">刷新</el-button>
      </div>
    </div>

    <div class="ws-grid">
      <!-- ── 左：Agent 列表与人设 ── -->
      <aside class="ws-col col-agents">
        <div class="col-title">
          <span class="col-title-text">我的 Agent</span>
          <el-button size="small" type="primary" plain @click="openProfileCreate">新建</el-button>
          <!-- v8.9：社区模板套用 + 本地配置包导入（同一套 Agent 配置可带走/可给别人）
               三个按钮并排会把标题挤换行，低频的两个折进「更多」 -->
          <el-dropdown trigger="click" placement="bottom-end" @command="onAgentPackCmd">
            <el-button size="small" text>更多 ⋯</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="templates">社区模板</el-dropdown-item>
                <el-dropdown-item command="import">导入配置包</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <input ref="packInput" type="file" accept=".json,application/json" style="display:none"
                 @change="onPackPicked" />
        </div>
        <div v-for="p in profiles" :key="p.id" class="agent-card"
             :class="{ active: p.id === activeAgentId }" @click="pickAgent(p)"
             @contextmenu.prevent="openProfileMenu($event, p)">
          <div class="agent-name">
            <span class="agent-name-text">{{ p.name }}</span>
            <el-tag v-if="p.is_default" size="small" type="success" effect="plain">默认</el-tag>
            <el-tag v-if="p.status !== 'active'" size="small" type="info">已停用</el-tag>
          </div>
          <div class="agent-meta">
            <el-tag size="small" effect="plain">{{ p.scope === 'teaching' ? '教学' : '学习' }}</el-tag>
            <span class="agent-drafts">暂存 {{ p.draft_count || 0 }}</span>
          </div>
          <div class="agent-persona">{{ p.persona || '（未设置人设）' }}</div>
          <div class="agent-ops">
            <!-- 停用行只留「恢复」：其余操作在后端都会按「Agent 不存在」404，
                 摆出来只会让用户点了才发现按不了 -->
            <el-button v-if="p.status !== 'active'" size="small" text type="success"
                       @click.stop="restoreProfile(p)">恢复</el-button>
            <template v-else>
              <el-button size="small" text type="primary" @click.stop="openProfileEdit(p)">编辑</el-button>
              <el-button size="small" text v-if="!p.is_default"
                         @click.stop="makeDefault(p)">设为默认</el-button>
              <!-- 低频动作（导出/分享/停用）折进「更多」与右键菜单：
                   4 个等宽按钮在 250px 左栏会挤出边界，最左边那个直接点不到 -->
              <el-dropdown trigger="click" placement="bottom-end"
                           @command="cmd => onAgentCmd(cmd, p)">
                <el-button size="small" text @click.stop>更多 ⋯</el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="export">导出配置包</el-dropdown-item>
                    <el-dropdown-item command="share">分享到社区</el-dropdown-item>
                    <el-dropdown-item v-if="!p.is_default" command="disable" divided>停用</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </template>
          </div>
        </div>
        <el-empty v-if="!profiles.length" description="暂无 Agent" :image-size="60" />
      </aside>

      <!-- ── 中：建议 + 对话 + 一键生成 ── -->
      <section class="ws-col col-chat">
        <!-- 今日建议（v8.12 P0-1）：进页只拉规则建议（零外呼），「换个建议」才真调模型。
             此前 /agent/suggestions 只有测试在调，用户打开工作台看到的是一片空白 -->
        <div class="suggest-card">
          <div class="suggest-head">
            <span class="suggest-title">
              <el-icon><MagicStick /></el-icon> 今日建议
              <el-tag size="small" :type="suggest.source === 'ai' ? 'success' : 'info'" effect="plain">
                {{ suggest.source === 'ai' ? 'AI' : '规则' }}
              </el-tag>
            </span>
            <span v-if="suggest.quota" class="suggest-quota">
              今日 AI 建议 {{ suggest.quota.used_today }}/{{ suggest.quota.daily_limit }}
            </span>
            <el-button size="small" text type="primary" :loading="suggestLoading"
                       :disabled="!activeAgentId" @click="refreshSuggestions">换个建议</el-button>
          </div>
          <div v-if="suggest.notice" class="suggest-notice">{{ suggest.notice }}</div>
          <ul v-if="suggest.items.length" class="suggest-list">
            <!-- 点一条即填入输入框：把「建议」变成对话起点，而不是只读一眼。
                 v8.14 P1-1：每条右侧「采纳」按 action 落今日任务/去生成/去提问，
                 「不感兴趣」回传反馈（下次生成不再出现同一条）。 -->
            <li v-for="(s, i) in visibleSuggestions" :key="s.signature || i"
                :title="s.why ? '依据：' + s.why : '点击填入对话框'"
                @click="useSuggestion(s)">
              <span class="suggest-idx">{{ i + 1 }}</span>
              <span class="suggest-text">
                {{ s.text }}
                <span v-if="s.why" class="suggest-why">{{ s.why }}</span>
              </span>
              <span class="suggest-ops" @click.stop>
                <el-tag v-if="suggestAdopted[s.signature]" size="small" type="success"
                        effect="plain">已加入今日任务</el-tag>
                <template v-else>
                  <el-button size="small" text type="primary"
                             @click="adoptSuggestion(s)">{{ adoptLabel(s) }}</el-button>
                  <el-button size="small" text @click="dismissSuggestion(s)"
                             title="不再推这条建议">不感兴趣</el-button>
                </template>
              </span>
            </li>
          </ul>
          <div v-else class="suggest-empty">
            还没有可用建议：先在对话框说说你的目标或最近的进度，Agent 会据此重新给建议。
          </div>
          <div v-if="suggest.items.length || suggest.basis" class="suggest-foot">
            <el-button v-if="suggest.items.length > 3" size="small" text
                       @click="suggestExpanded = !suggestExpanded">
              {{ suggestExpanded ? '收起' : `展开全部 ${suggest.items.length} 条` }}
            </el-button>
            <el-popover v-if="suggest.basis" placement="bottom-start" trigger="click" :width="380">
              <template #reference><el-button size="small" text>依据</el-button></template>
              <div class="suggest-basis">{{ suggest.basis }}</div>
            </el-popover>
          </div>
        </div>

        <!-- 对话工具条：历史会话（可回看/改名/删除）+ 新对话 -->
        <div class="chat-toolbar">
          <el-button size="small" text type="primary" @click="openHistory">
            <el-icon><Clock /></el-icon> 历史对话{{ conversations.length ? `（${conversations.length}）` : '' }}
          </el-button>
          <el-button size="small" text @click="newConversation">新对话</el-button>
          <span v-if="conversationId" class="conv-hint">会话 #{{ conversationId }}</span>
        </div>
        <!-- 对话（补丁四：整框可拖入文件/暂存产物当附件） -->
        <div class="chat-box" :class="{ dragover: chatDragOver }"
             @dragover.prevent="chatDragOver = true" @dragleave.prevent="chatDragOver = false"
             @drop.prevent="onChatDrop">
          <div ref="chatScroll" class="chat-msgs">
            <div v-if="!messages.length" class="chat-welcome">
              直接说需求即可，例如「我这周该复习什么」；要成文档时点右下「生成资料」选形态，
              产物会先进右侧暂存区，确认后再存入资料空间。
            </div>
            <div v-for="(m, i) in messages" :key="i" class="chat-msg" :class="m.role">
              <div class="msg-bubble">
                <!-- 工具过程卡：Agent 本轮查了什么数据（可解释性的一部分） -->
                <div v-if="m.tools && m.tools.length" class="tool-cards">
                  <div v-for="(t, j) in m.tools" :key="j" class="tool-card"
                       :class="{ fail: !t.ok }" :title="t.preview || t.summary">
                    <el-icon><Search /></el-icon>
                    <span>{{ toolLabel(t.name) }}</span>
                    <span class="tool-sum">{{ t.summary }}</span>
                  </div>
                </div>
                <template v-if="m.role === 'assistant' && m.streaming">
                  <span v-if="!m.content" class="thinking">思考中…</span>
                  <template v-else>{{ m.content }}<span class="caret">▍</span></template>
                </template>
                <RichContent v-else-if="m.role === 'assistant'" :content="m.content" />
                <template v-else>{{ m.content }}</template>
                <div v-if="m.degraded" class="msg-degraded">（服务抖动，已降级作答）</div>
                <div v-if="m.stopped" class="msg-degraded">（已停止，已收到的内容已保存）</div>
                <!-- 本轮新记住：可当场撤销（v8.16 P1-3 的抽取回执） -->
                <div v-if="m.memoriesAdded && m.memoriesAdded.length" class="msg-mem">
                  本轮新记住：
                  <el-tag v-for="mm in m.memoriesAdded" :key="mm.id" size="small" closable
                          @close="undoMemory(mm, m)">{{ mm.content }}</el-tag>
                </div>
              </div>
              <!-- v8.15 消息级动作：复制/重新生成（末条助手）/编辑重发（用户消息） -->
              <div v-if="!m.streaming" class="msg-ops">
                <template v-if="m.role === 'assistant'">
                  <el-button size="small" text @click="copyMessage(m)">复制</el-button>
                  <el-button v-if="i === messages.length - 1" size="small" text
                             @click="regenerate">重新生成</el-button>
                </template>
                <el-button v-else size="small" text @click="editResend(m, i)">编辑重发</el-button>
              </div>
            </div>
          </div>
          <div v-if="attachments.length" class="att-chips">
            <el-tag v-for="(att, i) in attachments" :key="i" size="small" closable
                    :title="att.name" @close="attachments.splice(i, 1)">
              <el-icon><Paperclip /></el-icon> {{ att.name }}
            </el-tag>
            <span class="att-tip">{{ attachments.length }}/3 · 拖入或回形针上传，随提问发给 Agent</span>
          </div>
          <div class="chat-input">
            <el-button class="att-btn" size="default" text :loading="attUploading"
                       title="上传附件（txt/md/代码等文本类，docx 可提取正文；最多 3 件）"
                       @click="pickFiles"><el-icon><Paperclip /></el-icon></el-button>
            <input ref="fileInput" type="file" multiple style="display:none"
                   @change="onFilePicked" />
            <el-input v-model="chatText" class="chat-text" type="textarea" :rows="2" resize="none"
                      placeholder="向 Agent 提问，Enter 发送 / Shift+Enter 换行；可拖入文件或右侧产物"
                      @keydown.enter.exact.prevent="sendChat" />
            <!-- 生成入口并入对话框：以输入框内容为主题，下拉选形态直接生成（建议/报告可留空） -->
            <el-dropdown trigger="click" :disabled="genSending" @command="doGenerate">
              <el-button class="gen-btn" :loading="genSending" :disabled="!activeAgentId"
                         title="以输入框内容为主题生成资料，产物先进暂存区">
                生成资料 ▾
              </el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item v-for="(name, k) in status.kind_names" :key="k" :command="k">
                    {{ name }}
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <!-- 生成期间给「停止」而不是只把按钮禁用：跑偏的回答要能中止（v8.15） -->
            <el-button v-if="chatSending" type="danger" plain @click="stopChat">停止</el-button>
            <el-button v-else type="primary" @click="sendChat"
                       :disabled="!chatText.trim() && !attachments.length">发送</el-button>
          </div>
        </div>
      </section>

      <!-- ── 右：暂存区卡片流 ── -->
      <aside class="ws-col col-stage">
        <div class="col-title">
          暂存区
          <el-button size="small" text type="primary" @click="toggleStageScope">
            {{ stageScope === 'agent' ? '看全部 Agent' : '只看本 Agent' }}
          </el-button>
          <el-button size="small" text @click="exportArtifactPack">导出产物包</el-button>
        </div>
        <el-segmented v-model="stageStatus" :options="stageTabs" size="small" block
                      @change="loadArtifacts" />
        <div class="stage-list" v-loading="stageLoading">
          <div v-for="a in artifacts" :key="a.id" class="art-card" draggable="true"
               @dragstart="onArtDragStart($event, a)" @contextmenu.prevent="openArtMenu($event, a)">
            <div class="art-head">
              <el-tag size="small" effect="plain">{{ a.kind_name || a.kind }}</el-tag>
              <span class="art-title" :title="a.title">{{ a.title }}</span>
            </div>
            <div class="art-meta">
              <span v-if="a.generating" class="art-gen">生成中…</span>
              <span>{{ fmtTime(a.updated_at || a.created_at) }}</span>
              <span v-if="a.content_len">· {{ a.content_len }} 字</span>
              <span v-if="a.origin === 'chat'" class="art-origin">· 对话引出</span>
              <span v-if="a.error" class="art-err">· {{ a.error }}</span>
            </div>
            <div class="art-ops">
              <el-button size="small" text type="primary" @click="openArtifact(a)">查看</el-button>
              <el-dropdown v-if="!a.generating" size="small" trigger="click"
                           @command="cmd => exportArtifact(a, cmd)">
                <el-button size="small" text type="primary">导出 ▴</el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="md">Markdown</el-dropdown-item>
                    <el-dropdown-item command="docx">Word</el-dropdown-item>
                    <el-dropdown-item command="pdf">PDF</el-dropdown-item>
                    <el-dropdown-item command="ipynb">Jupyter</el-dropdown-item>
                    <el-dropdown-item v-if="a.kind === 'mindmap'" command="mm">思维导图</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
              <template v-if="stageStatus === 'draft'">
                <el-button v-if="!a.generating" size="small" text type="success"
                           @click="openImport(a)">存入资料空间</el-button>
                <!-- 生成中的卡片给「取消生成」：丢弃会连带把作业置 cancelled（v8.17） -->
                <el-button size="small" text type="danger" @click="discardArtifact(a)">
                  {{ a.generating ? '取消生成' : '丢弃' }}
                </el-button>
              </template>
              <span v-else-if="a.material_id" class="art-linked">
                <el-link type="primary" :underline="false"
                         @click="$router.push('/learning/materials?material=' + a.material_id)">已入库</el-link>
              </span>
            </div>
          </div>
          <el-empty v-if="!artifacts.length && !stageLoading"
                    :description="stageStatus === 'draft' ? '暂存区是空的，先生成一份吧' : '暂无记录'"
                    :image-size="60" />
        </div>
      </aside>
    </div>

    <!-- 历史对话抽屉（升级批：会话不再只活在前端内存里） -->
    <el-drawer v-model="historyDrawer" title="历史对话" size="380px" append-to-body>
      <div class="hist-list" v-loading="historyLoading">
        <div v-for="c in conversations" :key="c.id" class="hist-item"
             :class="{ active: c.id === conversationId }" @click="openConversation(c)">
          <div class="hist-head">
            <span class="hist-title" :title="c.title">{{ c.title }}</span>
            <span class="hist-count">{{ c.message_count || 0 }} 条</span>
          </div>
          <div class="hist-meta">{{ fmtTime(c.updated_at) }}</div>
          <div v-if="c.preview" class="hist-preview">{{ c.preview }}</div>
          <div class="hist-ops">
            <el-button size="small" text type="primary" @click.stop="renameConv(c)">改名</el-button>
            <el-button size="small" text type="danger" @click.stop="removeConv(c)">删除</el-button>
          </div>
        </div>
        <el-empty v-if="!conversations.length && !historyLoading"
                  description="还没有历史对话，先聊一句吧" :image-size="60" />
      </div>
    </el-drawer>

    <!-- Agent 新建/编辑对话框 -->
    <el-dialog v-model="profileDialog" :title="profileForm.id ? '编辑 Agent' : '新建 Agent'"
               width="560px" append-to-body>
      <el-form label-width="72px">
        <el-form-item label="名称">
          <el-input v-model="profileForm.name" maxlength="30" show-word-limit
                    placeholder="如：考研冲刺教练" />
        </el-form-item>
        <el-form-item label="人设">
          <el-input v-model="profileForm.persona" type="textarea" :rows="3" maxlength="500"
                    show-word-limit placeholder="希望 Agent 扮演什么角色、用什么口吻" />
        </el-form-item>
        <el-form-item label="视角">
          <el-radio-group v-model="profileForm.scope">
            <el-radio value="learning">学习视角</el-radio>
            <el-radio value="teaching" :disabled="auth.user?.role !== 'teacher'">教学视角</el-radio>
          </el-radio-group>
        </el-form-item>
        <!-- v8.16 P1-3：画像逐条管理（来源可见、单条可删可改），自动沉淀可关 -->
        <el-form-item v-if="profileForm.id" label="记忆">
          <div class="mem-panel">
            <div class="mem-switch">
              <el-switch v-model="profileForm.memory_enabled" />
              <span>随对话自动沉淀（关掉后不再抽取新条目，已有条目保留）</span>
            </div>
            <div class="mem-tip">
              Agent 会从对话里的「我的目标是…」「我不擅长…」「记住…」自动沉淀；
              这里逐条可改可删，改动即时生效（不再走「保存」）。
            </div>
            <div v-for="g in MEMORY_GROUPS" :key="g.key" class="mem-group">
              <div class="mem-head">
                <span class="mem-label">{{ g.label }}</span>
                <el-button size="small" text type="primary"
                           @click="addMemory(g)">+ 添加</el-button>
              </div>
              <div v-for="m in memoriesOf(g.key)" :key="m.id" class="mem-item">
                <span class="mem-text" title="点击编辑" @click="editMemory(m)">{{ m.content }}</span>
                <el-tag size="small" effect="plain">{{ memSourceLabel(m.source) }}</el-tag>
                <el-button size="small" text type="danger"
                           @click="deleteMemory(m)">删除</el-button>
              </div>
              <div v-if="!memoriesOf(g.key).length" class="mem-empty">暂无</div>
            </div>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="profileDialog = false">取消</el-button>
        <el-button type="primary" @click="saveProfile" :loading="profileSaving">保存</el-button>
      </template>
    </el-dialog>

    <!-- 产物查看/编辑对话框 -->
    <el-dialog v-model="artifactDialog" :title="artifactView.title || '产物详情'" width="720px"
               top="6vh" append-to-body>
      <div class="art-view-meta">
        <el-tag size="small" effect="plain">{{ artifactView.kind_name || artifactView.kind }}</el-tag>
        <span>{{ fmtTime(artifactView.updated_at || artifactView.created_at) }}</span>
        <el-tag v-if="artifactView.generating" size="small" type="warning">生成中…</el-tag>
        <el-tag v-else-if="artifactView.status !== 'draft'" size="small"
                :type="artifactView.status === 'imported' ? 'success' : 'info'">
          {{ artifactView.status === 'imported' ? '已入库' : '已丢弃' }}
        </el-tag>
        <el-button v-if="artifactView.status === 'draft' && !artifactView.generating"
                   size="small" text type="primary"
                   style="margin-left:auto" @click="saveArtifact" :loading="artSaving">保存修改</el-button>
      </div>
      <el-input v-if="artEditing && artifactView.status === 'draft' && !artifactView.generating"
                v-model="artifactView.content"
                type="textarea" :autosize="{ minRows: 12, maxRows: 24 }" />
      <div v-else class="art-view-body"><RichContent :content="artifactView.content || ''" /></div>
      <template #footer>
        <el-button size="small" @click="artEditing = !artEditing"
                   v-if="artifactView.status === 'draft' && !artifactView.generating">{{ artEditing ? '预览' : '编辑' }}</el-button>
        <el-dropdown v-if="!artifactView.generating" trigger="click"
                     @command="cmd => exportArtifact(artifactView, cmd)">
          <el-button size="small">导出 ▴</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="md">Markdown</el-dropdown-item>
              <el-dropdown-item command="docx">Word</el-dropdown-item>
              <el-dropdown-item command="pdf">PDF</el-dropdown-item>
              <el-dropdown-item command="ipynb">Jupyter</el-dropdown-item>
              <el-dropdown-item v-if="artifactView.kind === 'mindmap' || (artifactView.content || '').includes('mermaid')"
                                command="mm">思维导图</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </template>
    </el-dialog>

    <!-- 存入资料空间对话框 -->
    <el-dialog v-model="importDialog" title="存入资料空间" width="420px" append-to-body>
      <el-form label-width="72px">
        <el-form-item label="学科">
          <el-input v-model="importForm.subject" maxlength="50" placeholder="可留空" />
        </el-form-item>
        <el-form-item label="难度">
          <el-select v-model="importForm.difficulty" clearable placeholder="可留空" style="width:100%">
            <el-option label="入门" value="入门" />
            <el-option label="基础" value="基础" />
            <el-option label="进阶" value="进阶" />
            <el-option label="挑战" value="挑战" />
          </el-select>
        </el-form-item>
      </el-form>
      <div class="import-tip">存入后可在「资料空间 → 资料库」查看；重复存入不会造第二份。</div>
      <template #footer>
        <el-button @click="importDialog = false">取消</el-button>
        <el-button type="primary" @click="doImport" :loading="importing">确认存入</el-button>
      </template>
    </el-dialog>

    <!-- v8.9：同步到在线考试 / 作业练习（只落草稿，不直接发布）
         v8.11：弹窗本体抽成 AgentSyncDialog（自带专业列表/提交/跳转），父组件只传产物 -->
    <AgentSyncDialog v-model="syncDialog" :artifact="syncArtifact" :target="syncTarget" />

    <!-- v8.9：社区模板套用 + 本地配置包导入（同一套 Agent 配置可带走/可给别人）
         v8.10：加「我分享过的」页签——分享出去的东西要能查、能撤回 -->
    <el-drawer v-model="tmplDrawer" title="Agent 模板与分享" size="440px" append-to-body>
      <el-tabs v-model="tmplTab">
        <el-tab-pane label="社区模板" name="community">
          <div class="hist-list" v-loading="tmplLoading">
            <div v-for="t in templates" :key="t.id" class="hist-item">
              <div class="hist-head">
                <span class="hist-title">{{ t.name }}</span>
                <span class="hist-count">套用 {{ t.fork_count || 0 }}</span>
              </div>
              <div class="hist-meta">{{ t.owner }} · {{ fmtTime(t.created_at) }}</div>
              <div v-if="t.persona" class="hist-preview">{{ t.persona }}</div>
              <div class="hist-ops">
                <el-button size="small" text type="primary" @click="goPost(t)">看原帖</el-button>
                <el-button size="small" text type="success" @click="forkTemplate(t)">套用这份配置</el-button>
              </div>
            </div>
            <el-empty v-if="!templates.length && !tmplLoading"
                      description="社区里还没有 Agent 模板，先把你的分享出去吧" :image-size="60" />
          </div>
        </el-tab-pane>
        <el-tab-pane label="我分享过的" name="mine">
          <div class="hist-list" v-loading="shareLoading">
            <div v-for="s in myShares" :key="s.id" class="hist-item">
              <div class="hist-head">
                <span class="hist-title">{{ s.name || ('分享 #' + s.target_id) }}</span>
                <el-tag v-if="s.expired" size="small" type="info">已过期</el-tag>
                <el-tag v-else-if="s.revoked" size="small" type="info">帖子已下架</el-tag>
                <el-tag v-else size="small" type="success" effect="plain">
                  {{ s.kind === 'profile' ? '模板' : '只读链接' }}
                </el-tag>
              </div>
              <div class="hist-meta">{{ fmtTime(s.created_at) }} · 套用 {{ s.fork_count || 0 }}</div>
              <div class="hist-ops">
                <el-button v-if="s.post_id" size="small" text type="primary"
                           @click="goPost(s)">看原帖</el-button>
                <el-button size="small" text type="danger" @click="revokeShare(s)">撤回</el-button>
              </div>
            </div>
            <el-empty v-if="!myShares.length && !shareLoading"
                      description="还没有分享过 Agent 模板或产物链接" :image-size="60" />
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-drawer>

    <!-- v8.9：只读链接查看（登录后可看；无学校字段，不假称「仅同校」） -->
    <el-dialog v-model="sharedDialog" :title="sharedView.title || '分享的产物'" width="720px"
               top="8vh" append-to-body>
      <div class="art-view-meta">
        <el-tag size="small" effect="plain">{{ sharedView.kind || '文档' }}</el-tag>
        <span v-if="sharedView.expires_at">有效期至 {{ fmtTime(sharedView.expires_at) }}</span>
        <el-tag size="small" type="info" effect="plain">只读</el-tag>
      </div>
      <div class="art-view-body"><RichContent :content="sharedView.content || ''" /></div>
      <template #footer>
        <el-button size="small" @click="copySharedText">复制正文</el-button>
        <el-button size="small" type="primary" @click="sharedDialog = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 补丁四：暂存卡片右键菜单（自绘 fixed，window click/Escape 关闭） -->
    <div v-if="artMenu.visible" class="art-menu" :style="{ left: artMenu.x + 'px', top: artMenu.y + 'px' }">
      <div class="art-menu-head">{{ artMenu.item?.title }}</div>
      <div class="art-menu-item" @click="menuDo(() => openArtifact(artMenu.item))">查看</div>
      <div class="art-menu-item" @click="menuDo(() => copyArtifact(artMenu.item))">复制正文</div>
      <div class="art-menu-item" @click="menuDo(() => renameArtifact(artMenu.item))">重命名</div>
      <div v-if="artMenu.item?.conversation_id" class="art-menu-item"
           @click="menuDo(() => openSourceConversation(artMenu.item))">查看来源会话</div>
      <div class="art-menu-item" @click="menuDo(() => insertToChat(artMenu.item))">插入对话</div>
      <!-- v8.9：习题/作业练习产物可直接同步成考试/作业草稿（仅教师） -->
      <template v-if="isTeacher">
        <div class="art-menu-sep"></div>
        <div class="art-menu-item ok" @click="menuDo(() => openSync(artMenu.item, 'exam'))">同步到在线考试</div>
        <div class="art-menu-item ok" @click="menuDo(() => openSync(artMenu.item, 'homework'))">同步到作业练习</div>
      </template>
      <div class="art-menu-sep"></div>
      <div class="art-menu-item" @click="menuDo(() => shareArtifact(artMenu.item))">分享到社区中心</div>
      <div class="art-menu-item" @click="menuDo(() => copyShareLink(artMenu.item))">生成只读链接</div>
      <div class="art-menu-sep"></div>
      <div class="art-menu-item" @click="menuDo(() => exportArtifact(artMenu.item, 'md'))">导出 Markdown</div>
      <div class="art-menu-item" @click="menuDo(() => exportArtifact(artMenu.item, 'docx'))">导出 Word</div>
      <div class="art-menu-item" @click="menuDo(() => exportArtifact(artMenu.item, 'pdf'))">导出 PDF</div>
      <div class="art-menu-item" @click="menuDo(() => exportArtifact(artMenu.item, 'ipynb'))">导出 Jupyter</div>
      <div v-if="artMenu.item?.kind === 'mindmap'" class="art-menu-item"
           @click="menuDo(() => exportArtifact(artMenu.item, 'mm'))">单独导出思维导图</div>
      <template v-if="artMenu.item?.status === 'draft'">
        <div class="art-menu-sep"></div>
        <div class="art-menu-item ok" @click="menuDo(() => openImport(artMenu.item))">存入资料空间</div>
        <div class="art-menu-item danger" @click="menuDo(() => discardArtifact(artMenu.item))">丢弃</div>
      </template>
      <template v-else-if="artMenu.item?.material_id">
        <div class="art-menu-sep"></div>
        <div class="art-menu-item" @click="menuDo(() => goMaterial(artMenu.item))">前往资料空间</div>
      </template>
    </div>

    <!-- Agent 卡片右键菜单：与卡上「编辑/更多」调同一批函数，不另造一套口径 -->
    <div v-if="profileMenu.visible" class="agent-menu"
         :style="{ left: profileMenu.x + 'px', top: profileMenu.y + 'px' }">
      <div class="agent-menu-head">{{ profileMenu.item?.name }}</div>
      <template v-if="profileMenu.item?.status !== 'active'">
        <div class="agent-menu-item ok"
             @click="profileMenuDo(() => restoreProfile(profileMenu.item))">恢复此 Agent</div>
      </template>
      <template v-else>
        <div v-if="profileMenu.item?.id !== activeAgentId" class="agent-menu-item"
             @click="profileMenuDo(() => pickAgent(profileMenu.item))">切换到对话</div>
        <div class="agent-menu-item"
             @click="profileMenuDo(() => openProfileEdit(profileMenu.item))">编辑人设与记忆</div>
        <div v-if="!profileMenu.item?.is_default" class="agent-menu-item"
             @click="profileMenuDo(() => makeDefault(profileMenu.item))">设为默认 Agent</div>
        <div class="agent-menu-sep"></div>
        <div class="agent-menu-item"
             @click="profileMenuDo(() => exportProfile(profileMenu.item))">导出配置包</div>
        <div class="agent-menu-item"
             @click="profileMenuDo(() => shareProfile(profileMenu.item))">分享到社区</div>
        <template v-if="!profileMenu.item?.is_default">
          <div class="agent-menu-sep"></div>
          <div class="agent-menu-item danger"
               @click="profileMenuDo(() => disableProfile(profileMenu.item))">停用</div>
        </template>
      </template>
    </div>
  </div>
</template>

<script setup>
// v8.6 批⑤：Agent 工作台——左 Agent 画像、中对话/建议/生成、右暂存区卡片流。
// 口径与后端 agent/routes.py（37 端点）对齐：产物一律先落 draft 暂存，
// 「存入资料空间」由用户确认后才 import（拍板②：暂存区是私人空间）。
// 补丁四：对话附件（本地上传/拖入文件/拖入或右键插入暂存产物）+ 导图单独导出 + 卡片右键菜单。
// 升级批：会话历史抽屉（可回看/改名/删除）、SSE 流式气泡、工具过程卡、记忆面板。
// v8.9：设为默认、配置包/产物包导入导出、社区模板套用、产物分享与只读链接、
//       习题产物右键同步成考试/作业草稿（仅教师）。
import { ref, reactive, computed, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { MagicStick, Paperclip, Clock, Search } from '@element-plus/icons-vue'
import request from '../utils/request'
import { useAuthStore } from '../stores/auth'
import RichContent from '../components/RichContent.vue'
import AgentSyncDialog from '../components/agent/AgentSyncDialog.vue'
import { useAgentShare } from '../composables/useAgentShare'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

// 返回回路：悬浮球/侧栏/通知深链进本页后，优先退历史栈回原页（免切模块重进）；
// 直输 URL 打开没有栈可退时兜底回首页
const goBack = () => {
  if (window.history.state?.back) router.back()
  else router.push('/home')
}

const loadingAll = ref(false)
const status = reactive({ agent: null, counts: {}, limits: null, kind_names: {}, quota: null })
const profiles = ref([])
// 名额只数 active：profiles 现在带停用行（为了「恢复」入口），拿它直接算会虚高
const activeCount = computed(() => profiles.value.filter(p => p.status === 'active').length)
const activeAgentId = ref(null)
// 当前选中的 Agent（切换后页头、暂存区口径都跟着它走，而不是永远显示默认 Agent）
const activeAgent = computed(
  () => profiles.value.find(p => p.id === activeAgentId.value) || status.agent)

const messages = ref([])
const chatText = ref('')
const chatSending = ref(false)
const conversationId = ref(null)
const chatScroll = ref(null)

// 历史对话（升级批）：后端 GET /agent/conversations 按当前 Agent 收口
const conversations = ref([])
const historyDrawer = ref(false)
const historyLoading = ref(false)
let historySeq = 0          // 请求序号守卫：慢响应不得覆盖新 Agent 的列表
const TOOL_LABELS = {
  profile_snapshot: '读取学习现状', wrong_answers: '查错题本', review_due: '查待复习错题',
  knowledge_mastery: '查知识点掌握度', study_plans: '查学习计划',
  materials: '查资料空间', notes: '查学习笔记', notebooks: '查代码笔记本',
  question_bank: '查题库', teacher_exams: '查考试与成绩',
}
function toolLabel(name) { return TOOL_LABELS[name] || name }

// 补丁四：对话附件。无状态设计——本地文件先 POST /agent/attach 解析成文本，
// 暂存产物拖入/右键插入直接取详情正文，不经上传接口
const attachments = ref([])
const attUploading = ref(false)
const chatDragOver = ref(false)
const fileInput = ref(null)

const genSending = ref(false)

const stageStatus = ref('draft')
// 暂存区默认只看当前 Agent（切 Agent 就换一批产物），可临时切「全部」看历史
const stageScope = ref('agent')
const stageTabs = ref([
  { label: '暂存中', value: 'draft' },
  { label: '已入库', value: 'imported' },
  { label: '已丢弃', value: 'discarded' },
])
const artifacts = ref([])
const stageLoading = ref(false)
let artSeq = 0              // 同上的序号守卫（切页签/切 Agent 时旧响应直接丢弃）

// 记忆面板：按四类展示，编辑即整类同步（后端 memory.sync_kind 逐类覆盖，
// 不会像旧实现那样「改目标把薄弱点一起清掉」）
const MEMORY_GROUPS = [
  { key: 'goals', label: '目标' },
  { key: 'preferences', label: '偏好' },
  { key: 'weaknesses', label: '薄弱点' },
  { key: 'facts', label: '已知事实' },
]
// v8.16 P1-3：面板数据源改为「按条」接口（GET/POST/PATCH/DELETE memories），
// 不再是「本地数组 + 保存时整类覆盖」——逐条可删可改、来源可见，且不再有
// 「改了没保存」和「保存把别人新增的条目覆盖掉」两套状态打架
const memories = ref([])
const MEMORY_KIND_BY_KEY = { goals: 'goal', preferences: 'preference',
                             weaknesses: 'weakness', facts: 'fact' }

function memoriesOf(key) {
  const kind = MEMORY_KIND_BY_KEY[key]
  return memories.value.filter(m => m.kind === kind)
}

function memSourceLabel(source) {
  return ({ chat: '来自对话', auto: '自动同步', manual: '手动' })[source] || '手动'
}

async function loadMemories(aid) {
  if (!aid) { memories.value = []; return }
  try {
    const { data } = await request.get(`/api/agent/profiles/${aid}/memories`)
    memories.value = data.items || []
    if (data.memory_enabled != null) profileForm.memory_enabled = !!data.memory_enabled
  } catch (e) { memories.value = [] }
}

// 进页可带 ?artifact=<id>（通知直达定位）或 ?agent=<id>（多 Agent 定位）
const deepLinkId = ref(route.query.artifact ? Number(route.query.artifact) : null)
if (route.query.agent) activeAgentId.value = Number(route.query.agent)

// 同一页内通知深链再次指向别的产物时也要生效（原实现只在 onMounted 读一次）
watch(() => route.query.artifact, (v) => {
  if (!v) return
  deepLinkId.value = Number(v)
  stageScope.value = 'all'
  loadArtifacts()
})

function fmtTime(s) {
  if (!s) return ''
  return String(s).replace('T', ' ').slice(5, 16)
}

function applyStatus(data) {
  Object.assign(status, data)
  stageTabs.value = [
    { label: `暂存中 ${data.counts?.draft || 0}`, value: 'draft' },
    { label: `已入库 ${data.counts?.imported || 0}`, value: 'imported' },
    { label: `已丢弃 ${data.counts?.discarded || 0}`, value: 'discarded' },
  ]
  if (!activeAgentId.value && data.agent) activeAgentId.value = data.agent.id
}

// ── 今日建议（v8.12 P0-1）─────────────────────────────────
// 进页只拉规则建议（ai=0：零外呼、不占 AI_SUGGEST 频控），「换个建议」才真调模型；
// 建议另有 20 次/日上限，超限时后端回落规则建议并带 notice（不报错）。
const suggest = reactive({
  items: [], basis: '', source: 'rule', quota: null, notice: '',
})
const suggestLoading = ref(false)
const suggestExpanded = ref(false)
const visibleSuggestions = computed(() =>
  (suggestExpanded.value ? suggest.items : suggest.items.slice(0, 3)))

async function loadSuggestions(withAi = false) {
  if (!activeAgentId.value) return
  suggestLoading.value = true
  try {
    const { data } = await request.get('/api/agent/suggestions', {
      params: { agent_id: activeAgentId.value, ai: withAi ? 1 : 0 },
    })
    suggest.items = data.items || []
    suggest.basis = data.basis || ''
    suggest.source = data.source || 'rule'
    suggest.quota = data.quota || null
    suggest.notice = data.notice || ''
    suggestExpanded.value = false
  } catch (e) { /* 拦截器已提示 */ } finally { suggestLoading.value = false }
}

async function refreshSuggestions() { await loadSuggestions(true) }

// 点建议 → 填进输入框（用户可改再发）：建议变成对话起点，而不是只读一眼
function useSuggestion(item) { chatText.value = (item && item.text) || item || '' }

// v8.14 P1-1：采纳去向由后端给的 action 决定，前端不自己猜形态。
// practice/review → 落「今日任务」（后端按天按标题幂等）；generate → 直接生成；
// ask → 填进对话框由用户自己发。
const suggestAdopted = reactive({})

function adoptLabel(item) {
  if (item.action === 'generate') return '去生成'
  if (item.action === 'ask') return '去提问'
  return '加入今日任务'
}

async function adoptSuggestion(item) {
  if (!item || !activeAgentId.value) return
  if (item.action === 'ask') { useSuggestion(item); return }
  if (item.action === 'generate') {
    chatText.value = item.text || ''
    await doGenerate((item.cta && item.cta.kind) || 'lecture')
    return
  }
  try {
    const { data } = await request.post('/api/agent/suggestions/adopt', {
      agent_id: activeAgentId.value, action: item.action, text: item.text,
      estimate_min: item.estimate_min, signature: item.signature, kp_id: item.kp_id,
    })
    suggestAdopted[item.signature] = true
    ElMessage.success(data.message || '已加入今日任务')
  } catch (e) { /* 拦截器已提示 */ }
}

async function dismissSuggestion(item) {
  if (!item || !activeAgentId.value) return
  try {
    await request.post('/api/agent/suggestions/feedback', {
      agent_id: activeAgentId.value, verdict: 'useless',
      signature: item.signature, title: item.text,
    })
    suggest.items = suggest.items.filter(x => x !== item)
  } catch (e) { /* 拦截器已提示 */ }
}

async function loadAll() {
  loadingAll.value = true
  try {
    // 暂存计数跟着暂存视图口径：本 Agent 视图只统计该 Agent，避免切 Agent 后数字不动
    const scoped = stageScope.value === 'agent' && activeAgentId.value
    const { data } = await request.get('/api/agent/status',
      { params: scoped ? { agent_id: activeAgentId.value } : {} })
    applyStatus(data)
    // 首屏 activeAgentId 还空时先拿到默认 Agent，再按该 Agent 口径补一次计数，
    // 否则会出现「页签数字是全账号、列表是本 Agent」的短暂错位
    if (stageScope.value === 'agent' && activeAgentId.value && !scoped) {
      const { data: scopedData } = await request.get('/api/agent/status',
        { params: { agent_id: activeAgentId.value } })
      applyStatus(scopedData)
    }
    await Promise.all([loadProfiles(), loadArtifacts(), loadConversations()])
    // 建议要在 profiles 之后：首屏 activeAgentId 由 loadProfiles 回填
    await loadSuggestions()
  } catch (e) { /* 拦截器已提示 */ } finally { loadingAll.value = false }
}

// ── 左：Agent 画像 CRUD ──────────────────────────────────────
async function loadProfiles() {
  try {
    // v8.10：带 include_disabled，停用行才看得见「恢复」按钮；切 Agent 只用 active
    const { data } = await request.get('/api/agent/profiles',
      { params: { include_disabled: 1 } })
    profiles.value = data.items || []
    if (!activeAgentId.value) {
      const actives = profiles.value.filter(p => p.status === 'active')
      const dft = actives.find(p => p.is_default) || actives[0]
      if (dft) activeAgentId.value = dft.id
    }
  } catch (e) { /* 拦截器已提示 */ }
}

// 切 Agent 是切「身份 + 会话 + 暂存视图」：消息清空、暂存与历史重拉、页头跟着换。
// 旧实现只改 activeAgentId，产物列表和页头都不动，用户会以为切换没生效。
async function pickAgent(p) {
  if (p.status !== 'active' || p.id === activeAgentId.value) return
  activeAgentId.value = p.id
  conversationId.value = null
  messages.value = []
  attachments.value = []
  conversations.value = []
  await loadAll()
}

async function toggleStageScope() {
  stageScope.value = stageScope.value === 'agent' ? 'all' : 'agent'
  await loadAll()
}

const profileDialog = ref(false)
const profileSaving = ref(false)
const profileForm = reactive({ id: null, name: '', persona: '', scope: 'learning',
                               memory_enabled: true })

function openProfileCreate() {
  if (status.limits && activeCount.value >= status.limits.max_agents) {
    ElMessage.warning(`最多 ${status.limits.max_agents} 个 Agent，先停用一位`)
    return
  }
  Object.assign(profileForm, { id: null, name: '', persona: '', scope: 'learning',
                               memory_enabled: true })
  memories.value = []
  profileDialog.value = true
}

function openProfileEdit(p) {
  Object.assign(profileForm, {
    id: p.id, name: p.name, persona: p.persona || '', scope: p.scope,
    memory_enabled: p.memory_enabled !== false,
  })
  loadMemories(p.id)
  profileDialog.value = true
}

// 记忆面板逐条操作（v8.16 P1-3）：改/删立即生效，不再等「保存」——
// 此前本地数组只在保存时整类覆盖，用户删一条再取消，删除就悄悄丢了
async function addMemory(g) {
  if (!profileForm.id) return
  let text = ''
  try {
    const r = await ElMessageBox.prompt(`添加一条「${g.label}」`, '新增记忆', {
      confirmButtonText: '添加', cancelButtonText: '取消',
      inputPlaceholder: '如：这学期目标是过四级', inputValidator: v => (v && v.trim().length >= 2) || '至少 2 个字',
    })
    text = (r.value || '').trim()
  } catch (e) { return }
  if (!text) return
  try {
    const { data } = await request.post(
      `/api/agent/profiles/${profileForm.id}/memories`,
      { kind: MEMORY_KIND_BY_KEY[g.key], content: text })
    memories.value.push(data.item)
    ElMessage.success('已添加')
  } catch (e) { /* 拦截器已提示 */ }
}

async function editMemory(m) {
  let text = ''
  try {
    const r = await ElMessageBox.prompt('修改这条记忆', '编辑记忆', {
      confirmButtonText: '保存', cancelButtonText: '取消', inputValue: m.content,
      inputValidator: v => (v && v.trim().length >= 2) || '至少 2 个字',
    })
    text = (r.value || '').trim()
  } catch (e) { return }
  if (!text || text === m.content) return
  try {
    const { data } = await request.patch(
      `/api/agent/profiles/${profileForm.id}/memories/${m.id}`, { content: text })
    Object.assign(m, data.item)
  } catch (e) { /* 拦截器已提示（如与已有条目重复） */ }
}

async function deleteMemory(m) {
  try {
    await request.delete(`/api/agent/profiles/${profileForm.id}/memories/${m.id}`)
    memories.value = memories.value.filter(x => x.id !== m.id)
  } catch (e) { /* 拦截器已提示 */ }
}

// 助手气泡下的「本轮新记住」撤销：DELETE 那条，并把标签从气泡上摘掉
async function undoMemory(mm, msg) {
  try {
    await request.delete(`/api/agent/profiles/${activeAgentId.value}/memories/${mm.id}`)
    msg.memoriesAdded = (msg.memoriesAdded || []).filter(x => x.id !== mm.id)
    ElMessage.success('已撤销这条记忆')
  } catch (e) { /* 拦截器已提示 */ }
}

async function saveProfile() {
  if (!profileForm.name.trim()) { ElMessage.warning('请给 Agent 起个名称'); return }
  profileSaving.value = true
  try {
    const body = {
      name: profileForm.name.trim(),
      persona: profileForm.persona.trim(),
      scope: profileForm.scope,
    }
    if (profileForm.id) {
      // 画像条目已改为逐条即时生效（见 addMemory/editMemory/deleteMemory），
      // 这里不再整类覆盖——两套写入口会让「面板里的旧快照」把别人新增的条目删掉
      body.memory_enabled = !!profileForm.memory_enabled
      await request.put(`/api/agent/profiles/${profileForm.id}`, body)
      ElMessage.success('已保存')
    } else {
      const { data } = await request.post('/api/agent/profiles', body)
      activeAgentId.value = data.item.id
      // 新建即切到新 Agent 的本 Agent 视图，否则「全部」视图下看不到它空空的暂存区
      stageScope.value = 'agent'
      ElMessage.success('已创建')
    }
    profileDialog.value = false
    await Promise.all([loadProfiles(), loadAll()])
  } catch (e) { /* 拦截器已提示 */ } finally { profileSaving.value = false }
}

async function disableProfile(p) {
  try {
    await ElMessageBox.confirm(
      `停用「${p.name}」？其历史产物保留在暂存区可查看。`, '确认停用',
      { confirmButtonText: '停用', cancelButtonText: '取消', type: 'warning' })
  } catch (e) { return }
  try {
    const { data } = await request.delete(`/api/agent/profiles/${p.id}`)
    ElMessage.success(data.message || '已停用')
    if (activeAgentId.value === p.id) activeAgentId.value = null
    await Promise.all([loadProfiles(), loadAll()])
  } catch (e) { /* 拦截器已提示 */ }
}

// v8.10：停用的 Agent 可原样接回来（名称唯一含停用行，改名重建不是等价操作）
async function restoreProfile(p) {
  try {
    const { data } = await request.post(`/api/agent/profiles/${p.id}/restore`)
    ElMessage.success(data.message || '已恢复')
    await Promise.all([loadProfiles(), loadAll()])
  } catch (e) { /* 拦截器已提示 */ }
}

// 卡上「更多」下拉与右键菜单共用（同一批动作只留一处 switch，避免两套入口长歪）
function onAgentCmd(cmd, p) {
  if (cmd === 'export') exportProfile(p)
  else if (cmd === 'share') shareProfile(p)
  else if (cmd === 'disable') disableProfile(p)
}

// 列头「更多」：社区模板 / 导入配置包
function onAgentPackCmd(cmd) {
  if (cmd === 'templates') openTemplates()
  else if (cmd === 'import') pickPack()
}

// ── 中：对话 / 生成 ───────────────────────────────────────────
// 与服务端 engine.agent_chat 同构的附件拼块（本地回显要和落库一致）
function composeUser(text, atts) {
  let out = text
  for (const a of atts.slice(0, 3)) {
    if (a.text && a.text.trim()) out += `\n\n〔附件：${a.name}〕\n${a.text.trim()}`
  }
  return out.slice(0, 20000)
}

// 流式事件落到气泡上：meta 定会话、delta 追加、tool 插过程卡、done 收尾
function applyStreamEvent(ev, msg) {
  if (ev.type === 'meta') {
    conversationId.value = ev.conversation_id
  } else if (ev.type === 'delta') {
    msg.content += ev.delta || ''
    scrollChat()
  } else if (ev.type === 'tool') {
    msg.tools.push({ name: ev.name, ok: ev.ok, summary: ev.summary, preview: ev.preview })
    scrollChat()
  } else if (ev.type === 'done') {
    if (ev.conversation_id) conversationId.value = ev.conversation_id
    msg.degraded = !!ev.degraded
    // v8.16 P1-3：本轮新记住的画像条目（可当场撤销，见 undoMemory）
    msg.memoriesAdded = ev.memories_added || []
  } else if (ev.type === 'error') {
    msg.content += (msg.content ? '\n\n' : '') + (ev.message || 'AI 服务暂不可用，请稍后重试')
  }
}

// ── 对话收发（v8.15：可停止 / 重新生成 / 复制 / 编辑重发）────────────
let chatAbort = null

function stopChat() {
  if (chatAbort) chatAbort.abort()
}

async function sendChat() {
  const text = chatText.value.trim()
  const atts = attachments.value.slice()
  if ((!text && !atts.length) || chatSending.value) return
  if (!activeAgentId.value) { ElMessage.warning('请先选择或新建一个 Agent'); return }
  messages.value.push({ role: 'user', content: composeUser(text, atts) })
  chatText.value = ''
  attachments.value = []
  scrollChat()
  await runChat({ text, atts })
}

// 跑一轮对话；retry=true 是「重新生成」——后端不追加用户句，窗口直接用会话历史
async function runChat({ text, atts, retry = false }) {
  // reactive：流式期间要按分片改 content，必须让这些赋值被 Vue 追踪
  const msg = reactive({ role: 'assistant', content: '', streaming: true, tools: [],
                         degraded: false, stopped: false })
  messages.value.push(msg)
  chatSending.value = true
  chatAbort = new AbortController()

  const base = import.meta.env.VITE_API_BASE_URL || ''
  const headers = { 'Content-Type': 'application/json' }
  const token = localStorage.getItem('token')
  if (token) headers.Authorization = `Bearer ${token}`
  try {
    const resp = await fetch(`${base}/api/agent/chat/stream`, {
      method: 'POST', headers, credentials: 'include', signal: chatAbort.signal,
      body: JSON.stringify({
        agent_id: activeAgentId.value, message: text,
        conversation_id: conversationId.value, retry,
        attachments: atts.map(a => ({ name: a.name, text: a.text })),
      }),
    })
    if (!resp.ok || !resp.body) {
      // 非 2xx 走 Flask 的 JSON 错误体（额度/会话不存在等），别当成流读了
      let m = '发送失败，请稍后重试'
      try { const j = await resp.json(); m = j.message || m } catch (e2) { /* 非 JSON 就沿用默认文案 */ }
      throw new Error(m)
    }
    const reader = resp.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      let idx
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, idx)
        buf = buf.slice(idx + 2)
        for (const line of block.split('\n')) {
          if (!line.startsWith('data:')) continue
          try { applyStreamEvent(JSON.parse(line.slice(5).trim()), msg) } catch (e3) { /* 坏帧跳过 */ }
        }
      }
    }
    if (!msg.content) msg.content = '（本轮没有返回内容，可重试）'
  } catch (e) {
    if (e.name === 'AbortError') {
      // 停止：页面保留已收到的片段；后端在生成器被关闭时把半截回答落库
      msg.stopped = true
      if (!msg.content) msg.content = '（已停止，本轮没有生成内容）'
    } else {
      msg.content += (msg.content ? '\n\n' : '') + `（${e.message || '本条没有回复成功，可稍后重试'}）`
    }
  } finally {
    msg.streaming = false
    chatSending.value = false
    chatAbort = null
    scrollChat()
    // 首句会回填标题，结束顺手刷一次历史列表与产物（工具可能落过产物）
    loadConversations()
  }
}

function copyMessage(m) {
  const text = m.content || ''
  if (!text) return
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text)
      .then(() => ElMessage.success('已复制'))
      .catch(() => ElMessage.warning('复制失败，请手动选择文本'))
  } else {
    ElMessage.warning('当前浏览器不支持一键复制')
  }
}

// 与后端对齐一次消息 id：本轮刚流出来的消息本地没有 id，编辑/重提取不到定位
async function syncMessagesFromServer() {
  if (!conversationId.value) return []
  const { data } = await request.get(`/api/agent/conversations/${conversationId.value}/messages`)
  messages.value = (data.items || []).map(x => ({
    id: x.id, role: x.role, content: x.content, degraded: x.degraded, tools: [],
  }))
  return messages.value
}

// 重新生成最后一轮：删掉最后一问之后的内容（含旧答案），用同一份历史重跑
async function regenerate() {
  if (chatSending.value || !conversationId.value) return
  try {
    const items = await syncMessagesFromServer()
    let lastUser = -1
    for (let k = items.length - 1; k >= 0; k--) {
      if (items[k].role === 'user') { lastUser = k; break }
    }
    if (lastUser < 0) { ElMessage.info('这段会话还没有提问'); return }
    await request.post(`/api/agent/conversations/${conversationId.value}/truncate`,
                       { after_message_id: items[lastUser].id })
    messages.value = items.slice(0, lastUser + 1)
    await runChat({ text: '', atts: [], retry: true })
  } catch (e) { /* 拦截器已提示 */ }
}

// 编辑重发：改完的文本作为新提问重发，该条及其后的消息一并移除（后端同样截断）
async function editResend(m, i) {
  if (chatSending.value || !conversationId.value) return
  let text = ''
  try {
    const r = await ElMessageBox.prompt('修改后重新发送；该条之后的消息会一并移除', '编辑重发', {
      confirmButtonText: '重发', cancelButtonText: '取消', inputValue: m.content,
      inputValidator: v => (v && v.trim()) || '内容不能为空',
    })
    text = (r.value || '').trim()
  } catch (e) { return }
  try {
    let prevId
    if (m.id != null) {
      const prev = messages.value[i - 1]
      prevId = prev && prev.id != null ? prev.id : 0
    } else {
      // 本轮刚发的消息还没有 id：先对齐一次，再按内容定位
      const items = await syncMessagesFromServer()
      const idx = items.findIndex(x => x.role === 'user' && x.content === m.content)
      if (idx < 0) { ElMessage.warning('这条消息还没落库，请稍后再试'); return }
      const prev = idx > 0 ? items[idx - 1] : null
      prevId = prev && prev.id != null ? prev.id : 0
      i = idx
    }
    await request.post(`/api/agent/conversations/${conversationId.value}/truncate`,
                       { after_message_id: prevId })
    messages.value = messages.value.slice(0, i)
    chatText.value = text
    await sendChat()
  } catch (e) { /* 拦截器已提示 */ }
}

async function uploadAttach(file) {
  if (attachments.value.length >= 3) {
    ElMessage.warning('附件最多 3 件，先移除一个再传')
    return
  }
  const fd = new FormData()
  fd.append('file', file)
  attUploading.value = true
  try {
    const { data } = await request.post('/api/agent/attach', fd, { timeout: 30000 })
    attachments.value.push({ name: data.name, text: data.text })
  } catch (e) { /* 拦截器已提示（格式不支持/空内容等后端均有 message） */ } finally {
    attUploading.value = false
  }
}

function pickFiles() { fileInput.value && fileInput.value.click() }

async function onFilePicked(ev) {
  for (const f of ev.target.files) await uploadAttach(f)
  ev.target.value = ''   // 同名文件二次选择也要能再触发 change
}

// 暂存产物→附件：不上传，拉详情直接取正文（多行卡列表里没有 content）
async function insertToChat(a) {
  if (!a) return
  if (attachments.value.length >= 3) { ElMessage.warning('附件最多 3 件'); return }
  if (attachments.value.some(at => at.artifactId === a.id)) {
    ElMessage.info('该产物已在附件区')
    return
  }
  try {
    const { data } = await request.get(`/api/agent/artifacts/${a.id}`)
    if (!data.item.content?.trim()) { ElMessage.warning('该产物正文为空'); return }
    attachments.value.push({
      name: `${data.item.title || a.kind}.md`, text: data.item.content,
      artifactId: a.id,
    })
  } catch (e) { /* 拦截器已提示 */ }
}

function onArtDragStart(ev, a) {
  // 自定义 MIME 在部分浏览器 dragover 期读不到，干脆只走 drop 期；把卡片对象
  // 直接序列化带走，省掉再按 id 反查页签列表那一步
  ev.dataTransfer.setData('application/x-agent-artifact', JSON.stringify({ id: a.id }))
  ev.dataTransfer.effectAllowed = 'copy'
}

async function onChatDrop(ev) {
  chatDragOver.value = false
  let hit = null
  try {
    const raw = ev.dataTransfer.getData('application/x-agent-artifact')
    if (raw) {
      const id = JSON.parse(raw).id
      hit = artifacts.value.find(x => x.id === id)
    }
  } catch (e) { /* 不是本应用拖的，当普通文件处理 */ }
  if (hit) { await insertToChat(hit); return }
  const files = [...(ev.dataTransfer.files || [])]
  if (files.length) for (const f of files) await uploadAttach(f)
}

function scrollChat() {
  nextTick(() => {
    if (chatScroll.value) chatScroll.value.scrollTop = chatScroll.value.scrollHeight
  })
}

// 生成入口已并入对话框：以输入框文字为主题，下拉选形态直接生成；
// 建议/报告可留空主题，其余形态必填（与后端 enqueue 的校验一致）。
// v8.17 P1-4：改为「受理即返回 + 轮询」——POST /agent/generate/jobs 只落一份
// 「生成中」占位产物就回 202，进度靠轮询原地更新气泡。长文档（教案/讲义，后端
// 最长 180 秒）不再顶着前端超时：请求断了也能在暂存区看到那份稿在生成。
const GEN_POLL_MS = 2000
const GEN_POLL_MAX_MS = 15 * 60 * 1000

function sleep(ms) { return new Promise(resolve => setTimeout(resolve, ms)) }

async function pollGenJob(jobId, holder, label) {
  const t0 = Date.now()
  for (;;) {
    const { data } = await request.get(`/api/agent/generate/jobs/${jobId}`)
    if (data.status === 'done') {
      const title = data.artifact?.title || label
      holder.content = `已生成《${title}》${data.error ? '（模型降级，已按大纲成稿）' : ''}，已放入右侧暂存区。`
      return
    }
    if (data.status === 'failed') {
      holder.content = `（生成失败：${data.error || '可稍后重试'}）`
      return
    }
    if (data.status === 'cancelled') {
      holder.content = '（已取消生成）'
      return
    }
    const secs = Math.round((Date.now() - t0) / 1000)
    holder.content = data.status === 'running'
      ? `正在生成《${label}》…（已用 ${secs} 秒）`
      : `排队中…（已等 ${secs} 秒）`
    if (Date.now() - t0 > GEN_POLL_MAX_MS) {
      holder.content = '（等待超时，仍在后台生成：稍后点右上「刷新」，成稿会出现在右侧暂存区）'
      return
    }
    await sleep(GEN_POLL_MS)
  }
}

async function doGenerate(kind) {
  if (genSending.value || !activeAgentId.value) return
  const topic = chatText.value.trim()
  const label = status.kind_names?.[kind] || kind
  if (!topic && kind !== 'advice' && kind !== 'report') {
    ElMessage.warning('请先在对话框输入要生成的主题')
    return
  }
  genSending.value = true
  const echo = topic ? `生成一份「${label}」：${topic}` : `生成一份「${label}」`
  messages.value.push({ role: 'user', content: echo })
  chatText.value = ''
  // 占位气泡：轮询期间原地改写，不做「发一条 → 再补一条」的双行噪音；
  // streaming=true 顺带把「复制/重新生成」动作藏起来，避免生成中触发二次请求
  const holder = reactive({
    role: 'assistant', content: `正在生成《${label}》…`, generating: true, streaming: true,
  })
  messages.value.push(holder)
  scrollChat()
  let jobId = null
  try {
    const { data } = await request.post('/api/agent/generate/jobs', {
      kind, topic, agent_id: activeAgentId.value, conversation_id: conversationId.value,
    })
    jobId = data.job?.id
    // 溢出如实回传：以前旧草稿被静默转进「已丢弃」，用户只会觉得「东西凭空少了」
    if (data.trimmed) {
      ElMessage.warning(`暂存区（上限 ${status.limits?.max_draft || 100} 份）已满，最早的 ${data.trimmed} 份草稿转入「已丢弃」页签，可去那里查看`)
    }
    stageStatus.value = 'draft'
    stageScope.value = 'agent'
    await loadArtifacts()          // 让「生成中」占位卡片立刻出现在右侧
    await pollGenJob(jobId, holder, label)
  } catch (e) {
    holder.content = `（生成没有成功：${e?.response?.data?.message || '可稍后重试'}）`
    // 受理成功但轮询失败：作业还在后台，如实说「稍后刷新」而不是让用户重生成第二份
    if (jobId) holder.content = '（进度查询失败，后台仍在生成：稍后点右上「刷新」查看暂存区）'
  } finally {
    holder.generating = false
    holder.streaming = false
    genSending.value = false
    await loadArtifacts()
    scrollChat()
  }
}

// ── 历史对话（升级批）───────────────────────────────────────
async function loadConversations() {
  if (!activeAgentId.value) { conversations.value = []; return }
  const my = ++historySeq
  historyLoading.value = true
  try {
    const { data } = await request.get('/api/agent/conversations', {
      params: { agent_id: activeAgentId.value, limit: 30 },
    })
    if (my !== historySeq) return          // 旧请求晚到：丢弃，别覆盖新 Agent 的列表
    conversations.value = data.items || []
  } catch (e) { /* 拦截器已提示 */ } finally {
    if (my === historySeq) historyLoading.value = false
  }
}

function openHistory() {
  historyDrawer.value = true
  loadConversations()
}

async function openConversation(c) {
  try {
    const { data } = await request.get(`/api/agent/conversations/${c.id}/messages`)
    conversationId.value = c.id
    messages.value = (data.items || []).map(m => ({
      // v8.15：保留消息 id，「编辑重发 / 重新生成」要靠它定位截断点
      id: m.id, role: m.role, content: m.content, degraded: m.degraded, tools: [],
    }))
    historyDrawer.value = false
    scrollChat()
  } catch (e) { /* 拦截器已提示 */ }
}

// 新对话立刻落一个空会话：刷新页面也能回到它（用户点名的问题就是「刷新就丢」）
async function newConversation() {
  try {
    const { data } = await request.post('/api/agent/conversations',
      { agent_id: activeAgentId.value })
    conversationId.value = data.item.id
    messages.value = []
    attachments.value = []
    historyDrawer.value = false
    await loadConversations()
  } catch (e) { /* 拦截器已提示 */ }
}

async function renameConv(c) {
  let title = ''
  try {
    const r = await ElMessageBox.prompt('新的会话标题', '重命名', {
      confirmButtonText: '保存', cancelButtonText: '取消',
      inputValue: c.title, inputValidator: v => (v && v.trim()) || '标题不能为空',
    })
    title = (r.value || '').trim()
  } catch (e) { return }
  try {
    await request.patch(`/api/agent/conversations/${c.id}`, { title })
    ElMessage.success('已重命名')
    await loadConversations()
  } catch (e) { /* 拦截器已提示 */ }
}

async function removeConv(c) {
  try {
    await ElMessageBox.confirm(
      `删除会话「${c.title}」？对话记录会一并删除，暂存区里的产物不受影响。`, '确认删除',
      { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' })
  } catch (e) { return }
  try {
    await request.delete(`/api/agent/conversations/${c.id}`)
    ElMessage.success('已删除')
    if (conversationId.value === c.id) {
      conversationId.value = null
      messages.value = []
    }
    await loadConversations()
  } catch (e) { /* 拦截器已提示 */ }
}

// ── 右：暂存区动作 ───────────────────────────────────────────
async function loadArtifacts() {
  const my = ++artSeq
  stageLoading.value = true
  try {
    const params = { status: stageStatus.value, limit: 50 }
    if (stageScope.value === 'agent' && activeAgentId.value) {
      params.agent_id = activeAgentId.value
    }
    const { data } = await request.get('/api/agent/artifacts', { params })
    if (my !== artSeq) return              // 切页签/切 Agent 后旧响应不得回填
    artifacts.value = data.items || []
    if (deepLinkId.value && stageStatus.value === 'draft') {
      const hit = artifacts.value.find(a => a.id === deepLinkId.value)
      if (hit) {
        deepLinkId.value = null
        openArtifact(hit)
      }
    }
  } catch (e) { /* 拦截器已提示 */ } finally {
    if (my === artSeq) stageLoading.value = false
  }
}

const artifactDialog = ref(false)
const artEditing = ref(false)
const artSaving = ref(false)
const artifactView = reactive({})

async function openArtifact(a) {
  try {
    const { data } = await request.get(`/api/agent/artifacts/${a.id}`)
    Object.assign(artifactView, data.item)
    artEditing.value = false
    artifactDialog.value = true
  } catch (e) { /* 拦截器已提示 */ }
}

async function saveArtifact() {
  artSaving.value = true
  try {
    const { data } = await request.put(`/api/agent/artifacts/${artifactView.id}`, {
      title: artifactView.title, content: artifactView.content,
    })
    Object.assign(artifactView, data.item)
    ElMessage.success('已保存')
    loadArtifacts()
  } catch (e) { /* 拦截器已提示 */ } finally { artSaving.value = false }
}

async function exportArtifact(a, fmt) {
  try {
    const res = await request.get(`/api/agent/artifacts/${a.id}/export.${fmt}`,
      { responseType: 'blob', timeout: 60000 })
    const url = URL.createObjectURL(res.data)
    const el = document.createElement('a')
    el.href = url
    // mm 是「思维导图」独立 md，与后端 export_artifact 落盘名同构；其余走 .fmt
    const stem = (a.title || 'agent-artifact').replace(/[\\/:*?"<>|]/g, '_')
    el.download = fmt === 'mm' ? `${stem}-思维导图.md` : `${stem}.${fmt}`
    document.body.appendChild(el)
    el.click()
    el.remove()
    URL.revokeObjectURL(url)
    ElMessage.success(`已导出 ${fmt.toUpperCase()} 文件`)
  } catch (e) {
    // blob 响应里 500 的 message 也在 data 里，但拦截器已统一提示，这里不重复弹窗
  }
}

const importDialog = ref(false)
const importing = ref(false)
const importForm = reactive({ id: null, title: '', subject: '', difficulty: '' })

function openImport(a) {
  Object.assign(importForm, { id: a.id, title: a.title, subject: '', difficulty: '' })
  importDialog.value = true
}

async function doImport() {
  importing.value = true
  try {
    const { data } = await request.post(`/api/agent/artifacts/${importForm.id}/import`, {
      subject: importForm.subject || undefined, difficulty: importForm.difficulty || undefined,
    })
    ElMessage.success(data.message || '已存入资料空间')
    importDialog.value = false
    artifactDialog.value = false
    await Promise.all([loadArtifacts(), loadAll()])
  } catch (e) { /* 拦截器已提示 */ } finally { importing.value = false }
}

async function discardArtifact(a) {
  try {
    await ElMessageBox.confirm(`丢弃「${a.title}」？丢弃后可在「已丢弃」页签找回查看。`,
      '确认丢弃', { confirmButtonText: '丢弃', cancelButtonText: '取消', type: 'warning' })
  } catch (e) { return }
  try {
    await request.delete(`/api/agent/artifacts/${a.id}`)
    ElMessage.success('已丢弃')
    await Promise.all([loadArtifacts(), loadAll()])
  } catch (e) { /* 拦截器已提示 */ }
}

// ── 补丁四：卡片右键菜单 ────────────────────────────────────
const artMenu = reactive({ visible: false, x: 0, y: 0, item: null })

function openArtMenu(ev, a) {
  // 视口夹取：菜单贴着鼠标弹，但贴右边/下边时整体回推，否则会跑到屏幕外点不到
  // v8.9 菜单多出同步/分享四项，高度按 560 预留（教师可见项最多）
  const W = 210, H = 560
  const x = Math.max(8, Math.min(ev.clientX, window.innerWidth - W - 8))
  const y = Math.max(8, Math.min(ev.clientY, window.innerHeight - H - 8))
  closeProfileMenu()
  Object.assign(artMenu, { visible: true, x, y, item: a })
}

// 复制正文：产物 content 在列表里没有（只有 content_len），按需拉详情再复制
async function copyArtifact(a) {
  try {
    let text = a.content
    if (!text) {
      const { data } = await request.get(`/api/agent/artifacts/${a.id}`)
      text = data.item?.content || ''
    }
    if (!text) { ElMessage.warning('这份产物没有正文'); return }
    await copyText(text)
    ElMessage.success('已复制正文')
  } catch (e) { ElMessage.warning('复制失败，请打开后再复制') }
}

async function renameArtifact(a) {
  let title = ''
  try {
    const r = await ElMessageBox.prompt('新的标题', '重命名产物', {
      confirmButtonText: '保存', cancelButtonText: '取消', inputValue: a.title,
      inputValidator: v => (v && v.trim()) || '标题不能为空',
    })
    title = (r.value || '').trim()
  } catch (e) { return }
  try {
    await request.put(`/api/agent/artifacts/${a.id}`, { title })
    ElMessage.success('已重命名')
    await loadArtifacts()
    if (artifactDialog.value && artifactView.id === a.id) artifactView.title = title
  } catch (e) { /* 拦截器已提示 */ }
}

// 回看这份产物是哪轮对话里出来的（产物只留 conversation_id，没有就藏入口）
async function openSourceConversation(a) {
  historyDrawer.value = true
  await loadConversations()
  await openConversation({ id: a.conversation_id })
}

function closeArtMenu() { artMenu.visible = false }

function menuDo(fn) {
  closeArtMenu()
  fn && fn()
}

function goMaterial(a) {
  if (a.material_id) router.push('/learning/materials?material=' + a.material_id)
}

// ── Agent 卡片右键菜单（与产物菜单同款视口夹取/关闭逻辑，样式也同一套）──
const profileMenu = reactive({ visible: false, x: 0, y: 0, item: null })

function openProfileMenu(ev, p) {
  // 菜单最多 6 项（含分段线），按 320 预留高度；贴右/下边时整体回推
  const W = 200, H = 320
  const x = Math.max(8, Math.min(ev.clientX, window.innerWidth - W - 8))
  const y = Math.max(8, Math.min(ev.clientY, window.innerHeight - H - 8))
  closeArtMenu()   // 两个菜单不同时挂着，否则点哪个都像没关掉另一个
  Object.assign(profileMenu, { visible: true, x, y, item: p })
}

function closeProfileMenu() { profileMenu.visible = false }

function profileMenuDo(fn) {
  closeProfileMenu()
  fn && fn()
}

// ── v8.9：关系更强 / 导入导出 / 共享 / 同步 ──────────────────────
// 同步进考试与作业属教务动作，入口只给教师：后端也会再判一次（不靠前端）。
const isTeacher = computed(() => auth.user?.role === 'teacher')

async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text)
    return
  }
  // 非安全上下文（http 局域网）没有 clipboard API，退回 textarea 方案
  const ta = document.createElement('textarea')
  ta.value = text
  ta.style.position = 'fixed'
  ta.style.opacity = '0'
  document.body.appendChild(ta)
  ta.select()
  document.execCommand('copy')
  document.body.removeChild(ta)
}

function downloadJson(data, filename) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const el = document.createElement('a')
  el.href = url
  el.download = filename
  document.body.appendChild(el)
  el.click()
  el.remove()
  URL.revokeObjectURL(url)
}

async function makeDefault(p) {
  try {
    await request.post(`/api/agent/profiles/${p.id}/default`)
    ElMessage.success('已设为默认 Agent，换设备登录仍会选中它')
    await loadAll()
  } catch (e) { /* 拦截器已提示 */ }
}

async function exportProfile(p) {
  try {
    const { data } = await request.get(`/api/agent/profiles/${p.id}/export.json`)
    downloadJson(data, `agent-${(p.name || 'profile').replace(/[\\/:*?"<>|]/g, '_')}.json`)
    ElMessage.success('已导出配置包')
  } catch (e) { /* 拦截器已提示 */ }
}

async function exportArtifactPack() {
  try {
    const params = stageScope.value === 'agent' && activeAgentId.value
      ? { agent_id: activeAgentId.value } : {}
    const { data } = await request.get('/api/agent/artifacts/export.json', { params })
    downloadJson(data, 'agent-artifacts.json')
    ElMessage.success(`已导出 ${data.count || 0} 份产物`)
  } catch (e) { /* 拦截器已提示 */ }
}

const packInput = ref(null)
function pickPack() { packInput.value && packInput.value.click() }

// 配置包与产物包共用一个入口：按 items 是否存在分流（两个 schema 的判别字段）
async function onPackPicked(ev) {
  const file = ev.target.files && ev.target.files[0]
  ev.target.value = ''
  if (!file) return
  let data
  try {
    data = JSON.parse(await file.text())
  } catch (e) {
    ElMessage.error('不是有效的 JSON 配置文件')
    return
  }
  try {
    if (Array.isArray(data && data.items)) {
      const { data: r } = await request.post('/api/agent/artifacts/import', {
        ...data, agent_id: activeAgentId.value || undefined,
      })
      ElMessage.success(r.message || '产物已导入暂存区')
      await loadAll()
    } else {
      const { data: r } = await request.post('/api/agent/profiles/import', data)
      ElMessage.success(r.message || '配置已导入')
      if (r.item && r.item.id) activeAgentId.value = r.item.id
      await Promise.all([loadProfiles(), loadAll()])
    }
  } catch (e) { /* 拦截器已提示 */ }
}

// 社区模板 / 我分享过的 / 产物分享 / 只读链接：整摊逻辑在 composables/useAgentShare.js
// （v8.11 拆分，纯搬家零行为改动）。依赖注入是为了不复制 fmtTime/copyText 的第二套口径。
const {
  tmplDrawer, tmplTab, tmplLoading, templates, myShares, shareLoading,
  openTemplates, revokeShare, goPost, forkTemplate,
  shareProfile, shareArtifact, copyShareLink,
  sharedDialog, sharedView, loadShared, copySharedText,
} = useAgentShare({
  fmtTime,
  copyText,
  onAgentPicked: (id) => { activeAgentId.value = id },
  reload: () => Promise.all([loadProfiles(), loadAll()]),
})

// 同步到考试/作业：只建草稿，成功后弹窗内直接跳原模块的编辑页
const syncDialog = ref(false)
const syncArtifact = ref(null)
const syncTarget = ref('exam')

function openSync(a, target) {
  syncArtifact.value = a
  syncTarget.value = target
  syncDialog.value = true
}

function onWinClick() { closeArtMenu(); closeProfileMenu() }

function onWinKey(ev) {
  if (ev.key === 'Escape') { closeArtMenu(); closeProfileMenu() }
}

function bindMenuClose() {
  window.addEventListener('click', onWinClick)
  window.addEventListener('keydown', onWinKey)
}

function unbindMenuClose() {
  window.removeEventListener('click', onWinClick)
  window.removeEventListener('keydown', onWinKey)
}

onMounted(async () => {
  bindMenuClose()
  // 通知深链（?artifact=）可能指向别的 Agent 的产物：先放宽到「全部」再加载，
  // 否则本 Agent 视图里找不到它，深链就白给了
  if (deepLinkId.value) stageScope.value = 'all'
  // 进页只加载状态与暂存，不自动外呼：AI 调用有成本，生成时机交给用户
  await loadAll()
  // v8.9 只读分享链接：/agent?shared=<token>，登录后直接弹出快照
  if (route.query.shared) loadShared(String(route.query.shared))
})

// 同一页内分享链接再换一个 token（复制链接后原地重开）也要生效
watch(() => route.query.shared, (v) => {
  if (v) loadShared(String(v))
})

onBeforeUnmount(unbindMenuClose)
</script>

<style scoped>
.agent-page { padding: 16px 20px; }
.page-head {
  display: flex; align-items: center; justify-content: space-between;
  flex-wrap: wrap; gap: 8px; margin-bottom: 12px;
}
.head-left { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.head-title {
  margin: 0; font-size: 19px; display: flex; align-items: center; gap: 6px;
  color: var(--el-text-color-primary);
}
.head-sub { font-size: 13px; color: var(--el-text-color-secondary); display: flex; align-items: center; gap: 6px; }
.head-right { display: flex; align-items: center; gap: 10px; }
.head-quota { font-size: 12px; color: var(--el-text-color-secondary); }

.ws-grid {
  display: grid; grid-template-columns: 250px minmax(0, 1fr) 330px; gap: 12px;
  align-items: start;
}
@media (max-width: 1100px) { .ws-grid { grid-template-columns: 1fr; } }
.ws-col {
  background: var(--el-bg-color-overlay); border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px; padding: 12px;
}
.col-title {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px; font-size: 14px; font-weight: 600;
  color: var(--el-text-color-primary); margin-bottom: 10px;
}
/* 标题不参与压缩：按钮多了宁可换行，也别把「我的 Agent」挤成两行 */
.col-title-text { margin-right: auto; white-space: nowrap; }

/* 左列 */
.col-agents { max-height: calc(100vh - 150px); overflow-y: auto; }
.agent-card {
  border: 1px solid var(--el-border-color-lighter); border-radius: 8px;
  padding: 10px; margin-bottom: 10px; cursor: pointer; transition: border-color .15s;
}
.agent-card:hover { border-color: var(--el-color-primary-light-5); }
.agent-card.active { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.agent-name { font-size: 14px; font-weight: 600; display: flex; align-items: center; gap: 6px; }
.agent-name-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.agent-meta { display: flex; align-items: center; gap: 8px; margin: 4px 0; font-size: 12px; color: var(--el-text-color-secondary); }
.agent-persona {
  font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.5;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
/* 动作行只留「编辑 / 设为默认 / 更多」，允许换行兜底窄栏 */
.agent-ops { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: 2px; margin-top: 2px; }

/* 中列 */
.col-chat { display: flex; flex-direction: column; gap: 12px; }

.chat-box {
  border: 1px solid var(--el-border-color-lighter); border-radius: 8px;
  display: flex; flex-direction: column; min-height: 320px;
  transition: border-color .15s, box-shadow .15s;
}
/* 补丁四：拖拽悬停时整框高亮，提示可松手 */
.chat-box.dragover {
  border-color: var(--el-color-primary);
  box-shadow: inset 0 0 0 2px var(--el-color-primary-light-7);
}
.chat-msgs { flex: 1; overflow-y: auto; max-height: 46vh; padding: 12px; }
.chat-welcome { font-size: 13px; color: var(--el-text-color-secondary); text-align: center; padding: 24px 12px; }
.chat-msg { display: flex; margin-bottom: 10px; }
.chat-msg.user { justify-content: flex-end; }
.chat-msg.assistant { justify-content: flex-start; }
.msg-bubble {
  max-width: 82%; padding: 8px 12px; border-radius: 10px; font-size: 13px; line-height: 1.6;
  background: var(--el-fill-color-light); color: var(--el-text-color-primary);
  white-space: pre-wrap; word-break: break-word;
}
.chat-msg.user .msg-bubble { background: var(--el-color-primary-light-8); white-space: pre-wrap; }
.chat-msg.assistant .msg-bubble { white-space: normal; }
.msg-degraded { font-size: 12px; color: var(--el-color-warning); margin-top: 4px; }
/* v8.16 P1-3：抽取回执行（本轮新记住的画像条目，可点 × 撤销） */
.msg-mem {
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px; margin-top: 4px;
  font-size: 12px; color: var(--el-text-color-secondary);
}
.mem-switch {
  display: flex; align-items: center; gap: 6px; margin-bottom: 4px;
  font-size: 12px; color: var(--el-text-color-secondary);
}
/* v8.15 消息级动作：悬停才出现，静态视图不吵闹；用户消息的按钮放在气泡左侧 */
.msg-ops { display: none; align-items: flex-end; margin: 0 2px; }
.chat-msg:hover .msg-ops { display: inline-flex; }
.chat-msg.user .msg-ops { order: -1; }
.thinking { color: var(--el-text-color-secondary); }
.chat-input {
  display: flex; gap: 8px; align-items: flex-end; padding: 10px;
  border-top: 1px solid var(--el-border-color-lighter);
}
.att-btn { flex-shrink: 0; height: 32px; }
.att-chips {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px;
  padding: 8px 10px 0;
}
.att-chips .el-tag { max-width: 220px; overflow: hidden; text-overflow: ellipsis; }
.att-tip { font-size: 12px; color: var(--el-text-color-secondary); }

.gen-btn { flex-shrink: 0; }
.chat-text { flex: 1; }

/* 右列 */
.col-stage { display: flex; flex-direction: column; max-height: calc(100vh - 150px); }
.stage-list { flex: 1; overflow-y: auto; margin-top: 10px; padding-right: 2px; }
.art-card {
  border: 1px solid var(--el-border-color-lighter); border-radius: 8px;
  padding: 10px; margin-bottom: 10px; cursor: context-menu;
}
.art-card:active { opacity: .7; }   /* 按住拖动时给点反馈 */
.art-head { display: flex; align-items: center; gap: 8px; }
.art-title {
  font-size: 13px; font-weight: 600; color: var(--el-text-color-primary);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.art-meta { display: flex; flex-wrap: wrap; gap: 4px; font-size: 12px; color: var(--el-text-color-secondary); margin: 4px 0 6px; }
.art-origin { color: var(--el-color-info); }
.art-err { color: var(--el-color-danger); }
.art-gen { color: var(--el-color-warning); }
.art-ops { display: flex; align-items: center; gap: 2px; flex-wrap: wrap; }
.art-linked { margin-left: auto; }

/* 对话框内 */
.art-view-meta {
  display: flex; align-items: center; gap: 10px; font-size: 12px;
  color: var(--el-text-color-secondary); margin-bottom: 8px;
}
.art-view-body {
  max-height: 56vh; overflow-y: auto; font-size: 13px; line-height: 1.7;
  border: 1px solid var(--el-border-color-lighter); border-radius: 6px; padding: 12px;
}
.import-tip { font-size: 12px; color: var(--el-text-color-secondary); }

/* 补丁四：自绘右键菜单（fixed 跟随鼠标，z-index 压过卡片流）
   Agent 卡片右键菜单与产物菜单是同一种控件，合并选择器共用一套样式 */
.art-menu, .agent-menu {
  position: fixed; z-index: 3000; min-width: 168px; padding: 4px 0;
  background: var(--el-bg-color-overlay); border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px; box-shadow: var(--el-box-shadow-light);
}
.art-menu-head, .agent-menu-head {
  font-size: 12px; color: var(--el-text-color-secondary); padding: 6px 14px 4px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 240px;
}
.art-menu-item, .agent-menu-item { font-size: 13px; padding: 7px 14px; cursor: pointer; }
.art-menu-item:hover, .agent-menu-item:hover { background: var(--el-fill-color-light); }
.art-menu-item.ok, .agent-menu-item.ok { color: var(--el-color-success); }
.art-menu-item.danger, .agent-menu-item.danger { color: var(--el-color-danger); }
.art-menu-sep, .agent-menu-sep { height: 1px; margin: 4px 0; background: var(--el-border-color-lighter); }

/* ── 升级批：对话工具条 / 工具过程卡 / 历史抽屉 / 记忆面板 ── */
.chat-toolbar {
  display: flex; align-items: center; gap: 6px; padding: 0 2px 6px;
  font-size: 12px; color: var(--el-text-color-secondary);
}
.conv-hint { margin-left: auto; font-size: 12px; color: var(--el-text-color-placeholder); }

.tool-cards { display: flex; flex-direction: column; gap: 4px; margin-bottom: 6px; }
.tool-card {
  display: flex; align-items: center; gap: 6px; font-size: 12px;
  padding: 4px 8px; border-radius: 6px; line-height: 1.4;
  background: var(--el-fill-color-lighter);
  border: 1px solid var(--el-border-color-lighter);
  color: var(--el-text-color-secondary);
}
.tool-card.fail { color: var(--el-color-danger); border-color: var(--el-color-danger-light-7); }
.tool-sum { color: var(--el-text-color-placeholder); }
.caret { display: inline-block; margin-left: 2px; animation: blink 1s steps(2) infinite; }
@keyframes blink { 50% { opacity: 0 } }
@media (prefers-reduced-motion: reduce) { .caret { animation: none } }

.hist-list { display: flex; flex-direction: column; gap: 8px; }
.hist-item {
  border: 1px solid var(--el-border-color-lighter); border-radius: 8px;
  padding: 8px 10px; cursor: pointer; transition: border-color .15s;
}
.hist-item:hover { border-color: var(--el-color-primary-light-5); }
.hist-item.active { border-color: var(--el-color-primary); }
.hist-head { display: flex; align-items: baseline; gap: 8px; }
.hist-title {
  font-size: 13px; font-weight: 600; color: var(--el-text-color-primary);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1;
}
.hist-count { font-size: 12px; color: var(--el-text-color-placeholder); }
.hist-meta { font-size: 12px; color: var(--el-text-color-placeholder); margin-top: 2px; }
.hist-preview {
  font-size: 12px; color: var(--el-text-color-secondary); margin-top: 4px;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.hist-ops { display: flex; justify-content: flex-end; gap: 2px; margin-top: 2px; }

.mem-panel { width: 100%; max-height: 320px; overflow-y: auto; }
.mem-tip { font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.5; margin-bottom: 8px; }
.mem-group { border-top: 1px dashed var(--el-border-color-lighter); padding: 6px 0; }
.mem-head { display: flex; align-items: center; justify-content: space-between; }
.mem-label { font-size: 13px; font-weight: 600; color: var(--el-text-color-primary); }
.mem-item { display: flex; align-items: center; gap: 6px; padding: 2px 0; }
.mem-text { flex: 1; font-size: 12px; color: var(--el-text-color-regular); line-height: 1.5; }
.mem-empty { font-size: 12px; color: var(--el-text-color-placeholder); }

/* ── 暗色模式（html.dark）局部分支 ──
   三栏卡片/右键菜单底色、lighter 边框、loading 遮罩已由 style.css .dark
   补齐 el 变量；这里只修页面内两处浅色调色板不适配暗色的点 */
/* 选中卡高亮：primary-light-9 是浅蓝，暗色下白字上浅底会隐形，换靛蓝半透 tint */
.dark .agent-card.active { background: rgba(99, 102, 241, 0.15); }
/* 用户消息气泡同理用 primary-light-8 浅底，换深色 tint 配浅字 */
.dark .chat-msg.user .msg-bubble { background: rgba(99, 102, 241, 0.32); color: var(--text-secondary); }
/* segmented 页签：选中滑块默认取 --el-bg-color 与暗色卡底同色会糊成一团，显式给主题色 */
.dark .agent-page :deep(.el-segmented) {
  --el-segmented-bg-color: rgba(148, 163, 184, 0.08);
  --el-segmented-color: var(--text-muted);
  --el-segmented-item-selected-bg-color: #6366f1;
  --el-segmented-item-selected-color: #ffffff;
}

/* ── 今日建议卡（v8.12 P0-1）───────────────────────────── */
.suggest-card {
  border: 1px solid var(--el-border-color-lighter); border-radius: 8px;
  padding: 8px 10px; margin-bottom: 8px; background: var(--el-fill-color-blank);
}
.suggest-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.suggest-title {
  display: inline-flex; align-items: center; gap: 4px;
  font-size: 13px; font-weight: 600;
}
.suggest-quota { margin-left: auto; font-size: 12px; color: var(--el-text-color-secondary); }
.suggest-notice { margin-top: 4px; font-size: 12px; color: var(--el-color-warning); }
.suggest-list { list-style: none; margin: 6px 0 0; padding: 0; }
.suggest-list li {
  display: flex; gap: 6px; padding: 4px 6px; border-radius: 6px;
  font-size: 13px; line-height: 1.5; cursor: pointer; align-items: flex-start;
}
.suggest-list li:hover { background: var(--el-fill-color-light); }
.suggest-idx { color: var(--el-color-primary); font-weight: 600; }
.suggest-text { flex: 1; word-break: break-all; }
/* v8.14：建议的「为什么给这条」小字 + 右侧采纳/不感兴趣 */
.suggest-why { display: block; margin-top: 2px; font-size: 12px; color: var(--el-text-color-secondary); }
.suggest-ops { display: inline-flex; align-items: center; gap: 2px; flex-shrink: 0; }
.suggest-empty { margin-top: 6px; font-size: 12px; color: var(--el-text-color-secondary); }
.suggest-foot { display: flex; align-items: center; gap: 4px; margin-top: 4px; }
.suggest-basis {
  max-height: 320px; overflow: auto; font-size: 12px; line-height: 1.6;
  white-space: pre-wrap;
}
</style>
