"""把 Python 控制台输出同时保存为有时间戳、可轮转的诊断日志。"""

from datetime import datetime
import atexit
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import threading

_log_path = None
_run_name = datetime.now().strftime('%Y-%m-%dT%H-%M-%S-%f')


def _configure_console():
    """关闭 Windows 快速编辑以免鼠标选择暂停服务, 正常退出时恢复输入模式."""
    if sys.platform != 'win32':
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel.GetStdHandle.restype = wintypes.HANDLE
    kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetConsoleMode.restype = wintypes.BOOL
    kernel.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.SetConsoleMode.restype = wintypes.BOOL
    handle = kernel.GetStdHandle(-10 & 0xffffffff)
    mode = wintypes.DWORD()
    if not kernel.GetConsoleMode(handle, ctypes.byref(mode)) or not mode.value & 0x0040:
        return
    if not kernel.SetConsoleMode(handle, (mode.value | 0x0080) & ~0x0040):
        return

    def restore_console():
        """将当前控制台交还启动服务前的输入模式."""
        kernel.SetConsoleMode(handle, mode.value)

    atexit.register(restore_console)


def client_log_directory(base):
    """按实际运行日志名称归档客户端文件；无文件日志时沿用本次运行标识。"""
    directory = Path(base) / 'logs'
    if _log_path is not None and _log_path.parent == directory.resolve():
        return _log_path.with_suffix('')
    return directory / _run_name


class _LogHandler(RotatingFileHandler):
    """日志写入失败仅向原始控制台告警，避免递归记录错误。"""

    def handleError(self, record):
        """磁盘不可写时保留控制台运行，不把错误写回日志包装器。"""
        if not getattr(self, '_warned', False):
            self._warned = True
            sys.__stderr__.write('[日志] 无法写入运行日志，控制台输出不受影响。\n')


class _LogStream:
    """保持原始控制台行为，按完整行同步写入共享日志处理器。"""

    def __init__(self, console, handler):
        """保存原始流和共享处理器，并为当前流维护未结束的行。"""
        self.console, self.handler = console, handler
        self.pending = ''
        self.lock = threading.RLock()

    def write(self, text):
        """完整行先落盘再输出原文, 控制台暂停时仍保留当前日志."""
        with self.lock:
            self.pending += text
            while '\n' in self.pending:
                line, self.pending = self.pending.split('\n', 1)
                self.handler.handle(logging.LogRecord('hoshimi', logging.INFO, '', 0, line.rstrip('\r'), (), None))
            return self.console.write(text)

    def flush(self):
        """刷新控制台和文件；完整行在 write 时已写入。"""
        self.console.flush()
        self.handler.flush()

    def __getattr__(self, name):
        """将编码、终端状态等未改动的流属性交还原始控制台。"""
        return getattr(self.console, name)


def install_log_capture(base):
    """关闭快速编辑并创建独立日志, 单文件 10 MiB, 保留三份轮转文件."""
    global _log_path
    _configure_console()
    directory = Path(base) / 'logs'
    try:
        directory.mkdir(parents=True, exist_ok=True)
        filename = datetime.now().strftime('%Y-%m-%dT%H-%M-%S-%f') + '.log'
        handler = _LogHandler(directory / filename, maxBytes=10 * 1024 * 1024, backupCount=3, encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
    except OSError:
        print('[日志] 无法创建运行日志，控制台输出不受影响。', file=sys.stderr)
        return
    sys.stdout, sys.stderr = _LogStream(sys.stdout, handler), _LogStream(sys.stderr, handler)
    _log_path = Path(handler.baseFilename)
