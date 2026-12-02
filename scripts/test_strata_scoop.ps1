$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-StrictMode -Version Latest

$env:SCOOP = Join-Path $env:RUNNER_TEMP 'strata-scoop'
$env:SCOOP_GLOBAL = Join-Path $env:RUNNER_TEMP 'strata-scoop-global'
$cacheDir = Join-Path $env:RUNNER_TEMP 'strata-scoop-cache'
& ./target/scoop-installer/install.ps1 -ScoopDir $env:SCOOP -ScoopGlobalDir $env:SCOOP_GLOBAL -ScoopCacheDir $cacheDir -RunAsAdmin
$shims = Join-Path $env:SCOOP 'shims'
$env:PATH = "$shims;$env:PATH"

# Controlled synthetic model and Strata data fixtures (never touch real user caches or %LOCALAPPDATA%\Strata)
$fakeHfHome = Join-Path $env:RUNNER_TEMP 'fake-hf-cache'
$fakeLlamaCache = Join-Path $env:RUNNER_TEMP 'fake-llama-cache'
$fakeStrataRoot = Join-Path $env:RUNNER_TEMP 'fake-strata-state'
$fakeComponents = Join-Path $fakeStrataRoot 'components'
$fakeDataDir = Join-Path $fakeStrataRoot 'Strata-data'
$fakeProfiles = Join-Path $fakeStrataRoot 'profiles'
$fakeRuntime = Join-Path $fakeStrataRoot 'runtime'
$fakeSettings = Join-Path $fakeStrataRoot 'settings.json'

New-Item -ItemType Directory -Force -Path $fakeHfHome, $fakeLlamaCache, $fakeComponents, (Join-Path $fakeDataDir 'models'), $fakeProfiles, $fakeRuntime | Out-Null
$fakeHfFile = Join-Path $fakeHfHome 'fixture.gguf'
$fakeLlamaFile = Join-Path $fakeLlamaCache 'fixture.gguf'
$fakeStrataModel = Join-Path $fakeDataDir 'models/user-model.gguf'
[System.IO.File]::WriteAllBytes($fakeHfFile, [byte[]](0..63))
[System.IO.File]::WriteAllBytes($fakeLlamaFile, [byte[]](64..127))
[System.IO.File]::WriteAllBytes($fakeStrataModel, [byte[]](10..73))
Set-Content -LiteralPath $fakeSettings -Value '{"installs":[]}' -Encoding utf8

$expectedHfHash = (Get-FileHash -LiteralPath $fakeHfFile -Algorithm SHA256).Hash
$expectedLlamaCacheHash = (Get-FileHash -LiteralPath $fakeLlamaFile -Algorithm SHA256).Hash
$expectedStrataModelHash = (Get-FileHash -LiteralPath $fakeStrataModel -Algorithm SHA256).Hash
$expectedSettingsHash = (Get-FileHash -LiteralPath $fakeSettings -Algorithm SHA256).Hash

$env:HF_HOME = $fakeHfHome
$env:LLAMA_CACHE = $fakeLlamaCache
$env:STRATA_COMPONENTS_DIR = $fakeComponents
$env:STRATA_DATA_DIR = $fakeDataDir
$env:STRATA_PROFILE_DIR = $fakeProfiles
$env:STRATA_RUNTIME_DIR = $fakeRuntime
$env:STRATA_SETTINGS_FILE = $fakeSettings

function Invoke-Captured([string]$Executable, [string[]]$Arguments, [switch]$AllowNonZero) {
    $output = & {
        $ErrorActionPreference = 'Continue'
        & $Executable @Arguments 2>&1
    } | ForEach-Object { "$_" }
    $exitCode = $LASTEXITCODE
    if (-not $AllowNonZero -and $exitCode -ne 0) {
        throw "Command '$Executable $($Arguments -join ' ')' exited with code $exitCode`n$($output -join "`n")"
    }
    return @{
        ExitCode = $exitCode
        Output   = ($output -join "`n")
    }
}

function Assert-DataPreserved {
    foreach ($pair in @(
        @($fakeHfFile, $expectedHfHash),
        @($fakeLlamaFile, $expectedLlamaCacheHash),
        @($fakeStrataModel, $expectedStrataModelHash),
        @($fakeSettings, $expectedSettingsHash)
    )) {
        if (-not (Test-Path -LiteralPath $pair[0] -PathType Leaf)) {
            throw "Persistent fixture removed: $($pair[0])"
        }
        if ((Get-FileHash -LiteralPath $pair[0] -Algorithm SHA256).Hash -ne $pair[1]) {
            throw "Persistent fixture modified: $($pair[0])"
        }
    }
}

function Get-CmdShimTarget([string]$CommandName) {
    $shimCmd = Join-Path $shims "$CommandName.cmd"
    if (-not (Test-Path -LiteralPath $shimCmd -PathType Leaf)) {
        throw "Missing cmd shim file: $shimCmd"
    }
    $line = Get-Content -LiteralPath $shimCmd | Where-Object { $_ -match '^@rem\s+' } | Select-Object -First 1
    if (-not $line) {
        throw "No @rem target line in cmd shim: $shimCmd"
    }
    return ($line -replace '^@rem\s+', '').Trim()
}

function Get-ExeShimTarget([string]$CommandName) {
    $shimFile = Join-Path $shims "$CommandName.shim"
    if (-not (Test-Path -LiteralPath $shimFile -PathType Leaf)) {
        throw "Missing shim file: $shimFile"
    }
    $line = Get-Content -LiteralPath $shimFile | Where-Object { $_ -match '^path\s*=' } | Select-Object -First 1
    return ($line -replace '^path\s*=\s*', '').Trim().Trim('"')
}

$manifestRel = 'bucket/strata.json'
$candidateRaw = Get-Content -Raw -LiteralPath $manifestRel
$candidateJson = $candidateRaw | ConvertFrom-Json
$candidateVersion = $candidateJson.version
$previousTag = 'v0.2.23'
$previousVersion = '0.2.23'

$testBucket = Join-Path $env:RUNNER_TEMP 'strata-test-bucket'
New-Item -ItemType Directory -Force -Path (Join-Path $testBucket 'bucket') | Out-Null
python -B scripts/update_strata.py --tag $previousTag --output (Join-Path $testBucket $manifestRel)
git -C $testBucket init -b main
git -C $testBucket add -- $manifestRel
git -C $testBucket -c user.name=CI -c user.email=ci@example.invalid commit -m "Publish strata $previousVersion"

scoop bucket add versions
scoop bucket add adil-adysh ([Uri]$testBucket).AbsoluteUri

scoop install main/jq
$jqBefore = (Get-FileHash -LiteralPath (Join-Path $env:SCOOP 'apps/jq/current/jq.exe') -Algorithm SHA256).Hash

Write-Host '=== Scenario A: Install standard llama.cpp-cu13 first ==='
scoop install versions/llama.cpp-cu13
$stdCliHashBefore = (Get-FileHash -LiteralPath (Join-Path $env:SCOOP 'apps/llama.cpp-cu13/current/llama-cli.exe') -Algorithm SHA256).Hash
$stdCliShimBefore = Get-ExeShimTarget 'llama-cli'
$stdSrvShimBefore = Get-ExeShimTarget 'llama-server'

function Assert-StandardUnchanged {
    $cmds = @(Get-Command 'llama-cli' -All)
    if ($cmds[0].Source -ne (Join-Path $shims 'llama-cli.exe')) {
        throw "llama-cli resolved unexpectedly to $($cmds[0].Source)"
    }
    if ((Get-ExeShimTarget 'llama-cli') -ne $stdCliShimBefore -or (Get-ExeShimTarget 'llama-server') -ne $stdSrvShimBefore) {
        throw 'Standard llama.cpp shim targets changed!'
    }
    $stdCliHashNow = (Get-FileHash -LiteralPath (Join-Path $env:SCOOP 'apps/llama.cpp-cu13/current/llama-cli.exe') -Algorithm SHA256).Hash
    if ($stdCliHashNow -ne $stdCliHashBefore) {
        throw 'Standard llama-cli.exe binary hash changed!'
    }
    $jqAfter = (Get-FileHash -LiteralPath (Join-Path $env:SCOOP 'apps/jq/current/jq.exe') -Algorithm SHA256).Hash
    if ($jqAfter -ne $jqBefore) {
        throw 'Unrelated package jq was modified!'
    }
    Assert-DataPreserved
}

function Assert-StrataInstall([string]$ExpectedVersion) {
    $app = Join-Path $env:SCOOP "apps/strata/$ExpectedVersion"
    $current = Join-Path $env:SCOOP 'apps/strata/current'
    $active = Get-Item -LiteralPath $current
    if ($active.LinkTarget -ne $app) {
        throw "Expected active strata dir $app, got $($active.LinkTarget)"
    }
    foreach ($rel in @('bin/strata.cmd', 'bin/strata-scoop.cmd', 'strata.py', 'VERSION', 'BUNDLE.json', 'python/python.exe')) {
        if (-not (Test-Path -LiteralPath (Join-Path $app $rel) -PathType Leaf)) {
            throw "Missing installed Strata file $rel in $app"
        }
    }
    $cmds = @(Get-Command 'strata' -All -ErrorAction Stop)
    $expectedShimCmd = Join-Path $shims 'strata.cmd'
    if ($cmds[0].Source -ne $expectedShimCmd) {
        throw "strata resolved to $($cmds[0].Source), expected $expectedShimCmd"
    }
    $shimTarget = Get-CmdShimTarget 'strata'
    if ($shimTarget -notlike '*apps\strata\current\bin\strata-scoop.cmd*') {
        throw "Unexpected strata shim target: $shimTarget"
    }
    # Ensure private Python and internal files are not shimmed
    if (Get-ChildItem -LiteralPath $shims | Where-Object { $_.Name -like 'python*' -or $_.Name -like 'strata-direct*' }) {
        throw 'Private Strata helper leaked into Scoop shims!'
    }
    $verOut = (Invoke-Captured (Join-Path $shims 'strata.cmd') @('--version')).Output
    if ($verOut -notmatch [Regex]::Escape("strata $ExpectedVersion ")) {
        throw "Expected strata --version to report $ExpectedVersion, got: $verOut"
    }
    Write-Host "Verified strata $ExpectedVersion ($($verOut.Trim()))"
}

Write-Host "=== Scenario A: Install Strata $previousVersion ==="
scoop install adil-adysh/strata
Assert-StrataInstall $previousVersion
Assert-StandardUnchanged

Write-Host "=== Scenario A: Upgrade Strata $previousVersion -> $candidateVersion ==="
Set-Content -LiteralPath (Join-Path $testBucket $manifestRel) -Value $candidateRaw -NoNewline -Encoding utf8
git -C $testBucket add -- $manifestRel
git -C $testBucket -c user.name=CI -c user.email=ci@example.invalid commit -m "Publish strata $candidateVersion"
scoop update
scoop update strata
Assert-StrataInstall $candidateVersion
Assert-StandardUnchanged

Write-Host '=== Verify Strata CLI functionality and self-handover isolation ==='
$null = Invoke-Captured (Join-Path $shims 'strata.cmd') @('--help')
$docJson = (Invoke-Captured (Join-Path $shims 'strata.cmd') @('doctor', '--output', 'json')).Output | ConvertFrom-Json
if (-not $docJson.ok) {
    throw 'strata doctor --output json did not return ok=true'
}
$planJson = (Invoke-Captured (Join-Path $shims 'strata.cmd') @('launch', '--plan', '--family', 'qwen', '--model', 'q2_0', '--output', 'json')).Output | ConvertFrom-Json
if (-not $planJson.ok -or -not $planJson.plan) {
    throw 'strata launch --plan did not return a valid plan'
}
$updHelp = (Invoke-Captured (Join-Path $shims 'strata.cmd') @('update', '--help')).Output
if ($updHelp -notmatch '--no-control') {
    throw 'strata update --help failed or missing --no-control'
}
$updCheck = (Invoke-Captured (Join-Path $shims 'strata.cmd') @('update', '--check', '--output', 'json')).Output | ConvertFrom-Json
if (-not $updCheck.ok) {
    throw 'strata update --check --output json failed'
}

# Verify STRATA_NO_HANDOVER=1 prevents a rogue components/control/active.json from hijacking Scoop's strata
$rogueControlDir = Join-Path $fakeComponents 'control/9.9.9'
New-Item -ItemType Directory -Force -Path (Join-Path $rogueControlDir 'python'), (Join-Path $rogueControlDir 'strata_control') | Out-Null
Set-Content -LiteralPath (Join-Path $rogueControlDir 'VERSION') -Value '9.9.9' -Encoding utf8
Set-Content -LiteralPath (Join-Path $rogueControlDir 'python/python.exe') -Value 'bad' -Encoding utf8
Set-Content -LiteralPath (Join-Path $rogueControlDir 'strata.py') -Value 'raise SystemExit(99)' -Encoding utf8
Set-Content -LiteralPath (Join-Path $fakeComponents 'control/active.json') -Value '{"version":"9.9.9","folder":"9.9.9"}' -Encoding utf8
$verAfterRogue = (Invoke-Captured (Join-Path $shims 'strata.cmd') @('--version')).Output
if ($verAfterRogue -notmatch [Regex]::Escape("strata $candidateVersion ")) {
    throw "Handover bypass detected! Got: $verAfterRogue"
}
Remove-Item -Recurse -Force (Join-Path $fakeComponents 'control')

Write-Host '=== Scenario A: Reset Strata ==='
scoop reset strata
Assert-StrataInstall $candidateVersion
Assert-StandardUnchanged

Write-Host '=== Scenario A: Uninstall Strata ==='
scoop uninstall strata
if (Get-ChildItem -LiteralPath $shims | Where-Object { $_.Name -like 'strata*' }) {
    throw 'Scoop left strata shims behind after uninstall!'
}
if (Test-Path -LiteralPath (Join-Path $env:SCOOP 'apps/strata/current')) {
    throw 'Scoop left active strata current directory after uninstall!'
}
Assert-StandardUnchanged

Write-Host '=== Scenario B: Reverse order (Strata first, standard llama.cpp second) ==='
scoop uninstall llama.cpp-cu13
scoop install adil-adysh/strata
Assert-StrataInstall $candidateVersion
$strataShimBefore = Get-CmdShimTarget 'strata'
scoop install versions/llama.cpp-cu13
if ((Get-CmdShimTarget 'strata') -ne $strataShimBefore) {
    throw 'llama.cpp-cu13 altered strata shim!'
}
$null = Invoke-Captured (Join-Path $shims 'strata.cmd') @('--version')
$null = Invoke-Captured (Join-Path $shims 'llama-cli.exe') @('--version')
Assert-DataPreserved

scoop uninstall llama.cpp-cu13
scoop uninstall strata
if (Get-ChildItem -LiteralPath $shims | Where-Object { $_.Name -like 'strata*' -or $_.Name -like 'llama-*' }) {
    throw 'Scoop left shims behind after cleanup!'
}
Assert-DataPreserved
Write-Host 'All Strata Scoop lifecycle and coexistence checks passed!'
