# 話者メモ（worker.py）を終了する。デスクトップの「話者メモを終了」ショートカットから呼ばれます。
import ctypes, subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
PID = HERE / "worker.pid"


def msg(text):
    ctypes.windll.user32.MessageBoxW(None, text, "話者メモ", 0x40)


def stopped_by_pid():
    if not PID.exists():
        return False
    pid = PID.read_text().strip()
    r = subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    PID.unlink(missing_ok=True)
    return r.returncode == 0


def stopped_by_name():
    # PowerShell から手で起動した worker.py も止める
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*worker.py*' -and ($_.CommandLine -like '*speaker-memo*' -or $_.ExecutablePath -like '*speaker-memo*') }"
          " | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; 1 }")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return "1" in r.stdout


a = stopped_by_pid()
b = stopped_by_name()
msg("話者メモを終了しました。" if (a or b) else "話者メモは動いていませんでした。")
