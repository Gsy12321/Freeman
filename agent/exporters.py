# -*- coding: utf-8 -*-
"""agent 域导出层（v8.6 批④）：暂存产物 → md / docx / pdf / ipynb 四格式字节流。

三条口径先说清：

1. **md 块解析只有一份**（`parse_md_blocks`）。docx 与 pdf 都吃同一棵块树，
   ipynb 也按同一棵树的 code 块切 cell——若每种格式各写各的 md 解析，四个渲染器
   就是四个口径（本仓 parity 事故的老温床），导出同一份产物出现「Word 里是表格、
   PDF 里是乱段落」这类分裂。
2. **PDF 依赖 fpdf2 + 系统中文字体**（拍板⑤ B 路线）。本仓没有内嵌字体，字体按
   候选路径现找（Windows 黑体 / Linux 文泉驿·Noto），找不到就抛 `ExportError`
   由路由转 500 明说「服务器未安装中文字体」——与 `question_routes.py` 的
   「服务器未安装python-docx」同一拒法，不拿英文字体凑一份豆腐渣 PDF。
3. **ipynb 复用 notebook 域公开面**（`notebook_to_ipynb`，v6.9 起手写 nbformat
   v4.5 映射、不引 nbformat 依赖）。实测该函数吃的是 **dict 形状的 notebook**
   （`Notebook.to_dict(with_cells=True)` 形状），不是 ORM 对象——预案 §二.8 的
   「吃 ORM 对象」一句按实测修正，agent 域自拼 `{'cells': [...]}` 即可，
   notebook 域零改动。代价是 `_DOMAIN_DEPS['agent']` 明面新增 notebook 出向边，
   这条边由门禁快照替人看着，而不是复刻第二套 ipynb 映射。

产出只读：本文件不写库、不动 artifact 状态（导出即导出，「已导出」不该改变
暂存区语义）。
"""
import io
import json
import os
import re

from utils.timeutil import fmt_local

# 四格式的下载 mimetype（路由侧不再各写一份，防口径漂移）
MIMETYPES = {
    'md': 'text/markdown; charset=utf-8',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'pdf': 'application/pdf',
    'ipynb': 'application/x-ipynb+json',
    'mm': 'text/markdown; charset=utf-8',  # 仅导图的独立 md（v8.6 导图单独导出）
}

# 中文字体／数学符号字体两条链住在 `agent/fonts.py`：候选、哈希校验、cmap 探针
# 都在那边（补丁期踩过「文件存在 ≠ 能画汉字」的坑，DejaVu 曾被当中文字体用）。
_HEADING_RE = re.compile(r'^(#{1,6})\s+(.*)$')
_UL_RE = re.compile(r'^[-*]\s+(.*)$')
_OL_RE = re.compile(r'^\d+[.、]\s+(.*)$')
_TABLE_SPLIT_RE = re.compile(r'^\s*[-:| ]+\|$')


def _cjk_font():
    """能渲染汉字的字体路径；找不到返回 None（调用方转 ExportError）。"""
    from agent.fonts import cjk_path
    return cjk_path()


def _math_font():
    """数学/物理/化学符号字体（PDF 的 fallback）；没有也能导，只是符号可能缺字。"""
    from agent.fonts import math_path
    return math_path()


def _mathify(blocks):
    """块树里的公式记号压成 Unicode（docx/pdf 用；md 保留 LaTeX 交给 Typora）。

    只动正文类块：代码块原样保留——代码里的 `_` 和 `^` 是运算符，不能被当上下标。
    """
    from agent.formula import render
    out = []
    for blk in blocks:
        kind = blk[0]
        if kind in ('h', 'p', 'quote'):
            out.append((kind, blk[1], render(blk[2])) if kind == 'h'
                       else (kind, render(blk[1])))
        elif kind in ('ul', 'ol'):
            out.append((kind, [render(x) for x in blk[1]]))
        elif kind == 'table':
            out.append(('table', [[render(c) for c in row] for row in blk[1]], blk[2]))
        else:
            out.append(blk)
    return out


def parse_md_blocks(md):
    """Markdown 文本 → 块列表（docx/pdf/ipynb 三渲染器的唯一真源）。

    元素：('h', level, text) / ('p', text) / ('quote', text) /
    ('ul', [items]) / ('ol', [items]) / ('code', lang, text) /
    ('table', [行], [列])。刻意只认这几样——Agent 产出的都是本域生成的规范
    md（标题/列表/引用/代码块/表格），嵌套、行内加链接等高级语法按段落落，
    不追求 pandoc 级保真。
    """
    blocks = []
    lines = (md or '').splitlines()
    i, n = 0, len(lines)
    para = []

    def flush_para():
        if para:
            blocks.append(('p', ' '.join(para)))
            para.clear()

    while i < n:
        ln = lines[i]
        s = ln.strip()
        if not s:
            flush_para()
            i += 1
            continue
        m = _HEADING_RE.match(s)
        if m:
            flush_para()
            blocks.append(('h', len(m.group(1)), m.group(2).strip()))
            i += 1
            continue
        if s.startswith('```'):
            flush_para()
            lang = s[3:].strip().lower()
            buf = []
            i += 1
            while i < n and not lines[i].strip().startswith('```'):
                buf.append(lines[i])
                i += 1
            i += 1  # 跳过收尾围栏；没收尾就到底也正常收块
            blocks.append(('code', lang, '\n'.join(buf)))
            continue
        if s.startswith('|') and i + 1 < n and _TABLE_SPLIT_RE.match(lines[i + 1].strip()):
            flush_para()
            rows = []
            while i < n and lines[i].strip().startswith('|'):
                row = lines[i].strip()
                if not _TABLE_SPLIT_RE.match(row):
                    cells = [c.strip() for c in row.strip('|').split('|')]
                    rows.append(cells)
                i += 1
            cols = max((len(r) for r in rows), default=0)
            blocks.append(('table', rows, cols))
            continue
        if s.startswith('> '):
            flush_para()
            blocks.append(('quote', s[2:].strip()))
            i += 1
            continue
        m = _UL_RE.match(s)
        if m:
            flush_para()
            items = [m.group(1).strip()]
            i += 1
            while i < n and _UL_RE.match(lines[i].strip()):
                items.append(_UL_RE.match(lines[i].strip()).group(1).strip())
                i += 1
            blocks.append(('ul', items))
            continue
        m = _OL_RE.match(s)
        if m:
            flush_para()
            items = [m.group(1).strip()]
            i += 1
            while i < n and _OL_RE.match(lines[i].strip()):
                items.append(_OL_RE.match(lines[i].strip()).group(1).strip())
                i += 1
            blocks.append(('ol', items))
            continue
        para.append(s)
        i += 1
    flush_para()
    return blocks


# ── mermaid → 层级大纲（v8.6 补丁三：docx/pdf 里的思维导图不再吐源码）──────
#
# 背景：旧模板产出的 ```mermaid mindmap 块，Typora 8.x 渲染不了（mindmap 图类型
# 9.3+ 才有），Word/PDF 导出更是原样吐 `A --> B` 源码。模板已改 graph TD + 嵌套
# 列表双形态管新产物；这里管所有存量产物——只要块是 mermaid，就顺手解析成
# 缩进大纲落进 docx/pdf，解析失败仍原样透传（导出层永不吞内容）。

_MMD_DIR_RE = re.compile(r'^\s*(?:graph|flowchart)\b\s*', re.I)
_MMD_ARROW_RE = re.compile(r'-{2,}>|={2,}>|-{3,}|->')
_MMD_SKIP_RE = re.compile(r'^(?:subgraph\b|end\b|classDef\b|class\b|style\b|click\b|%%)', re.I)


def _mmd_node(tok):
    """mermaid 节点 token → (id, label)：`A[文本]`/`A((文本))`/裸 `A` 都吃。"""
    tok = re.sub(r'^\s*\|[^|]*\|\s*', '', tok).strip()  # `-->|标签| B` 的残段
    if not tok:
        return None
    m = re.match(r'^([A-Za-z_][\w.-]*)\s*(.*)$', tok)
    if not m:
        return tok, tok  # 纯文本节点（中文常见）
    nid, rest = m.group(1), m.group(2).strip()
    if rest:
        inner = re.sub(r'^[\[({]+|[\]\)}`]+$', '', rest).strip()
        inner = re.sub(r'^\(+|\)+$', '', inner).strip().strip('"\'')
        return nid, inner or nid
    return nid, nid


def _graph_outline(lines):
    """graph TD/TB/LR 边表 → [(depth, label)]：`-->` 拆链建邻接，无入度为根。"""
    labels, adj, indeg, order = {}, {}, {}, []

    def _note(nid, label):
        if nid not in labels:
            labels[nid] = label
            order.append(nid)

    edges = 0
    for ln in lines:
        s = ln.strip()
        if not s or _MMD_SKIP_RE.match(s):
            continue
        s = _MMD_DIR_RE.sub('', s, count=1)
        if not s or _MMD_SKIP_RE.match(s):
            continue
        parts = [p for p in _MMD_ARROW_RE.split(s) if p.strip()]
        if len(parts) < 2:
            continue
        prev = None
        for p in parts:
            node = _mmd_node(p)
            if not node:
                prev = None
                continue
            _note(*node)
            if prev is not None:
                adj.setdefault(prev, [])
                if node[0] not in adj[prev]:
                    adj[prev].append(node[0])
                    indeg[node[0]] = indeg.get(node[0], 0) + 1
                    edges += 1
            prev = node[0]
    if not edges:
        return None
    roots = [nid for nid in order if not indeg.get(nid)] or order[:1]
    out, seen = [], set()

    def _dfs(nid, depth):
        if nid in seen or depth > 12 or len(out) > 200:
            return
        seen.add(nid)
        out.append((depth, labels[nid]))
        for ch in adj.get(nid, []):
            _dfs(ch, depth + 1)

    for r in roots:
        _dfs(r, 0)
    return out if len(out) >= 2 else None


def _mindmap_outline(lines):
    """mindmap 缩进语法 → [(depth, label)]：按前导空格定层，`root((X))` 剥壳。"""
    out, stack = [], []  # stack: [indent...]
    started = False
    for ln in lines:
        s = ln.replace('\t', '    ').rstrip()
        t = s.strip()
        if not t:
            continue
        if not started:
            if t.lower() == 'mindmap':
                started = True
            continue
        indent = len(s) - len(s.lstrip())
        node = _mmd_node(t)
        label = node[1] if node else t
        if not label:
            continue
        while stack and stack[-1] >= indent:
            stack.pop()
        out.append((len(stack), label))
        stack.append(indent)
    return out if started and len(out) >= 2 else None


def _mermaid_outline(code):
    """mermaid 代码 → 层级大纲 [(depth, label)]；两种语法都认，解析不了返回 None。"""
    lines = (code or '').splitlines()
    if not any(x.strip() for x in lines):
        return None
    if any(re.match(r'^\s*mindmap\s*$', x, re.I) for x in lines[:3]):
        return _mindmap_outline(lines)
    return _graph_outline(lines)


def artifact_filename(a):
    """下载文件名主干：标题去非法字符截 60，兜底用形态名+产物 id。"""
    from agent.store import artifact_kind_name
    name = re.sub(r'[\\/:*?"<>|\r\n]+', '_', a.title or '').strip()[:60]
    return name or ('%s_%s' % (artifact_kind_name(a.kind), a.id))


def export_md(a):
    """产物 → Markdown 文本（抄 materials.py export.md 的元信息头做法）。"""
    from agent.store import artifact_kind_name
    meta = ['> 形态：%s' % artifact_kind_name(a.kind),
            '> 来源：Agent 暂存区（%s）' % (a.origin or 'oneshot'),
            '> 更新时间：%s' % fmt_local(a.updated_at, '%Y-%m-%d %H:%M')]
    if a.error:
        meta.append('> 注：本稿为降级产物（%s）' % a.error)
    lines = ['# %s' % a.title, ''] + meta + ['', (a.content or '').strip(), '']
    return '\n'.join(lines).rstrip() + '\n'


def export_docx(a):
    """产物 → docx 字节。标题/列表/表格/代码块四样按块树落，其余按段落。"""
    try:
        from docx import Document
        from docx.shared import Pt
    except ImportError:
        raise ExportError('服务器未安装python-docx')
    doc = Document()
    doc.add_heading(a.title or 'Agent 产物', level=1)
    for blk in _mathify(parse_md_blocks(a.content or '')):
        kind = blk[0]
        if kind == 'h':
            _, level, text = blk
            doc.add_heading(text, level=min(level + 1, 9))
        elif kind == 'p':
            doc.add_paragraph(blk[1])
        elif kind == 'quote':
            p = doc.add_paragraph(blk[1], style='Intense Quote')
            if p.runs:
                p.runs[0].font.size = Pt(10)
        elif kind == 'ul':
            for it in blk[1]:
                doc.add_paragraph(it, style='List Bullet')
        elif kind == 'ol':
            # 双重编号的教训：'List Number' 样式自己会编号，手写 `1. ` 前缀会让
            # Word 显示「1. 1. xxx」。序号交给样式，正文只放内容。
            for it in blk[1]:
                doc.add_paragraph(it, style='List Number')
        elif kind == 'code':
            outline = (_mermaid_outline(blk[2])
                       if blk[1] in ('mermaid', 'mindmap') else None)
            if outline:
                doc.add_paragraph('思维导图（层级大纲）：')
                for depth, label in outline:
                    p = doc.add_paragraph('• ' + label)
                    p.paragraph_format.left_indent = Pt(12 + depth * 14)
            else:
                for line in blk[2].split('\n'):
                    p = doc.add_paragraph()
                    r = p.add_run(line)
                    r.font.name = 'Consolas'
                    r.font.size = Pt(9)
        elif kind == 'table':
            rows, cols = blk[1], blk[2]
            if not rows:
                continue
            t = doc.add_table(rows=len(rows), cols=cols)
            t.style = 'Table Grid'
            for ri, row in enumerate(rows):
                for ci in range(cols):
                    t.cell(ri, ci).text = row[ci] if ci < len(row) else ''
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def export_pdf(a):
    """产物 → PDF 字节（fpdf2 + 中文字体，拍板⑤ B 路线）。

    排版能力如实有限（这正是当时没选 A/reportlab 之外第三条路的代价）：块树
    逐块落 multi_cell，表格按「列竖线拼接」的紧凑行呈现而不是画线表格——
    Agent 产物以清单/正文为主，表格是少数形态，先把中文不乱码这件事做对。
    """
    font = _cjk_font()
    if not font:
        raise ExportError('服务器未安装中文字体，无法生成 PDF')
    try:
        from fpdf import FPDF
    except ImportError:
        raise ExportError('服务器未安装fpdf2')
    pdf = FPDF(format='A4')
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.add_font('cjk', '', font)
    pdf.add_font('cjk', 'B', font)
    # 数学/物理/化学符号走 fallback 字体：主字体管汉字，副字体管 ∑∫√⇌ 之类。
    # 没有副字体也照常导出（只是符号可能缺字），不把「缺符号」升级成 500。
    math_font = _math_font()
    if math_font and os.path.abspath(math_font) != os.path.abspath(font):
        try:
            pdf.add_font('mathsym', '', math_font)
            pdf.set_fallback_fonts(['mathsym'])
        except Exception:
            pass
    pdf.set_font('cjk', size=11)

    def _text(s, size=11, bold=False, indent=0.0, fill=False):
        # fpdf2 2.9 实测 multi_cell 不再接受 x= 关键字，缩进用 set_x 实现
        pdf.set_font('cjk', 'B' if bold else '', size=size)
        pdf.set_x(pdf.l_margin + indent)
        w = pdf.w - pdf.x - pdf.r_margin
        pdf.multi_cell(w, size * 0.62, s, fill=fill)

    _text(a.title or 'Agent 产物', size=16, bold=True)
    pdf.ln(2)
    for blk in _mathify(parse_md_blocks(a.content or '')):
        kind = blk[0]
        if kind == 'h':
            _, level, text = blk
            _text(text, size=max(16 - level * 1.5, 11), bold=True)
            pdf.ln(1)
        elif kind == 'p':
            _text(blk[1])
            pdf.ln(1)
        elif kind == 'quote':
            _text('▍' + blk[1], size=10, indent=4)
        elif kind == 'ul':
            for it in blk[1]:
                _text('• ' + it, indent=4)
            pdf.ln(1)
        elif kind == 'ol':
            for idx, it in enumerate(blk[1], 1):
                _text('%d. %s' % (idx, it), indent=4)
            pdf.ln(1)
        elif kind == 'code':
            outline = (_mermaid_outline(blk[2])
                       if blk[1] in ('mermaid', 'mindmap') else None)
            if outline:
                _text('思维导图（层级大纲）', size=11, bold=True)
                for depth, label in outline:
                    _text('• ' + label, size=10, indent=4 + depth * 6)
                pdf.ln(1)
            else:
                pdf.set_fill_color(244, 244, 244)
                _text(blk[2] or ' ', size=9, indent=4, fill=True)
                pdf.ln(1)
        elif kind == 'table':
            for row in blk[1]:
                _text(' | '.join(row), size=9, indent=2)
            pdf.ln(1)
    out = pdf.output()
    return bytes(out)


def artifact_to_cells(md):
    """产物正文 markdown → notebook 内部形状的 cells（供 ipynb 导出复用真映射）。

    连续非代码块并成一个 markdown cell（保留原行序），每个代码围栏单独成
    code cell——导出的 .ipynb 在 Jupyter 里可直接逐块运行代码。
    """
    cells, md_buf = [], []

    def flush():
        if md_buf:
            cells.append({'cell_type': 'markdown', 'source': '\n'.join(md_buf),
                          'outputs': [], 'exec_count': 0})
            md_buf.clear()

    for blk in parse_md_blocks(md or ''):
        if blk[0] == 'code':
            flush()
            cells.append({'cell_type': 'code', 'source': blk[2],
                          'outputs': [], 'exec_count': 0})
        elif blk[0] == 'h':
            md_buf.append('#' * blk[1] + ' ' + blk[2])
        elif blk[0] == 'p':
            md_buf.append(blk[1])
        elif blk[0] == 'quote':
            md_buf.append('> ' + blk[1])
        elif blk[0] == 'ul':
            md_buf += ['- ' + x for x in blk[1]]
        elif blk[0] == 'ol':
            md_buf += ['%d. %s' % (i, x) for i, x in enumerate(blk[1], 1)]
        elif blk[0] == 'table':
            rows = blk[1]
            if rows:
                md_buf += ['| ' + ' | '.join(r) + ' |' for r in rows]
    flush()
    if not cells:
        cells = [{'cell_type': 'markdown', 'source': '', 'outputs': [],
                  'exec_count': 0}]
    return cells


def export_ipynb(a):
    """产物 → .ipynb 字节（nbformat v4，走 notebook 域公开面）。"""
    from notebook import notebook_to_ipynb
    nb = notebook_to_ipynb({'cells': artifact_to_cells(a.content)},
                           language='python')
    nb['metadata']['title'] = a.title or 'Agent 产物'
    return (json.dumps(nb, ensure_ascii=False, indent=1) + '\n').encode('utf-8')


class ExportError(Exception):
    """导出前置条件不满足（缺库/缺字体），由路由转 500 并如实带 message。"""


class NothingToExport(ExportError):
    """产物里没有可提取的内容（如无导图块的导图单独导出）：是输入问题不是
    环境问题，路由转 400 明说，不混进环境类的 500。"""


_FENCE_RE = re.compile(r'```([a-zA-Z]*)\s*\n(.*?)```', re.S)


def _outline_from_md(md):
    """产物正文 → 导图层级大纲：优先 mermaid 围栏块，回落嵌套无序列表。

    回落路径直接扫原始行而不走块树——`parse_md_blocks` 的 ul 解析把缩进抹平
    了（对新模板的嵌套列表形态会丢层级），而单独导导图恰恰只吃这一样。
    """
    for m in _FENCE_RE.finditer(md or ''):
        if m.group(1).lower() in ('', 'mermaid', 'mindmap'):
            outline = _mermaid_outline(m.group(2))
            if outline:
                return outline
    out, stack = [], []
    for ln in (md or '').splitlines():
        s = ln.replace('\t', '    ')
        m = _UL_RE.match(s.strip())
        if not m:
            continue
        indent = len(s) - len(s.lstrip())
        while stack and stack[-1] >= indent:
            stack.pop()
        out.append((len(stack), m.group(1).strip()))
        stack.append(indent)
    # 至少 3 项且有层级差才算导图，正文里的普通平铺清单不算
    if len(out) >= 3 and len({d for d, _ in out}) >= 2:
        return out
    return None


def _mm_label(s):
    """节点文案安全化：去掉会撞坏 mermaid 语法的括号/引号/竖线，截 60。"""
    return (re.sub(r'[\[\]()"\'`|<>{}]', '', str(s)).strip()[:60]) or '节点'


def _outline_to_list_md(outline):
    return '\n'.join('%s- %s' % ('  ' * d, x) for d, x in outline)


def _outline_to_graph_td(outline):
    """大纲 → graph TD 边表（重编号 n0..，缩进栈认父）——旧 mindmap 语法产物
    经这一手直接升级成 Typora 8.x 能渲染的形状。"""
    lines = ['graph TD']
    stack = []  # [(depth, idx)]
    for i, (d, label) in enumerate(outline):
        while stack and stack[-1][0] >= d:
            stack.pop()
        lines.append('  n%d[%s]' % (i, _mm_label(label)))
        if stack:
            lines.append('  n%d --> n%d' % (stack[-1][1], i))
        stack.append((d, i))
    return '\n'.join(lines)


def export_mindmap(a):
    """产物 → 仅思维导图的独立 markdown（层级大纲 + graph TD 双形态）。

    讲义里嵌的导图与单独导出的导图同源：都从正文现提，不提不装，
    如实 NothingToExport 让用户知道这份产物里没有导图。
    """
    outline = _outline_from_md(a.content or '')
    if not outline:
        raise NothingToExport('该产物里没有找到可解析的思维导图（mermaid 块或嵌套列表）')
    title = a.title or 'Agent 产物'
    parts = ['# %s · 思维导图' % title, '',
             '> 从 Agent 产物「%s」单独导出（%s）'
             % (title, fmt_local(a.updated_at, '%Y-%m-%d %H:%M')), '',
             '## 层级大纲', '', _outline_to_list_md(outline), '',
             '## 思维导图（mermaid graph TD）', '', '```mermaid',
             _outline_to_graph_td(outline), '```', '']
    return '\n'.join(parts)


EXPORTERS = {'md': export_md, 'docx': export_docx, 'pdf': export_pdf,
             'ipynb': export_ipynb, 'mm': export_mindmap}


def export_artifact(a, fmt):
    """统一入口：返回 (body, mimetype, filename) 三元组，路由只管包 Response。

    md 返回 str，其余返回 bytes——都是 Response 合法 body，不必在此抹平。
    mm 落盘名特殊：后缀仍是 .md（它就是 markdown），加「-思维导图」尾缀区分。
    """
    fn = EXPORTERS[fmt]
    body = fn(a)
    if fmt == 'mm':
        return body, MIMETYPES[fmt], '%s-思维导图.md' % artifact_filename(a)
    return body, MIMETYPES[fmt], '%s.%s' % (artifact_filename(a), fmt)
