"""
MoniterSwitch - Main Entry Point
"""
import sys
import os
import ctypes
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

import win32event
import win32api
import winerror

from monitor_controller import MonitorController
from hotkey_manager import HotkeyManager, parse_hotkey_string, format_hotkey, MOD_CONTROL, MOD_ALT, MOD_SHIFT, MOD_WIN, GetAsyncKeyState
from tray import SystemTray
from autostart import AutostartManager

# Virtual key lists for hotkey capture (built once, not rebuilt every tick).
_CAPTURE_STANDARD_KEYS = list(range(0x30, 0x3A)) + list(range(0x41, 0x5B))
_CAPTURE_FUNCTION_KEYS = list(range(0x70, 0x80))
_CAPTURE_NAV_KEYS = [0x0D, 0x09, 0x1B, 0x08, 0x2E, 0x2D, 0x20,
                    0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x27, 0x25]
_CAPTURE_ALL_KEYS = _CAPTURE_STANDARD_KEYS + _CAPTURE_FUNCTION_KEYS + _CAPTURE_NAV_KEYS
_CAPTURE_MODIFIER_VKS = {0x11, 0x12, 0x10, 0x5B, 0x5C}


class _SingleInstance:
    """Named-mutex single instance guard with cross-process show signaling."""

    MUTEX_NAME = "MoniterSwitch_SingleInstance_Mutex"
    EVENT_NAME = "MoniterSwitch_ShowEvent"

    def __init__(self):
        self._mutex = None
        self._event = None
        self._listener_thread = None

    def acquire(self):
        """Return True if this is the only instance, False if another is running."""
        self._mutex = win32event.CreateMutex(None, False, self.MUTEX_NAME)
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            return False
        return True

    def signal_existing(self):
        """Tell the running instance to bring its window to the front."""
        try:
            event = win32event.OpenEvent(
                win32event.EVENT_MODIFY_STATE, False, self.EVENT_NAME)
            win32event.SetEvent(event)
            win32api.CloseHandle(event)
        except Exception:
            pass

    def start_listener(self, show_callback):
        """Listen in the background for show signals from later instances."""
        self._event = win32event.CreateEvent(None, False, False, self.EVENT_NAME)

        def _loop():
            while True:
                result = win32event.WaitForSingleObject(self._event, win32event.INFINITE)
                if result != win32event.WAIT_OBJECT_0:
                    break
                try:
                    show_callback()
                except Exception:
                    pass

        self._listener_thread = threading.Thread(target=_loop, daemon=True)
        self._listener_thread.start()


class MoniterSwitchApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("黑屏设定 - MoniterSwitch")
        self.root.geometry("460x560")
        self.root.resizable(False, False)

        style = ttk.Style()
        style.theme_use('clam')

        self.monitor_ctrl = None
        self.hotkey_mgr = HotkeyManager()
        self.autostart_mgr = AutostartManager()
        self.tray = None

        self._is_minimized = False
        self._is_capturing_hotkey = False
        self._capture_start_time = 0
        self._selected_monitor_index = 0
        self._monitor_rects = {}
        self._ignore_unmap = False

        self.default_hotkey = 'Alt+Q'
        
        self._recovery_window = None
        
        self._setup_ui()

        self.tray = SystemTray("黑屏设定")
        self.tray.set_tk_root(self.root)
        self.tray.set_callbacks(
            show_window=self._show_window,
            quit=self._quit_app,
            black_screen=self._black_screen,
            restore_screen=self._restore_screen,
            toggle_screen=self._toggle_current_screen,
            restore_all=self._restore_all
        )
        self.tray.start()

        self.root.after(100, self._init_monitor_controller)
        self._init_hotkeys()
        self.autostart_var.set(self.autostart_mgr.is_enabled())

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind('<Unmap>', self._on_window_unmap)

    def _setup_ui(self):
        main_frame = ttk.Frame(self.root, padding=10)
        main_frame.pack(fill=tk.BOTH, expand=True)

        monitor_frame = ttk.LabelFrame(main_frame, text="屏幕控制", padding=10)
        monitor_frame.pack(fill=tk.X, pady=(0, 10))

        canvas_frame = ttk.Frame(monitor_frame)
        canvas_frame.pack(fill=tk.X, pady=(0, 5))

        self.canvas = tk.Canvas(canvas_frame, height=140, bg='#f0f0f0',
                                highlightthickness=1, highlightbackground='#cccccc')
        self.canvas.pack(fill=tk.X, expand=True)
        self.canvas.bind('<Button-1>', self._on_canvas_click)

        btn_frame = ttk.Frame(monitor_frame)
        btn_frame.pack(fill=tk.X, pady=(5, 0))

        self.black_btn = ttk.Button(btn_frame, text="黑屏", command=self._black_screen)
        self.black_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))

        self.restore_btn = ttk.Button(btn_frame, text="亮屏", command=self._restore_screen)
        self.restore_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(3, 0))

        self.restore_all_btn = ttk.Button(monitor_frame, text="⚡ 恢复全部屏幕 (ESC)", command=self._restore_all)
        self.restore_all_btn.pack(fill=tk.X, pady=(8, 0))

        self.status_label = ttk.Label(monitor_frame, text="状态: 就绪", foreground="gray")
        self.status_label.pack(pady=(8, 0))

        hotkey_frame = ttk.LabelFrame(main_frame, text="快捷键设置", padding=10)
        hotkey_frame.pack(fill=tk.X, pady=(0, 10))

        current_hotkey_label = ttk.Label(hotkey_frame, text="当前快捷键:")
        current_hotkey_label.pack(anchor=tk.W)

        self.hotkey_display = ttk.Label(hotkey_frame, text=self.default_hotkey,
                                         font=("Arial", 12, "bold"),
                                         foreground="blue")
        self.hotkey_display.pack(pady=5)

        hotkey_input_frame = ttk.Frame(hotkey_frame)
        hotkey_input_frame.pack(fill=tk.X, pady=5)

        self.hotkey_entry = ttk.Entry(hotkey_input_frame, font=("Arial", 10))
        self.hotkey_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        self.hotkey_entry.insert(0, self.default_hotkey)
        self.hotkey_entry.bind('<KeyRelease>', self._on_hotkey_input)

        capture_btn = ttk.Button(hotkey_frame, text="捕捉按键", command=self._start_hotkey_capture)
        capture_btn.pack(fill=tk.X, pady=(5, 0))
        self.capture_btn = capture_btn

        settings_frame = ttk.LabelFrame(main_frame, text="设置", padding=10)
        settings_frame.pack(fill=tk.X, pady=(0, 10))

        self.autostart_var = tk.BooleanVar(value=False)
        self.autostart_cb = ttk.Checkbutton(
            settings_frame, text="开机自动启动",
            variable=self.autostart_var,
            command=self._on_autostart_toggle
        )
        self.autostart_cb.pack(anchor=tk.W, pady=2)

        footer_frame = ttk.Frame(main_frame)
        footer_frame.pack(fill=tk.X, pady=(5, 0))

        self.monitor_count_label = ttk.Label(footer_frame, text="检测屏幕数量: 未知")
        self.monitor_count_label.pack(side=tk.LEFT)

        refresh_btn = ttk.Button(footer_frame, text="刷新", command=self._refresh_monitors, width=8)
        refresh_btn.pack(side=tk.RIGHT)

    def _init_monitor_controller(self):
        if self.monitor_ctrl is not None:
            try:
                self.monitor_ctrl.cleanup()
            except Exception:
                pass
        try:
            self.monitor_ctrl = MonitorController()
            self._update_monitor_list()
            self.status_label.config(text="状态: 已连接", foreground="green")
        except Exception as e:
            self.status_label.config(text=f"错误: {str(e)}", foreground="red")
            self.monitor_count_label.config(text="检测屏幕数量: 未知")
            self.monitor_ctrl = None

    def _update_monitor_list(self):
        if not self.monitor_ctrl:
            return
        monitors = self.monitor_ctrl.get_all_monitors()
        self.monitor_count_label.config(text=f"检测屏幕数量: {len(monitors)}")
        if len(monitors) > 0:
            self._selected_monitor_index = 0
        self._draw_monitors()
        self._update_status_for_selected()

    def _draw_monitors(self):
        self.canvas.delete("all")
        if not self.monitor_ctrl:
            self.canvas.create_text(100, 70, text="未检测到屏幕", fill="gray")
            return

        monitors = self.monitor_ctrl.get_all_monitors()
        if not monitors:
            self.canvas.create_text(100, 70, text="未检测到屏幕", fill="gray")
            return

        canvas_w = self.canvas.winfo_width() or 400
        canvas_h = self.canvas.winfo_height() or 140

        all_left = min(m['rect'][0] for m in monitors)
        all_top = min(m['rect'][1] for m in monitors)
        all_right = max(m['rect'][2] for m in monitors)
        all_bottom = max(m['rect'][3] for m in monitors)

        total_w = all_right - all_left
        total_h = all_bottom - all_top
        if total_w == 0:
            total_w = 1
        if total_h == 0:
            total_h = 1

        padding = 20
        avail_w = canvas_w - padding * 2
        avail_h = canvas_h - padding * 2

        scale_x = avail_w / total_w
        scale_y = avail_h / total_h
        scale = min(scale_x, scale_y)

        offset_x = padding + (avail_w - total_w * scale) / 2
        offset_y = padding + (avail_h - total_h * scale) / 2

        self._monitor_rects = {}

        for m in monitors:
            idx = m['index']
            mx1, my1, mx2, my2 = m['rect']
            x1 = offset_x + (mx1 - all_left) * scale
            y1 = offset_y + (my1 - all_top) * scale
            x2 = offset_x + (mx2 - all_left) * scale
            y2 = offset_y + (my2 - all_top) * scale

            is_selected = (idx == self._selected_monitor_index)
            is_black = m['is_black']

            if is_black:
                fill = '#333333'
                outline = '#666666'
                text_color = '#aaaaaa'
            elif is_selected:
                fill = '#1a73e8'
                outline = '#0d47a1'
                text_color = 'white'
            else:
                fill = '#5a9fd4'
                outline = '#2d6da3'
                text_color = 'white'

            self.canvas.create_rectangle(
                x1, y1, x2, y2,
                fill=fill, outline=outline, width=2,
                tags=f"monitor_{idx}"
            )

            label = str(idx + 1)
            if m['is_primary']:
                label += " 主屏"
            self.canvas.create_text(
                (x1 + x2) / 2, (y1 + y2) / 2,
                text=label, fill=text_color,
                font=("Arial", 11, "bold"),
                tags=f"monitor_{idx}"
            )

            self._monitor_rects[idx] = (x1, y1, x2, y2)

    def _on_canvas_click(self, event):
        if not self.monitor_ctrl:
            return
        for idx, rect in self._monitor_rects.items():
            x1, y1, x2, y2 = rect
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                self._selected_monitor_index = idx
                self._draw_monitors()
                self._update_status_for_selected()
                break

    def _update_status_for_selected(self):
        if not self.monitor_ctrl:
            return
        idx = self._selected_monitor_index
        monitors = self.monitor_ctrl.get_all_monitors()
        if idx < len(monitors):
            m = monitors[idx]
            state = "黑屏中" if m['is_black'] else "正常"
            color = "orange" if m['is_black'] else "green"
            method_info = ""
            if m['is_black']:
                info = self.monitor_ctrl.get_status_info()
                if idx < len(info):
                    method = info[idx]['method']
                    obs = info[idx]['obs_compatible']
                    method_info = f" ({method}"
                    if obs:
                        method_info += ", OBS可录制)"
                    else:
                        method_info += ")"
            self.status_label.config(
                text=f"状态: {m['label']} - {state}{method_info}",
                foreground=color
            )

    def _init_hotkeys(self):
        self.hotkey_mgr.start()
        self.hotkey_mgr.set_hotkey('emergency_restore', self._restore_all, 0, 0x1B)

        default_config = parse_hotkey_string(self.default_hotkey)
        if default_config:
            mod, vk = default_config
            self.hotkey_mgr.set_hotkey('toggle_black', self._toggle_current_screen, mod, vk)
            self.hotkey_display.config(text=self.default_hotkey)

        saved = self.hotkey_mgr.get_all_saved_configs()
        if 'toggle_black' in saved and saved['toggle_black'] != default_config:
            config = saved['toggle_black']
            self.hotkey_display.config(text=format_hotkey(config['modifiers'], config['vk_code']))
            self.hotkey_entry.delete(0, tk.END)
            self.hotkey_entry.insert(0, format_hotkey(config['modifiers'], config['vk_code']))

    def _on_window_unmap(self, event):
        if self._ignore_unmap:
            self._ignore_unmap = False
            return
        if self.root.state() == 'withdrawn':
            return
        if self._is_minimized:
            return
        if self._has_black_screens():
            return
        self._is_minimized = True
        self.root.withdraw()
        if self.tray:
            self.tray.show_notification("黑屏设定", "程序已最小化到系统托盘")

    def _show_window(self):
        self._is_minimized = False
        self._ignore_unmap = True
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _has_black_screens(self):
        if not self.monitor_ctrl:
            return False
        return any(
            self.monitor_ctrl.is_black(i)
            for i in range(self.monitor_ctrl.get_monitor_count())
        )

    def _hide_to_tray(self):
        if self._has_black_screens():
            self.root.iconify()
            return
        self._is_minimized = True
        self.root.withdraw()
        if self.tray:
            self.tray.show_notification("黑屏设定", "程序已最小化到系统托盘")

    def _show_recovery_widget(self):
        if self._recovery_window and self._recovery_window.winfo_exists():
            return

        if not self.monitor_ctrl:
            return

        monitors = self.monitor_ctrl.get_all_monitors()
        target_monitor = None

        for m in monitors:
            if not m['is_black']:
                target_monitor = m
                break

        if not target_monitor and len(monitors) > 0:
            target_monitor = monitors[0]

        if not target_monitor:
            return

        rect = target_monitor['rect']
        left, top, right, bottom = rect
        w = 240
        h = 110
        x = right - w - 30
        y = top + 30

        self._recovery_window = tk.Toplevel(self.root)
        self._recovery_window.title("恢复控件")
        self._recovery_window.geometry(f"{w}x{h}+{x}+{y}")
        self._recovery_window.resizable(False, False)
        self._recovery_window.overrideredirect(True)
        self._recovery_window.attributes('-topmost', True)
        self._recovery_window.attributes('-alpha', 0.92)
        self._recovery_window.configure(bg='#1a1a2e')

        frame = tk.Frame(self._recovery_window, bg='#1a1a2e')
        frame.pack(fill=tk.BOTH, expand=True, padx=2, pady=2)

        title = tk.Label(frame, text="⚡ 屏幕恢复", bg='#1a1a2e', fg='#00d4ff',
                        font=("Arial", 10, "bold"))
        title.pack(pady=(6, 2))

        hint = tk.Label(frame, text="按 ESC 紧急恢复所有屏幕", bg='#1a1a2e',
                        fg='#888888', font=("Arial", 8))
        hint.pack()

        btn_frame = tk.Frame(frame, bg='#1a1a2e')
        btn_frame.pack(pady=6)

        restore_btn = tk.Button(btn_frame, text="恢复全部屏幕",
                                command=self._on_recovery_restore,
                                bg='#0f3460', fg='white',
                                activebackground='#16537e',
                                font=("Arial", 10, "bold"),
                                relief=tk.FLAT, padx=12, pady=4,
                                cursor='hand2')
        restore_btn.pack(side=tk.LEFT, padx=(0, 4))

        close_btn = tk.Button(btn_frame, text="✕",
                              command=self._on_recovery_close,
                              bg='#16213e', fg='#aaaaaa',
                              activebackground='#333333',
                              font=("Arial", 9),
                              relief=tk.FLAT, padx=6, pady=4,
                              cursor='hand2')
        close_btn.pack(side=tk.LEFT)

        self._recovery_window.focus_force()

    def _hide_recovery_widget(self):
        if self._recovery_window and self._recovery_window.winfo_exists():
            self._recovery_window.destroy()
        self._recovery_window = None

    def _on_recovery_restore(self):
        self._restore_all()

    def _on_recovery_close(self):
        self._hide_recovery_widget()

    def _check_recovery_widget(self):
        if not self.monitor_ctrl:
            return
        any_black = any(
            self.monitor_ctrl.is_black(i)
            for i in range(self.monitor_ctrl.get_monitor_count())
        )
        if any_black:
            self._show_recovery_widget()
        else:
            self._hide_recovery_widget()

    def _on_close(self):
        self._hide_to_tray()

    def _black_screen(self):
        if not self.monitor_ctrl:
            self._show_warning("未检测到屏幕，无法执行此操作")
            return
        idx = self._selected_monitor_index
        self.monitor_ctrl.black_screen(idx)
        self._draw_monitors()
        self._update_status_for_selected()
        if self.tray:
            self.tray.update_tooltip("黑屏中")
        self._show_recovery_widget()

    def _restore_screen(self):
        if not self.monitor_ctrl:
            self._show_warning("未检测到屏幕，无法执行此操作")
            return
        idx = self._selected_monitor_index
        self.monitor_ctrl.restore_screen(idx)
        self._draw_monitors()
        self._update_status_for_selected()
        if self.tray:
            self.tray.update_tooltip("正常")
        self._check_recovery_widget()

    def _toggle_current_screen(self):
        if not self.monitor_ctrl:
            return
        idx = self._selected_monitor_index
        if self.monitor_ctrl.is_black(idx):
            self.monitor_ctrl.restore_screen(idx)
        else:
            self.monitor_ctrl.black_screen(idx)
        self._draw_monitors()
        self._update_status_for_selected()
        self._check_recovery_widget()

    def _restore_all(self):
        if not self.monitor_ctrl:
            return
        self.monitor_ctrl.restore_all()
        self._draw_monitors()
        self._update_status_for_selected()
        if self.tray:
            self.tray.update_tooltip("正常")
        self._hide_recovery_widget()

    def _refresh_monitors(self):
        if self.monitor_ctrl:
            self.monitor_ctrl.refresh()
            self._update_monitor_list()
            self.status_label.config(text="状态: 已连接", foreground="green")
        else:
            self._init_monitor_controller()

    def _on_autostart_toggle(self):
        if self.autostart_var.get():
            if self.autostart_mgr.enable():
                self._show_info("已设置开机自动启动")
            else:
                self.autostart_var.set(False)
                self._show_error("无法设置开机自动启动")
        else:
            if self.autostart_mgr.disable():
                self._show_info("已取消开机自动启动")
            else:
                self.autostart_var.set(True)
                self._show_error("无法取消开机自动启动")

    def _start_hotkey_capture(self):
        self._is_capturing_hotkey = True
        self._capture_start_time = time.time()
        self.capture_btn.config(text="正在捕捉按键... 请按下新快捷键", state=tk.DISABLED)
        self.hotkey_entry.config(state=tk.DISABLED)
        self._poll_hotkey_capture()

    def _poll_hotkey_capture(self):
        # Only runs while capturing; stops rescheduling once capture ends.
        if not self._is_capturing_hotkey:
            return
        if time.time() - self._capture_start_time > 5:
            self._cancel_hotkey_capture()
            return
        try:
            mods = 0
            if GetAsyncKeyState(0x11) & 0x8000:
                mods |= MOD_CONTROL
            if GetAsyncKeyState(0x12) & 0x8000:
                mods |= MOD_ALT
            if GetAsyncKeyState(0x10) & 0x8000:
                mods |= MOD_SHIFT
            if GetAsyncKeyState(0x5B) & 0x8000:
                mods |= MOD_WIN
            if GetAsyncKeyState(0x5C) & 0x8000:
                mods |= MOD_WIN

            vk = None
            for key in _CAPTURE_ALL_KEYS:
                if GetAsyncKeyState(key) & 0x8000 and key not in _CAPTURE_MODIFIER_VKS:
                    vk = key
                    break

            if vk is not None and not (mods == 0 and vk < 0x30):
                self._apply_hotkey_capture(mods, vk)
                return
        except Exception as e:
            print(f"Capture check error: {e}")

        self.root.after(100, self._poll_hotkey_capture)

    def _apply_hotkey_capture(self, mods, vk):
        self._is_capturing_hotkey = False
        self.capture_btn.config(text="捕捉按键", state=tk.NORMAL)
        self.hotkey_entry.config(state=tk.NORMAL)

        success = self.hotkey_mgr.set_hotkey('toggle_black', self._toggle_current_screen, mods, vk)

        if success:
            hotkey_str = format_hotkey(mods, vk)
            self.hotkey_display.config(text=hotkey_str)
            self.hotkey_entry.delete(0, tk.END)
            self.hotkey_entry.insert(0, hotkey_str)
            self._show_info(f"快捷键已设置: {hotkey_str}")
        else:
            self._show_error("此快捷键已被其他程序占用，请尝试其他组合")

    def _cancel_hotkey_capture(self):
        self._is_capturing_hotkey = False
        self.capture_btn.config(text="捕捉按键", state=tk.NORMAL)
        self.hotkey_entry.config(state=tk.NORMAL)

    def _on_hotkey_input(self, event=None):
        hotkey_str = self.hotkey_entry.get().strip()
        config = parse_hotkey_string(hotkey_str)

        if config:
            mod, vk = config
            success = self.hotkey_mgr.set_hotkey('toggle_black', self._toggle_current_screen, mod, vk)
            if success:
                self.hotkey_display.config(text=format_hotkey(mod, vk))
                self.status_label.config(text="快捷键已更新", foreground="green")
            else:
                self.status_label.config(text="快捷键已被占用", foreground="red")
        else:
            self.status_label.config(text="无效的快捷键格式", foreground="orange")

    def _quit_app(self):
        if messagebox.askyesno("退出", "确定要退出黑屏设定吗？"):
            self._cleanup()
            self.root.quit()
            sys.exit(0)

    def _cleanup(self):
        self._hide_recovery_widget()
        self.hotkey_mgr.stop()
        if self.tray:
            self.tray.stop()
        if self.monitor_ctrl:
            self.monitor_ctrl.cleanup()

    def _show_warning(self, msg):
        self._show_info(msg)

    def _show_info(self, msg):
        self.status_label.config(text=msg, foreground="blue")

    def _show_error(self, msg):
        messagebox.showerror("错误", msg)

    def run(self):
        self.root.mainloop()


def main():
    single = _SingleInstance()
    if not single.acquire():
        single.signal_existing()
        ctypes.windll.user32.MessageBoxW(
            0, "黑屏设定已在运行，已为您显示主窗口。", "黑屏设定", 0x40)
        return
    app = MoniterSwitchApp()
    single.start_listener(lambda: app.root.after(0, app._show_window))
    app.run()


if __name__ == "__main__":
    main()
