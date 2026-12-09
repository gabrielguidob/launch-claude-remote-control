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
import tempfile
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
# Grava em logs/launcher.log (rotativo, necessario quando roda via pythonw /
# Agendador, sem console) e tambem no console quando houver um.
from logging.handlers import RotatingFileHandler

_LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
_handlers = []
try:
    os.makedirs(_LOG_DIR, exist_ok=True)
    _handlers.append(RotatingFileHandler(
        os.path.join(_LOG_DIR, "launcher.log"),
        maxBytes=2_000_000, backupCount=3, encoding="utf-8",
    ))
except OSError:
    pass  # sem permissao de escrita — continua so com console
if sys.stderr is not None:
    # Console cp1252 nao suporta emojis da mensagem: substitui em vez de quebrar
    try:
        sys.stderr.reconfigure(errors="replace")
    except Exception:
        pass
    _handlers.append(logging.StreamHandler())

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s  %(levelname)s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=_handlers,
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

def send_text_to_console(hwnd: int, pid: int, text: str) -> bool:
    """
    Injeta texto no buffer de input do console via WriteConsoleInput.
    Recebe o PID diretamente para evitar erros de GetWindowThreadProcessId.
    """
    kernel32 = ctypes.windll.kernel32
    user32   = ctypes.windll.user32

    log.debug("send_text_to_console: hwnd=%s pid=%s texto=%r", hwnd, pid, text)

    # Traz a janela para frente para que o processo esteja ativo lendo input
    fg_ok = user32.SetForegroundWindow(hwnd)
    log.debug("SetForegroundWindow(%s) => %s (err=%s)", hwnd, fg_ok, kernel32.GetLastError())
    time.sleep(0.5)

    # Desconecta do console atual para poder anexar ao console alvo
    free_ok = kernel32.FreeConsole()
    log.debug("FreeConsole => %s", free_ok)

    success = False
    try:
        attach_ok = kernel32.AttachConsole(ctypes.wintypes.DWORD(pid))
        log.debug("AttachConsole(%s) => %s (err=%s)", pid, attach_ok, kernel32.GetLastError())
        if not attach_ok:
            log.warning("AttachConsole(%s) falhou (err=%s)", pid, kernel32.GetLastError())
            return False

        handle = kernel32.CreateFileW(
            "CONIN$", GENERIC_READ_WRITE, FILE_SHARE_READWRITE,
            None, OPEN_EXISTING, 0, None,
        )
        log.debug("CreateFileW CONIN$ => handle=%s (err=%s)", handle, kernel32.GetLastError())
        if handle == ctypes.wintypes.HANDLE(-1).value:
            log.warning("CreateFileW CONIN$ falhou (err=%s)", kernel32.GetLastError())
            return False

        try:
            flush_ok = kernel32.FlushConsoleInputBuffer(handle)
            log.debug("FlushConsoleInputBuffer => %s", flush_ok)
            time.sleep(0.2)

            written = ctypes.wintypes.DWORD(0)
            for char in text + "\r":
                vk = user32.VkKeyScanW(ord(char)) & 0xFF
                sc = user32.MapVirtualKeyW(vk, 0) & 0xFF
                log.debug("  char=%r vk=0x%02X sc=0x%02X", char, vk, sc)

                for key_down in (True, False):
                    rec = _INPUT_RECORD()
                    rec.EventType                 = KEY_EVENT
                    rec.KeyEvent.bKeyDown         = 1 if key_down else 0
                    rec.KeyEvent.wRepeatCount     = 1
                    rec.KeyEvent.wVirtualKeyCode  = vk
                    rec.KeyEvent.wVirtualScanCode = sc
                    rec.KeyEvent.UnicodeChar      = char
                    rec.KeyEvent.dwControlKeyState = 0

                    w_ok = kernel32.WriteConsoleInputW(
                        handle,
                        ctypes.byref(rec),
                        1,
                        ctypes.byref(written),
                    )
                    if not w_ok:
                        log.warning("WriteConsoleInputW falhou char=%r err=%s", char, kernel32.GetLastError())
                    time.sleep(0.05)

            success = True
            log.debug("Injecao de %r concluida com sucesso", text)
        finally:
            kernel32.CloseHandle(handle)

    except Exception as exc:
        log.error("Erro em send_text_to_console: %s", exc)
    finally:
        kernel32.FreeConsole()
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


def _find_window_by_pid(pid: int) -> int:
    found = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
            if wpid == pid:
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


def wait_for_window_by_pid(pid: int, timeout: int = 60) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = _find_window_by_pid(pid)
        if hwnd:
            log.debug("Janela encontrada por PID=%s hwnd=%s titulo=%r", pid, hwnd, win32gui.GetWindowText(hwnd))
            return hwnd
        time.sleep(0.5)
    return 0


# ── Abertura de terminal + envio de /remote-control ──────────────────────────

def open_claude_terminal(path: str) -> dict:
    """
    Abre novo CMD com Claude usando CREATE_NEW_CONSOLE para capturar o PID
    real do processo, evitando problemas com GetWindowThreadProcessId.
    """
    nome      = os.path.basename(path.rstrip("\\/"))
    win_title = _window_title(nome)
    claude    = config.CLAUDE_CMD

    if config.TERMINAL == "wt":
        cmd = f'wt new-tab --startingDirectory "{path}" cmd /k "{claude}"'
        log.info("Abrindo WinTerminal: %s", cmd)
        subprocess.Popen(cmd, shell=True)
        return {"nome": nome, "terminal_ok": True, "remote_ctrl_ok": False, "hwnd": 0}

    # Escreve bat temporario para evitar problemas com aspas aninhadas no cmd /k
    bat_content = (
        f'@echo off\r\n'
        f'title {win_title}\r\n'
        f'cd /d "{path}"\r\n'
        f'"{claude}" --dangerously-skip-permissions\r\n'
    )
    bat_fd, bat_path = tempfile.mkstemp(suffix=".bat")
    with os.fdopen(bat_fd, "w", encoding="utf-8-sig") as f:
        f.write(bat_content)
    log.info("Bat temporario: %s", bat_path)

    CREATE_NEW_CONSOLE = 0x00000010
    log.info("Abrindo terminal para '%s'", nome)
    proc = subprocess.Popen(
        ["cmd", "/k", bat_path],
        creationflags=CREATE_NEW_CONSOLE,
    )
    pid = proc.pid
    log.info("CMD aberto com PID=%s", pid)

    hwnd = wait_for_window_by_pid(pid, timeout=60)
    if not hwnd:
        log.warning("Janela do PID=%s nao apareceu no tempo limite", pid)
        return {"nome": nome, "terminal_ok": True, "remote_ctrl_ok": False, "hwnd": 0}

    log.info(
        "Janela encontrada (hwnd=%s, pid=%s). Aguardando %ds para Claude inicializar...",
        hwnd, pid, config.CLAUDE_STARTUP_WAIT,
    )
    time.sleep(config.CLAUDE_STARTUP_WAIT)

    session_name = config.SESSION_NAME_PATTERN.format(
        server=config.SERVER_NAME, project=nome
    )
    send_text_to_console(hwnd, pid, f"/rename {session_name}")
    time.sleep(3)

    rc_ok = send_text_to_console(hwnd, pid, "/remote-control")
    if rc_ok:
        log.info("Sessao '%s' exposta via /remote-control", session_name)
    else:
        log.warning("Falha ao injetar /remote-control para '%s'", nome)

    try:
        os.remove(bat_path)
    except OSError:
        pass

    return {"nome": nome, "terminal_ok": True, "remote_ctrl_ok": rc_ok, "hwnd": hwnd}


SW_MINIMIZE = 6

def minimize_windows(hwnds: list) -> None:
    for hwnd in hwnds:
        try:
            if hwnd and win32gui.IsWindow(hwnd):
                win32gui.ShowWindow(hwnd, SW_MINIMIZE)
        except Exception as exc:
            log.warning("Falha ao minimizar janela %s: %s", hwnd, exc)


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

    # Minimiza os terminais abertos nesta execucao
    minimize_windows([r["hwnd"] for r in resultados])

    # ── Monta mensagem ────────────────────────────────────────────────────────
    linhas = [f"<b>Claude Launcher — {config.SERVER_NAME} — {now}</b>\n"]

    for r in resultados:
        if r["remote_ctrl_ok"]:
            linhas.append(f"✅ <b>{r['nome']}</b> — terminal aberto + /remote-control iniciado")
        else:
            linhas.append(f"⚠️ <b>{r['nome']}</b> — terminal aberto (falha ao enviar /remote-control)")

    for nome in ja_ativos:
        linhas.append(f"🔵 <b>{nome}</b> — Claude ja estava rodando")

    for nome in nao_existe:
        linhas.append(f"❌ <b>{nome}</b> — pasta nao encontrada")

    rc_ok = sum(1 for r in resultados if r["remote_ctrl_ok"])
    linhas.append(
        f"\n<i>{len(config.PROJECTS)} projeto(s) | {len(resultados)} iniciado(s) | "
        f"{len(ja_ativos)} ja ativo(s) | {rc_ok}/{len(resultados)} /remote-control ok</i>"
    )

    mensagem = "\n".join(linhas)
    log.info("\n%s", mensagem)
    # O Agendador roda o launcher a cada poucos minutos: so notifica
    # quando algo foi (re)aberto ou ha pasta faltando, para nao gerar spam.
    if resultados or nao_existe:
        send_telegram(mensagem)
    else:
        log.info("Todas as sessoes ja ativas — Telegram nao enviado")
    log.info("=== Concluido ===")


if __name__ == "__main__":
    main()
