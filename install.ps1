# Установка:  irm https://raw.githubusercontent.com/maks-gargamel/code-reviewer/main/install.ps1 | iex
# Параметры через переменные окружения (задать перед запуском):
#   $env:CR_VERSION      - версия (по умолчанию latest)
#   $env:CR_INSTALL_DIR  - папка установки
#   $env:CR_LOCAL_BINARY - путь к локальному exe вместо скачивания
#   $env:CR_UNINSTALL=1  - удалить

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

try {
    [Net.ServicePointManager]::SecurityProtocol = (
        [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    )
} catch {}

$Version     = if ($env:CR_VERSION)      { $env:CR_VERSION }      else { "latest" }
$InstallDir  = if ($env:CR_INSTALL_DIR)  { $env:CR_INSTALL_DIR }  else { "$env:LOCALAPPDATA\Programs\code-reviewer" }
$LocalBinary = if ($env:CR_LOCAL_BINARY) { $env:CR_LOCAL_BINARY } else { "" }
$Uninstall   = ($env:CR_UNINSTALL -match "^(?i:1|true|yes)$")

$Repo      = "maks-gargamel/code-reviewer"
$Asset     = "code-reviewer-windows-x86_64.exe"
$TargetExe = Join-Path $InstallDir "code-reviewer.exe"
$AliasCmd  = Join-Path $InstallDir "cr.cmd"

function Download-ReleaseFile {
    param(
        [Parameter(Mandatory = $true)][string]$Uri,
        [Parameter(Mandatory = $true)][string]$OutFile
    )

    $lastErr = $null
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        try {
            if (Test-Path $OutFile) { Remove-Item -Force $OutFile }
            Invoke-WebRequest -UseBasicParsing -Uri $Uri -OutFile $OutFile
            return
        } catch {
            $lastErr = $_
            if (Test-Path $OutFile) { Remove-Item -Force $OutFile -ErrorAction SilentlyContinue }
            if ($attempt -lt 3) {
                Start-Sleep -Seconds (2 * $attempt)
            }
        }
    }

    $curlCmd = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curlCmd) {
        if (Test-Path $OutFile) { Remove-Item -Force $OutFile }
        & $curlCmd.Source -fsSL --retry 3 --retry-delay 2 -o $OutFile $Uri
        if ($LASTEXITCODE -eq 0 -and (Test-Path $OutFile)) {
            return
        }
    }

    if (Test-Path $OutFile) { Remove-Item -Force $OutFile -ErrorAction SilentlyContinue }
    $msg = if ($lastErr) { $lastErr.Exception.Message } else { "неизвестная ошибка" }
    throw "Не удалось скачать $Uri ($msg). Проверьте релизы: https://github.com/$Repo/releases или установите локальный exe через `$env:CR_LOCAL_BINARY"
}

if ($Uninstall) {
    foreach ($file in @($TargetExe, $AliasCmd)) {
        if (Test-Path $file) {
            Remove-Item -Force $file
            Write-Host "Удалено: $file"
        }
    }
}
else {
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

    if ($LocalBinary -ne "") {
        if (-not (Test-Path $LocalBinary)) {
            throw "Файл не найден: $LocalBinary"
        }
        Copy-Item -Force $LocalBinary $TargetExe
    }
    else {
        if ($Version -eq "latest") {
            $BaseUrl = "https://github.com/$Repo/releases/latest/download/$Asset"
        } else {
            $BaseUrl = "https://github.com/$Repo/releases/download/$Version/$Asset"
        }

        $TempExe = Join-Path ([System.IO.Path]::GetTempPath()) $Asset
        $TempSum = "$TempExe.sha256"

        Write-Host "Скачивание $Asset ($Version)..."
        Download-ReleaseFile -Uri $BaseUrl -OutFile $TempExe

        try {
            Download-ReleaseFile -Uri "$BaseUrl.sha256" -OutFile $TempSum
            $Expected = ((Get-Content $TempSum -Raw).Trim().Split()[0]).ToLowerInvariant()
            $Actual   = (Get-FileHash -Path $TempExe -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($Expected -and ($Actual -ne $Expected)) {
                Remove-Item -Force $TempExe -ErrorAction SilentlyContinue
                throw "Не совпала контрольная сумма SHA-256!"
            }
        } catch {
            if ($_.Exception.Message -like "*SHA-256*") { throw }
        } finally {
            if (Test-Path $TempSum) { Remove-Item -Force $TempSum -ErrorAction SilentlyContinue }
        }

        Move-Item -Force $TempExe $TargetExe
    }

    Set-Content -Path $AliasCmd -Value "@echo off`r`n`"%~dp0code-reviewer.exe`" %*`r`n" -Encoding Ascii

    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $UserPath) { $UserPath = "" }
    $Parts = $UserPath -split ";" | Where-Object { $_ -ne "" }
    if ($Parts -notcontains $InstallDir) {
        $NewPath = ($Parts + $InstallDir) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
        $env:Path = "$env:Path;$InstallDir"
        Write-Host "Добавлено в пользовательский PATH: $InstallDir (перезапустите терминал при необходимости)"
    }

    Write-Host "Установлено: $TargetExe (и алиас $AliasCmd)"
    & $TargetExe --version

    try {
        & $TargetExe --install-completion | Out-Null
        Write-Host "Автодополнение команд для PowerShell настроено (перезапустите терминал при необходимости)."
    } catch {}
}
