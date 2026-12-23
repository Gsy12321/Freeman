// v8.11：Agent 分享/社区模板这一摊的编排（从 AgentWorkspace.vue 抽出）。
//
// 抽出的理由与「只搬不改」的边界：这组逻辑（社区模板列表、我分享过的、撤回、套用、
// 产物分享、只读链接查看）只依赖 request/路由/提示，与工作台的对话、暂存区状态无
// 耦合，放在 1600 行的单文件里纯属让版本库的 diff 变糊。
//
// 依赖仍由父组件注入（`fmtTime`/`copyText`/`onAgentPicked`/`reload`），不在这里
// 复制第二套口径：时间格式与剪贴板降级方案在工作台里已经有一份，重复实现迟早分家。
import { ref, reactive } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRouter } from 'vue-router'
import request from '../utils/request'

export function useAgentShare({ fmtTime, copyText, onAgentPicked, reload }) {
  const router = useRouter()

  // 社区模板：他人分享的 Agent 配置，一键套用成自己的新 Agent
  const tmplDrawer = ref(false)
  const tmplTab = ref('community')
  const tmplLoading = ref(false)
  const templates = ref([])
  const myShares = ref([])
  const shareLoading = ref(false)

  async function openTemplates() {
    tmplDrawer.value = true
    await Promise.all([loadTemplates(), loadMyShares()])
  }

  async function loadTemplates() {
    tmplLoading.value = true
    try {
      const { data } = await request.get('/api/agent/shared/templates')
      templates.value = data.items || []
    } catch (e) { /* 拦截器已提示 */ } finally { tmplLoading.value = false }
  }

  async function loadMyShares() {
    shareLoading.value = true
    try {
      const { data } = await request.get('/api/agent/shares')
      myShares.value = data.items || []
    } catch (e) { /* 拦截器已提示 */ } finally { shareLoading.value = false }
  }

  async function revokeShare(s) {
    const what = s.kind === 'profile' ? '模板帖' : '只读链接'
    try {
      await ElMessageBox.confirm(
        `撤回后这份${what}立即失效，社区里也看不到原帖了，确定撤回？`, '撤回分享',
        { confirmButtonText: '撤回', cancelButtonText: '取消', type: 'warning' })
    } catch (e) { return }
    try {
      const { data } = await request.delete(`/api/agent/shares/${s.id}`)
      ElMessage.success(data.message || '已撤回分享')
      await loadMyShares()
    } catch (e) { /* 拦截器已提示 */ }
  }

  function goPost(t) {
    if (t.post_id) router.push(`/community/${t.post_id}`)
  }

  async function forkTemplate(t) {
    try {
      const { data } = await request.post('/api/agent/profiles/fork', { post_id: t.post_id })
      ElMessage.success(data.message || '已套用模板')
      if (data.item && data.item.id) onAgentPicked?.(data.item.id)
      tmplDrawer.value = false
      await reload?.()
    } catch (e) { /* 拦截器已提示 */ }
  }

  async function shareProfile(p) {
    try {
      const { data } = await request.post(`/api/agent/profiles/${p.id}/share`)
      ElMessage.success('已分享到社区中心')
      if (data.post_id) router.push(`/community/${data.post_id}`)
    } catch (e) { /* 拦截器已提示 */ }
  }

  async function shareArtifact(a) {
    try {
      const { data } = await request.post(`/api/agent/artifacts/${a.id}/share`)
      ElMessage.success('已分享到社区中心')
      if (data.post_id) router.push(`/community/${data.post_id}`)
    } catch (e) { /* 拦截器已提示 */ }
  }

  // 只读链接走 /agent?shared=<token>：复用本页，不再多开一条前端路由
  async function copyShareLink(a) {
    try {
      const { data } = await request.post(`/api/agent/artifacts/${a.id}/share-link`)
      await copyText(`${location.origin}/agent?shared=${encodeURIComponent(data.token)}`)
      ElMessage.success(data.expires_at
        ? `只读链接已复制，有效期至 ${fmtTime(data.expires_at)}`
        : '只读链接已复制')
    } catch (e) { /* 拦截器已提示 */ }
  }

  // 只读链接打开：/agent?shared=<token> → 拉快照只看不改
  const sharedDialog = ref(false)
  const sharedView = reactive({})

  async function loadShared(token) {
    try {
      const { data } = await request.get(`/api/agent/shared/${encodeURIComponent(token)}`)
      Object.assign(sharedView, data.item || {})
      sharedDialog.value = true
    } catch (e) { /* 拦截器已提示 */ }
  }

  async function copySharedText() {
    await copyText(sharedView.content || '')
    ElMessage.success('已复制正文')
  }

  return {
    tmplDrawer, tmplTab, tmplLoading, templates, myShares, shareLoading,
    openTemplates, loadTemplates, loadMyShares, revokeShare, goPost, forkTemplate,
    shareProfile, shareArtifact, copyShareLink,
    sharedDialog, sharedView, loadShared, copySharedText,
  }
}
