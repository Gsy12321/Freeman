# -*- coding: utf-8 -*-
"""agent 域字体资产（v8.6 升级批②）：中文 + 数学符号两条独立字体链。

为什么要拆成两条链：一份字体几乎不可能同时把 2 万个汉字和 ∑∫√⇌ 之类符号都做全。
以前只有一条「中文字体」链，于是数学/物理/化学公式里的符号要么缺字变方块，要么
整份 PDF 直接 500。现在主字体管汉字、副字体（fallback）管符号，各按各的码点探针
验真——**文件存在不等于能画**，这是补丁期踩过的坑（DejaVu 曾被当中文字体用，
生成了整页方块的「成功」PDF）。

三条口径：

1. **按哈希认字体**（`fonts.json` 清单）：随包/仓库里的字体是二进制资产，光看文件名
   无法确认它没被截断、没被别的版本覆盖。清单里写了 sha256 就必须对上，对不上宁可
   跳过——字体坏了只会让导出报「无可用字体」，不会污染产物。
2. **探针验真**：加载字体后直接查 cmap 是否含探针字，查不到即判不可用。
3. **只读系统字体**：仓库外（`_MEIPASS` / 系统目录）的字体只读不写，不参与哈希校验
   （系统字体版本随发行版变化，钉哈希只会天天误报）。
"""
import hashlib
import json
import logging
import os
import sys

logger = logging.getLogger(__name__)

# 随包/仓库字体目录（frozen 下 `_MEIPASS` 才是随包分发的那份）
BUNDLED_RELATIVE = ('assets', 'fonts')
# 清单文件名：{文件名: {"sha256": "...", "kind": "cjk|math"}}
MANIFEST_NAME = 'fonts.json'

# 探针字：必须全部命中才算可用
CJK_PROBE = '汉字校准'
MATH_PROBE = '∑∫√≤π∞'

# 随包候选（放进来就能用，不必改代码）
BUNDLED_CJK = ('NotoSansSC-Regular.otf', 'NotoSansSC-Regular.ttf',
               'NotoSansSC-VF.ttf', 'SourceHanSansSC-Regular.otf',
               'SourceHanSans-Regular.otf')
BUNDLED_MATH = ('NotoSansMath-Regular.ttf', 'STIXTwoMath-Regular.otf',
                'LatinModernMath-Regular.otf')

# 系统字体候选：中文
SYSTEM_CJK = (
    r'C:\Windows\Fonts\msyh.ttc',
    r'C:\Windows\Fonts\simhei.ttf',
    r'C:\Windows\Fonts\simsun.ttc',
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
    '/usr/share/fonts/wenquanyi/wqy-zenhei/wqy-zenhei.ttc',
)
# 系统字体候选：数学符号（Windows 的 Segoe UI Symbol / Cambria、Linux 的 DejaVu）。
# DejaVu 在这里是**正确角色**：它几乎不含汉字，但 ∑∫√≤≠ 这些符号很全，做 fallback
# 刚好——以前把它当主字体才是错的。
SYSTEM_MATH = (
    r'C:\Windows\Fonts\seguisym.ttf',
    r'C:\Windows\Fonts\cambria.ttc',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
    '/usr/share/fonts/truetype/noto/NotoSansMath-Regular.ttf',
    '/usr/share/fonts/opentype/stix/STIXTwoMath-Regular.otf',
)

_cache = {'manifest': None, 'probe': {}}


def bundled_dir():
    """随包字体目录；没有就返回仓库根下的 `assets/fonts`（可能不存在）。"""
    roots = []
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        roots.append(meipass)
    roots.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for root in roots:
        path = os.path.join(root, *BUNDLED_RELATIVE)
        if os.path.isdir(path):
            return path
    return os.path.join(roots[-1], *BUNDLED_RELATIVE)


def manifest():
    """读 `assets/fonts/fonts.json`（没有则空表，等价「不校验」）。"""
    if _cache['manifest'] is not None:
        return _cache['manifest']
    path = os.path.join(bundled_dir(), MANIFEST_NAME)
    data = {}
    if os.path.isfile(path):
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                raw = json.load(fh) or {}
            if isinstance(raw, dict):
                data = {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            logger.warning('[agent.fonts] 字体清单解析失败：%s', path)
    _cache['manifest'] = data
    return data


def sha256_of(path):
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b''):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def verify(path, expected=None):
    """哈希校验：清单里没登记或没给 expected 时返回 True（不校验 ≠ 不可用）。"""
    if expected is None:
        entry = manifest().get(os.path.basename(path)) or {}
        expected = entry.get('sha256')
    if not expected:
        return True
    actual = sha256_of(path)
    if actual != expected:
        logger.warning('[agent.fonts] 字体哈希不匹配，已跳过：%s', path)
        return False
    return True


def probe(path, text):
    """真渲染判定：加载字体后查 cmap 是否含全部探针字。"""
    key = (path, text)
    if key in _cache['probe']:
        return _cache['probe'][key]
    ok = False
    try:
        from fpdf import FPDF
        pdf = FPDF()
        pdf.add_page()
        pdf.add_font('probe', '', path)
        cmap = getattr(pdf.fonts.get('probe'), 'cmap', None) or {}
        ok = all(ord(ch) in cmap for ch in text)
    except Exception:
        ok = False
    _cache['probe'][key] = ok
    return ok


def _resolve(bundled, system, probe_text):
    """先随包（须过哈希）再系统（只验探针），返回第一个可用路径。"""
    bdir = bundled_dir()
    for name in bundled:
        path = os.path.join(bdir, name)
        if os.path.isfile(path) and verify(path) and probe(path, probe_text):
            return path
    for path in system:
        if os.path.isfile(path) and probe(path, probe_text):
            return path
    return None


def cjk_path():
    """能渲染汉字的字体路径；找不到返回 None（调用方转「无可用字体」）。"""
    return _resolve(BUNDLED_CJK, SYSTEM_CJK, CJK_PROBE)


def math_path():
    """能渲染数学符号的字体路径；找不到返回 None（降级为「符号可能缺字」）。"""
    p = _resolve(BUNDLED_MATH, SYSTEM_MATH, MATH_PROBE)
    if p is None:
        logger.warning('[agent.fonts] 未找到数学符号字体，导出中的 ∑∫√ 等可能缺字')
    return p


def status():
    """给 /agent/status 之类运维口径用：字体链路当前状态（不含路径隐私，只给文件名）。"""
    cjk, math = cjk_path(), math_path()
    return {'cjk': os.path.basename(cjk) if cjk else None,
            'math': os.path.basename(math) if math else None,
            'bundled_dir': bundled_dir(),
            'manifest_entries': len(manifest())}


def reset_cache():
    """测试用：清掉清单与探针缓存（换字体目录后立刻生效）。"""
    _cache['manifest'] = None
    _cache['probe'] = {}
