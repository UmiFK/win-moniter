"""
System tray module - manages system tray icon and context menu
Uses pystray for Windows system tray integration.
Callbacks are safely dispatched to the Tkinter main thread.
"""
import os
import sys
import threading


class SystemTray:
    def __init__(self, app_name="MoniterSwitch"):
        self.app_name = app_name
        self.icon = None
        self.menu = None
        self.visible = False
        self.tray_thread = None
        self._tk_root = None

        self.show_window_callback = None
        self.quit_callback = None
        self.black_screen_callback = None
        self.restore_screen_callback = None
        self.toggle_screen_callback = None
        self.restore_all_callback = None

    def set_tk_root(self, root):
        """Store Tk root widget for thread-safe callback dispatch"""
        self._tk_root = root

    def set_callbacks(self, show_window=None, quit=None,
                      black_screen=None, restore_screen=None,
                      toggle_screen=None, restore_all=None):
        self.show_window_callback = show_window
        self.quit_callback = quit
        self.black_screen_callback = black_screen
        self.restore_screen_callback = restore_screen
        self.toggle_screen_callback = toggle_screen
        self.restore_all_callback = restore_all

    def _dispatch(self, callback):
        """Thread-safe callback dispatch to Tk main thread"""
        if self._tk_root and callback:
            try:
                self._tk_root.after(0, callback)
            except Exception:
                pass

    def _make_wrapper(self, callback):
        """Create a wrapper that dispatches to main thread"""
        def wrapper(icon=None, item=None):
            self._dispatch(callback)
        return wrapper

    def start(self, icon_path=None):
        try:
            import pystray
            from pystray import MenuItem as pystray_item
            from pystray import Menu as pystray_menu
            from PIL import Image, ImageDraw

            if not icon_path or not os.path.exists(icon_path):
                icon_image = self._create_default_icon()
            else:
                icon_image = Image.open(icon_path)

            show_cb = self._make_wrapper(self.show_window_callback)
            quit_cb = self._make_wrapper(self.quit_callback)
            black_cb = self._make_wrapper(self.black_screen_callback)
            restore_cb = self._make_wrapper(self.restore_screen_callback)
            toggle_cb = self._make_wrapper(self.toggle_screen_callback)
            restore_all_cb = self._make_wrapper(self.restore_all_callback)

            menu_items = []

            if self.black_screen_callback:
                menu_items.append(pystray_item('黑屏', black_cb))

            if self.restore_screen_callback:
                menu_items.append(pystray_item('亮屏', restore_cb))

            if self.toggle_screen_callback:
                menu_items.append(pystray_item('切换黑屏/亮屏', toggle_cb))

            if self.restore_all_callback:
                if menu_items:
                    menu_items.append(pystray_menu.SEPARATOR)
                menu_items.append(pystray_item('⚡ 恢复全部屏幕', restore_all_cb))

            if menu_items:
                menu_items.append(pystray_menu.SEPARATOR)

            if self.show_window_callback:
                menu_items.append(pystray_item('显示主窗口', show_cb, default=True))

            menu_items.append(pystray_menu.SEPARATOR)

            if self.quit_callback:
                menu_items.append(pystray_item('退出', quit_cb))

            self.menu = pystray_menu(*menu_items)

            self.icon = pystray.Icon(self.app_name, icon_image, self.app_name, self.menu)
            self.visible = True

            self.tray_thread = threading.Thread(target=self._run_tray, daemon=True)
            self.tray_thread.start()

            return True
        except ImportError:
            print("pystray and Pillow required for system tray support")
            print("Install with: pip install pystray pillow")
            return False
        except Exception as e:
            print(f"Error starting system tray: {e}")
            import traceback
            traceback.print_exc()
            return False

    def _create_default_icon(self):
        from PIL import Image, ImageDraw

        img = Image.new('RGB', (64, 64), color=(50, 50, 50))
        draw = ImageDraw.Draw(img)

        draw.rectangle([8, 12, 56, 44], outline=(100, 200, 255), width=2)
        draw.rectangle([20, 44, 44, 48], outline=(100, 200, 255), width=2)
        draw.rectangle([12, 16, 52, 40], fill=(30, 30, 30))
        draw.text((24, 26), '2', fill=(100, 200, 255))

        return img

    def _run_tray(self):
        try:
            self.icon.run()
        except Exception as e:
            print(f"Tray icon error: {e}")
            self.visible = False

    def stop(self):
        if self.icon:
            try:
                self.icon.stop()
            except Exception:
                pass
        self.visible = False

    def update_tooltip(self, text):
        if self.icon:
            try:
                self.icon.title = text
            except Exception:
                pass

    def show_notification(self, title, message):
        if self.icon:
            try:
                self.icon.notify(message, title)
            except Exception:
                pass
