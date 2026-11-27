# -*- coding: utf-8 -*-
"""下拉框真机运行时诊断：把容器窗口信息与屏幕深色点写入日志，定位黑点来源。"""
import ctypes
from ctypes import wintypes
import os
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox

from ..resources import data_dir

_GWL_STYLE = -16
_GWL_EXSTYLE = -20


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD)]


def _grab_screen(rect):
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    sdc = user32.GetDC(0)
    mdc = gdi32.CreateCompatibleDC(sdc)
    bmp = gdi32.CreateCompatibleBitmap(sdc, w, h)
    gdi32.SelectObject(mdc, bmp)
    gdi32.BitBlt(mdc, 0, 0, w, h, sdc, x0, y0, 0x00CC0020)
    bi = _BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    bi.biWidth, bi.biHeight = w, h
    bi.biPlanes, bi.biBitCount = 1, 32
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mdc)
    user32.ReleaseDC(0, sdc)
    return buf, w, h


def _log_path():
    d = os.path.join(data_dir(), "logs")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "combo_diag.log")


def _write(lines):
    with open(_log_path(), "a", encoding="utf-8") as f:
        f.write("\n==== %s ====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        for line in lines:
            f.write(line + "\n")


def diagnose_container(container) -> None:
    """容器显示后延迟扫描，记录窗口信息与屏幕深色点（含归属窗口）。"""
    QTimer.singleShot(350, lambda: _run(container))


def _run(container) -> None:
    try:
        user32 = ctypes.windll.user32
        hwnd = int(container.winId())
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        style = user32.GetWindowLongW(hwnd, _GWL_STYLE) & 0xFFFFFFFF
        ex = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & 0xFFFFFFFF
        rc = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
        lines = [
            "container size=%sx%s" % (
                rc.right - rc.left, rc.bottom - rc.top),
            "container hwnd=%s class=%s" % (hwnd, cls.value),
            "style=0x%x exstyle=0x%x rect=(%s,%s,%s,%s)" % (
                style, ex, rc.left, rc.top, rc.right, rc.bottom),
        ]
        buf, w, h = _grab_screen((rc.left, rc.top, rc.right, rc.bottom))
        raw = bytes(buf)
        # 深色点（<100）
        dark = []
        for y in range(h):
            row = y * w * 4
            for x in range(w):
                i = row + x * 4
                b, g, r = raw[i], raw[i + 1], raw[i + 2]
                if r < 100 and g < 100 and b < 100:
                    dark.append((x, y, (r, g, b)))
        lines.append("screen size=%sx%s dark_points=%s" % (w, h, len(dark)))
        # 聚类（8 邻域简化：按 x,y 排序后分组）
        clusters = _clusters(dark)
        for c in clusters:
            xs = [p[0] for p in c]
            ys = [p[1] for p in c]
            cxp = (min(xs) + max(xs)) // 2
            cyp = (min(ys) + max(ys)) // 2
            # 归属窗口（屏幕绝对坐标）
            pt = wintypes.POINT(rc.left + cxp, rc.top + cyp)
            owner = user32.WindowFromPoint(pt)
            ocls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(owner, ocls, 256)
            lines.append(
                " cluster size=%s rel=(%s..%s,%s..%s) center=(%s,%s) "
                "owner_hwnd=%s owner_class=%s" % (
                    len(c), min(xs), max(xs), min(ys), max(ys),
                    cxp, cyp, owner, ocls.value))
        _write(lines)
    except Exception as exc:  # 诊断绝不能影响正常使用
        try:
            _write(["diag error: %r" % exc])
        except Exception:
            pass


def _clusters(points):
    pts = set((p[0], p[1]) for p in points)
    seen = set()
    out = []
    for p in list(pts):
        if p in seen:
            continue
        stack = [p]
        seen.add(p)
        group = []
        while stack:
            x, y = stack.pop()
            group.append((x, y))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    np = (x + dx, y + dy)
                    if np in pts and np not in seen:
                        seen.add(np)
                        stack.append(np)
        full = [q for q in points if (q[0], q[1]) in set(group)]
        out.append(full)
    out.sort(key=len, reverse=True)
    return out
