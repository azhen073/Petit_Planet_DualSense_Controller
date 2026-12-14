param([string]$SdkRoot, [string]$CompilerRoot)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$x86 = [Environment]::GetFolderPath('ProgramFilesX86')
if (!$CompilerRoot) {
    $vs = & "$x86\Microsoft Visual Studio\Installer\vswhere.exe" -all -products '*' -property installationPath | Select-Object -First 1
    $CompilerRoot = (Get-ChildItem "$vs\VC\Tools\MSVC" -Directory | Sort-Object Name -Descending | Select-Object -First 1).FullName
}
if (!$SdkRoot) {
    $SdkRoot = "$root\build\haptics-sdk\c"
    if (!(Test-Path $SdkRoot)) { $SdkRoot = "$x86\Windows Kits\10" }
}
$inc = Get-ChildItem "$SdkRoot\Include" -Directory | Sort-Object Name -Descending | Select-Object -First 1
$lib = "$SdkRoot\Lib\$($inc.Name)"
if (!(Test-Path "$lib\um\x64\kernel32.lib")) { $lib = $SdkRoot }
$out = New-Item -ItemType Directory -Force "$root\build\hud"
$includes = @("/I$CompilerRoot\include") + @('um','shared','ucrt','winrt').ForEach({"/I$($inc.FullName)\$_"})
Push-Location $out.FullName
try {
    & "$CompilerRoot\bin\Hostx64\x64\cl.exe" /nologo /O2 /EHsc /MT /std:c++20 /utf-8 /LD @includes "$root\native\hud_overlay.cpp" /link "/libpath:$CompilerRoot\lib\x64" "/libpath:$lib\um\x64" "/libpath:$lib\ucrt\x64" d3d11.lib dxgi.lib d2d1.lib dwrite.lib dcomp.lib user32.lib gdi32.lib ole32.lib uuid.lib kernel32.lib /out:PetitHud.dll
    if ($LASTEXITCODE) { throw 'PetitHud build failed' }
} finally { Pop-Location }
Write-Host "[PetitPad] Built native HUD overlay: $($out.FullName)\PetitHud.dll"
