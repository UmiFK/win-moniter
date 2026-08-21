"""
Hotkey manager module - manages global keyboard shortcuts even when window is not focused
"""
import ctypes
from ctypes import wintypes
import win32api
import win32con
import win32gui
import threading
import json
import os

# Explicitly load user32.dll (robust for PyInstaller bundled apps)
_user32 = ctypes.WinDLL("user32", use_last_error=True)

RegisterHotKey = _user32.RegisterHotKey
RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
RegisterHotKey.restype = wintypes.BOOL

UnregisterHotKey = _user32.UnregisterHotKey
UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
UnregisterHotKey.restype = wintypes.BOOL

GetAsyncKeyState = _user32.GetAsyncKeyState
GetAsyncKeyState.argtypes = [ctypes.c_int]
GetAsyncKeyState.restype = wintypes.SHORT

# Windows Hotkey Constants
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312

class HotkeyManager:
    def __init__(self, config_path=None):
        self.hotkeys = {}  # id -> (modifiers, vk_code, callback)
        self.running = False
        self.message_window = None
        self.thread = None
        self.config_path = config_path or os.path.join(os.path.expanduser('~'), '.monitorswitch_hotkeys.json')
        self._next_id = 1
        self._load_config()
        
    def _load_config(self):
        """Load saved hotkey configurations"""
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, 'r') as f:
                    self.saved_configs = json.load(f)
            except:
                self.saved_configs = {}
        else:
            self.saved_configs = {}

    def _save_config(self):
        """Save hotkey configurations"""
        try:
            with open(self.config_path, 'w') as f:
                json.dump(self.saved_configs, f, indent=2)
        except:
            pass

    def _create_message_window(self):
        """Create a hidden window to receive WM_HOTKEY messages"""
        wc = win32gui.WNDCLASS()
        wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = "MoniterSwitchHotkeyWindow"
        wc.lpfnWndProc = {
            win32con.WM_HOTKEY: self._on_hotkey_message
        }
        
        try:
            # Try to register class (may already exist)
            win32gui.RegisterClass(wc)
        except:
            pass
            
        self.message_window = win32gui.CreateWindow(
            "MoniterSwitchHotkeyWindow",
            "MoniterSwitchHotkeyWindow",
            0, 0, 0, 0, 0,
            0, 0, wc.hInstance, None
        )

    def _on_hotkey_message(self, hwnd, msg, wparam, lparam):
        """Handle WM_HOTKEY message"""
        hotkey_id = wparam
        if hotkey_id in self.hotkeys:
            _, _, callback = self.hotkeys[hotkey_id]
            if callback:
                try:
                    callback()
                except Exception as e:
                    print(f"Hotkey callback error: {e}")
        return 0

    def start(self):
        """Start the hotkey listener"""
        if self.running:
            return
            
        self.running = True
        self._create_message_window()
        
        # Start message loop in a separate thread
        self.thread = threading.Thread(target=self._message_loop, daemon=True)
        self.thread.start()
        
    def _message_loop(self):
        """Windows message loop"""
        try:
            win32gui.PumpMessages()
        except:
            pass

    def stop(self):
        """Stop the hotkey listener"""
        self.running = False
        
        # Unregister all hotkeys
        for hotkey_id in list(self.hotkeys.keys()):
            self.unregister_hotkey(hotkey_id)
            
        # Close the message window
        if self.message_window:
            try:
                win32gui.DestroyWindow(self.message_window)
            except:
                pass
                
        if self.thread:
            self.thread.join(timeout=1)

    def register_hotkey(self, modifiers, vk_code, callback, save_name=None):
        """
        Register a global hotkey
        
        Args:
            modifiers: combination of MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN
            vk_code: virtual key code (use win32con.VK_*)
            callback: function to call when hotkey is pressed
            save_name: name to save this hotkey config
            
        Returns:
            hotkey_id on success, None on failure
        """
        hotkey_id = self._next_id
        
        # Check for duplicate registration
        for existing_id, (mod, vk, _) in self.hotkeys.items():
            if mod == modifiers and vk == vk_code:
                hotkey_id = existing_id
                break
        
        success = RegisterHotKey(
            self.message_window,
            hotkey_id,
            modifiers | MOD_NOREPEAT,
            vk_code
        )
        
        if success:
            self.hotkeys[hotkey_id] = (modifiers, vk_code, callback)
            self._next_id = max(self._next_id, hotkey_id + 1)
            
            if save_name:
                self.saved_configs[save_name] = {
                    'modifiers': modifiers,
                    'vk_code': vk_code
                }
                self._save_config()
                
            return hotkey_id
        return None

    def unregister_hotkey(self, hotkey_id):
        """Unregister a hotkey"""
        if hotkey_id in self.hotkeys:
            UnregisterHotKey(self.message_window, hotkey_id)
            del self.hotkeys[hotkey_id]

    def set_hotkey(self, save_name, callback, modifiers, vk_code):
        """
        Set or update a hotkey by save name
        
        Args:
            save_name: name to identify this hotkey
            callback: function to call
            modifiers: modifier flags
            vk_code: virtual key code
        """
        # Unregister existing hotkey with this name if any
        if save_name in self.saved_configs:
            old_mod = self.saved_configs[save_name]['modifiers']
            old_vk = self.saved_configs[save_name]['vk_code']
            for hid, (mod, vk, _) in self.hotkeys.items():
                if mod == old_mod and vk == old_vk:
                    self.unregister_hotkey(hid)
                    break
        
        # Register new hotkey
        return self.register_hotkey(modifiers, vk_code, callback, save_name)

    def restore_hotkeys(self, callbacks_map):
        """
        Restore all saved hotkeys
        
        Args:
            callbacks_map: dict mapping save_name -> callback function
        """
        for name, config in self.saved_configs.items():
            if name in callbacks_map:
                self.register_hotkey(
                    config['modifiers'],
                    config['vk_code'],
                    callbacks_map[name],
                    name
                )

    def clear_all(self):
        """Clear all hotkeys"""
        for hotkey_id in list(self.hotkeys.keys()):
            self.unregister_hotkey(hotkey_id)
        self.hotkeys.clear()

    def get_saved_config(self, name):
        """Get a saved hotkey configuration"""
        return self.saved_configs.get(name)

    def get_all_saved_configs(self):
        """Get all saved hotkey configurations"""
        return self.saved_configs.copy()


# Helper functions to convert between key names and virtual key codes
KEY_NAME_TO_VK = {
    'SPACE': win32con.VK_SPACE,
    'ENTER': win32con.VK_RETURN,
    'TAB': win32con.VK_TAB,
    'ESCAPE': win32con.VK_ESCAPE,
    'BACKSPACE': win32con.VK_BACK,
    'DELETE': win32con.VK_DELETE,
    'INSERT': win32con.VK_INSERT,
    'HOME': win32con.VK_HOME,
    'END': win32con.VK_END,
    'PAGEUP': win32con.VK_PRIOR,
    'PAGEDOWN': win32con.VK_NEXT,
    'UP': win32con.VK_UP,
    'DOWN': win32con.VK_DOWN,
    'LEFT': win32con.VK_LEFT,
    'RIGHT': win32con.VK_RIGHT,
    'F1': win32con.VK_F1, 'F2': win32con.VK_F2, 'F3': win32con.VK_F3,
    'F4': win32con.VK_F4, 'F5': win32con.VK_F5, 'F6': win32con.VK_F6,
    'F7': win32con.VK_F7, 'F8': win32con.VK_F8, 'F9': win32con.VK_F9,
    'F10': win32con.VK_F10, 'F11': win32con.VK_F11, 'F12': win32con.VK_F12,
    '0': 0x30, '1': 0x31, '2': 0x32, '3': 0x33, '4': 0x34,
    '5': 0x35, '6': 0x36, '7': 0x37, '8': 0x38, '9': 0x39,
    'A': 0x41, 'B': 0x42, 'C': 0x43, 'D': 0x44, 'E': 0x45,
    'F': 0x46, 'G': 0x47, 'H': 0x48, 'I': 0x49, 'J': 0x4A,
    'K': 0x4B, 'L': 0x4C, 'M': 0x4D, 'N': 0x4E, 'O': 0x4F,
    'P': 0x50, 'Q': 0x51, 'R': 0x52, 'S': 0x53, 'T': 0x54,
    'U': 0x55, 'V': 0x56, 'W': 0x57, 'X': 0x58, 'Y': 0x59,
    'Z': 0x5A,
    'NUMPAD0': win32con.VK_NUMPAD0, 'NUMPAD1': win32con.VK_NUMPAD1,
    'NUMPAD2': win32con.VK_NUMPAD2, 'NUMPAD3': win32con.VK_NUMPAD3,
    'NUMPAD4': win32con.VK_NUMPAD4, 'NUMPAD5': win32con.VK_NUMPAD5,
    'NUMPAD6': win32con.VK_NUMPAD6, 'NUMPAD7': win32con.VK_NUMPAD7,
    'NUMPAD8': win32con.VK_NUMPAD8, 'NUMPAD9': win32con.VK_NUMPAD9,
}

def vk_code_to_name(vk_code):
    """Convert virtual key code to readable name"""
    for name, code in KEY_NAME_TO_VK.items():
        if code == vk_code:
            return name
    return f"Key_{vk_code}"

def parse_hotkey_string(hotkey_str):
    """
    Parse a hotkey string like 'Ctrl+Alt+2' into (modifiers, vk_code)
    
    Returns None if invalid
    """
    parts = hotkey_str.strip().upper().split('+')
    
    modifiers = 0
    vk_code = None
    
    for part in parts:
        part = part.strip()
        if part == 'CTRL' or part == 'CONTROL':
            modifiers |= MOD_CONTROL
        elif part == 'ALT':
            modifiers |= MOD_ALT
        elif part == 'SHIFT':
            modifiers |= MOD_SHIFT
        elif part == 'WIN' or part == 'WINDOWS':
            modifiers |= MOD_WIN
        elif part in KEY_NAME_TO_VK:
            vk_code = KEY_NAME_TO_VK[part]
        else:
            # Try to handle single characters
            if len(part) == 1 and part.isalnum():
                vk_code = KEY_NAME_TO_VK.get(part, ord(part))
    
    if vk_code is None:
        return None
    return (modifiers, vk_code)

def format_hotkey(modifiers, vk_code):
    """Format modifiers and vk_code into a readable string"""
    parts = []
    
    if modifiers & MOD_CONTROL:
        parts.append('Ctrl')
    if modifiers & MOD_ALT:
        parts.append('Alt')
    if modifiers & MOD_SHIFT:
        parts.append('Shift')
    if modifiers & MOD_WIN:
        parts.append('Win')
    
    parts.append(vk_code_to_name(vk_code))
    return '+'.join(parts)
