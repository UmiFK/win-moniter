"""
Autostart module - manages application startup with Windows
"""
import winreg
import os
import sys

class AutostartManager:
    """Manages application autostart via Windows Registry"""
    
    REG_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
    APP_NAME = "MoniterSwitch"
    
    def __init__(self):
        self.app_path = self._get_app_path()
        
    def _get_app_path(self):
        """Get the path to the current application"""
        if getattr(sys, 'frozen', False):
            # Running as compiled exe
            return sys.executable
        else:
            # Running as script
            return os.path.abspath(sys.argv[0])
    
    def is_enabled(self):
        """Check if autostart is enabled"""
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                self.REG_KEY_PATH,
                0,
                winreg.KEY_READ
            )
            value, _ = winreg.QueryValueEx(key, self.APP_NAME)
            winreg.CloseKey(key)
            # Verify the path matches
            return self.app_path in value
        except FileNotFoundError:
            return False
        except Exception:
            return False
    
    def enable(self):
        """Enable autostart"""
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                self.REG_KEY_PATH,
                0,
                winreg.KEY_SET_VALUE
            )
            
            # Set the value to launch the app
            # For exe, just use the path
            # For script, use pythonw to run silently
            if getattr(sys, 'frozen', False):
                value = f'"{self.app_path}"'
            else:
                python_exe = os.path.join(
                    os.path.dirname(sys.executable),
                    'pythonw.exe'
                )
                if os.path.exists(python_exe):
                    value = f'"{python_exe}" "{self.app_path}"'
                else:
                    value = f'"{sys.executable}" "{self.app_path}"'
            
            winreg.SetValueEx(key, self.APP_NAME, 0, winreg.REG_SZ, value)
            winreg.CloseKey(key)
            return True
        except PermissionError:
            print("Permission denied when setting autostart")
            return False
        except Exception as e:
            print(f"Error enabling autostart: {e}")
            return False
    
    def disable(self):
        """Disable autostart"""
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                self.REG_KEY_PATH,
                0,
                winreg.KEY_SET_VALUE
            )
            winreg.DeleteValue(key, self.APP_NAME)
            winreg.CloseKey(key)
            return True
        except FileNotFoundError:
            return True  # Already disabled
        except Exception as e:
            print(f"Error disabling autostart: {e}")
            return False
    
    def toggle(self):
        """Toggle autostart"""
        if self.is_enabled():
            return self.disable()
        else:
            return self.enable()
    
    def get_status(self):
        """Get autostart status as string"""
        return "启用" if self.is_enabled() else "未启用"
