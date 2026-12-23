<!-- v8.11：Agent 产物 → 在线考试/作业练习 同步弹窗（从 AgentWorkspace.vue 抽出）。

为什么单独成组件：本弹窗是**自闭环**的（自己拉专业列表、自己 POST、自己跳编辑页），
留在工作台里只让那个 1600 行的单文件更厚。抽出后父组件只需「打开 + 说是哪份产物」。

行为与抽出前逐字一致：只建草稿不发布；成功后 `router.push(edit_path)` 去原模块编辑页。
v8.11 新增班级输入（本仓无班级表，自由文本，可留空）。
-->
<template>
  <el-dialog :model-value="modelValue" @update:model-value="onVisible"
             :title="`同步到${form.target === 'exam' ? '在线考试' : '作业练习'}`"
             width="460px" append-to-body>
    <el-form label-width="80px">
      <el-form-item label="标题">
        <el-input v-model="form.title" maxlength="100" show-word-limit />
      </el-form-item>
      <el-form-item label="专业">
        <el-select v-model="form.major_id" placeholder="题目必填（题库按专业归档）"
                   style="width:100%" filterable>
          <el-option v-for="m in majors" :key="m.id" :label="m.name" :value="m.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="班级">
        <el-input v-model="form.class_name" maxlength="50" show-word-limit
                  placeholder="如：计算机2301（可留空，不指定班级）" />
      </el-form-item>
      <el-form-item label="每题分值">
        <el-input-number v-model="form.score" :min="0.5" :max="100" :step="0.5" />
      </el-form-item>
      <el-form-item v-if="form.target === 'exam'" label="时长(分)">
        <el-input-number v-model="form.duration" :min="1" :max="600" />
      </el-form-item>
    </el-form>
    <div class="import-tip">
      会解析产物里的「第N题 / 题干 / A. / 答案： / 解析：」格式，题目先进题库，
      再生成{{ form.target === 'exam' ? '考试' : '作业' }}<b>草稿</b>——不会直接发布，
      发布仍在原模块完成。
    </div>
    <template #footer>
      <el-button @click="onVisible(false)">取消</el-button>
      <el-button type="primary" :loading="saving" @click="doSync">生成草稿并去编辑</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref, reactive, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import request from '../../utils/request'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  artifact: { type: Object, default: null },   // {id, title}
  target: { type: String, default: 'exam' },   // exam / homework
})
const emit = defineEmits(['update:modelValue'])

const router = useRouter()
const saving = ref(false)
const majors = ref([])
const form = reactive({ id: null, target: 'exam', title: '', major_id: null,
                        class_name: '', duration: 60, score: 1 })

async function loadMajors() {
  if (majors.value.length) return
  try {
    const { data } = await request.get('/api/majors')
    majors.value = Array.isArray(data) ? data : (data.items || [])
  } catch (e) { /* 拦截器已提示 */ }
}

function onVisible(v) { emit('update:modelValue', v) }

// 每次打开都重置表单：同一份产物先同步成考试、再同步成作业时，专业/班级不该被上次的选择绑住
watch(() => props.modelValue, async (open) => {
  if (!open) return
  const a = props.artifact || {}
  Object.assign(form, { id: a.id ?? null, target: props.target || 'exam',
                        title: a.title || '', major_id: null, class_name: '',
                        duration: 60, score: 1 })
  await loadMajors()
})

async function doSync() {
  if (!form.major_id) { ElMessage.warning('请选择题目所属专业'); return }
  saving.value = true
  try {
    const { data } = await request.post(`/api/agent/artifacts/${form.id}/sync`, {
      target: form.target, title: form.title, major_id: form.major_id,
      class_name: form.class_name, duration: form.duration, score: form.score,
    })
    ElMessage.success(data.message || '已生成草稿')
    emit('update:modelValue', false)
    if (data.edit_path) router.push(data.edit_path)
  } catch (e) { /* 拦截器已提示 */ } finally { saving.value = false }
}
</script>

<style scoped>
.import-tip { font-size: 12px; color: var(--el-text-color-secondary); }
</style>
