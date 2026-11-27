<#
  QR Opener - installer / updater / uninstaller
  Dipanggil oleh install.bat, update.bat, dan uninstall.bat (tidak perlu dijalankan langsung).
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Install", "Update", "Uninstall")]
    [string]$Action,
    [string]$SourceDir = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$AppName    = "QR Opener"
$InstallDir = Join-Path $env:LOCALAPPDATA "QR Opener"
$ExeName    = "QR Opener.exe"
$PyName     = "qr_screenshot_opener.pyw"
$IconName   = "qr_icon_lucu.ico"
$Packages   = @("opencv-python", "pillow", "rapidocr", "onnxruntime", "zxing-cpp",
                "websocket-client", "2captcha-python", "pystray")
$SupportFiles = @("update.bat", "uninstall.bat", "qro_setup.ps1", $IconName)
$PinnedLnk  = Join-Path $env:APPDATA "Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar\QR Opener.lnk"
$PinKey     = 'HKCU\Software\Classes\*\shell\QROpenerPin'
if (-not $SourceDir) { $SourceDir = $PSScriptRoot }

function Say([string]$msg, [string]$color = "Cyan") { Write-Host $msg -ForegroundColor $color }

function Get-FirstExisting([string[]]$paths) {
    foreach ($p in $paths) { if ($p -and (Test-Path -LiteralPath $p)) { return $p } }
    return $null
}

# ---------------------------------------------------------------- proses & Python
function Stop-App {
    Get-Process -Name "QR Opener" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*qr_screenshot_opener*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 800
}

function Find-Python {
    $cands = @()
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        try {
            $exe = & py -3 -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1
            if ($exe) { $cands += $exe.Trim() }
        } catch { }
    }
    $c = Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) { $cands += $c.Source }
    foreach ($py in $cands) {
        if (-not (Test-Path -LiteralPath $py)) { continue }
        try {
            $v = & $py -c "import sys; print(sys.version_info[0])" 2>$null | Select-Object -First 1
            if ("$v".Trim() -ne "3") { continue }
        } catch { continue }
        $pyw = Join-Path (Split-Path $py) "pythonw.exe"
        if (Test-Path -LiteralPath $pyw) { return @{ Py = $py; PyW = $pyw } }
    }
    return $null
}

function Install-Packages([string]$py) {
    Say "Memasang / memperbarui library Python (butuh internet, bisa beberapa menit)..."
    & $py -m pip install --upgrade pip --disable-pip-version-check
    & $py -m pip install --upgrade @Packages --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw "Pemasangan library Python gagal. Cek koneksi internet lalu coba lagi." }
}

# ---------------------------------------------------------------- file & backup
function Backup-Current {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $dest  = Join-Path $InstallDir "backup\$stamp"
    foreach ($f in @($ExeName, $PyName)) {
        $p = Join-Path $InstallDir $f
        if (Test-Path -LiteralPath $p) {
            New-Item -ItemType Directory -Force -Path $dest | Out-Null
            Copy-Item -LiteralPath $p -Destination $dest -Force
        }
    }
    $root = Join-Path $InstallDir "backup"
    if (Test-Path -LiteralPath $root) {
        Get-ChildItem -LiteralPath $root -Directory | Sort-Object Name -Descending | Select-Object -Skip 5 |
            ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

# ---------------------------------------------------------------- shortcut & taskbar
function New-Lnk([string]$path, [string]$target, [string]$arguments, [string]$workDir, [string]$icon, [string]$desc) {
    $ws = New-Object -ComObject WScript.Shell
    $l = $ws.CreateShortcut($path)
    $l.TargetPath = $target
    if ($arguments) { $l.Arguments = $arguments }
    $l.WorkingDirectory = $workDir
    if ($icon) { $l.IconLocation = $icon }
    $l.Description = $desc
    $l.Save()
}

function Get-LaunchSpec {
    $modeFile = Join-Path $InstallDir "mode.txt"
    $mode = if (Test-Path -LiteralPath $modeFile) { (Get-Content -LiteralPath $modeFile | Select-Object -First 1).Trim() } else { "exe" }
    if ($mode -eq "exe") {
        return @{ Target = (Join-Path $InstallDir $ExeName); Args = "" }
    }
    $pyinfo = Find-Python
    if (-not $pyinfo) { throw "Python 3 tidak ditemukan untuk membuat shortcut." }
    return @{ Target = $pyinfo.PyW; Args = ('"' + (Join-Path $InstallDir $PyName) + '"') }
}

function Update-Shortcuts {
    $spec = Get-LaunchSpec
    $icon = Join-Path $InstallDir $IconName
    $iconLoc = if (Test-Path -LiteralPath $icon) { $icon } else { "" }
    $desktop  = [Environment]::GetFolderPath("Desktop")
    $programs = Join-Path ([Environment]::GetFolderPath("Programs")) $AppName
    New-Item -ItemType Directory -Force -Path $programs | Out-Null

    # shortcut utama di folder program (juga dipakai untuk disematkan ke taskbar)
    New-Lnk (Join-Path $InstallDir "$AppName.lnk") $spec.Target $spec.Args $InstallDir $iconLoc $AppName
    New-Lnk (Join-Path $desktop "$AppName.lnk")    $spec.Target $spec.Args $InstallDir $iconLoc $AppName
    New-Lnk (Join-Path $programs "$AppName.lnk")   $spec.Target $spec.Args $InstallDir $iconLoc $AppName
    # menu update, folder, dan hapus di Start Menu
    New-Lnk (Join-Path $programs "Update $AppName.lnk") (Join-Path $InstallDir "update.bat") "" $InstallDir $iconLoc "Perbarui $AppName"
    New-Lnk (Join-Path $programs "Folder $AppName.lnk") (Join-Path $env:WINDIR "explorer.exe") ('"' + $InstallDir + '"') $InstallDir $iconLoc "Buka folder program"
    New-Lnk (Join-Path $programs "Hapus $AppName.lnk")  (Join-Path $InstallDir "uninstall.bat") "" $InstallDir $iconLoc "Hapus $AppName"
}

function Pin-ToTaskbar {
    if (Test-Path -LiteralPath $PinnedLnk) { return $true }
    try {
        & reg.exe add $PinKey /v ExplorerCommandHandler /t REG_SZ /d "{90AA3A4E-1CBA-4233-B8BB-535773D48449}" /f | Out-Null
        $shell = New-Object -ComObject Shell.Application
        $item = $shell.Namespace($InstallDir).ParseName("$AppName.lnk")
        if ($item) { $item.InvokeVerb("QROpenerPin") }
        Start-Sleep -Seconds 2
    } catch {
    } finally {
        & reg.exe delete $PinKey /f 2>$null | Out-Null
    }
    return (Test-Path -LiteralPath $PinnedLnk)
}

# ---------------------------------------------------------------- INSTALL
function Do-Install {
    Say "== Instalasi $AppName ==" "Green"
    $exeSrc = Get-FirstExisting @((Join-Path $SourceDir $ExeName), (Join-Path $SourceDir "dist\$ExeName"))
    $pySrc  = Get-FirstExisting @((Join-Path $SourceDir $PyName))
    if ($exeSrc)    { $mode = "exe" }
    elseif ($pySrc) { $mode = "py" }
    else { throw "Tidak ada '$ExeName' maupun '$PyName' di folder ini. Letakkan salah satunya di sebelah install.bat." }
    Say "Mode: $mode"

    $python = $null
    if ($mode -eq "py") {
        $python = Find-Python
        if (-not $python) { throw "Python 3 tidak ditemukan. Pasang dari python.org (centang 'Add Python to PATH') atau pakai paket EXE." }
    }

    Say "Menutup program yang sedang berjalan..."
    Stop-App

    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    Backup-Current

    $srcFull = (Resolve-Path -LiteralPath $SourceDir).Path.TrimEnd('\')
    if ($srcFull -ine $InstallDir.TrimEnd('\')) {
        Say "Menyalin file ke $InstallDir ..."
        if ($mode -eq "exe") { Copy-Item -LiteralPath $exeSrc -Destination (Join-Path $InstallDir $ExeName) -Force }
        else                 { Copy-Item -LiteralPath $pySrc  -Destination (Join-Path $InstallDir $PyName) -Force }
        foreach ($f in $SupportFiles) {
            $p = Join-Path $SourceDir $f
            if (Test-Path -LiteralPath $p) { Copy-Item -LiteralPath $p -Destination (Join-Path $InstallDir $f) -Force }
            else { Say "  (file $f tidak ada, dilewati)" "Yellow" }
        }
    }
    Set-Content -LiteralPath (Join-Path $InstallDir "mode.txt") -Value $mode -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $InstallDir "version.txt") -Value (Get-Date -Format "yyyy-MM-dd HH:mm") -Encoding ASCII
    if ($mode -eq "py") { Install-Packages $python.Py }

    Say "Membuat shortcut..."
    Update-Shortcuts
    $desktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "$AppName.lnk"
    if (Test-Path -LiteralPath $desktopLnk) { Say "[OK] Shortcut di Desktop" "Green" } else { Say "[!] Shortcut Desktop gagal dibuat" "Yellow" }
    Say "[OK] Start Menu > $AppName : QR Opener, Update, Folder, Hapus" "Green"

    Say "Menyematkan ke taskbar..."
    if (Pin-ToTaskbar) {
        Say "[OK] Tersemat di taskbar" "Green"
    } else {
        Say "[!] Windows menolak menyematkan otomatis. Lakukan manual (sekali saja):" "Yellow"
        Say "    klik kanan ikon 'QR Opener' di Desktop > (Tampilkan opsi lainnya) > Sematkan ke taskbar" "Yellow"
    }

    Say ""
    Say "Instalasi selesai. Folder program: $InstallDir" "Green"
    Say "Untuk update: Start Menu > $AppName > Update $AppName (atau tombol Update di panel opsi aplikasi)."
    $ans = Read-Host "Jalankan $AppName sekarang? (Y/n)"
    if ($ans -notmatch '^[nN]') { Start-Process -FilePath (Join-Path $InstallDir "$AppName.lnk") }
}

# ---------------------------------------------------------------- UPDATE
function Resolve-Stage([string]$source, [string]$mainName) {
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("qro_update_" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $root = $null
    if ($source -match '^https?://') {
        $zip = Join-Path $tmp "update.zip"
        Say "Mengunduh update..."
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $source -OutFile $zip -UseBasicParsing
        $root = Join-Path $tmp "x"
        Expand-Archive -LiteralPath $zip -DestinationPath $root -Force
    } elseif ((Test-Path -LiteralPath $source -PathType Leaf) -and ($source -like "*.zip")) {
        $root = Join-Path $tmp "x"
        Expand-Archive -LiteralPath $source -DestinationPath $root -Force
    } elseif (Test-Path -LiteralPath $source -PathType Container) {
        $root = $source
    } else {
        throw "Sumber update tidak ditemukan: $source"
    }
    $found = Get-ChildItem -LiteralPath $root -Recurse -Filter $mainName -File -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $found) { throw "File '$mainName' tidak ada di sumber update." }
    return $found.DirectoryName
}

function Do-Update {
    Say "== Update $AppName ==" "Green"
    if (-not (Test-Path -LiteralPath $InstallDir)) { throw "$AppName belum terpasang. Jalankan install.bat dulu." }
    $modeFile = Join-Path $InstallDir "mode.txt"
    $mode = if (Test-Path -LiteralPath $modeFile) { (Get-Content -LiteralPath $modeFile | Select-Object -First 1).Trim() } else { "exe" }
    $mainName = if ($mode -eq "exe") { $ExeName } else { $PyName }

    $srcFile = Join-Path $InstallDir "update_source.txt"
    $source = ""
    if (Test-Path -LiteralPath $srcFile) { $source = ((Get-Content -LiteralPath $srcFile | Select-Object -First 1) + "").Trim().Trim('"') }
    if (-not $source) {
        Say "Sumber update belum diatur. Isi dengan SALAH SATU:"
        Say "  - folder berisi versi terbaru (mis. D:\QROpener atau \\server\share\QROpener)"
        Say "  - link .zip berisi versi terbaru (https://...)"
        $source = (Read-Host "Sumber update").Trim().Trim('"')
        if (-not $source) { throw "Sumber update kosong, dibatalkan." }
        Set-Content -LiteralPath $srcFile -Value $source -Encoding UTF8
        Say "Disimpan di $srcFile (hapus file itu bila ingin mengganti sumber)." "DarkGray"
    }
    Say "Sumber: $source"

    $stage = Resolve-Stage $source $mainName
    $newMain = Join-Path $stage $mainName
    $curMain = Join-Path $InstallDir $mainName
    $same = (Test-Path -LiteralPath $curMain) -and ((Get-FileHash -LiteralPath $newMain).Hash -eq (Get-FileHash -LiteralPath $curMain).Hash)
    if ($same) {
        Say "Program sudah versi terbaru. Tidak ada yang diubah." "Green"
        return
    }

    Say "Menutup program yang sedang berjalan..."
    Stop-App
    Backup-Current
    Copy-Item -LiteralPath $newMain -Destination $curMain -Force
    $iconNew = Join-Path $stage $IconName
    if (Test-Path -LiteralPath $iconNew) { Copy-Item -LiteralPath $iconNew -Destination (Join-Path $InstallDir $IconName) -Force }
    if ($mode -eq "py") {
        $python = Find-Python
        if ($python) { Install-Packages $python.Py } else { Say "[!] Python tidak ditemukan, library tidak diperbarui." "Yellow" }
    }
    Set-Content -LiteralPath (Join-Path $InstallDir "version.txt") -Value (Get-Date -Format "yyyy-MM-dd HH:mm") -Encoding ASCII
    Update-Shortcuts

    # file pendukung (update.bat dll) diperbarui paling akhir; kegagalan tidak fatal
    foreach ($f in @("update.bat", "uninstall.bat", "qro_setup.ps1")) {
        $p = Join-Path $stage $f
        if (Test-Path -LiteralPath $p) {
            try { Copy-Item -LiteralPath $p -Destination (Join-Path $InstallDir $f) -Force } catch { }
        }
    }
    Say "[OK] Update selesai. Versi lama disimpan di folder 'backup'." "Green"
    Start-Process -FilePath (Join-Path $InstallDir "$AppName.lnk")
}

# ---------------------------------------------------------------- UNINSTALL
function Do-Uninstall {
    Say "== Hapus $AppName ==" "Green"
    $ans = Read-Host "Yakin hapus $AppName dari komputer ini? (y/N)"
    if ($ans -notmatch '^[yY]') { Say "Dibatalkan."; return }
    $keep = Read-Host "Simpan pengaturan (config, API key, profil browser)? (Y/n)"
    Stop-App

    $desktop  = [Environment]::GetFolderPath("Desktop")
    $programs = Join-Path ([Environment]::GetFolderPath("Programs")) $AppName
    Remove-Item -LiteralPath (Join-Path $desktop "$AppName.lnk") -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $programs -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $PinnedLnk -Force -ErrorAction SilentlyContinue
    & reg.exe delete $PinKey /f 2>$null | Out-Null

    Set-Location ([IO.Path]::GetTempPath())
    if (Test-Path -LiteralPath $InstallDir) {
        try {
            if ($keep -match '^[nN]') {
                Remove-Item -LiteralPath $InstallDir -Recurse -Force
            } else {
                $keepNames = @("qr_opener_config.json", "browser_profile", "update_source.txt")
                Get-ChildItem -LiteralPath $InstallDir -Force |
                    Where-Object { $keepNames -notcontains $_.Name } |
                    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
                Say "Pengaturan disimpan di $InstallDir"
            }
        } catch {
            Say "[!] Sebagian file belum terhapus (sedang dipakai). Hapus manual: $InstallDir" "Yellow"
        }
    }
    Say "[OK] Selesai. Ikon taskbar yang tersisa hilang setelah Explorer dimulai ulang." "Green"
}

# ---------------------------------------------------------------- utama
if (-not $env:QRO_NO_MAIN) {
    $Host.UI.RawUI.WindowTitle = "$AppName - $Action"
    try {
        switch ($Action) {
            "Install"   { Do-Install }
            "Update"    { Do-Update }
            "Uninstall" { Do-Uninstall }
        }
    } catch {
        Write-Host ""
        Write-Host "GAGAL: $($_.Exception.Message)" -ForegroundColor Red
    }
    Write-Host ""
    Read-Host "Tekan Enter untuk menutup" | Out-Null
}
