# -*- coding: utf-8 -*-
"""notebook 域包：代码笔记本（Jupyter 式分单元 + 持久 kernel）的对外契约面。

v8.2 Phase B 域化：本域原先散在 `api/notebook_routes.py`（路由）与 `utils/`
（`kernel.py` / `kernel_ipython.py` / `ipynb.py` / `cell_runner.py` /
`_notebook_kernel.py` 执行层）两处——路由在上层、执行引擎却住在基础设施层，
`utils` 因此反向 import `oj`（3 处层倒置）。归位成一个域包后，「执行复用 OJ 沙箱」
变成域与域之间的平级引用，基础设施层不再认识业务域。

目录职责：
- `routes.py`          蓝图 `api_notebook_bp`（18 个路由端点，前缀 /api/notebooks）
- `lint.py`            蓝图 `api_lint_bp`（报错标红，只读静态检查，前缀 /api/notebooks/lint）
- `kernel.py`          持久 kernel 管理与后端解析（subprocess / docker / ipython）
- `kernel_ipython.py`  真·Jupyter 消息协议后端（需 ipykernel + jupyter_client）
- `cell_runner.py`     Java/JS/C/C++ 单次编译运行（复用 oj.adapters）
- `ipynb.py`           与 nbformat v4 的双向映射（不引 nbformat 依赖）
- `_notebook_kernel.py` worker 引导脚本：**作为长驻子进程运行、不被 import**，
  `kernel.py` 以 `__file__` 同目录拼路径，移动本包即随之生效

外部只允许 `from notebook import <本面>`（装配根 app.py 取蓝图）；子模块是域内
私事，改名/再分组不得牵连包外——由 `tests/test_module_boundaries.py` 门 1/2/4/7 钉住。
"""
from notebook.cell_runner import (SUPPORTED_LANGUAGES, is_oneshot,
                                  language_catalog, normalize_language,
                                  run_oneshot, starter_code)
from notebook.ipynb import ipynb_to_cells, notebook_to_ipynb
from notebook.kernel import (interrupt_cell, kernel_manager, resolve_backend,
                             run_cell)
from notebook.kernel_ipython import ipykernel_available
from notebook.lint import api_lint_bp
from notebook.routes import api_notebook_bp

# v8.3 Phase C 蓝图注册表：本域有两个蓝图（笔记本主路由 + 报错标红），装配根只遍历本表。
BLUEPRINTS = [api_notebook_bp, api_lint_bp]

__all__ = [
    'api_notebook_bp',
    'api_lint_bp',
    'BLUEPRINTS',
    'kernel_manager',
    'run_cell',
    'interrupt_cell',
    'resolve_backend',
    'ipykernel_available',
    'notebook_to_ipynb',
    'ipynb_to_cells',
    'SUPPORTED_LANGUAGES',
    'is_oneshot',
    'run_oneshot',
    'language_catalog',
    'normalize_language',
    'starter_code',
]
