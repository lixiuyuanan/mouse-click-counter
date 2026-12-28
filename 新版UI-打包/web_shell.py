# -*- coding: utf-8 -*-
"""鼠标点击次数记录 · Web 外壳（新版界面）

计数钩子、托盘、备份、自启动、单实例等逻辑全部来自 mouse_counter.py
（该文件与原项目逐字节一致，未作任何修改）。本文件只做三件事：

  1) 复用原模块的后台线程（鼠标钩子 + 托盘）与 Stats 数据层
  2) 把界面需要的数据打包成 JSON：GET /api/state
  3) 起一个只监听 127.0.0.1 的本地 HTTP 服务，WebView2 窗口指向它

命令行：
  （无参数）      正常启动：后台线程 + 窗口
  --serve PORT    只起本地服务，不装钩子、不建托盘、不开窗口（调试用）
  --selftest      起服务并自检数据通路，打印结果后退出（不弹窗）
"""
import atexit
import ctypes
import ctypes.wintypes as wintypes
import datetime
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import mouse_counter as mc

APP_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DAYS = 90          # 送给前端的日历窗口长度
APP_VERSION = "3.2.1"  # 界面显示的版本号（exe / version_info.txt 一致）


def message_box(text, title=None):
    """原生 MessageBox（不引 tkinter，窗口风格跟系统一致）。"""
    import ctypes
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title or mc.APP_TITLE, 0x10)
    except Exception:
        pass


def old_instance_running():
    """旧版（V2.x）是否还在跑。两版共用同一份数据文件，同时跑会重复计数。"""
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, 0, mc.MUTEX_NAME)
    already = ctypes.get_last_error() == mc.ERROR_ALREADY_EXISTS
    if handle:
        kernel32.CloseHandle(handle)
    return already


def res_dir():
    """web_ui 目录（打包后位于临时解包目录）。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, "web_ui")
    return os.path.join(APP_DIR, "web_ui")


def isolate_data():
    """把模块的所有落盘入口指向临时目录（仅测试用，绝不碰用户真实数据）。"""
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="mcweb_"))
    mc.EXE_DIR = tmp
    mc.APP_DIR = tmp
    mc.DATA_FILE = os.path.join(tmp, mc.DATA_NAME)
    mc.LOG_FILE = os.path.join(tmp, "error.log")
    mc.TRAY_LOG = os.path.join(tmp, "tray.log")
    mc._data_search_dirs = lambda: []
    return tmp


# ---------------------------------------------------------------------------
# 单实例提权交接 & 托盘图标彻底清理（只在 web_shell 层包装，不改 mouse_counter.py）
# ---------------------------------------------------------------------------

_TRAY_HWNDS = set()          # 本进程所有曾成功 NIM_ADD 的托盘窗口句柄，用于退出/重建时全部 NIM_DELETE
_TRAY_ORIG_ADD = mc.add_tray_icon
_TRAY_ORIG_CREATE_WIN = mc.create_tray_window


def _delete_tray_hwnd(hwnd):
    if not hwnd:
        return
    try:
        nid = mc.NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(mc.NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        mc.shell32_api().Shell_NotifyIconW(2, ctypes.byref(nid))   # NIM_DELETE = 2
    except Exception:
        pass


def cleanup_tray_everywhere():
    """删除本进程出现过的所有托盘图标项（含窗口已销毁留下的幽灵图标）。"""
    try:
        hwnds = set(_TRAY_HWNDS)
        cur = mc.TRAY.get("hwnd")
        if cur:
            hwnds.add(cur)
        for h in hwnds:
            _delete_tray_hwnd(h)
        mc.tray_remove()
    except Exception:
        pass


def _tray_add_recorded(u, hwnd):
    ok = _TRAY_ORIG_ADD(u, hwnd)
    if ok and hwnd:
        _TRAY_HWNDS.add(hwnd)
    return ok


def _tray_create_recorded(u, sink):
    # 新建托盘窗口前先清掉旧句柄对应的图标项，避免新旧图标并存
    hwnds = set(_TRAY_HWNDS)
    cur = mc.TRAY.get("hwnd")
    if cur:
        hwnds.add(cur)
    for h in hwnds:
        _delete_tray_hwnd(h)
    return _TRAY_ORIG_CREATE_WIN(u, sink)


mc.add_tray_icon = _tray_add_recorded
mc.create_tray_window = _tray_create_recorded
atexit.register(cleanup_tray_everywhere)


def mutex_exists():
    """只读探测当前单实例互斥体是否已存在（不创建互斥体、不占锁）。"""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenMutexW.restype = ctypes.c_void_p
    k.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.OpenMutexW(0x00100000, False, mc.MUTEX_NAME)   # SYNCHRONIZE
    if h:
        k.CloseHandle(ctypes.c_void_p(h))
        return True
    return False


def _release_singleton_mutex():
    h = mc.SINGLETON.get("mutex")
    if h:
        try:
            ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(h))
        except Exception:
            pass
        mc.SINGLETON["mutex"] = None


def relaunch_elevated_no_unlock(extra=""):
    """请求 UAC 提权重启自身，但不释放本进程互斥体。
    成功返回 True（此时 UAC 已批准、提权子进程已拉起，由调用方随后放锁退出）；
    取消或失败返回 False（互斥体与托盘均未动过，当前实例照常运行）。"""
    tail = (" " + extra) if extra else ""
    args = ("--elevated" + tail) if mc.FROZEN else '"%s" --elevated%s' % (
        os.path.join(mc.EXE_DIR, "mouse_counter.py"), tail)
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.ShellExecuteW.restype = ctypes.c_void_p
        shell32.ShellExecuteW.argtypes = [
            ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
            ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
        ret = shell32.ShellExecuteW(None, "runas", sys.executable, args, mc.EXE_DIR, 1)
        if (ret or 0) > 32:
            mc.tray_log("已请求以管理员身份重启")
            return True
        mc.log("提权被取消或失败, 返回值=%s" % (ret,))
    except Exception as exc:
        mc.log("提权重启失败: %r" % (exc,))
    return False


def startup_elevate_check(args, test_mode, silent):
    """启动期提权：返回 True 表示已拉起提权子进程、本进程应立即退出（尚未抢锁/建窗/建托盘）。"""
    if test_mode or silent or "--elevated" in args or mc.is_elevated():
        return False
    if mutex_exists():
        return False
    return bool(relaunch_elevated_no_unlock())


def acquire_single_instance_retry(retries=0, interval=0.1):
    """抢单实例互斥体；retries>0 时允许等旧实例放锁后接管（用于 --elevated 交接）。"""
    for i in range(max(1, retries + 1)):
        unique, handle = mc.acquire_single_instance()
        if unique:
            return unique, handle
        _release_singleton_mutex()
        if i < retries:
            time.sleep(interval)
    return False, None


def stop_hook_thread():
    """通知后台钩子/托盘消息线程退出循环，避免退出时留下未清理托盘图标。"""
    try:
        tid = mc.HOOK_STATE.get("thread_id")
        if tid:
            mc.user32_api().PostThreadMessageW(ctypes.c_int(tid), 0x0012, 0, 0)  # WM_QUIT
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 鼠标硬件识别（Raw Input）：只用于档案绑定与自动切换，不参与点击计数
# 计数仍走 mouse_counter.py 的 WH_MOUSE_LL 全局钩子，统计口径不变。
# ---------------------------------------------------------------------------

RIM_TYPEMOUSE = 0
RIDI_DEVICENAME = 0x20000007
RIDEV_REMOVE = 0x00000001
RIDEV_INPUTSINK = 0x00000100
RID_INPUT = 0x10000003
WM_INPUT = 0x00FF
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_QUIT = 0x0012
RI_MOUSE_DOWN_MASK = 0x0001 | 0x0004 | 0x0010 | 0x0040 | 0x0100  # 左右中/侧键按下
_HWID_RE = re.compile(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})")


class _RAWINPUTDEVICELIST(ctypes.Structure):
    _fields_ = [("hDevice", wintypes.HANDLE), ("dwType", wintypes.DWORD)]


class _RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]


class _RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD),
                ("hDevice", wintypes.HANDLE), ("wParam", wintypes.WPARAM)]


class _RAWBUTTONS(ctypes.Structure):
    _fields_ = [("usButtonFlags", wintypes.USHORT), ("usButtonData", wintypes.USHORT)]


class _RAWBUTTONU(ctypes.Union):
    _fields_ = [("ulButtons", wintypes.ULONG), ("buttons", _RAWBUTTONS)]


class _RAWMOUSE(ctypes.Structure):
    _fields_ = [("usFlags", wintypes.USHORT), ("u", _RAWBUTTONU),
                ("ulRawButtons", wintypes.ULONG), ("lLastX", wintypes.LONG),
                ("lLastY", wintypes.LONG), ("ulExtraInformation", wintypes.ULONG)]


class _RAWINPUTMOUSE(ctypes.Structure):
    _fields_ = [("header", _RAWINPUTHEADER), ("mouse", _RAWMOUSE)]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", wintypes.LPVOID),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HANDLE),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


def _user32():
    if hasattr(_user32, "u"):
        return _user32.u
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetRawInputDeviceList.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.UINT), wintypes.UINT]
    u.GetRawInputDeviceList.restype = wintypes.UINT
    u.GetRawInputDeviceInfoW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID, ctypes.POINTER(wintypes.UINT)]
    u.GetRawInputDeviceInfoW.restype = wintypes.UINT
    u.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID,
                                 ctypes.POINTER(wintypes.UINT), wintypes.UINT]
    u.GetRawInputData.restype = wintypes.UINT
    u.RegisterRawInputDevices.argtypes = [wintypes.LPVOID, wintypes.UINT, wintypes.UINT]
    u.RegisterRawInputDevices.restype = wintypes.BOOL
    u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.DefWindowProcW.restype = wintypes.LPARAM
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                 wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    u.CreateWindowExW.restype = wintypes.HWND
    u.DestroyWindow.argtypes = [wintypes.HWND]
    u.DestroyWindow.restype = wintypes.BOOL
    _user32.u = u
    return u


def _device_name(hdev):
    u = _user32()
    size = wintypes.UINT(1024)
    buf = ctypes.create_unicode_buffer(1024)
    if not u.GetRawInputDeviceInfoW(hdev, RIDI_DEVICENAME, buf, ctypes.byref(size)):
        return ""
    return buf.value or ""


def _hwid_from_path(path):
    m = _HWID_RE.search(path or "")
    if not m:
        return ""
    return "%s:%s" % (m.group(1).upper(), m.group(2).upper())


def online_mouse_hwids():
    """当前在线鼠标的 VID:PID 集合（无 VID/PID 的虚拟鼠标节点自然排除）。"""
    u = _user32()
    n = wintypes.UINT(0)
    if u.GetRawInputDeviceList(None, ctypes.byref(n), ctypes.sizeof(_RAWINPUTDEVICELIST)) != 0 or n.value == 0:
        return set()
    arr = (_RAWINPUTDEVICELIST * n.value)()
    got = u.GetRawInputDeviceList(arr, ctypes.byref(n), ctypes.sizeof(_RAWINPUTDEVICELIST))
    if got == 0xFFFFFFFF or got == 0xFFFFFFFFFFFF:
        return set()
    out = set()
    for i in range(min(int(n.value), int(got))):
        if arr[i].dwType != RIM_TYPEMOUSE:
            continue
        hwid = _hwid_from_path(_device_name(arr[i].hDevice))
        if hwid:
            out.add(hwid)
    return out


_BIND_CLASS = "MCBindOnceWnd"
_BIND_CTX = None
_BIND_PROC = None
_BIND_CLASS_REGISTERED = False


def _bind_wnd_proc(hwnd, msg, wp, lp):
    ctx = _BIND_CTX
    u = ctypes.windll.user32
    try:
        if msg == WM_INPUT and ctx is not None and not ctx.get("done"):
            # 只接受真实硬件设备（hDevice 非空）的按键按下；软件注入点击 hDevice 为空，自然忽略
            if time.monotonic() - ctx["t0"] >= 0.25:
                size = wintypes.UINT(0)
                hdr_size = ctypes.sizeof(_RAWINPUTHEADER)
                u.GetRawInputData(wintypes.HANDLE(lp), RID_INPUT, None, ctypes.byref(size), hdr_size)
                if size.value >= ctypes.sizeof(_RAWINPUTMOUSE):
                    buf = (ctypes.c_byte * size.value)()
                    got = u.GetRawInputData(wintypes.HANDLE(lp), RID_INPUT, buf, ctypes.byref(size), hdr_size)
                    if got != 0xFFFFFFFF:
                        raw = _RAWINPUTMOUSE.from_buffer_copy(bytes(buf))
                        if (raw.header.dwType == RIM_TYPEMOUSE
                                and (raw.mouse.u.buttons.usButtonFlags & RI_MOUSE_DOWN_MASK)
                                and raw.header.hDevice):
                            hwid = _hwid_from_path(_device_name(raw.header.hDevice))
                            if hwid:
                                ctx["done"] = True
                                ctx["result"] = {"ok": True, "hwid": hwid,
                                                 "label": "VID_" + hwid.replace(":", "&PID_")}
                                u.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        if msg == WM_CLOSE:
            # 窗口由创建它的本线程销毁，避免跨线程 DestroyWindow 失败
            u.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            u.PostQuitMessage(0)
            return 0
    except Exception as exc:                       # noqa: BLE001
        mc.log("绑定窗口回调异常: %r" % (exc,))
    return _user32().DefWindowProcW(hwnd, msg, wp, lp)


def _ensure_bind_class(u):
    global _BIND_PROC, _BIND_CLASS_REGISTERED
    if _BIND_CLASS_REGISTERED:
        return True
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    u.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
    u.RegisterClassW.restype = wintypes.ATOM
    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_long, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    _BIND_PROC = WNDPROC(_bind_wnd_proc)
    wc = _WNDCLASSW()
    wc.lpfnWndProc = ctypes.cast(_BIND_PROC, wintypes.LPVOID)
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.lpszClassName = _BIND_CLASS
    if not u.RegisterClassW(ctypes.byref(wc)):
        err = ctypes.get_last_error()
        if err != 1410:                     # ERROR_CLASS_ALREADY_EXISTS
            mc.log("绑定窗口类注册失败 err=%s" % err)
            return False
    _BIND_CLASS_REGISTERED = True
    return True


def _capture_click_thread(box, timeout):
    """在独立线程里建窗口 + 消息循环 + RIDEV_INPUTSINK 监听一次点击，同线程销毁。"""
    global _BIND_CTX
    u = _user32()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    u.GetMessageW.argtypes = [wintypes.LPVOID, wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u.GetMessageW.restype = ctypes.c_int
    u.TranslateMessage.argtypes = [wintypes.LPVOID]
    u.DispatchMessageW.argtypes = [wintypes.LPVOID]
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.PostQuitMessage.argtypes = [ctypes.c_int]

    class _MSG(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                    ("wParam", wintypes.WPARAM), ("lParam", wintypes.LPARAM),
                    ("time", wintypes.DWORD), ("pt", wintypes.POINT),
                    ("lPrivate", wintypes.ULONG)]

    u.GetMessageW.argtypes = [ctypes.POINTER(_MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]

    ctx = {"done": False, "result": None, "t0": 0.0}
    hwnd = None
    try:
        if not _ensure_bind_class(u):
            box.put({"ok": False, "error": "无法初始化绑定监听窗口"})
            return
        # RIDEV_INPUTSINK 需要可见顶层窗口才投递后台输入；用 TOOLWINDOW 小窗 + 不激活显示，不抢焦点
        hwnd = u.CreateWindowExW(0x00000080, _BIND_CLASS, "MCBind", 0x00000000,
                                 0, 0, 4, 4, None, None,
                                 kernel32.GetModuleHandleW(None), None)
        if not hwnd:
            box.put({"ok": False, "error": "无法创建绑定监听窗口"})
            return
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.ShowWindow(hwnd, 4)               # SW_SHOWNOACTIVATE
        _BIND_CTX = ctx
        rid = _RAWINPUTDEVICE(0x01, 0x02, RIDEV_INPUTSINK, hwnd)
        if not u.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(_RAWINPUTDEVICE)):
            box.put({"ok": False, "error": "无法注册鼠标原始输入监听"})
            return
        ctx["t0"] = time.monotonic()
        deadline = ctx["t0"] + timeout

        PM_REMOVE = 0x0001
        u.PeekMessageW.argtypes = [ctypes.POINTER(_MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        u.PeekMessageW.restype = wintypes.BOOL
        u.MsgWaitForMultipleObjects.argtypes = [wintypes.DWORD, wintypes.LPVOID, wintypes.BOOL, wintypes.DWORD, wintypes.DWORD]
        u.MsgWaitForMultipleObjects.restype = wintypes.DWORD

        got_quit = False
        msg = _MSG()
        while not got_quit:
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                if msg.message == WM_QUIT:
                    got_quit = True
                    break
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            if got_quit or ctx.get("done"):
                break
            now = time.monotonic()
            if now >= deadline:
                break
            u.MsgWaitForMultipleObjects(0, None, False, int(min(0.1, max(0.01, deadline - now)) * 1000), 0x04FF)
        box.put(ctx.get("result") or {"ok": False, "error": "%d 秒内未检测到鼠标点击，请重试" % int(timeout)})
    except Exception as exc:                       # noqa: BLE001
        mc.log("鼠标绑定监听异常: %r" % (exc,))
        box.put({"ok": False, "error": "绑定监听出错：%s" % exc})
    finally:
        if hwnd:
            try:
                u.DestroyWindow(hwnd)
            except Exception:
                pass
        try:
            rid_rm = _RAWINPUTDEVICE(0x01, 0x02, RIDEV_REMOVE, None)
            u.RegisterRawInputDevices(ctypes.byref(rid_rm), 1, ctypes.sizeof(_RAWINPUTDEVICE))
        except Exception:
            pass
        _BIND_CTX = None


def capture_one_mouse_click(timeout=10.0):
    """记录下一次鼠标点击的硬件 ID（VID:PID）。超时或失败返回 ok False。"""
    box = queue.Queue()
    t = threading.Thread(target=_capture_click_thread, args=(box, float(timeout)),
                         name="MouseBindCapture", daemon=True)
    t.start()
    try:
        return box.get(timeout=float(timeout) + 4.0)
    except queue.Empty:
        return {"ok": False, "error": "绑定监听超时，请重试"}


def screen_metrics():
    """主屏的逻辑尺寸（CSS 像素）与缩放比。"""
    u = ctypes.windll.user32
    try:
        w_px = u.GetSystemMetrics(0)          # SM_CXSCREEN
        h_px = u.GetSystemMetrics(1)          # SM_CYSCREEN
        dpi = u.GetDpiForSystem()
    except Exception:
        return 1920, 1080, 1.0
    scale = (dpi or 96) / 96.0
    return int(w_px / scale), int(h_px / scale), scale


def find_own_window():
    """按进程号找自己的主窗口（打包后 WebView2 窗口在子进程里，句柄取不到时的兜底）。"""
    u = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lparam):
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid() and u.IsWindowVisible(hwnd):
            r = wintypes.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            if (r.right - r.left) > 200 and (r.bottom - r.top) > 200:
                found.append((hwnd, (r.right - r.left) * (r.bottom - r.top)))
        return True

    u.EnumWindows(cb, 0)
    if not found:
        return None
    found.sort(key=lambda x: -x[1])
    return found[0][0]


# ---------------------------------------------------------------------------
# 数据桥：Stats → JSON
# ---------------------------------------------------------------------------

class _MINMAXINFO(ctypes.Structure):
    _fields_ = [("ptReserved", wintypes.POINT),
                ("ptMaxSize", wintypes.POINT),
                ("ptMaxPosition", wintypes.POINT),
                ("ptMinTrackSize", wintypes.POINT),
                ("ptMaxTrackSize", wintypes.POINT)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


# 最大化时用工作区（不含任务栏）而不是整块屏幕。
WM_GETMINMAXINFO = 0x0024
_FRAME_PROC = None      # 必须保持引用，否则回调被 GC 回收后窗口直接崩


def install_frame_hooks(hwnd):
    """子类化窗口过程：最大化尺寸贴合工作区。返回 True 表示已装上。"""
    global _FRAME_PROC
    if not hwnd or _FRAME_PROC is not None:
        return False
    u = ctypes.windll.user32
    PTR = ctypes.c_void_p
    u.GetWindowLongPtrW.restype = PTR
    u.GetWindowLongPtrW.argtypes = [PTR, ctypes.c_int]
    u.SetWindowLongPtrW.restype = PTR
    u.SetWindowLongPtrW.argtypes = [PTR, ctypes.c_int, PTR]
    u.CallWindowProcW.restype = PTR
    u.CallWindowProcW.argtypes = [PTR, PTR, ctypes.c_uint, PTR, PTR]
    u.MonitorFromWindow.restype = PTR
    u.MonitorFromWindow.argtypes = [PTR, ctypes.c_uint]
    u.GetMonitorInfoW.restype = wintypes.BOOL
    u.GetMonitorInfoW.argtypes = [PTR, ctypes.POINTER(_MONITORINFO)]

    old_proc = u.GetWindowLongPtrW(hwnd, -4)     # GWLP_WNDPROC
    PROC = ctypes.WINFUNCTYPE(PTR, PTR, ctypes.c_uint, PTR, PTR)

    def wnd_proc(h, msg, wp, lp):
        try:
            if msg == WM_GETMINMAXINFO:
                rc = u.CallWindowProcW(old_proc, h, msg, wp, lp)
                mmi = ctypes.cast(lp, ctypes.POINTER(_MINMAXINFO)).contents
                mon = u.MonitorFromWindow(h, 2)   # MONITOR_DEFAULTTONEAREST
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if u.GetMonitorInfoW(mon, ctypes.byref(mi)):
                    work = mi.rcWork
                    mmi.ptMaxPosition.x = work.left - mi.rcMonitor.left
                    mmi.ptMaxPosition.y = work.top - mi.rcMonitor.top
                    mmi.ptMaxSize.x = work.right - work.left
                    mmi.ptMaxSize.y = work.bottom - work.top
                return rc
        except Exception:
            pass
        return u.CallWindowProcW(old_proc, h, msg, wp, lp)

    _FRAME_PROC = PROC(wnd_proc)
    u.SetWindowLongPtrW(hwnd, -4, ctypes.cast(_FRAME_PROC, PTR))
    return True


class Bridge(object):
    """把 Stats 的状态整理成前端要的 JSON，并处理前端发回来的写操作。"""

    def __init__(self, stats, sink, test=False, silent=False):
        self.stats = stats
        self.sink = sink
        self.test = test
        self.silent = silent          # 开机静默启动：窗口先藏着，只驻留托盘
        self.window_shown = False     # 窗口是否已经显示过一次
        self.window = None
        self.status = ""
        self.tip = ""
        self.quit_flag = False
        self.quitting = False
        self.maximized = False
        self.normal_rect = None       # 最大化前的窗口矩形；自绘边框下靠它精确还原
        self._lock = threading.Lock()
        self._snap = None
        self._snap_at = 0.0
        self._last_save = time.time()
        self._last_tip = 0.0
        self._last_status = 0.0
        self._last_health = 0.0
        self._hw_bind_lock = threading.Lock()
        self._hw_manual_hold = False     # 用户手动切过档案后，本次设备组合内不自动抢切
        self._last_online = None

    # ---------- 读 ----------

    def profile_usage(self, prof):
        """档案起始日以来该档案的各键用量（与原程序 profile_usage 一致）。"""
        try:
            since = datetime.date.fromisoformat(prof.get("since") or mc.today().isoformat())
        except ValueError:
            since = mc.today()
        return self.stats.sum_range_for(prof["id"], since, mc.today())

    def _days(self):
        """最近 WEB_DAYS 天的每日各键计数；当天没有记录 = present False。"""
        stats = self.stats
        t = mc.today()
        out = []
        for i in range(WEB_DAYS - 1, -1, -1):
            d = t - datetime.timedelta(days=i)
            raw = stats.days.get(d.isoformat())
            present = isinstance(raw, dict) and bool(raw)
            keys = {k: stats._int_val(raw.get(k, 0)) for k in mc.KEYS} if present \
                else {k: 0 for k in mc.KEYS}
            out.append({"date": d.isoformat(), "present": present, "keys": keys})
        return out

    def _profiles(self):
        profs = mc.ensure_profiles(self.stats)
        pid = self.stats.settings.get("profile_id")
        out = []
        for p in profs:
            out.append({
                "id": p["id"],
                "name": p["name"],
                "device": p.get("switch") or "",
                "since": p.get("since") or "",
                "added": p.get("added") or "",
                "active": p["id"] == pid,
                "used": self.profile_usage(p),
                "life": p.get("life") or {},
                "labels": p.get("labels") or {},
                "hidden": list(p.get("hidden") or []),
                "hwid": p.get("hwid") or "",
            })
        return out

    def snapshot(self):
        """前端要的一份完整状态。"""
        now = time.time()
        with self._lock:
            if self._snap is not None and now - self._snap_at < 0.6:
                return self._snap
        stats = self.stats
        prof = mc.current_profile(stats)
        snap = {
            "version": APP_VERSION,
            "today": mc.today().isoformat(),
            "days": self._days(),
            "totals": {k: stats._int_val(v) for k, v in (stats.total or {}).items()},
            "profiles": self._profiles(),
            "active_profile": prof["id"],
            "labels": prof.get("labels") or {},
            "hidden": list(prof.get("hidden") or []),
            "settings": {
                "theme": "light",
                "autostart": mc.startup_enabled(),
                "backup_dir": stats.backup_dir(),
                "data_file": mc.DATA_FILE,
                "disclaimer_ok": bool(stats.get_setting("disclaimer_ok")),
                "elevated": mc.is_elevated(),
            },
            "status": self.status,
            "tip": self.tip,
            "recorded_days": stats.recorded_days(),
            "app": True,
            "silent": bool(self.silent),
            "window_shown": bool(self.window_shown),
            "about": {
                "version": APP_VERSION,
                "byline": mc.BYLINE,
                "github": mc.GITHUB_URL,
                "disclaimer": mc.DISCLAIMER_TEXT,
                "disclaimer_agree": mc.DISCLAIMER_AGREE,
                "help": mc.HELP_TEXT.replace("界面模式（跟随系统/浅色/深色）、", ""),
            },
        }
        with self._lock:
            self._snap = snap
            self._snap_at = now
        return snap

    # ---------- 写 ----------

    def action(self, name, args):
        """处理前端写操作；返回 {"ok": True/False, ...}。"""
        args = args or {}
        stats = self.stats
        try:
            if name == "set_theme":
                # 已取消深色模式，固定浅色
                stats.set_setting("theme", "light")
                stats.save(force=True)

            elif name == "set_disclaimer_ok":
                stats.set_setting("disclaimer_ok", True)
                stats.save()

            elif name == "set_key_label":
                prof = mc.current_profile(stats)
                key = args.get("key")
                if key not in mc.KEYS:
                    return {"ok": False, "error": "未知按键"}
                text = (args.get("value") or "").strip()
                labels = prof.setdefault("labels", {})
                if text:
                    labels[key] = text[:12]
                else:
                    labels.pop(key, None)
                stats.dirty = True
                stats.save()

            elif name == "set_key_hidden":
                prof = mc.current_profile(stats)
                key = args.get("key")
                if key not in mc.HIDEABLE_KEYS:
                    return {"ok": False, "error": "该按键不可隐藏"}
                hidden = list(prof.get("hidden") or [])
                if args.get("hidden"):
                    if key not in hidden:
                        hidden.append(key)
                elif key in hidden:
                    hidden.remove(key)
                prof["hidden"] = hidden
                stats.dirty = True
                stats.save()

            elif name == "set_autostart":
                want = bool(args.get("value"))
                mc.set_startup(want, stats)

            elif name == "switch_profile":
                self._hw_manual_hold = True     # 手动切换优先，本次设备组合内不被自动抢回
                if not self._apply_switch(args.get("id")):
                    return {"ok": False, "error": "档案不存在"}

            elif name == "bind_mouse_click":
                if not self._hw_bind_lock.acquire(blocking=False):
                    return {"ok": False, "error": "已有一次绑定正在等待点击"}
                try:
                    return capture_one_mouse_click(10.0)
                finally:
                    self._hw_bind_lock.release()

            elif name == "save_profile":
                self._save_profile(args)

            elif name == "delete_profile":
                self._delete_profile(args.get("id"))

            elif name == "manual_backup":
                dest = stats.manual_backup()
                return {"ok": True, "message": "已备份到：%s" % dest}

            elif name == "list_backups":
                d, names = stats.list_backups()
                return {"ok": True, "dir": d, "names": names}

            elif name == "restore_backup":
                name = args.get("name")
                if not name:
                    return {"ok": False, "error": "未指定备份"}
                total = stats.restore_backup(name)
                mc.ensure_profiles(stats)
                stats.select_profile(stats.settings.get("profile_id"))
                stats.dirty = True
                stats.save(force=True)
                return {"ok": True, "message": "已恢复，点击总计 %s 次。" % mc.fmt_full(total)}

            elif name == "set_backup_dir":
                path = (args.get("path") or "").strip()
                if path:
                    os.makedirs(path, exist_ok=True)
                stats.set_setting("backup_dir", path)
                stats.save()

            elif name == "open_data_folder":
                target = os.path.dirname(mc.DATA_FILE)
                os.makedirs(target, exist_ok=True)
                os.startfile(target)

            elif name == "open_link":
                webbrowser.open(args.get("url") or "")

            elif name == "hide_window":
                self.hide_window()

            elif name == "minimize_window":
                self.minimize_window()

            elif name == "maximize_window":
                self.maximize_window()

            elif name == "start_drag":
                self.start_drag()

            elif name == "start_resize":
                self.start_resize(args.get("edge") or "right")

            elif name == "restart_as_admin":
                stats.save(force=True)
                if relaunch_elevated_no_unlock():
                    # UAC 已批准、提权子进程已拉起（子进程会短暂重试等锁）：现在再放锁并退出
                    cleanup_tray_everywhere()
                    _release_singleton_mutex()
                    self.quitting = True
                    self.quit_flag = True
                    if self.window is not None:
                        try:
                            self.window.destroy()
                        except Exception as exc:
                            mc.log("关闭窗口失败: %r" % (exc,))
                    self._force_exit_later(2.0)
                    return {"ok": True, "message": "已请求以管理员身份重启"}
                return {"ok": False, "message": "已取消授权或提权失败，程序继续以普通权限运行。"}

            elif name == "quit":
                self.request_quit()

            else:
                return {"ok": False, "error": "未知操作 %s" % name}
        except Exception as exc:                       # noqa: BLE001
            mc.log("web action 失败 %s: %r" % (name, exc))
            return {"ok": False, "error": str(exc)}

        with self._lock:
            self._snap = None
        return {"ok": True}

    def _apply_switch(self, pid):
        """切换当前档案（手动、托盘与硬件自动切换共用同一实现）。"""
        stats = self.stats
        target = next((p for p in mc.ensure_profiles(stats)
                       if p["id"] == pid), None)
        if target is None:
            return False
        stats.settings["profile_id"] = target["id"]
        stats.select_profile(target["id"])
        stats.dirty = True
        stats.save()
        mc.update_tray_menu_state(stats)
        with self._lock:
            self._snap = None
        return True

    def check_hw_auto_switch(self):
        """按在线已绑定鼠标检测是否需要切换档案。

        规则：
        - 只有「恰好一只已绑定鼠标在线」才考虑切换；多只同时在线不猜。
        - 当前活跃档案的绑定鼠标已离线、而另一只已绑定鼠标在线 → 自动切过去。
        - 当前档案未绑定硬件时，只在设备插拔/上线集合变化（含启动首次）时切一次，
          避免用户在未绑定档案上工作时被定时器反复切走。
        - 用户手动切过档案（_hw_manual_hold）后，在线硬件组合不变就不再自动切。
        """
        if self.quitting or self.quit_flag:
            return False
        online = online_mouse_hwids()
        changed = (self._last_online is None) or (online != self._last_online)
        self._last_online = set(online)
        if changed:
            self._hw_manual_hold = False
        if self._hw_manual_hold or not online:
            return False

        profs = mc.ensure_profiles(self.stats)
        matched = [p for p in profs if p.get("hwid") and p["hwid"] in online]
        if len(matched) != 1:
            return False
        target = matched[0]
        cur_pid = self.stats.settings.get("profile_id")
        if target["id"] == cur_pid:
            return False
        cur = next((p for p in profs if p["id"] == cur_pid), None)
        cur_hwid = (cur or {}).get("hwid") or ""
        if not cur_hwid and not changed:
            return False
        # 投递给后台 loop 线程统一执行，避免与点击统计写盘并发
        self.sink.put(("switch-profile-auto", target["id"]))
        return True

    def start_hw_monitor(self):
        def loop():
            time.sleep(4.0)
            while not self.quit_flag and not self.quitting:
                try:
                    self.check_hw_auto_switch()
                except Exception as exc:           # noqa: BLE001
                    mc.log("鼠标硬件自动切换异常: %r" % (exc,))
                for _ in range(100):
                    if self.quit_flag or self.quitting:
                        return
                    time.sleep(0.1)

        threading.Thread(target=loop, daemon=True, name="MouseHwMonitor").start()

    def _save_profile(self, args):
        """新建 / 编辑档案。字段与原程序的档案表单一致。"""
        stats = self.stats
        name = (args.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "请填写鼠标名称"}
        hwid = args.get("hwid")
        if hwid is not None:
            hwid = str(hwid).strip().upper()
            if not re.fullmatch(r"[0-9A-F]{4}:[0-9A-F]{4}", hwid):
                hwid = ""
        life = {}
        for k, v in (args.get("life") or {}).items():
            if k in mc.KEYS:
                try:
                    n = int(float(v))
                except (TypeError, ValueError):
                    continue
                if n > 0:
                    life[k] = n
        profs = mc.ensure_profiles(stats)
        pid = args.get("id")
        target = next((p for p in profs if p["id"] == pid), None) if pid else None
        if target is None:
            pid = "p%d" % (int(time.time() * 1000) % 100000000)
            target = {
                "id": pid, "name": name, "switch": (args.get("switch") or "").strip(),
                "added": mc.today().isoformat(), "since": mc.today().isoformat(),
                "life": life, "labels": {}, "hidden": [], "hwid": hwid or "",
            }
            profs.append(target)
            stats.settings["profile_id"] = pid
            stats.select_profile(pid)
        else:
            target["name"] = name
            target["switch"] = (args.get("switch") or "").strip()
            target["life"] = life
            if args.get("since"):
                target["since"] = args["since"]
            if hwid is not None:
                target["hwid"] = hwid
        stats.dirty = True
        stats.save()
        mc.update_tray_menu_state(stats)
        with self._lock:
            self._snap = None
        return {"ok": True, "message": "已保存「%s」" % name}

    def _delete_profile(self, pid):
        stats = self.stats
        profs = mc.ensure_profiles(stats)
        if len(profs) <= 1:
            return {"ok": False, "error": "至少要保留一个鼠标档案。"}
        target = next((p for p in profs if p["id"] == pid), None)
        if target is None:
            return {"ok": False, "error": "档案不存在"}
        profs.remove(target)
        if stats.settings.get("profile_id") == pid:
            stats.settings["profile_id"] = profs[0]["id"]
        stats.select_profile(stats.settings["profile_id"])
        stats.dirty = True
        stats.save()
        mc.update_tray_menu_state(stats)
        with self._lock:
            self._snap = None
        return {"ok": True, "message": "已删除「%s」" % target["name"]}

    # ---------- 窗口 ----------

    def hwnd(self):
        try:
            h = self.window.native.Handle
            try:
                return int(h.ToInt64())
            except AttributeError:
                return int(h)
        except Exception:
            return find_own_window()

    def strip_caption(self):
        """去掉系统标题栏与边框，只留内容区；顺手给 DWM 要个圆角。"""
        hwnd = self.hwnd()
        if not hwnd:
            return
        try:
            u = ctypes.windll.user32
            u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            u.GetWindowLongW.restype = ctypes.c_long
            u.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            u.SetWindowLongW.restype = ctypes.c_long
            GWL_STYLE = -16
            WS_CAPTION, WS_THICKFRAME = 0x00C00000, 0x00040000
            style = u.GetWindowLongW(hwnd, GWL_STYLE)
            # 标题栏和粗边框都摘掉，客户区直接等于窗口（拉伸由网页边缘的
            # 拖拽带 + start_resize 完成，不靠系统边框命中）
            want = style & ~(WS_CAPTION | WS_THICKFRAME)
            if want != style:
                u.SetWindowLongW(hwnd, GWL_STYLE, want)
                SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_FRAMECHANGED = 1, 2, 4, 0x20
                u.SetWindowPos(hwnd, 0, 0, 0, 0, 0,
                               SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_FRAMECHANGED)
            install_frame_hooks(hwnd)
            try:
                pref = ctypes.c_int(2)              # DWMWCP_ROUND
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
            except Exception:
                pass
        except Exception as exc:
            mc.log("去除系统标题栏失败: %r" % (exc,))

    def start_drag(self):
        """按标题栏拖动窗口（鼠标左键松开即停）。

        偏移量直接取「当前光标位置 − 窗口左上角」，两边都是物理像素，
        不用管网页里的 CSS 坐标和缩放比，所以按下去不会先跳一下，
        鼠标走多少窗口就 1:1 跟多少。
        """
        hwnd = self.hwnd()
        if not hwnd:
            return
        u = ctypes.windll.user32
        cur = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(cur))
        rect = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rect))
        off_x = cur.x - rect.left
        off_y = cur.y - rect.top
        trace("start_drag hwnd=%s off=(%.0f,%.0f)" % (hwnd, off_x, off_y))

        def loop():
            pt = wintypes.POINT()
            n = 0
            while True:
                if not (u.GetAsyncKeyState(0x01) & 0x8000):   # VK_LBUTTON
                    break
                if not u.GetCursorPos(ctypes.byref(pt)):
                    break
                u.SetWindowPos(hwnd, 0, int(pt.x - off_x), int(pt.y - off_y),
                               0, 0, 0x0001 | 0x0004 | 0x0010)  # NOSIZE|NOZORDER|NOACTIVATE
                n += 1
                time.sleep(0.010)
            trace("drag loop done, %d frames" % n)

        threading.Thread(target=loop, daemon=True, name="WindowDrag").start()

    def start_resize(self, edge="right"):
        """按网页边缘的拖拽带拉伸窗口（鼠标左键松开即停）。

        edge 取 n/s/e/w/ne/nw/se/sw。尺寸照样按物理像素算，
        网页那边只负责在边缘 8px 内把按下事件报过来。
        """
        hwnd = self.hwnd()
        if not hwnd:
            return
        edge = str(edge).lower()
        if any(c not in "nsew" for c in edge):
            return
        u = ctypes.windll.user32
        u.IsZoomed.argtypes = [ctypes.c_void_p]
        u.IsZoomed.restype = wintypes.BOOL
        if u.IsZoomed(hwnd):                 # 最大化状态不拉伸
            return
        cur = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(cur))
        r0 = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r0))
        try:
            u.GetDpiForWindow.argtypes = [ctypes.c_void_p]
            u.GetDpiForWindow.restype = ctypes.c_uint
            dpi = u.GetDpiForWindow(hwnd) or 96
        except Exception:
            dpi = 96
        min_w = int(round(380 * dpi / 96.0))
        min_h = int(round(380 * dpi / 96.0))
        pw, ph = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        max_w = max(min_w, int(round(pw * 0.30)))
        max_h = max(min_h, int(round(ph * 0.60)))
        trace("start_resize edge=%s rect=%s" % (edge, (r0.left, r0.top, r0.right, r0.bottom)))

        def loop():
            pt = wintypes.POINT()
            n = 0
            l, t, r, b = r0.left, r0.top, r0.right, r0.bottom
            while True:
                if not (u.GetAsyncKeyState(0x01) & 0x8000):   # VK_LBUTTON
                    break
                if not u.GetCursorPos(ctypes.byref(pt)):
                    break
                dx = pt.x - cur.x
                dy = pt.y - cur.y
                l, t, r, b = r0.left, r0.top, r0.right, r0.bottom
                if "w" in edge:
                    l = max(min(r0.left + dx, r0.right - min_w), r0.right - max_w)
                if "e" in edge:
                    r = min(max(r0.right + dx, r0.left + min_w), r0.left + max_w)
                if "n" in edge:
                    t = max(min(r0.top + dy, r0.bottom - min_h), r0.bottom - max_h)
                if "s" in edge:
                    b = min(max(r0.bottom + dy, r0.top + min_h), r0.top + max_h)
                u.SetWindowPos(hwnd, 0, l, t, r - l, b - t,
                               0x0004 | 0x0010)              # NOZORDER|NOACTIVATE
                n += 1
                time.sleep(0.010)
            trace("resize loop done, %d frames, rect=%s" % (
                n, (l, t, r, b)))

        threading.Thread(target=loop, daemon=True, name="WindowResize").start()

    def minimize_window(self):
        if self.window is not None:
            try:
                self.window.minimize()
            except Exception:
                pass

    def maximize_window(self):
        """小窗的「放大 / 还原」：只在默认尺寸与 30%×50% 屏幕上限之间切换，不铺满全屏。"""
        if self.window is None:
            return
        try:
            hwnd = self.hwnd()
            u = ctypes.windll.user32
            if not hwnd:
                return
            if self.maximized:
                if self.normal_rect:
                    l, t, r, b = self.normal_rect
                    u.SetWindowPos(hwnd, 0, l, t, r - l, b - t, 0x0002 | 0x0004)
                self.maximized = False
            else:
                rect = wintypes.RECT()
                if not u.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return
                self.normal_rect = (rect.left, rect.top, rect.right, rect.bottom)
                pw, ph = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
                max_w, max_h = int(round(pw * 0.30)), int(round(ph * 0.60))
                if (rect.right - rect.left) < max_w - 4 or (rect.bottom - rect.top) < max_h - 4:
                    u.SetWindowPos(hwnd, 0, rect.left, rect.top, max_w, max_h, 0x0002 | 0x0004)
                    self.maximized = True
        except Exception:
            pass

    def hide_window(self):
        """× / 「隐藏到后台」：只隐藏窗口，程序留在托盘继续记录。"""
        if self.window is not None:
            try:
                self.window.hide()
            except Exception as exc:
                mc.log("隐藏窗口失败: %r" % (exc,))
        hwnd = self.hwnd()
        if hwnd:
            try:
                ctypes.windll.user32.ShowWindow(hwnd, 0)     # SW_HIDE
            except Exception as exc:
                mc.log("隐藏窗口失败: %r" % (exc,))

    def show_window(self):
        """托盘单击 / 唤回：窗口显示出来并置前（隐藏了或最小化了都能恢复）。"""
        hwnd = self.hwnd()
        if hwnd:
            try:
                u = ctypes.windll.user32
                # 隐藏的窗口要用 SW_SHOW 才显示得出来；最小化的要用 SW_RESTORE 还原
                u.ShowWindow(hwnd, 9 if u.IsIconic(hwnd) else 5)
                u.SetForegroundWindow(hwnd)
            except Exception as exc:
                mc.log("显示窗口失败: %r" % (exc,))
        if self.window is not None:
            try:
                self.window.show()
            except Exception as exc:
                mc.log("显示窗口失败: %r" % (exc,))
        # 开机静默启动时窗口是先藏着的：第一次显示出来才算「用户看到界面了」，
        # 这时再去掉系统标题栏，并通知前端把免责声明弹出来。
        first_show = not self.window_shown
        self.window_shown = True
        if first_show:
            try:
                self.strip_caption()
            except Exception as exc:
                mc.log("去除系统标题栏失败: %r" % (exc,))
            self._notify_shown()
        trace("show_window hwnd=%s visible=%s"
              % (hwnd, bool(ctypes.windll.user32.IsWindowVisible(hwnd)) if hwnd else None))

    def _notify_shown(self):
        """窗口第一次显示：叫前端把「免责声明」弹出来（静默启动时不在开机就弹）。"""
        def run():
            try:
                self.window.evaluate_js("window.__mcShow && window.__mcShow()")
            except Exception as exc:
                mc.log("通知前端显示失败: %r" % (exc,))
        threading.Thread(target=run, daemon=True, name="NotifyShown").start()

    def _force_exit_later(self, delay=1.5):
        """兜底结束进程：GUI 线程收尾不顺利时，到点直接退，不留残余实例。"""
        def hard_exit():
            time.sleep(delay)
            try:
                self.stats.save(force=True)
            except Exception:
                pass
            cleanup_tray_everywhere()
            time.sleep(0.15)
            trace("hard exit")
            os._exit(0)

        threading.Thread(target=hard_exit, daemon=True, name="HardExit").start()

    def request_quit(self):
        """「退出程序」：存盘 → 收托盘图标 → 结束进程（与原程序 quit_app 一致）。"""
        self.quitting = True
        self.quit_flag = True
        try:
            self.stats.save(force=True)
        except Exception as exc:
            mc.log("退出前保存失败: %r" % (exc,))
        try:
            cleanup_tray_everywhere()
        except Exception as exc:
            mc.log("移除托盘图标失败: %r" % (exc,))
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception as exc:
                mc.log("关闭窗口失败: %r" % (exc,))
        self._force_exit_later(1.5)

    # ---------- 后台循环（对应原程序的 App.poll） ----------

    def loop(self):
        while not self.quit_flag:
            changed = False
            while True:
                try:
                    item = self.sink.get_nowait()
                except queue.Empty:
                    break
                if isinstance(item, tuple):
                    kind, payload = item
                    if kind == "ready":
                        self.status = "运行中 · 后台监听中（系统级鼠标钩子，空闲占用≈0）"
                    elif kind == "error":
                        self.status = str(payload)
                    elif kind == "show":
                        self.show_window()
                    elif kind == "quit":
                        self.request_quit()
                        return
                    elif kind == "toggle-startup":
                        self.action("set_autostart",
                                    {"value": not mc.startup_enabled()})
                    elif kind == "switch-profile":
                        self.action("switch_profile", {"id": payload})
                    elif kind == "switch-profile-auto":
                        if self._apply_switch(payload):
                            nm = mc.current_profile(self.stats).get("name") or ""
                            mc.tray_log("按绑定鼠标自动切换档案：%s" % nm)
                            self.status = "已按鼠标自动切换档案：" + nm
                    elif kind == "wheel-notches":
                        self.stats.add_wheel_delta(payload)
                        changed = True
                        mc.HOOK_STATE["blocked_logged"] = False
                else:
                    self.stats.add(item)
                    changed = True
                    mc.HOOK_STATE["blocked_logged"] = False

            now = time.time()
            if self.stats.dirty and (changed is False or now - self._last_save > 3):
                self.stats.save()
                self._last_save = now
            if now - self._last_status >= 2:
                self._last_status = now
                self._update_status()
            if now - self._last_tip >= 5:
                self._last_tip = now
                if not self.test:
                    self._update_tip()
            if now - self._last_health >= 3:
                self._last_health = now
                if not self.test:
                    self._health_check()
            time.sleep(0.4)

    def _update_status(self):
        parts = ["v" + APP_VERSION, "运行中"]
        elevated = mc.is_elevated()
        parts.append("管理员权限" if elevated else "普通权限")
        if mc.AUTOSTART["mode"] == "task":
            parts.append("自启动：计划任务（最高权限）")
        elif mc.AUTOSTART["mode"] == "run":
            parts.append("自启动：注册表")
        else:
            parts.append("自启动：未开启")
        self.status = " · ".join(parts)

    def _update_tip(self):
        prof = mc.current_profile(self.stats)
        self.tip = "%s｜今日 %s｜总计 %s" % (
            prof["name"],
            mc.fmt(self.stats.click_sum(self.stats.day_row(mc.today()))),
            mc.fmt(self.stats.click_sum(self.stats.total)))
        try:
            mc.tray_modify(tip="%s｜%s" % (mc.APP_TITLE, self.tip))
        except Exception:
            pass

    def _health_check(self):
        """看门狗：后台线程或托盘窗口没了就重新拉起（与原程序一致）。"""
        thread = mc.WORKER.get("thread")
        thread_alive = thread is not None and thread.is_alive()
        tray_alive = mc.is_tray_window_alive()
        if thread_alive and tray_alive:
            return
        mc.tray_log("看门狗：后台线程存活=%s 托盘窗口存活=%s" % (thread_alive, tray_alive))
        mc.TRAY["hwnd"] = None
        mc.TRAY["ready"] = False
        if thread_alive:
            try:
                mc.request_tray_rebuild()
            except Exception:
                pass
            return
        mc.start_worker(self.sink)


# ---------------------------------------------------------------------------
# HTTP 服务（只监听 127.0.0.1）
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    bridge = None
    server_version = "MouseCounterWeb"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def _static(self, name, ctype):
        path = os.path.join(res_dir(), name)
        try:
            with open(path, "rb") as f:
                body = f.read()
        except OSError:
            self._send(404, "text/plain; charset=utf-8", b"not found")
            return
        self._send(200, ctype, body)

    def _guard(self):
        """接口必须带自定义头：浏览器里的陌生页面无法伪造（会先触发 CORS 预检）。"""
        if self.headers.get("X-MouseCounter") != "1":
            self._send(403, "text/plain; charset=utf-8", b"forbidden")
            return False
        return True

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/state":
            if not self._guard():
                return
            body = json.dumps(self.bridge.snapshot(), ensure_ascii=False).encode("utf-8")
            self._send(200, "application/json; charset=utf-8", body)
        elif path in ("/", "/index.html"):
            self._static("index.html", "text/html; charset=utf-8")
        elif path == "/app.css":
            self._static("app.css", "text/css; charset=utf-8")
        elif path == "/vendor-daisyui.css":
            self._static("vendor-daisyui.css", "text/css; charset=utf-8")
        elif path == "/app.js":
            self._static("app.js", "application/javascript; charset=utf-8")
        else:
            self._send(404, "text/plain; charset=utf-8", b"not found")

    def do_POST(self):
        if self.path.split("?")[0] != "/api/action":
            self._send(404, "text/plain; charset=utf-8", b"not found")
            return
        if not self._guard():
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            payload = {}
        result = self.bridge.action(payload.get("action") or "", payload.get("args") or {})
        body = json.dumps(result, ensure_ascii=False).encode("utf-8")
        self._send(200, "application/json; charset=utf-8", body)


def start_server(bridge, port=0):
    handler = type("BoundHandler", (Handler,), {"bridge": bridge})
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, name="web", daemon=True)
    thread.start()
    return httpd, httpd.server_address[1]


# ---------------------------------------------------------------------------
# 窗口
# ---------------------------------------------------------------------------

def open_window(url, bridge, hidden=False):
    """用 WebView2 开一个无系统标题栏的原生窗口。

    hidden=True：开机静默启动时窗口照样建出来但不显示（与原程序 root.withdraw()
    一个路子），只驻留托盘；用户点托盘图标再 show() 叫出来。
    """
    # pythonnet 3 默认走 .NET Core，System.Windows.Forms 解析不到；
    # 显式切到 .NET Framework（Win11 自带 4.8），pywebview 的 winforms 后端才能起来。
    try:
        from pythonnet import load
        load("netfx")
        trace("clr netfx ok")
    except Exception as exc:
        trace("clr load failed: %r" % (exc,))
        mc.log("加载 .NET Framework 运行时失败: %r" % (exc,))
    import webview

    # 默认尺寸：按屏幕的百分比算，四周留出边距，不再上下顶到屏幕边；
    # 1080p 屏幕上打开也还能看到「按键明细」的合计行。
    # WebView2 页面缩放约是系统缩放的 1.1 倍，上限给到 1400 才够 CSS 视口
    # 跨过 1240 断点，默认就显示「每日点击」日历那一栏。
    sw, sh, scale = screen_metrics()
    # 小方窗：宽约占工作区 28.3%（<30%），高约占 58.5%（<60% 上限），一屏宽松展示全部核心数据
    u = ctypes.windll.user32
    pw, ph = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    width = int(round(pw * 0.283 / scale))
    height = int(round(ph * 0.585 / scale))
    x = max(0, (sw - width) // 2)
    y = max(0, (sh - height) // 2)

    win = webview.create_window(
        mc.APP_TITLE, url,
        width=width, height=height, x=x, y=y,
        min_size=(380, 380),
        background_color="#FFFFFF",
        text_select=False,
        hidden=hidden,
    )
    bridge.window = win

    def on_closing():
        # pywebview 的 closing 事件：返回 False 才是「取消关闭」。
        # 正在退出程序 → 放行关闭，进程随之结束；
        # 否则（×、Alt+F4）→ 隐藏到后台，程序继续在托盘记录（与原程序一致）。
        if bridge.quitting:
            return True
        bridge.hide_window()
        return False

    def on_closed():
        bridge.quit_flag = True

    def on_shown():
        bridge.strip_caption()

    win.events.closing += on_closing
    win.events.closed += on_closed
    win.events.shown += on_shown
    try:
        webview.start()
    except Exception:
        import traceback
        tb = traceback.format_exc()
        trace("window error:\n" + tb)
        mc.log("窗口启动失败:\n" + tb)
        raise


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------

def _seed(stats, days=30):
    """塞一批假数据（仅自检用）。"""
    prof = mc.ensure_profiles(stats)[0]
    stats.select_profile(prof["id"])
    t = mc.today()
    for i in range(days):
        d = (t - datetime.timedelta(days=i)).isoformat()
        stats.days[d] = {"left": 900 + i * 13, "right": 90 + i, "middle": 12,
                         "x1": 21, "x2": 8, "wheel": 33}
    stats.select_profile(prof["id"])   # 重新绑定并按天数重算 total
    stats.set_setting("disclaimer_ok", True)
    stats.dirty = True


def selftest():
    """无窗口自检：起服务、打接口、验数据通路。"""
    import urllib.request

    out_dir = mc.EXE_DIR          # isolate_data 会改掉这个，先留一份
    tmp = isolate_data()
    stats = mc.Stats(mc.DATA_FILE)
    mc.ensure_profiles(stats)
    _seed(stats)
    sink = queue.Queue()
    bridge = Bridge(stats, sink, test=True)
    httpd, port = start_server(bridge, 0)
    base = "http://127.0.0.1:%d" % port
    results = []

    def ok(name, cond, detail=""):
        results.append((bool(cond), name, str(detail)))

    def get(path, guard=True):
        import urllib.error
        req = urllib.request.Request(base + path)
        if guard:
            req.add_header("X-MouseCounter", "1")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def post(name, args=None, guard=True):
        req = urllib.request.Request(
            base + "/api/action", method="POST",
            data=json.dumps({"action": name, "args": args or {}}).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        if guard:
            req.add_header("X-MouseCounter", "1")
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))

    try:
        st, body = get("/")
        ok("首页可访问", st == 200 and b"<html" in body.lower(), st)
        st, body = get("/app.css")
        ok("样式可访问", st == 200 and len(body) > 1000, len(body))
        st, body = get("/vendor-daisyui.css")
        ok("daisyUI 样式可访问", st == 200 and b"daisyUI" in body, len(body))
        st, body = get("/app.js")
        ok("脚本可访问", st == 200 and len(body) > 1000, len(body))

        st, body = get("/api/state")
        state = json.loads(body.decode("utf-8"))
        ok("状态接口可用", st == 200 and state.get("today"), state.get("today"))
        ok("日历窗口长度正确", len(state.get("days") or []) == WEB_DAYS,
           len(state.get("days") or []))
        ok("今日有数据", state["days"][-1]["present"] is True)
        ok("总计有值", sum(state["totals"].values()) > 0, state["totals"])
        ok("档案列表可读", len(state["profiles"]) >= 1, len(state["profiles"]))
        ok("档案带寿命用量", state["profiles"][0]["used"].get("left", 0) > 0,
           state["profiles"][0]["used"])
        ok("设置项齐全",
           all(k in state["settings"] for k in
               ("theme", "autostart", "backup_dir", "data_file")),
           state["settings"].get("theme"))

        st, body = get("/api/state", guard=False)
        ok("无凭据的接口请求被拒", st == 403, st)

        st, r = post("set_theme", {"mode": "dark"})
        ok("主题锁定浅色（忽略深色请求）",
           r.get("ok") and stats.get_setting("theme") == "light", r)
        st, r = post("set_key_label", {"key": "x1", "value": "前进"})
        ok("改按键名", r.get("ok") and
           mc.current_profile(stats).get("labels", {}).get("x1") == "前进", r)
        st, r = post("set_key_hidden", {"key": "x1", "hidden": True})
        ok("隐藏侧键", r.get("ok") and
           "x1" in (mc.current_profile(stats).get("hidden") or []), r)
        st, r = post("save_profile", {"name": "测试鼠标", "switch": "X1",
                                      "life": {"left": 1000000}, "hwid": "373B:10C9"})
        ok("新建档案", r.get("ok") and len(stats.settings["profiles"]) == 2, r)
        new_id = stats.settings.get("profile_id")
        st, body = get("/api/state")
        state2 = json.loads(body.decode("utf-8"))
        ok("档案硬件绑定读写", any(
            p.get("id") == new_id and p.get("hwid") == "373B:10C9"
            for p in state2.get("profiles", [])), state2.get("profiles", [{}])[-1].get("hwid"))
        st, r = post("switch_profile", {"id": "p1"})
        ok("切换档案", r.get("ok") and stats.settings.get("profile_id") == "p1", r)
        st, r = post("delete_profile", {"id": new_id})
        ok("删除档案", r.get("ok") and len(stats.settings["profiles"]) == 1, r)
        st, r = post("list_backups")
        ok("列备份", r.get("ok") and "dir" in r, r.get("dir"))
        st, r = post("unknown_action")
        ok("未知操作被拒", r.get("ok") is False, r.get("error"))

        import re as _re
        css_dir = res_dir()
        own_css = open(os.path.join(css_dir, "app.css"), encoding="utf-8").read()
        own_js = open(os.path.join(css_dir, "app.js"), encoding="utf-8").read()
        daisy_css = open(os.path.join(css_dir, "vendor-daisyui.css"), encoding="utf-8").read()
        ok("提示气泡类名避开 daisyUI",
           ".app-toast" in own_css and "'app-toast'" in own_js
           and not _re.search(r"(?<![a-zA-Z0-9_-])\.toast(?![a-zA-Z0-9_-])", own_css)
           and ".app-toast" not in daisy_css, "app-toast")
        prof_rule = _re.search(r"\.profiles\s*\{([^}]*)\}", own_css)
        ok("档案卡片紧凑顶排不撑开",
           bool(prof_rule) and "justify-content: flex-start" in prof_rule.group(1)
           and "space-between" not in prof_rule.group(1),
           prof_rule.group(1).strip() if prof_rule else "missing")
        ok("折线图无最大值角标+悬停实心圆数字",
           "chart__tip" not in own_js and "showChartTip" not in own_js
           and "var cap" not in own_js
           and "var hoverDot" in own_js and "var hoverNum" in own_js
           and "'font-size': '9.5'" in own_js, "9.5")
        ok("解绑按钮红色文字",
           ".hwbind__clear" in own_css and "#DC2626" in own_css.split(".hwbind__clear")[1].split("}")[0],
           "#DC2626")
    finally:
        httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for okk, _, _ in results if okk)
    lines = []
    for okk, name, detail in results:
        lines.append("  %s  %s%s" % ("PASS" if okk else "FAIL", name,
                                    ("   [%s]" % detail) if detail else ""))
    lines.append("自检结果：%d / %d 通过" % (passed, len(results)))
    text = "\n".join(lines)
    try:
        print(text)
    except Exception:
        pass                      # 打包成无控制台 exe 时 stdout 是 None
    try:
        with open(os.path.join(out_dir, "selftest_结果.txt"), "w",
                  encoding="utf-8") as f:
            f.write(text + "\n")
    except Exception:
        pass
    return 0 if passed == len(results) else 1


def trace(msg):
    if os.environ.get("MCWEB_TRACE"):
        try:
            with open(os.path.join(tempfile.gettempdir(), "mcweb_trace.log"),
                      "a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except Exception:
            pass


def main():
    args = [a.lower() for a in sys.argv[1:]]
    if "--selftest" in args:
        return selftest()

    trace("start")
    mc.enable_dpi_awareness()
    sink = queue.Queue()
    trace("dpi ok")

    if "--serve" in args:
        # 调试模式：数据落到临时目录，绝不碰用户真实数据
        isolate_data()
        stats = mc.Stats(mc.DATA_FILE)
        mc.ensure_profiles(stats)
        _seed(stats)
        bridge = Bridge(stats, sink, test=True)
        port = 0
        if len(args) > args.index("--serve") + 1:
            try:
                port = int(args[args.index("--serve") + 1])
            except ValueError:
                port = 0
        httpd, port = start_server(bridge, port)
        print("READY http://127.0.0.1:%d/" % port, flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            httpd.shutdown()
        return 0

    test_mode = "--test-window" in args
    silent = "--startup" in args     # 由开机自启动拉起：只驻留托盘，不弹窗口

    if not test_mode and old_instance_running():
        # 旧版还在跑：两版写同一个数据文件，同时跑会重复计数
        if silent:
            # 开机静默：不弹框，只留日志，免得登录时弹个框出来
            mc.tray_log("旧版（V2.x）还在运行，静默启动已退出（避免重复计数）")
        else:
            message_box("旧版（V2.x）还在运行，请先从托盘退出旧版，再启动新版。\n"
                        "两版同时运行会重复计数。")
        return 0

    # 新版用独立的互斥体与唤醒事件名，互不干扰
    mc.MUTEX_NAME = mc.MUTEX_NAME + ("-v3test" if test_mode else "-v3")
    mc.SHOW_EVENT_NAME = mc.SHOW_EVENT_NAME + ("-v3test" if test_mode else "-v3")

    stats = mc.Stats(mc.DATA_FILE)
    mc.ensure_profiles(stats)
    bridge = Bridge(stats, sink, test=test_mode, silent=silent)

    if test_mode:
        # 自测窗口：临时数据、不抢单实例、不动注册表
        isolate_data()
        stats = mc.Stats(mc.DATA_FILE)
        mc.ensure_profiles(stats)
        _seed(stats)
        bridge = Bridge(stats, sink, test=test_mode, silent=silent)

    # 提权放在抢互斥体之前：弹 UAC 期间互斥体要么还没人拿、要么由已在跑的实例一直拿着，
    # 绝不出现「先释放互斥体再等 UAC」的空窗期。已有实例在跑时不弹 UAC，直接走单实例唤醒。
    if startup_elevate_check(args, test_mode, silent):
        return 0

    trace("before single instance")
    unique, handle = acquire_single_instance_retry(
        retries=(60 if "--elevated" in args and not test_mode else 0), interval=0.1)
    trace("single instance unique=%s" % unique)
    if not unique:
        # 已经有实例在跑：acquire_single_instance 已经点了唤醒事件，
        # 这里补一句提示，别让人以为程序没反应（开机自启时保持静默）
        if not test_mode and not silent:
            message_box("程序已经在运行（可能已缩到托盘）。\n"
                        "请点击右下角托盘图标把窗口唤回来；\n"
                        "如果唤不回来，请在任务管理器里结束「鼠标点击次数记录」进程后再打开。")
        return 0
    kernel32, event = handle

    mc.tray_log("程序启动 v%s pid=%s frozen=%s silent=%s cwd=%s"
                % (mc.APP_VERSION, os.getpid(), mc.FROZEN, silent, os.getcwd()))
    if not test_mode:
        synced = mc.sync_autostart(stats)
        if silent and not synced and not stats.get_setting("autostart_choice"):
            # 开机首次自启（从未手动开/关过）→ 默认帮用户开启，避免找不到入口
            # （与原程序一致）
            if mc.set_startup(True, stats):
                mc.tray_log("首次开机自启：默认开启自启动")

    httpd, port = start_server(bridge, 0)
    url = "http://127.0.0.1:%d/" % port
    threading.Thread(target=bridge.loop, name="ui", daemon=True).start()
    bridge.start_hw_monitor()
    mc.watch_show_event(kernel32, event, sink)
    mc.start_worker(sink)
    if test_mode:
        threading.Timer(45.0, bridge.request_quit).start()
    trace("opening window " + url)
    try:
        open_window(url, bridge, hidden=silent)
    finally:
        stats.save(force=True)
        httpd.shutdown()
        cleanup_tray_everywhere()
        stop_hook_thread()
    trace("window closed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
