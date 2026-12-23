# -*- coding: utf-8 -*-
"""agent 域习题解析（v8.9）：把产物里的 Markdown 练习题还原成结构化题目。

真源是 `ai_service.services.MATERIAL_TEMPLATES['quiz']` 的固定纯文本格式
（第N题【题型】难度：… / 题干： / A. / 答案： / 解析： / 知识点：）。解析只按
行读、只认这套标记，**不做「像题就抽」的模糊猜测**：抽错的题会直接进题库/考卷，
比抽不到坏得多。抽不到就如实返回空列表，由调用方回 400 说明格式要求。

为什么解析放在 agent 域而不是 exam 域：产物正文属于本域，跨域只传「结构化结果」
（题目 dict 列表），exam/homework 侧不认 Markdown 格式，只收字段。
"""
import re

# 中文题型名 → 题库类型码（真源 QuestionTypeEnum）
_TYPE_NAMES = {
    '单选题': 'single_choice', '单选': 'single_choice',
    '多选题': 'multiple_choice', '多选': 'multiple_choice',
    '填空题': 'fill_blank', '填空': 'fill_blank',
    '判断题': 'true_false', '判断': 'true_false',
    '问答题': 'short_answer', '简答题': 'short_answer', '简答': 'short_answer',
    '应用题': 'application', '计算题': 'calculation', '编程题': 'programming',
    'single_choice': 'single_choice', 'multiple_choice': 'multiple_choice',
    'fill_blank': 'fill_blank', 'true_false': 'true_false',
    'short_answer': 'short_answer', 'application': 'application',
    'calculation': 'calculation', 'programming': 'programming',
}
_DIFF_NAMES = {'简单': 'easy', '中等': 'medium', '困难': 'hard',
               'easy': 'easy', 'medium': 'medium', 'hard': 'hard'}
_CHOICE_TYPES = ('single_choice', 'multiple_choice')

_HEAD_RE = re.compile(
    r'^第\s*\d+\s*题\s*(?:[【（(]\s*([^】）)]+)\s*[】）)])?\s*'
    r'(?:难度\s*[：:]\s*([^\s，,；;]+))?')
_NUM_HEAD_RE = re.compile(r'^(\d{1,3})\s*[.、)．]\s*(.+)$')
_STEM_RE = re.compile(r'^(?:题干|题目)\s*[：:]\s*(.*)$')
_OPT_RE = re.compile(r'^([A-Ha-h])\s*[.、)．:：]\s*(.+)$')
_ANS_RE = re.compile(r'^(?:答案|参考答案|正确答案)\s*[：:]\s*(.*)$')
_ANA_RE = re.compile(r'^(?:解析|分析|答案解析)\s*[：:]\s*(.*)$')
_KP_RE = re.compile(r'^知识点\s*[：:]\s*(.*)$')
_LETTERS_RE = re.compile(r'[A-Ha-h]')

# 单产物最多解析 100 道：与作业题集上限一致（`_apply_questions` 的 100）
MAX_PARSE_QUESTIONS = 100


def _new_block(qtype, difficulty):
    return {'type': qtype, 'difficulty': difficulty, 'stem': [],
            'options': [], 'answer': '', 'analysis': '', 'knowledge': ''}


def _finalize(block):
    """块 → 题目 dict；信息不足的块丢弃（返回 None）。"""
    content = '\n'.join(x for x in block['stem'] if x).strip()
    answer = (block['answer'] or '').strip()
    qtype = block['type']
    options = [text for _letter, text in block['options']]
    if not content or not answer:
        return None
    if qtype in _CHOICE_TYPES:
        if len(options) < 2:
            return None
        letters = ''.join(x.upper() for x in _LETTERS_RE.findall(answer))
        if not letters:
            return None
        answer = letters
    elif qtype == 'true_false':
        if answer in ('对', '正确', '√', 'T', 't', 'True', 'true'):
            answer = '正确'
        elif answer in ('错', '错误', '×', 'F', 'f', 'False', 'false'):
            answer = '错误'
    return {'content': content, 'type': qtype, 'difficulty': block['difficulty'],
            'options': options or None, 'answer': answer,
            'analysis': (block['analysis'] or '').strip(),
            'knowledge': (block['knowledge'] or '').strip()}


def parse_questions(text):
    """Markdown/纯文本 → 题目 dict 列表（字段与 `api.question_routes` 建题同形）。"""
    blocks = []
    cur = None
    for raw in str(text or '').splitlines():
        line = raw.strip()
        if not line or line.startswith('```') or set(line) <= set('-=*_ '):
            continue                       # 空行/代码围栏/分割线：都不是题目内容
        m = _HEAD_RE.match(line)
        if m:
            qtype = _TYPE_NAMES.get((m.group(1) or '').strip(), 'single_choice')
            cur = _new_block(qtype, _DIFF_NAMES.get((m.group(2) or '').strip(), 'medium'))
            blocks.append(cur)
            continue
        m = _NUM_HEAD_RE.match(line)
        # 编号行只有「上一题已经写全（有答案）」或「还没有任何题」时才当新题起点，
        # 否则解析/选项里的编号会把一道题劈成两半
        if m and (cur is None or (cur['stem'] and cur['answer'])):
            cur = _new_block('single_choice', 'medium')
            blocks.append(cur)
            cur['stem'].append(m.group(2).strip())
            continue
        if cur is None:
            continue
        m = _STEM_RE.match(line)
        if m:
            cur['stem'].append(m.group(1).strip())
            continue
        m = _OPT_RE.match(line)
        if m and not cur['answer']:
            cur['options'].append((m.group(1).upper(), m.group(2).strip()))
            continue
        m = _ANS_RE.match(line)
        if m:
            cur['answer'] = m.group(1).strip()
            continue
        m = _ANA_RE.match(line)
        if m:
            cur['analysis'] = m.group(1).strip()
            continue
        m = _KP_RE.match(line)
        if m:
            cur['knowledge'] = m.group(1).strip()
            continue
        # 续行：还没写答案时归题干，写完答案后归解析（模型常把解析折行）
        if cur['answer']:
            cur['analysis'] = (cur['analysis'] + '\n' + line).strip()
        else:
            cur['stem'].append(line)
    out = []
    for b in blocks:
        item = _finalize(b)
        if item is not None:
            out.append(item)
        if len(out) >= MAX_PARSE_QUESTIONS:
            break
    return out


__all__ = ['MAX_PARSE_QUESTIONS', 'parse_questions']
