"""winhide.py - 让 pywebview 主进程派生的子进程不再闪黑框。

问题：N3 ROOT 用 `pythonw.exe` 启动（无控制台）。在这种进程里 spawn 一个
控制台程序（adb.exe / powershell.exe / ffmpeg.exe / cmd.exe），Windows 会给它
新建一个控制台窗口 —— 表现为"投屏时每隔几秒弹一个窗，然后自己消失"。

修法：给 subprocess 的每次调用补上 CREATE_NO_WINDOW，让控制台程序在后台跑。
只处理没有显式指定 creationflags 的调用，已有的（比如开终端的 DETACHED_PROCESS）
保持原样，不改变行为。

这个模块要在任何业务代码之前 import（webapp.py / main.py 的第一行）。
"""
from __future__ import annotations

import subprocess
import sys

CREATE_NO_WINDOW = 0x08000000
_APPLIED = False


def apply() -> bool:
    """给 subprocess.Popen / run 打补丁；返回是否生效。"""
    global _APPLIED
    if _APPLIED or not sys.platform.startswith("win"):
        return _APPLIED

    _popen = subprocess.Popen

    class _Popen(_popen):  # type: ignore[misc,valid-type]
        def __init__(self, *args, **kwargs):
            if "creationflags" not in kwargs:
                kwargs["creationflags"] = CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)

    _run = subprocess.run

    def _run_hidden(*args, **kwargs):
        if "creationflags" not in kwargs:
            kwargs["creationflags"] = CREATE_NO_WINDOW
        return _run(*args, **kwargs)

    subprocess.Popen = _Popen          # type: ignore[assignment]
    subprocess.run = _run_hidden       # type: ignore[assignment]
    _APPLIED = True
    return True


apply()
