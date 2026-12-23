# -*- coding: utf-8 -*-
"""v8.7 身份数据分类分级 + 脱敏单一来源。

背景：系统身份面字段只有 username / email / role（无手机号、身份证、真实姓名），
此前 email 在教师端接口全量明文下发、访问日志留痕，属未分级对待的缺口。
本模块是「敏感度分级字典 + 脱敏函数」的单源：
- 分级口径供代码与文档互查（说明文档「身份数据分类分级」节与本字典同源）；
- mask_email / redact_pii 供接口序列化与日志格式化统一调用，禁止各出口自写遮蔽正则。

只依赖标准库，任何模块可安全 import（不得反依赖 db/logger，防环）。
"""

import re

# ── 分级定义（参照个人信息保护通行的四级口径） ──────────────────────────
GRADE_LABELS = {
    'L1': '极密：泄露直接危害账号或系统安全，任何接口/日志/导出都不得出现原文',
    'L2': '个人信息（PII）：仅在最小必要范围可见，跨角色展示与日志必须脱敏',
    'L3': '内部业务数据：登录态/角色门禁内可见原文，匿名与他人在展示层脱敏',
    'L4': '公开数据：无需脱敏',
}

# 字段级登记（table.column 口径；新增身份类字段必须在此登记，否则视为未定级）
FIELD_GRADING = {
    'user.password_hash': ('L1', 'bcrypt 哈希，永不出任何接口与日志'),
    'user.token_valid_at': ('L1', '吊销水位，仅服务端比对用，不下发'),
    'sys_config.secret': ('L1', '密钥类配置，下发一律 ******（utils/sys_config.py 既有口径）'),
    'user.email': ('L2', '直接标识符：本人可见原文；教师端名册默认脱敏，reveal=1 显式查看；日志一律 redact'),
    'user.username': ('L2', '准标识符：全站展示字段（社区匿名场景展示层除外，见 community 脱敏口径）'),
    'user.role': ('L3', '角色标签，接口按需下发'),
    'user.is_study_report_public': ('L3', '本人可见的学习报告开关'),
    'access_log.remote_addr': ('L2', 'IP 属个人信息，日志文件不外发、不入 git（logs/ 已 ignore）'),
    'result.score': ('L3', '成绩：本人/归属教师可见，同学间不可见（既有 RBAC 门）'),
}


def mask_email(email):
    """邮箱遮蔽：保留 local 首字符与域名，其余以 *** 替代。

    - 空值原样返回（None/'' 不造假数据，前端按既有口径显示占位）；
    - 无 @ 的脏值整串打为 ***（宁可全遮不可漏尾）；
    - local 只有一个字符时不重复叠加，输出 *@domain。
    """
    if not email:
        return email
    local, sep, domain = str(email).partition('@')
    if not sep:
        return '***'
    if len(local) <= 1:
        return f'*@{domain}'
    return f'{local[0]}***@{domain}'


# 文本内邮箱识别（与 mask 同处的唯一正则；RFC 简化版，够用且不会误吞 URL 路径）
_EMAIL_RE = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}')


def redact_pii(text):
    """把任意文本（日志行/URL query）中出现的邮箱全部替换为遮蔽形态。

    给日志 Formatter 用：非字符串入参先 str() 再洗，保证日志链路本身绝不因
    洗数据失败而丢日志——任何异常都退回原文（宁留原文不炸日志）。
    """
    try:
        if not isinstance(text, str):
            text = str(text)
        return _EMAIL_RE.sub(lambda m: mask_email(m.group(0)), text)
    except Exception:  # noqa: BLE001 日志兜底路径，绝不抛出
        return text
