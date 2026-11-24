<#
deploy/instalar_agente.ps1 — Deja a Jarvis arrancando solo en el PC (una sola vez).

Ejecútelo en PowerShell COMO ADMINISTRADOR, desde la carpeta del repo:
    powershell -ExecutionPolicy Bypass -File deploy\instalar_agente.ps1

Qué hace:
  1. Instala en su venv lo que necesita el agente (websockets, pypdf, docx2pdf).
  2. Revisa el .env del PC (JARVIS_ROL=agente, JARVIS_SERVIDOR, AGENTE_TOKEN).
  3. Quita tareas viejas que arrancaban el backend local (para que Telegram no quede duplicado).
  4. Crea la tarea «Jarvis Agente»: al iniciar sesión, oculta, con permisos de administrador (para el
     filtro) y se reinicia sola si falla. Las apps se siguen abriendo como usuario normal.
  5. Pone la app de Jarvis (instalada desde Chrome) en el Inicio de Windows.
#>
$ErrorActionPreference = "Stop"
$Repo = (Resolve-Path "$PSScriptRoot\..").Path
$Venv = Join-Path $Repo "venv"
$PythonW = Join-Path $Venv "Scripts\pythonw.exe"
$Pip = Join-Path $Venv "Scripts\pip.exe"
$EnvFile = Join-Path $Repo ".env"

function Paso($t) { Write-Host "`n════ $t ════" -ForegroundColor Cyan }

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw "Abra PowerShell como ADMINISTRADOR y vuelva a ejecutar el script." }
if (-not (Test-Path $PythonW)) { throw "No encontré $PythonW. ¿El venv está en la carpeta del repo?" }

Paso "1/5 Dependencias del agente"
& $Pip install -q websockets pypdf docx2pdf

Paso "2/5 .env del PC"
$envTexto = if (Test-Path $EnvFile) { Get-Content $EnvFile -Raw } else { "" }
function Poner($clave, $valor) {
    if ($script:envTexto -match "(?m)^$clave=") {
        $script:envTexto = [regex]::Replace($script:envTexto, "(?m)^$clave=.*$", "$clave=$valor")
    } else { $script:envTexto = $script:envTexto.TrimEnd() + "`r`n$clave=$valor`r`n" }
}
Poner "JARVIS_ROL" "agente"
if ($envTexto -notmatch "(?m)^JARVIS_SERVIDOR=") { Poner "JARVIS_SERVIDOR" "wss://jarvis-erick.duckdns.org/api/agente" }
if ($envTexto -notmatch "(?m)^AGENTE_TOKEN=.+") {
    $tk = Read-Host "Pegue el AGENTE_TOKEN que mostró el servidor"
    Poner "AGENTE_TOKEN" $tk.Trim()
}
Set-Content -Path $EnvFile -Value $envTexto -Encoding UTF8 -NoNewline
Write-Host "  .env listo (JARVIS_ROL=agente)."

Paso "3/5 Tareas viejas del backend local"
Get-ScheduledTask | Where-Object { $_.TaskName -match "Jarvis" -and $_.TaskName -ne "Jarvis Agente" } | ForEach-Object {
    Write-Host "  Quitando tarea vieja: $($_.TaskName)"
    Unregister-ScheduledTask -TaskName $_.TaskName -Confirm:$false
}
$inicio = [Environment]::GetFolderPath("Startup")
Get-ChildItem $inicio -Filter "*jarvis*backend*" -ErrorAction SilentlyContinue | Remove-Item -Force

Paso "4/5 Tarea «Jarvis Agente»"
$accion = New-ScheduledTaskAction -Execute $PythonW -Argument "-m backend.agente" -WorkingDirectory $Repo
$disparador = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$disparador.Delay = "PT20S"                                  # deja que arranque la red primero
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Highest
$ajustes = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Days 0) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "Jarvis Agente" -Action $accion -Trigger $disparador -Principal $principal `
    -Settings $ajustes -Description "Agente de Jarvis: conecta el PC con el servidor" -Force | Out-Null
Start-ScheduledTask -TaskName "Jarvis Agente"
Write-Host "  Tarea creada e iniciada. Registro: backend\data\agente.log"

Paso "5/5 App de Jarvis al iniciar Windows"
$apps = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Aplicaciones de Chrome"
$acceso = Get-ChildItem $apps -Filter "Jarvis*.lnk" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($acceso) {
    Copy-Item $acceso.FullName (Join-Path $inicio $acceso.Name) -Force
    Write-Host "  La app «$($acceso.BaseName)» abrirá al iniciar sesión."
} else {
    Write-Host "  Aún no encuentro la app instalada. Instálela desde Chrome (https://jarvis-erick.duckdns.org →"
    Write-Host "  menú ⋮ → «Instalar Jarvis») y vuelva a ejecutar este script." -ForegroundColor Yellow
}

Start-Sleep 8
$log = Join-Path $Repo "backend\data\agente.log"
if (Test-Path $log) { Write-Host "`nÚltimas líneas del agente:"; Get-Content $log -Tail 5 }
Write-Host "`n✅ Listo. Compruebe en https://jarvis-erick.duckdns.org/api/salud que diga ""pc"": true" -ForegroundColor Green
