# ============================================================
#  CONFIGURACAO — edite apenas este arquivo em cada servidor
# ============================================================

SERVER_NAME = "SALUD"

# Pastas que devem ter o Claude rodando
PROJECTS = [
    r"C:\Users\Salud\Desktop\automacoes-rpa\automacao",
    r"C:\Users\Salud\Desktop\LancamentoNFS",
]

# Telegram
TELEGRAM_BOT_TOKEN = "8264349986:AAF0GehIvyHOrynviX2AV-sFLkHPkGN3a_Q"
TELEGRAM_CHAT_ID   = "8264349986"

# Terminal a usar: "cmd" = Prompt classico | "wt" = Windows Terminal
TERMINAL = "cmd"

# Caminho completo do executavel do Claude (evita problema de PATH no CMD aberto)
# Para descobrir: abra um CMD e rode: where claude
CLAUDE_CMD = r"C:\Users\Salud\AppData\Roaming\npm\claude.cmd"

# Segundos de espera para o Claude inicializar antes de enviar /remote-control
CLAUDE_STARTUP_WAIT = 10

# Padrao de nome da sessao remote-control — aparece no Claude desktop/mobile
# Variaveis disponiveis: {server} = SERVER_NAME, {project} = nome da pasta
SESSION_NAME_PATTERN = "{server}-{project}"
