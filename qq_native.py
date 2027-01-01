"""Submit local paths using QQ Music's registered Windows playback commands."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from functools import cache
from pathlib import Path
import re
import subprocess
import time
import winreg

import cv2
import numpy as np
import pywintypes
import win32api
import win32con
import win32gui
import win32process


class PlaybackError(RuntimeError):
    pass


CONTROLS = Path(__file__).with_name("controls")
USER = ctypes.WinDLL("user32", use_last_error=True)
USER.SetThreadDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
USER.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
USER.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
USER.GetDpiForWindow.argtypes = (wintypes.HWND,)
USER.PrintWindow.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)
KERNEL.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
)


def find_player() -> Path:
    key = r"QQMusic.mflac\shell\open\command"
    try:
        command = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, key)
    except FileNotFoundError as error:
        raise PlaybackError("Windows 没有找到已注册的 QQ 音乐桌面版。") from error
    match = re.match(r'^\s*"([^"]+)"\s+/play\s', command, re.IGNORECASE)
    if not match:
        raise PlaybackError("这版 QQ 音乐的本地播放命令与预期不同。")
    executable = Path(match[1])
    if executable.name.lower() != "qqmusic.exe" or not executable.is_file():
        raise PlaybackError("QQ 音乐桌面版的安装路径已失效。")
    return executable


def player_command_batches(player: Path, songs: Sequence[Path]) -> Iterator[list[str]]:
    """Limit the Windows command line by UTF-16 length, preserving order."""
    batch = [str(player), "/play"]
    used = len(subprocess.list2cmdline(batch).encode("utf-16-le")) // 2
    for path in songs:
        item = str(path)
        cost = 1 + len(subprocess.list2cmdline([item]).encode("utf-16-le")) // 2
        if len(batch) > 2 and (used + cost >= 24000 or len(batch) >= 142):
            yield batch
            batch = [str(player), "/add"]
            used = len(subprocess.list2cmdline(batch).encode("utf-16-le")) // 2
        if used + cost >= 24000:
            raise PlaybackError(f"单个路径太长：{path.name}")
        batch.append(item)
        used += cost
    if len(batch) > 2:
        yield batch


def windows() -> list[int]:
    found = []
    win32gui.EnumWindows(lambda hwnd, _: found.append(hwnd), None)
    return [hwnd for hwnd in found if win32gui.IsWindowVisible(hwnd)]


def process_id(hwnd: int) -> int:
    return win32process.GetWindowThreadProcessId(hwnd)[1]


def player_process(hwnd: int, executable: Path) -> bool:
    try:
        process = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, process_id(hwnd))
    except (OSError, pywintypes.error):
        return False
    try:
        actual = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(actual))
        return bool(KERNEL.QueryFullProcessImageNameW(int(process), 0, actual, ctypes.byref(size))) and Path(actual.value) == executable
    finally:
        process.Close()


def main_window(executable: Path) -> int | None:
    for hwnd in windows():
        if win32gui.GetClassName(hwnd) != "TXGuiFoundation":
            continue
        with system_dpi():
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        if right - left >= 820 and bottom - top >= 540 and player_process(hwnd, executable):
            return hwnd
    return None


def current_title() -> str:
    hwnd = main_window(find_player())
    return win32gui.GetWindowText(hwnd).strip() if hwnd else ""


@cache
def queue_recognizer():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)


@contextmanager
def system_dpi():
    previous = USER.SetThreadDpiAwarenessContext(ctypes.c_void_p(-2))
    try:
        yield
    finally:
        USER.SetThreadDpiAwarenessContext(previous)


def capture(hwnd: int) -> np.ndarray:
    with system_dpi():
        return capture_at_system_dpi(hwnd)


def capture_at_system_dpi(hwnd: int) -> np.ndarray:
    import win32ui

    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    handle = win32gui.GetWindowDC(hwnd)
    original = win32ui.CreateDCFromHandle(handle)
    memory = original.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(original, width, height)
    memory.SelectObject(bitmap)
    try:
        if not USER.PrintWindow(hwnd, memory.GetSafeHdc(), 2):
            raise PlaybackError("读取 QQ 音乐控件失败。")
        pixels = np.frombuffer(bitmap.GetBitmapBits(True), np.uint8).reshape(height, width, 4)
        return cv2.cvtColor(pixels, cv2.COLOR_BGRA2GRAY)
    finally:
        memory.DeleteDC()
        win32gui.DeleteObject(bitmap.GetHandle())
        win32gui.ReleaseDC(hwnd, handle)


class QQMusic:
    def __init__(self, executable: Path):
        self.executable = executable
        self.main = 0

    def open(self) -> None:
        USER.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        subprocess.Popen([str(self.executable)])
        time.sleep(0.65)
        end = time.monotonic() + 12
        while time.monotonic() < end:
            hwnd = main_window(self.executable)
            if hwnd and not win32gui.IsIconic(hwnd):
                self.main = hwnd
                if win32gui.GetForegroundWindow() != hwnd:
                    try:
                        win32gui.SetForegroundWindow(hwnd)
                    except (OSError, pywintypes.error):
                        pass
                return
            time.sleep(0.25)
        raise PlaybackError("找不到 QQ 音乐主窗口。请打开桌面端后重试。")

    @property
    def scale(self) -> float:
        return (USER.GetDpiForWindow(self.main) or 120) / 120

    def popup(self, title: str) -> int | None:
        return next((hwnd for hwnd in windows() if win32gui.GetWindowText(hwnd) == title
                     and process_id(hwnd) == process_id(self.main)), None)

    def locate(self, hwnd: int, name: str, region: str) -> tuple[int, int] | None:
        return self.locate_in(capture(hwnd), name, region)

    def locate_in(self, image: np.ndarray, name: str, region: str) -> tuple[int, int] | None:
        icon = cv2.imdecode(np.frombuffer((CONTROLS / f"{name}.png").read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
        if self.scale != 1:
            icon = cv2.resize(icon, None, fx=self.scale, fy=self.scale, interpolation=cv2.INTER_LINEAR)
        height, width = image.shape
        bands = {
            "sidebar": (0, int(260 * self.scale), 0, height - int(80 * self.scale)),
            "header": (int(270 * self.scale), width, int(75 * self.scale), min(height, int(410 * self.scale))),
            "content": (int(290 * self.scale), width, int(185 * self.scale), height - int(110 * self.scale)),
            "bottom": (int(300 * self.scale), width, height - int(125 * self.scale), height),
            "popup": (0, width, 0, min(height, int(180 * self.scale))),
        }
        x0, x1, y0, y1 = bands[region]
        crop = image[y0:y1, x0:x1]
        if crop.shape[0] < icon.shape[0] or crop.shape[1] < icon.shape[1]:
            return None
        result = cv2.matchTemplate(crop, icon, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(result)
        threshold = 0.95 if name == "queue_empty" else 0.82
        if score < threshold:
            return None
        return x0 + x + icon.shape[1] // 2, y0 + y + icon.shape[0] // 2

    def click(self, hwnd: int, point: tuple[int, int]) -> None:
        with system_dpi():
            logical_left, logical_top, logical_right, logical_bottom = win32gui.GetWindowRect(hwnd)
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        absolute = (
            left + round(point[0] * (right - left) / (logical_right - logical_left)),
            top + round(point[1] * (bottom - top) / (logical_bottom - logical_top)),
        )
        win32api.SetCursorPos(absolute)
        time.sleep(0.12)
        target = win32gui.WindowFromPoint(absolute)
        foreground = win32gui.GetForegroundWindow()
        if not target or win32gui.GetAncestor(target, 2) != hwnd:
            raise PlaybackError("QQ 音乐的目标控件被遮挡，请把主窗口完整显示在屏幕上后重试。")
        if not foreground or process_id(foreground) != process_id(self.main):
            raise PlaybackError("QQ 音乐失去了焦点，请保持它在前台后重试。")
        x, y = win32api.GetCursorPos()
        if abs(x - absolute[0]) > 2 or abs(y - absolute[1]) > 2:
            raise PlaybackError("鼠标在准备播放时移动了，请重试。")
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
        time.sleep(0.08)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
        time.sleep(0.32)

    def click_control(self, hwnd: int, icon: str, region: str, message: str) -> None:
        point = self.wait_for_control(hwnd, icon, region)
        if not point:
            raise PlaybackError(message)
        self.click(hwnd, point)

    def wait_for_control(self, hwnd: int, name: str, region: str) -> tuple[int, int] | None:
        for _ in range(5):
            if point := self.locate(hwnd, name, region):
                return point
            time.sleep(0.25)
        return None

    def set_ordered(self) -> None:
        menu = self.popup("播放模式选择")
        if not menu:
            previous = self.wait_for_control(self.main, "previous", "bottom")
            if not previous:
                raise PlaybackError("找不到 QQ 音乐的播放模式。")
            x, y = previous
            self.click(self.main, (x - round(78 * self.scale), y))
            menu = self.popup("播放模式选择")
        if not menu:
            raise PlaybackError("QQ 音乐没有打开播放模式菜单。")
        self.click_control(menu, "ordered", "popup", "找不到「顺序播放」。")
        if self.popup("播放模式选择"):
            raise PlaybackError("QQ 音乐未确认所选播放模式。")

    def reset_audition(self) -> None:
        if point := self.locate(self.main, "exit_batch", "header"):
            self.click(self.main, point)
        self.click_control(self.main, "audition", "sidebar", "找不到「试听列表」。")
        self.ensure_audition_selected()
        if self.locate(self.main, "empty_audition", "content"):
            return
        self.click_control(self.main, "batch", "header", "找不到「试听列表」的批量操作。")
        select_all = self.locate(self.main, "select_all", "header")
        if not select_all:
            raise PlaybackError("找不到「试听列表」的全选控件。")
        x, y = select_all
        self.click(self.main, (x - round(22 * self.scale), y))
        self.click_control(self.main, "delete_from_audition", "header", "找不到试听列表里的移除按钮。")
        if not self.wait_for_control(self.main, "empty_audition", "content"):
            raise PlaybackError("QQ 音乐未显示试听列表已清空。")

    def ensure_audition_selected(self) -> None:
        image = capture(self.main)
        active = self.locate_in(image, "audition_active", "sidebar")
        if active:
            x, y = active
            inside = int(image[y, x + round(100 * self.scale)])
            outside = int(image[y, max(0, x - round(78 * self.scale))])
            if abs(inside - outside) >= 12:
                return
        raise PlaybackError("当前页面无法核实为「试听列表」，已暂停。")

    def queue_panel(self) -> int:
        queue = self.popup("播放队列")
        if not queue:
            self.click_control(self.main, "queue", "bottom", "找不到「播放队列」。")
            for _ in range(5):
                queue = self.popup("播放队列")
                if queue:
                    break
                time.sleep(0.15)
        if not queue:
            raise PlaybackError("QQ 音乐没有打开播放队列。")
        return queue

    def reset_queue(self) -> None:
        queue = self.queue_panel()
        if not self.locate(queue, "queue_empty", "popup"):
            self.click_control(queue, "queue_clear", "popup", "找不到清空播放队列的按钮。")
            if not self.locate(queue, "queue_empty", "popup"):
                raise PlaybackError("QQ 音乐未显示播放队列已清空。")

    def queue_count(self, expected: int) -> int | None:
        queue = self.queue_panel()
        recognizer = queue_recognizer()
        counts = []
        for _ in range(3):
            image = capture(queue)
            y0, y1, x0, x1 = (round(v * self.scale) for v in (86, 129, 12, 190))
            crop = image[y0:y1, x0:x1]
            if not crop.size:
                return None
            scaled = cv2.resize(255 - crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
            lines, _ = recognizer(cv2.cvtColor(scaled, cv2.COLOR_GRAY2BGR), use_det=False, use_cls=False)
            for _, value, confidence in lines or ():
                match = re.fullmatch(r"共\s*([\d,]+)\s*首歌曲", value.strip())
                if match and float(confidence) >= 0.62:
                    counts.append(int(match[1].replace(",", "")))
                    break
            if len(counts) >= 2 and counts[-1] == counts[-2] == expected:
                return expected
            time.sleep(0.25)
        return counts[-1] if len(counts) >= 2 and counts[-1] == counts[-2] else None

    def play(self, commands: Sequence[list[str]]) -> None:
        for command in commands:
            process = subprocess.Popen(command)
            try:
                code = process.wait(timeout=8)
            except subprocess.TimeoutExpired as error:
                raise PlaybackError("QQ 音乐没有及时接收本批文件。") from error
            if code:
                raise PlaybackError(f"QQ 音乐返回错误 {code}。")
            time.sleep(0.7)
