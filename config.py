# ============================================================
#  CONFIGURACAO COMUM — igual em todos os servidores
#  O que muda por servidor fica em projetos.txt (fora do git):
#  copie projetos.example.txt para projetos.txt e edite.
# ============================================================

import os
import shutil

_DIR = os.path.dirname(os.path.abspath(__file__))

# Telegram
TELEGRAM_BOT_TOKEN = "8264349986:AAF0GehIvyHOrynviX2AV-sFLkHPkGN3a_Q"
TELEGRAM_CHAT_ID   = "6251234699"

# Terminal a usar: "cmd" = Prompt classico | "wt" = Windows Terminal
TERMINAL = "cmd"

# Segundos de espera para o Claude inicializar antes de enviar /remote-control
CLAUDE_STARTUP_WAIT = 10

# Padrao de nome da sessao remote-control — aparece no Claude desktop/mobile
# Variaveis disponiveis: {server} = SERVER_NAME, {project} = nome da pasta
SESSION_NAME_PATTERN = "{server}-{project}"


# ── Executavel do Claude: detectado automaticamente ──────────────────────────
def _find_claude() -> str:
    home = os.path.expanduser("~")
    candidatos = [
        os.path.join(home, ".local", "bin", "claude.exe"),
        os.path.join(os.environ.get("APPDATA", ""), "npm", "claude.cmd"),
        shutil.which("claude") or "",
    ]
    for c in candidatos:
        if c and os.path.isfile(c):
            return c
    return "claude"  # ultimo recurso: depende do PATH

CLAUDE_CMD = _find_claude()


# ── Configuracao local do servidor: projetos.txt ─────────────────────────────
def _load_local():
    path = os.path.join(_DIR, "projetos.txt")
    server, projects = os.environ.get("COMPUTERNAME", "SERVIDOR"), []
    if not os.path.isfile(path):
        raise SystemExit(
            f"Arquivo {path} nao encontrado. "
            "Copie projetos.example.txt para projetos.txt e coloque as pastas."
        )
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.upper().startswith("SERVIDOR="):
                server = line.split("=", 1)[1].strip() or server
            else:
                projects.append(line.strip('"'))
    return server, projects

SERVER_NAME, PROJECTS = _load_local()
