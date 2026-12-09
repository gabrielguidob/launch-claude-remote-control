# Handoff — Claude Launcher em um novo servidor

Objetivo: o servidor deve **sempre** manter abertas as sessões do Claude Code dos
projetos listados, expostas via `/remote-control`, inclusive depois de reiniciar.

Como funciona:

1. O Windows faz login automático no usuário (Autologon).
2. O Agendador de Tarefas roda `launcher.py` 1 min após o login e repete **a cada 5 min**.
3. Para cada pasta do `projetos.txt`, o launcher verifica se já há Claude rodando ali.
   Se não houver, abre um CMD, inicia o Claude, envia `/rename <SERVIDOR>-<projeto>`
   e `/remote-control`, e minimiza a janela.
4. O Telegram recebe uma mensagem **só quando** alguma sessão foi (re)aberta ou falta
   alguma pasta, com o nome de cada projeto e o status.
5. O log fica em `logs\launcher.log`.

---

## Pré-requisitos

- Windows com o usuário que vai rodar as sessões.
- **Python 3.10+** instalado pelo instalador do python.org (marque *Add to PATH*).
  Não use o Python da Microsoft Store.
- **Claude Code** instalado e **já logado** nesse usuário (abra `claude` uma vez e faça o login).
- Pastas dos projetos já presentes no servidor.

## Passo a passo

### 1. Copiar o projeto

Servidor novo: clone na Área de Trabalho do usuário.

```bat
cd %USERPROFILE%\Desktop
git clone https://github.com/gabrielguidob/launch-claude-remote-control.git
```

Servidor que **já tem a versão antiga**: o `config.py` local, que ficava fora do git,
bloqueia o `git pull`. Anote as pastas e o `SERVER_NAME` dele (vão para o `projetos.txt`
no passo 3) e depois rode:

```bat
cd %USERPROFILE%\Desktop\launch-claude-remote-control
ren config.py config.antigo.py
git pull
```

Depois de configurar o `projetos.txt` e testar, pode apagar o `config.antigo.py`.

### 2. Instalar dependências

Abra o CMD na pasta e rode:

```bat
python -m pip install -r requirements.txt
```

### 3. Criar o `projetos.txt` (único arquivo que muda por servidor)

O `config.py` é igual em todos os servidores: não edite. O caminho do Claude é detectado
sozinho. Copie `projetos.example.txt` para `projetos.txt` e edite:

```
SERVIDOR=SALUD
C:\Users\Salud\Desktop\automacoes-rpa\automacao
C:\Users\Salud\Desktop\LancamentoNFS
```

- **`SERVIDOR=`** — nome curto do servidor. Vira o prefixo das sessões (`SALUD-LancamentoNFS`)
  e o título do Telegram. Se omitir, usa o nome do computador.
- **Demais linhas** — caminho completo de cada pasta de projeto, uma por linha. Linhas com `#` são comentários.

O `projetos.txt` fica fora do git, então um `git pull` nunca sobrescreve os caminhos do servidor.

Ajustes opcionais no `config.py` (valem para todos os servidores): `CLAUDE_STARTUP_WAIT`
(aumente para 15–20 se o `/remote-control` falhar em servidor lento) e o Telegram.

### 4. Testar manualmente

```bat
python launcher.py
```

Esperado:

- abre um CMD por projeto;
- cada um recebe `/rename` e `/remote-control`;
- as janelas são minimizadas no fim;
- chega a mensagem no Telegram;
- as sessões aparecem no Claude (desktop/mobile) como `SERVIDOR-projeto`.

Rode de novo: o log deve mostrar `[JA ATIVO]` em todos, sem abrir duplicatas.

### 5. Registrar a tarefa automática

No PowerShell, **logado como o usuário que vai rodar as sessões**:

```powershell
powershell -ExecutionPolicy Bypass -File .\instalar_tarefa.ps1
```

Isso cria a tarefa **"Claude Launcher"**: dispara no logon com atraso de 1 min e repete a
cada 5 min, sem janela própria (`pythonw`). Pode rodar o script de novo a qualquer momento:
ele sobrescreve a tarefa.

Para testar sem reiniciar:

```powershell
Start-ScheduledTask -TaskName "Claude Launcher"
Get-Content .\logs\launcher.log -Tail 20
```

### 6. Ativar o login automático (obrigatório para sobreviver a reinício)

Sem isso, depois de um reinício ninguém está logado e os terminais não abrem.

1. Baixe o **Autologon** da Sysinternals (Microsoft): https://learn.microsoft.com/sysinternals/downloads/autologon
2. Execute `Autologon64.exe` como administrador.
3. Informe usuário, domínio (nome do computador, ex: `ROBO01`) e senha, e clique em **Enable**.
   A senha fica criptografada (segredo LSA), não em texto puro no registro.
4. Reinicie o servidor e confira se, em ~2 min, chega a mensagem no Telegram.

### 7. Cuidados no dia a dia

- **Acesso por RDP:** ao terminar, **feche a janela do RDP ("Desconectar")**, não use
  "Sair". Sair encerra a sessão e fecha todos os terminais. Se isso acontecer, o
  Autologon só volta no próximo reinício.
- Se fechar uma janela do Claude sem querer, ela volta sozinha em até 5 min.
- Para adicionar ou remover projetos, edite o `projetos.txt`. Não precisa
  reinstalar a tarefa.
- Para desativar:

  ```powershell
  Unregister-ScheduledTask -TaskName "Claude Launcher" -Confirm:$false
  ```

## Problemas comuns

| Sintoma | Causa / solução |
|---|---|
| Telegram diz "falha ao enviar /remote-control" | O Claude demorou para abrir: aumente `CLAUDE_STARTUP_WAIT`. Ou o Claude não está logado: rode `claude` manualmente e faça o login. |
| CMD abre e fecha / "não é reconhecido" | Claude não encontrado: confira com `where claude` e se ele está em `%USERPROFILE%\\.local\\bin` ou `%APPDATA%\\npm`. |
| Nada acontece após reiniciar | Autologon não ativo, ou a tarefa não existe (`Get-ScheduledTask "Claude Launcher"`). |
| `projetos.txt nao encontrado` no log | Crie o arquivo a partir do `projetos.example.txt`. |
| Tarefa com resultado diferente de 0 | Veja `logs\launcher.log`. `267009` significa que ainda está rodando, o que é normal. |
| "pythonw.exe nao encontrado" no `instalar_tarefa.ps1` | Python da Microsoft Store: instale pelo python.org. |
| Abre sessão duplicada | O processo do Claude roda em outra pasta (cwd). Confira se o caminho no `projetos.txt` é exatamente a pasta do projeto. |
