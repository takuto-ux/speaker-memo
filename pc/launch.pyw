# 話者メモをダブルクリックで起動する（黒い画面を出さずに worker.py を動かし、ページを開く）
# デスクトップの「話者メモ」ショートカットから呼ばれます。すでに動いていればページを開くだけです。
import ctypes, json, os, socket, subprocess, sys, time, webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOG = HERE / "worker.log"
PID = HERE / "worker.pid"


def msg(text, title="話者メモ", icon=0x40):
    ctypes.windll.user32.MessageBoxW(None, text, title, icon)


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def python_exe():
    for p in (HERE.parent / "venv" / "Scripts" / "python.exe", Path(sys.executable).with_name("python.exe")):
        if p.exists():
            return str(p)
    return "python"


def main():
    try:
        port = int(json.loads((HERE / "config.json").read_text(encoding="utf-8")).get("port", 8765))
    except FileNotFoundError:
        return msg("pc\\config.json がありません。config.example.json をコピーして作ってください。", icon=0x10)
    url = f"http://localhost:{port}"
    if port_open(port):  # もう動いている
        return webbrowser.open(url)

    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    log = open(LOG, "w", encoding="utf-8")
    proc = subprocess.Popen([python_exe(), str(HERE / "worker.py")], cwd=str(HERE), env=env,
                            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    PID.write_text(str(proc.pid))
    for _ in range(240):  # 最大2分待つ
        if port_open(port):
            return webbrowser.open(url)
        if proc.poll() is not None:
            break
        time.sleep(0.5)
    tail = LOG.read_text(encoding="utf-8", errors="replace")[-800:] if LOG.exists() else ""
    msg("起動できませんでした。\n\n" + tail + f"\n\n（詳しくは {LOG}）", icon=0x10)


main()
