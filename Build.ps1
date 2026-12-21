param([Parameter(Mandatory=$true)][string]$RuntimeZip, [string]$SigningThumbprint="")
$ErrorActionPreference = 'Stop'
$zip = (Resolve-Path -LiteralPath $RuntimeZip).Path
$expected = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $expected) {throw 'Unexpected Python runtime'}
$stage = Join-Path $PSScriptRoot ('build-' + [Guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Path $stage | Out-Null
$src = Join-Path $stage 'src'
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'src') -Destination $src -Recurse
Copy-Item -LiteralPath $zip -Destination (Join-Path $src 'pyembed.zip')
$embed = Join-Path $stage 'embed'
Expand-Archive -LiteralPath $zip -DestinationPath $embed
$python = Join-Path $embed 'python.exe'
$env:SJ_BUILD_SHELL = (Get-Process -Id $PID).Path
$env:SJ_BUILD_SIGNER = $SigningThumbprint
& $python -I -B -X utf8 (Join-Path $src 'fetch_office.py')
if ($LASTEXITCODE -ne 0) {throw 'Office dependency verification failed'}
$csc = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$native = Join-Path $src 'sejong_next\NativeExcel'
& $csc /nologo /platform:x64 /target:exe /optimize+ /codepage:65001 /r:Microsoft.CSharp.dll "/out:$native.exe" "$native.cs"
if ($LASTEXITCODE -ne 0) {throw 'Native Excel helper build failed'}
& $python -I -B -X utf8 (Join-Path $src 'next_release.py') P40
if ($LASTEXITCODE -ne 0) {throw 'Release test or build failed'}
$program = Get-Content -LiteralPath (Join-Path $src 'P40-path.txt') -Raw -Encoding UTF8
$root = Split-Path -Parent $program
$binary = Get-ChildItem -Path (Join-Path $root 'release\*.exe')
if (@($binary).Count -ne 1) {throw 'Expected a single verified executable'}
$install = Join-Path $stage 'installer'
& $python -I -B -X utf8 (Join-Path $src 'installer\build_setup.py') $binary.FullName (Join-Path $root 'pilot.ico') $install
if ($LASTEXITCODE -ne 0) {throw 'Installer build failed'}
$setup = Get-ChildItem -Path (Join-Path $install '*.exe')
if (@($setup).Count -ne 1) {throw 'Expected one installer'}
foreach ($attempt in 1,2) {
    $check = Start-Process -FilePath $setup.FullName -ArgumentList '--verify-install' -Wait -PassThru -WindowStyle Hidden
    if ($check.ExitCode -ne 0) {throw 'Installer smoke test failed'}
}
$copy = Get-ChildItem -Path (Join-Path $install 'test-install\Programs\SejongPayrollPilotP80\*.exe')
if ((Get-FileHash -LiteralPath $copy.FullName).Hash -ne (Get-FileHash -LiteralPath $binary.FullName).Hash) {throw 'Installed executable mismatch'}
Write-Output $setup.FullName
