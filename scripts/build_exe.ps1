param(
    [switch]$NoAdmin,
    [switch]$Lite,
    [string]$OutputDirectory,
    [ValidateSet('None', 'AutoInject', 'NoInject')]
    [string]$NativeVariant = 'None'
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (!$OutputDirectory) { $OutputDirectory = Join-Path $Root "dist" }
$OutputDirectory = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)

$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    throw "Virtual environment not found at $Py. Create it with: py -3.12 -m venv .venv"
}

$Name = if ($NativeVariant -eq 'AutoInject') { "PetitPad-AutoInject" }
        elseif ($NativeVariant -eq 'NoInject') { "PetitPad-NoInject" }
        elseif ($Lite) { "PetitPad-Lite" }
        else { "PetitPad" }
$BuildDir = Join-Path $Root ("build\windows\" + [guid]::NewGuid().ToString("N"))
$StageDir = Join-Path $BuildDir "source"
$StagePackage = Join-Path $StageDir "gamepad"
$BuildOutput = Join-Path $BuildDir "output"
New-Item -ItemType Directory -Force -Path $StagePackage, $BuildOutput | Out-Null
Get-ChildItem -LiteralPath (Join-Path $Root "gamepad") -File -Filter "*.py" | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $StagePackage
}
$EntryName = switch ($NativeVariant) {
    'AutoInject' { 'petitpad_autoinject_entry.py' }
    'NoInject' { 'petitpad_noinject_entry.py' }
    default { 'petitpad_entry.py' }
}
Copy-Item -LiteralPath (Join-Path $Root $EntryName) -Destination (Join-Path $StageDir "petitpad_entry.py")
if ($NativeVariant -eq 'AutoInject') {
    Copy-Item -LiteralPath (Join-Path $Root "petitpad_native_launcher.py") -Destination $StageDir
}
if ($Lite) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "menu_navigation_stub.py") `
        -Destination (Join-Path $StagePackage "menu_navigation.py") -Force
}
$Icon = Join-Path $Root "assets\petitpad.ico"
if (!(Test-Path -LiteralPath $Icon)) { throw "Application icon not found: $Icon" }

$pyiArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--onefile",
    "--windowed",
    "--name", $Name,
    "--icon", $Icon,
    "--distpath", $BuildOutput,
    "--workpath", (Join-Path $BuildDir "pyinstaller"),
    "--specpath", $BuildDir
)
if ($Lite) {
    # Lite build ships without Pillow / numpy: menu navigation and HUD stay disabled.
    $pyiArgs += @("--exclude-module", "PIL", "--exclude-module", "numpy")
}

& (Join-Path $PSScriptRoot "build_haptic_native.ps1")
$pyiArgs += @("--add-binary", ((Join-Path $Root "build\haptics\PetitAudio.dll") + ";."))
$pyiArgs += @("--add-data", ((Join-Path $Root "assets\haptics") + ";assets/haptics"))
$UiFiles = @("index.html", "workbench.css", "workbench-api.js", "workbench.js", "feedback.js", "feedback.css")
foreach ($UiFile in $UiFiles) {
    $pyiArgs += @("--add-data", ((Join-Path $Root "ui\$UiFile") + ";ui"))
}

if ($NativeVariant -eq 'AutoInject') {
    $Payload = Join-Path $Root "native-gamepad-prototype\GamepadInject\publish-selfcontained"
    if (!(Test-Path -LiteralPath $Payload)) {
        throw "Native payload not found: $Payload. Run scripts\build_native_gamepad.ps1 first."
    }
    $pyiArgs += @("--add-data", ($Payload + ";native"))
}

if (-not $NoAdmin) {
    $pyiArgs += "--uac-admin"
}

$pyiArgs += (Join-Path $StageDir "petitpad_entry.py")

Write-Host "[PetitPad] Building $Name from $StageDir"
Push-Location -LiteralPath $StageDir
try {
    & $Py @pyiArgs
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
} finally {
    Pop-Location
}

$BuiltExe = Join-Path $BuildOutput "$Name.exe"
$Variant = if ($Lite) { "lite" } else { "full" }
& $Py (Join-Path $PSScriptRoot "verify_windows_bundle.py") $BuiltExe $Variant
if ($LASTEXITCODE -ne 0) { throw "Bundle verification failed: $BuiltExe" }

New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$ExePath = Join-Path $OutputDirectory "$Name.exe"
Copy-Item -LiteralPath $BuiltExe -Destination $ExePath -Force
if (Test-Path -LiteralPath $BuildDir) {
    Remove-Item -LiteralPath $BuildDir -Recurse -Force -ErrorAction SilentlyContinue
}
$Info = Get-Item $ExePath
Write-Host ("[PetitPad] Built: {0} ({1:N2} MB)" -f $Info.FullName, ($Info.Length / 1MB))
