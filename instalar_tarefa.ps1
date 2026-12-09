# ============================================================
#  Registra o Claude Launcher no Agendador de Tarefas do Windows
#  - roda ao fazer logon do usuario atual (apos 1 min)
#  - repete a cada 5 min: reabre qualquer sessao que tenha fechado
#  Uso: powershell -ExecutionPolicy Bypass -File instalar_tarefa.ps1
# ============================================================

$TaskName = "Claude Launcher"
$Dir      = Split-Path -Parent $MyInvocation.MyCommand.Path
$Script   = Join-Path $Dir "launcher.py"

# pythonw = sem janela de console para o proprio launcher
$Pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $Pythonw -or $Pythonw -like "*WindowsApps*") {
    $py = (Get-Command python.exe -ErrorAction Stop).Source
    $Pythonw = Join-Path (Split-Path $py) "pythonw.exe"
}
if (-not (Test-Path $Pythonw)) { throw "pythonw.exe nao encontrado" }

$User = "$env:USERDOMAIN\$env:USERNAME"

$Action = New-ScheduledTaskAction -Execute $Pythonw -Argument "`"$Script`"" -WorkingDirectory $Dir

$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $User
$Trigger.Delay = "PT1M"
$Trigger.Repetition = (New-ScheduledTaskTrigger -Once -At (Get-Date) `
    -RepetitionInterval (New-TimeSpan -Minutes 5)).Repetition

# Interactive: precisa da sessao do usuario logado para abrir os terminais
$Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited

$Settings = New-ScheduledTaskSettingsSet `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger `
    -Principal $Principal -Settings $Settings -Force | Out-Null

Write-Host "Tarefa '$TaskName' registrada para $User usando $Pythonw"
