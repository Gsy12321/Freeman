# -*- coding: utf-8 -*-
# 覆盖 PyInstaller hooks-contrib 的内置 `hook-notebook.py`（v8.5 frozen 实测）。
#
# 起因：本仓的 `notebook/` 是 v8.2 域化建起来的**自有业务包**（代码笔记本：
# routes/lint/kernel/cell_runner/ipynb），而 PyInstaller 按**顶层模块名**匹配
# hook，`_pyinstaller_hooks_contrib/stdhooks/hook-notebook.py` 针对的是
# Jupyter Notebook 那个发行包。它第一行就 `from jupyter_core.paths import ...`，
# 本机没装 jupyter_core，于是打包直接死在：
#   ImportErrorWhenRunningHook: Failed to import module __PyInstaller_hooks_0_notebook
# 也就是说，v8.2 把执行层从 utils/ 归位成 `notebook/` 域包那天起，frozen 形态
# 就被这个名字撞车悄悄打断了（当时没打 exe，所以没响）。
#
# 本文件放在 app.spec 的 `hookspath` 里，**同名覆盖**内置 hook：我们的 `notebook/`
# 就是普通源码包，由 Analysis 顺依赖正常收集，不需要任何 Jupyter 数据/子模块处理。
# 所以这里刻意什么都不做——若将来真的引入 Jupyter 发行包，应改本域包名或删掉本文件。
