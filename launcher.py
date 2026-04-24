"""
Claude Launcher — abre terminais com Claude Code por projeto,
evitando duplicatas, envia /remote-control apos inicializar,
e notifica via Telegram ao final.
"""

import ctypes
import ctypes.wintypes
import os
import subprocess
import sys
import time
import logging
from datetime import datetime

import psutil
import requests
import win32gui
import win32process

# Adiciona o diretorio do script ao path para importar config.py
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config

# ── Logging basico ────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)


# ── Estruturas ctypes para WriteConsoleInput ──────────────────────────────────

class _CHAR_UNION(ctypes.Union):
    _fields_ = [
        ("UnicodeChar", ctypes.c_wchar),
        ("AsciiChar",   ctypes.c_char),
    ]

class _KEY_EVENT_RECORD(ctypes.Structure):
    _anonymous_ = ("uChar",)
    _fields_ = [
        ("bKeyDown",          ctypes.wintypes.BOOL),
        ("wRepeatCount",      ctypes.wintypes.WORD),
        ("wVirtualKeyCode",   ctypes.wintypes.WORD),
        ("wVirtualScanCode",  ctypes.wintypes.WORD),
        ("uChar",             _CHAR_UNION),
        ("dwControlKeyState", ctypes.wintypes.DWORD),
    ]

class _INPUT_EVENT_UNION(ctypes.Union):
    _fields_ = [("KeyEvent", _KEY_EVENT_RECORD)]

class _INPUT_RECORD(ctypes.Structure):
    _anonymous_ = ("Event",)
    _fields_ = [
        ("EventType", ctypes.wintypes.WORD),
        ("Event",     _INPUT_EVENT_UNION),
    ]

KEY_EVENT = 0x0001
GENERIC_READ_WRITE = 0xC0000000
FILE_SHARE_READWRITE = 0x3
OPEN_EXISTING = 3
ATTACH_PARENT_PROCESS = ctypes.wintypes.DWORD(-1)


# ── Injecao de texto via WriteConsoleInput ────────────────────────────────────

def send_text_to_console(hwnd: int, text: str) -> bool:
    """
    Injeta texto diretamente no buffer de input do console do processo
    dono de `hwnd` via WriteConsoleInput.
    Nao depende de foco de janela.
    """
    kernel32 = ctypes.windll.kernel32
    user32   = ctypes.windll.user32

    _, pid = win32process.GetWindowThreadProcessId(hwnd)

    # Desconecta do console atual para poder anexar ao console alvo
    kernel32.FreeConsole()

    success = False
    try:
        if not kernel32.AttachConsole(pid):
            log.warning("AttachConsole(%s) falhou (err=%s)", pid, kernel32.GetLastError())
            return False

        handle = kernel32.CreateFileW(
            "CONIN$", GENERIC_READ_WRITE, FILE_SHARE_READWRITE,
            None, OPEN_EXISTING, 0, None,
        )
        if handle == ctypes.wintypes.HANDLE(-1).value:
            log.warning("CreateFileW CONIN$ falhou (err=%s)", kernel32.GetLastError())
            return False

        try:
            written = ctypes.wintypes.DWORD(0)
            for char in text + "\r":
                vk = user32.VkKeyScanW(ord(char)) & 0xFF
                sc = user32.MapVirtualKeyW(vk, 0) & 0xFF

                for key_down in (True, False):
                    rec = _INPUT_RECORD()
                    rec.EventType                 = KEY_EVENT
                    rec.KeyEvent.bKeyDown         = 1 if key_down else 0
                    rec.KeyEvent.wRepeatCount     = 1
                    rec.KeyEvent.wVirtualKeyCode  = vk
                    rec.KeyEvent.wVirtualScanCode = sc
                    rec.KeyEvent.UnicodeChar      = char
                    rec.KeyEvent.dwControlKeyState = 0

                    kernel32.WriteConsoleInputW(
                        handle,
                        ctypes.byref(rec),
                        1,
                        ctypes.byref(written),
                    )
                    time.sleep(0.01)

            success = True
        finally:
            kernel32.CloseHandle(handle)

    except Exception as exc:
        log.error("Erro em send_text_to_console: %s", exc)
    finally:
        kernel32.FreeConsole()
        # Reconecta ao console do processo pai (terminal do launcher)
        kernel32.AttachConsole(ATTACH_PARENT_PROCESS)

    return success


# ── Deteccao de processo ──────────────────────────────────────────────────────

def is_claude_running_in(path: str) -> bool:
    """
    Retorna True se encontrar um processo cujo nome contenha 'claude'
    e cujo diretorio de trabalho seja exatamente `path`.
    Tambem verifica a linha de comando para cobrir wrappers Node.
    """
    target = os.path.normcase(os.path.abspath(path))

    for proc in psutil.process_iter(["name", "cmdline", "cwd"]):
        try:
            name    = (proc.info["name"] or "").lower()
            cmdline = " ".join(proc.info["cmdline"] or []).lower()
            cwd_raw = proc.info["cwd"] or ""

            is_claude = "claude" in name or ("node" in name and "claude" in cmdline)
            if not is_claude:
                continue

            cwd = os.path.normcase(os.path.abspath(cwd_raw))
            if cwd == target:
                return True

        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass

    return False


# ── Helpers de janela ─────────────────────────────────────────────────────────

def _window_title(nome: str) -> str:
    # Timestamp garante titulo unico a cada execucao,
    # evitando que wait_for_window encontre uma janela antiga com o mesmo nome
    return f"CLauncher_{nome}_{int(time.time())}"


def _find_window_hwnd(partial: str) -> int:
    found = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and partial in win32gui.GetWindowText(hwnd):
            found.append(hwnd)

    win32gui.EnumWindows(cb, None)
    return found[0] if found else 0


def wait_for_window(partial: str, timeout: int = 30) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = _find_window_hwnd(partial)
        if hwnd:
            return hwnd
        time.sleep(0.5)
    return 0


# ── Abertura de terminal + envio de /remote-control ──────────────────────────

def open_claude_terminal(path: str) -> dict:
    """
    Abre novo CMD com Claude usando o caminho completo definido em CLAUDE_CMD,
    aguarda CLAUDE_STARTUP_WAIT segundos e injeta /remote-control via
    WriteConsoleInput (sem depender de foco de janela).
    """
    nome      = os.path.basename(path.rstrip("\\/"))
    safe_path = path.replace('"', '\\"')
    win_title = _window_title(nome)
    claude    = config.CLAUDE_CMD.replace('"', '\\"')

    if config.TERMINAL == "wt":
        cmd = f'wt new-tab --startingDirectory "{safe_path}" cmd /k "{claude}"'
        log.info("Abrindo WinTerminal: %s", cmd)
        subprocess.Popen(cmd, shell=True)
        return {"nome": nome, "terminal_ok": True, "remote_ctrl_ok": False}

    cmd = f'start "{win_title}" cmd /k "cd /d "{safe_path}" && "{claude}" --dangerously-skip-permissions"'
    log.info("Abrindo terminal: %s", cmd)
    subprocess.Popen(cmd, shell=True)

    hwnd = wait_for_window(win_title, timeout=30)
    if not hwnd:
        log.warning("Janela '%s' nao apareceu no tempo limite", win_title)
        return {"nome": nome, "terminal_ok": True, "remote_ctrl_ok": False}

    log.info(
        "Janela encontrada (hwnd=%s). Aguardando %ds para Claude inicializar...",
        hwnd, config.CLAUDE_STARTUP_WAIT,
    )
    time.sleep(config.CLAUDE_STARTUP_WAIT)

    # Renomeia a sessao antes de expor via remote-control
    session_name = config.SESSION_NAME_PATTERN.format(
        server=config.SERVER_NAME, project=nome
    )
    send_text_to_console(hwnd, f"/rename {session_name}")
    time.sleep(1)  # aguarda o rename ser processado

    rc_ok = send_text_to_console(hwnd, "/remote-control")
    if rc_ok:
        log.info("Sessao '%s' exposta via /remote-control", session_name)
    else:
        log.warning("Falha ao injetar /remote-control para '%s'", nome)

    return {"nome": nome, "terminal_ok": True, "remote_ctrl_ok": rc_ok}


# ── Telegram ──────────────────────────────────────────────────────────────────

def send_telegram(text: str) -> None:
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": config.TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"}
    try:
        resp = requests.post(url, json=payload, timeout=10)
        resp.raise_for_status()
        log.info("Telegram OK")
    except requests.RequestException as exc:
        log.error("Falha ao enviar Telegram: %s", exc)


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    now = datetime.now().strftime("%d/%m/%Y %H:%M")
    log.info("=== Claude Launcher iniciado — %s ===", now)

    resultados = []
    ja_ativos  = []
    nao_existe = []

    for path in config.PROJECTS:
        nome = os.path.basename(path.rstrip("\\/"))

        if not os.path.isdir(path):
            log.warning("Pasta nao encontrada: %s", path)
            nao_existe.append(nome)
            continue

        if is_claude_running_in(path):
            log.info("[JA ATIVO]  %s", nome)
            ja_ativos.append(nome)
        else:
            log.info("[ABRINDO]   %s", nome)
            resultados.append(open_claude_terminal(path))

    # ── Monta mensagem ────────────────────────────────────────────────────────
    linhas = [f"<b>Claude Launcher — {config.SERVER_NAME} — {now}</b>\n"]

    for r in resultados:
        if r["remote_ctrl_ok"]:
            linhas.append(f"Terminal aberto + /remote-control iniciado")
        else:
            linhas.append(f"Terminal aberto (falha ao enviar /remote-control)")

    for nome in ja_ativos:
        linhas.append(f"Claude ja estava rodando")

    for nome in nao_existe:
        linhas.append(f"Pasta nao encontrada")

    rc_ok = sum(1 for r in resultados if r["remote_ctrl_ok"])
    linhas.append(
        f"\n<i>{len(config.PROJECTS)} projeto(s) | {len(resultados)} iniciado(s) | "
        f"{len(ja_ativos)} ja ativo(s) | {rc_ok}/{len(resultados)} /remote-control ok</i>"
    )

    mensagem = "\n".join(linhas)
    log.info("\n%s", mensagem)
    send_telegram(mensagem)
    log.info("=== Concluido ===")


if __name__ == "__main__":
    main()
