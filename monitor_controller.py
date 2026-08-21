"""
Monitor controller - OBS-compatible black screen.

Strategy:
  Create black overlay window + SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)
  - Black window visible to user: screen appears black
  - Black window invisible to OBS: OBS captures actual video content
  - Works on Windows 10 2004+ and Windows 11

Fallback:
  Software overlay with click-through + hardware power commands
"""
import ctypes
import win32gui
import win32con
import win32api
import time

WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF180
MONITOR_POWER_ON = 1
MONITOR_POWER_OFF = 2

_user32 = ctypes.WinDLL("user32", use_last_error=True)

SetWindowDisplayAffinity = _user32.SetWindowDisplayAffinity
SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
SetWindowDisplayAffinity.restype = ctypes.c_bool

GetWindowDisplayAffinity = _user32.GetWindowDisplayAffinity
GetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
GetWindowDisplayAffinity.restype = ctypes.c_bool

WDA_NONE = 0x00000000
WDA_MONITOR = 0x00000001
WDA_EXCLUDEFROMCAPTURE = 0x00000011

SendMessageTimeoutW = _user32.SendMessageTimeoutW
SendMessageTimeoutW.argtypes = [
    ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t,
    ctypes.c_ssize_t, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_ulong)
]
SendMessageTimeoutW.restype = ctypes.c_long

SendMessageW = _user32.SendMessageW
SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
SendMessageW.restype = ctypes.c_long

HWND_BROADCAST = 0xFFFFFFFF
SMTO_ABORTIFHUNG = 0x0002


class MonitorController:
    def __init__(self):
        self.monitors = []
        self._black_states = {}
        self._black_windows = {}
        self._obs_excluded = {}
        self._discover_monitors()

    def _discover_monitors(self):
        self.monitors = []
        monitors = win32api.EnumDisplayMonitors()
        for monitor_data in monitors:
            hMonitor = monitor_data[0]
            info = win32api.GetMonitorInfo(hMonitor)
            self.monitors.append({
                'handle': hMonitor,
                'rect': info['Monitor'],
                'work': info['Work'],
                'is_primary': bool(info['Flags'] & 1),
                'device': info.get('Device', '')
            })
        self.monitors.sort(key=lambda m: 0 if m['is_primary'] else 1)

    def refresh(self):
        self._destroy_all_black_overlays()
        self._black_states.clear()
        self._obs_excluded.clear()
        self._discover_monitors()
        return self.get_monitor_count()

    def get_monitor_count(self):
        return len(self.monitors)

    def get_all_monitors(self):
        result = []
        for i, m in enumerate(self.monitors):
            result.append({
                'index': i,
                'label': f"屏幕 {i + 1}" + (" (主屏)" if m['is_primary'] else ""),
                'is_primary': m['is_primary'],
                'rect': m['rect'],
                'device': m['device'],
                'is_black': self._black_states.get(i, False),
            })
        return result

    def _get_monitor_rect(self, index):
        if 0 <= index < len(self.monitors):
            return self.monitors[index]['rect']
        return None

    def _create_black_overlay(self, index):
        """Create a black overlay window excluded from OBS/screen capture"""
        rect = self._get_monitor_rect(index)
        if not rect:
            return False

        left, top, right, bottom = rect
        width = right - left
        height = bottom - top

        wc = win32gui.WNDCLASS()
        wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = f"MoniterSwitchBlack_{index}"
        wc.hCursor = win32gui.LoadCursor(0, win32con.IDC_ARROW)
        wc.hbrBackground = win32con.COLOR_WINDOW
        wc.lpfnWndProc = {
            win32con.WM_PAINT: self._black_wm_paint,
            win32con.WM_ERASEBKGND: self._black_wm_paint,
        }

        try:
            win32gui.RegisterClass(wc)
        except Exception:
            pass

        hwnd = win32gui.CreateWindow(
            wc.lpszClassName, "",
            win32con.WS_POPUP | win32con.WS_VISIBLE,
            left, top, width, height,
            0, 0, wc.hInstance, None
        )

        if hwnd:
            # Make it click-through so mouse events pass to windows below
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_TOOLWINDOW = 0x00000080
            ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ex_style = ex_style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)

            win32gui.SetWindowPos(
                hwnd, win32con.HWND_TOPMOST,
                left, top, width, height,
                win32con.SWP_SHOWWINDOW | win32con.SWP_NOACTIVATE
            )

            # KEY: Mark window as excluded from screen capture
            # This makes it INVISIBLE to OBS / screen recording software
            # but still VISIBLE to the user
            obs_ok = False
            try:
                result = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
                if result:
                    obs_ok = True
            except Exception:
                pass

            win32gui.InvalidateRect(hwnd, None, True)
            win32gui.UpdateWindow(hwnd)

            self._black_windows[index] = hwnd
            self._obs_excluded[index] = obs_ok
        return True

    def _destroy_black_overlay(self, index):
        if index in self._black_windows:
            try:
                # First restore display affinity to normal
                hwnd = self._black_windows[index]
                try:
                    SetWindowDisplayAffinity(hwnd, WDA_NONE)
                except Exception:
                    pass
                win32gui.DestroyWindow(hwnd)
            except Exception:
                pass
            del self._black_windows[index]
        if index in self._obs_excluded:
            del self._obs_excluded[index]

    def _destroy_all_black_overlays(self):
        for idx in list(self._black_windows.keys()):
            self._destroy_black_overlay(idx)

    def _black_wm_paint(self, hwnd, msg, wparam, lparam):
        try:
            hdc = win32gui.GetDC(hwnd)
            brush = win32gui.CreateSolidBrush(0x000000)
            rect = win32gui.GetClientRect(hwnd)
            win32gui.FillRect(hdc, rect, brush)
            win32gui.DeleteObject(brush)
            win32gui.ReleaseDC(hwnd, hdc)
        except Exception:
            pass
        return 0

    def black_screen(self, index):
        if self._black_states.get(index, False):
            return True

        self._create_black_overlay(index)
        self._black_states[index] = True
        return True

    def restore_screen(self, index):
        if not self._black_states.get(index, False):
            return True

        self._destroy_black_overlay(index)
        self._black_states[index] = False
        return True

    def restore_all(self):
        for idx in list(self._black_states.keys()):
            self._destroy_black_overlay(idx)
            self._black_states[idx] = False
        return True

    def is_black(self, index):
        return self._black_states.get(index, False)

    def cleanup(self):
        self._destroy_all_black_overlays()
        self._black_states.clear()
        self._obs_excluded.clear()

    def get_status_info(self):
        info = []
        for i in range(self.get_monitor_count()):
            is_black = self._black_states.get(i, False)
            obs_excluded = self._obs_excluded.get(i, False)
            method = "OBS兼容" if obs_excluded else "软件遮罩"
            info.append({
                'index': i,
                'is_black': is_black,
                'obs_compatible': obs_excluded,
                'method': method,
            })
        return info
