# -*- coding: utf-8 -*-
"""agent 域公式符号落字（v8.6 升级批②）：把 LaTeX 记号压成可读 Unicode。

为什么做这件事：聊天里 `RichContent` 有 KaTeX，公式是渲染好的；可**导出**的
docx / PDF 不认识 LaTeX，`\\frac{a}{b}` 会原样印出来——学生拿到的复习卷里全是
反斜杠。Word/PDF 也不需要真排版公式，把常见记号压成 Unicode（∑ ∫ √ ≤ ⇌ α）
就足以阅读，且任何中文字体都认得。

边界（宁可少换也不换错）：
- 只换**确定有 Unicode 对应**的记号；换不了的保持原样（`\\begin{matrix}` 之类），
  打印出来至少还是原文，不会变成乱码。
- 上下标只在**每个字符都有对应上/下标字形**时才转（`x^{2}`→x²、`H_{2}O`→H₂O）；
  含字母的指数（`x^{n}`）转不了，退化为 `x^(n)`。
- 化学式只处理 `\\ce{...}` 和 `-> / <=> / =` 箭头，不做配平、不做结构式。
"""
import re

# LaTeX 命令 → Unicode。只收「一对一、无歧义」的记号。
_CMDS = {
    # 希腊字母（数学/物理高频）
    'alpha': 'α', 'beta': 'β', 'gamma': 'γ', 'delta': 'δ', 'epsilon': 'ε',
    'varepsilon': 'ε', 'zeta': 'ζ', 'eta': 'η', 'theta': 'θ', 'vartheta': 'ϑ',
    'iota': 'ι', 'kappa': 'κ', 'lambda': 'λ', 'mu': 'μ', 'nu': 'ν', 'xi': 'ξ',
    'pi': 'π', 'varpi': 'ϖ', 'rho': 'ρ', 'sigma': 'σ', 'tau': 'τ', 'upsilon': 'υ',
    'phi': 'φ', 'varphi': 'φ', 'chi': 'χ', 'psi': 'ψ', 'omega': 'ω',
    'Gamma': 'Γ', 'Delta': 'Δ', 'Theta': 'Θ', 'Lambda': 'Λ', 'Xi': 'Ξ', 'Pi': 'Π',
    'Sigma': 'Σ', 'Upsilon': 'Υ', 'Phi': 'Φ', 'Psi': 'Ψ', 'Omega': 'Ω',
    # 运算与关系
    'times': '×', 'div': '÷', 'pm': '±', 'mp': '∓', 'cdot': '·', 'ast': '∗',
    'le': '≤', 'leq': '≤', 'ge': '≥', 'geq': '≥', 'ne': '≠', 'neq': '≠',
    'approx': '≈', 'equiv': '≡', 'sim': '∼', 'propto': '∝', 'll': '≪', 'gg': '≫',
    'infty': '∞', 'partial': '∂', 'nabla': '∇', 'sum': '∑', 'prod': '∏',
    'int': '∫', 'iint': '∬', 'oint': '∮', 'sqrt': '√', 'angle': '∠',
    'perp': '⊥', 'parallel': '∥', 'triangle': '△', 'square': '□', 'circ': '∘',
    'degree': '°', 'prime': '′', 'ldots': '…', 'cdots': '⋯', 'dots': '…',
    # 集合与逻辑
    'in': '∈', 'notin': '∉', 'subset': '⊂', 'supset': '⊃', 'subseteq': '⊆',
    'supseteq': '⊇', 'cup': '∪', 'cap': '∩', 'emptyset': '∅', 'varnothing': '∅',
    'forall': '∀', 'exists': '∃', 'neg': '¬', 'land': '∧', 'lor': '∨',
    'therefore': '∴', 'because': '∵',
    # 箭头（化学反应尤其常用）
    'rightarrow': '→', 'to': '→', 'leftarrow': '←', 'leftrightarrow': '↔',
    'Rightarrow': '⇒', 'Leftarrow': '⇐', 'Leftrightarrow': '⇔',
    'rightleftharpoons': '⇌', 'uparrow': '↑', 'downarrow': '↓',
    'longrightarrow': '⟶', 'Longrightarrow': '⟹',
    # 其它常用
    'hbar': 'ℏ', 'ell': 'ℓ', 'Re': 'ℜ', 'Im': 'ℑ', 'aleph': 'ℵ',
    'langle': '⟨', 'rangle': '⟩', 'lfloor': '⌊', 'rfloor': '⌋',
    'lceil': '⌈', 'rceil': '⌉', 'star': '⋆', 'bullet': '•',
}

# 上下标映射（只在整段都能映射时才启用，否则退化用 ^()/()）
_SUP = {'0': '⁰', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵', '6': '⁶',
        '7': '⁷', '8': '⁸', '9': '⁹', '+': '⁺', '-': '⁻', '=': '⁼', '(': '⁽',
        ')': '⁾', 'n': 'ⁿ', 'i': 'ⁱ', 'x': 'ˣ', '°': '°', 'a': 'ᵃ', 'b': 'ᵇ',
        'c': 'ᶜ', 'k': 'ᵏ', 'm': 'ᵐ', 'p': 'ᵖ', 't': 'ᵗ', 'o': 'º'}
_SUB = {'0': '₀', '1': '₁', '2': '₂', '3': '₃', '4': '₄', '5': '₅', '6': '₆',
        '7': '₇', '8': '₈', '9': '₉', '+': '₊', '-': '₋', '=': '₌', '(': '₍',
        ')': '₎', 'a': 'ₐ', 'e': 'ₑ', 'i': 'ᵢ', 'j': 'ⱼ', 'n': 'ₙ', 'o': 'ₒ',
        'p': 'ₚ', 'r': 'ᵣ', 's': 'ₛ', 't': 'ₜ', 'u': 'ᵤ', 'v': 'ᵥ', 'x': 'ₓ'}

_MATH_DELIM_RE = re.compile(r'\$\$(.+?)\$\$|\$(.+?)\$|\\\((.+?)\\\)|\\\[(.+?)\\\]', re.S)
_FRAC_RE = re.compile(r'\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}')
_SQRT_N_RE = re.compile(r'\\sqrt\s*\[([^\]]*)\]\s*\{([^{}]*)\}')
_SQRT_RE = re.compile(r'\\sqrt\s*\{([^{}]*)\}')
_CMD_RE = re.compile(r'\\([A-Za-z]+)')
_WRAP_RE = re.compile(r'\\(?:text|mathrm|mathbf|mathit|operatorname)\s*\{([^{}]*)\}')
_SPACING_RE = re.compile(r'\\[,;:!>]|\\q?quad\b')
_LEFT_RIGHT_RE = re.compile(r'\\(?:left|right)\s*')
_CE_RE = re.compile(r'\\ce\s*\{([^{}]*)\}')
_SUP_RE = re.compile(r'\^\{([^{}]*)\}|\^(\w)')
_SUB_RE = re.compile(r'_\{([^{}]*)\}|_(\w)')
# 定界符之外的裸写法：只认带花括号的 `_{2}`/`^{2}`。自然文本里几乎不会出现
# `_{`，而英文标识符里的 `snake_case` 很常见——所以裸 `_2` 只在 `$...$` 里转。
_BRACED_SUP_RE = re.compile(r'\^\{([^{}]*)\}')
_BRACED_SUB_RE = re.compile(r'_\{([^{}]*)\}')
_ARROW_RE = re.compile(r'<=>|--+>|<->|->')


def _sup(text):
    mapped = ''.join(_SUP.get(ch, '') for ch in text)
    return mapped if len(mapped) == len(text) else '^(' + text + ')'


def _sub(text):
    mapped = ''.join(_SUB.get(ch, '') for ch in text)
    return mapped if len(mapped) == len(text) else '_(' + text + ')'


def _chem(expr):
    """\\ce{H2O + CO2 -> H2CO3}：数字转下标、箭头转 Unicode，不做配平。"""
    body = expr.replace('<=>', '⇌').replace('<->', '↔')
    body = re.sub(r'--+>', '→', body).replace('->', '→').replace('<-', '←')
    # 元素/括号后的数字转下标（H2O → H₂O、(OH)2 → (OH)₂）；开头系数不动
    body = re.sub(r'(?<=[A-Za-z\)\]])(\d+)', lambda m: _sub(m.group(1)), body)
    return body.replace('^', '')


def _common(s):
    """定界符内外都安全的替换：分式、根式、包装、化学式、命令、花括号上下标、箭头。"""
    for _ in range(3):                      # \frac 允许一层套嵌，三轮足够
        s = _FRAC_RE.sub(r'(\1)/(\2)', s)
    s = _SQRT_N_RE.sub(lambda m: _sup(m.group(1)) + '√(' + m.group(2) + ')', s)
    s = _SQRT_RE.sub(r'√(\1)', s)
    s = _WRAP_RE.sub(r'\1', s)
    s = _LEFT_RIGHT_RE.sub('', s)
    s = _SPACING_RE.sub('', s)
    s = _CE_RE.sub(lambda m: _chem(m.group(1)), s)
    s = _CMD_RE.sub(lambda m: _CMDS.get(m.group(1), m.group(0)), s)
    s = s.replace('\\{', '{').replace('\\}', '}').replace('\\%', '%')
    s = _BRACED_SUP_RE.sub(lambda m: _sup(m.group(1)), s)
    s = _BRACED_SUB_RE.sub(lambda m: _sub(m.group(1)), s)
    # 箭头：`->` 在正文里几乎总是反应/推导箭头（代码块已被 _mathify 排除）
    return _ARROW_RE.sub(lambda m: '⇌' if m.group(0) == '<=>' else
                         ('↔' if m.group(0) == '<->' else '→'), s)


def _inline(text):
    """单个公式体 → Unicode（已去掉 $ 定界符）：额外认裸写 `x^2` / `H_2O`。"""
    s = _common(text)
    s = _SUP_RE.sub(lambda m: _sup(m.group(1) if m.group(1) is not None else m.group(2)), s)
    s = _SUB_RE.sub(lambda m: _sub(m.group(1) if m.group(1) is not None else m.group(2)), s)
    return s


def render(text):
    """把一段正文里的公式/记号压成 Unicode。

    `$...$` / `\\(...\\)` / `\\[...\\]` 里的内容按公式处理（裸写上下标也转）；
    定界符之外只转**无歧义**的写法（`\\frac`、`\\sqrt`、`\\alpha`、`H_{2}O`、`->`），
    不碰裸写 `snake_case` 这类普通文本——宁可少转，不可把正文改坏。
    """
    if not text:
        return text
    s = _MATH_DELIM_RE.sub(
        lambda m: _inline(next(g for g in m.groups() if g is not None)), text)
    return _common(s)


def has_formula(text):
    """是否含公式记号（导出层用来决定是否提示「已转为 Unicode」）。"""
    return bool(text) and bool(_MATH_DELIM_RE.search(text) or '\\' in text)


__all__ = ['has_formula', 'render']
