$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-StrictMode -Version Latest

$env:SCOOP = Join-Path $env:RUNNER_TEMP 'prism-scoop'
$env:SCOOP_GLOBAL = Join-Path $env:RUNNER_TEMP 'prism-scoop-global'
$cacheDir = Join-Path $env:RUNNER_TEMP 'prism-scoop-cache'
& ./target/scoop-installer/install.ps1 -ScoopDir $env:SCOOP -ScoopGlobalDir $env:SCOOP_GLOBAL -ScoopCacheDir $cacheDir -RunAsAdmin
$shims = Join-Path $env:SCOOP 'shims'
$env:PATH = "$shims;$env:PATH"

# Controlled synthetic model cache fixtures (never touch real user caches)
$fakeHfHome = Join-Path $env:RUNNER_TEMP 'fake-hf-cache'
$fakeLlamaCache = Join-Path $env:RUNNER_TEMP 'fake-llama-cache'
$fakeSnapshotDir = Join-Path $fakeHfHome 'hub/models--AtomicChat--Ternary-Bonsai-2.5-27B-Uncensored-GGUF/snapshots/test-snapshot'
New-Item -ItemType Directory -Force -Path $fakeSnapshotDir, $fakeLlamaCache | Out-Null
$fakeHfFile = Join-Path $fakeSnapshotDir 'Ternary-Bonsai-2.5-27B-Uncensored-PTQ1_0.gguf'
$fakeLlamaFile = Join-Path $fakeLlamaCache 'AtomicChat_Ternary-Bonsai-2.5-27B-Uncensored-GGUF_PTQ1_0.gguf'
[System.IO.File]::WriteAllBytes($fakeHfFile, [byte[]](0..63))
[System.IO.File]::WriteAllBytes($fakeLlamaFile, [byte[]](64..127))
$expectedHfHash = (Get-FileHash -LiteralPath $fakeHfFile -Algorithm SHA256).Hash
$expectedLlamaCacheHash = (Get-FileHash -LiteralPath $fakeLlamaFile -Algorithm SHA256).Hash
$env:HF_HOME = $fakeHfHome
$env:LLAMA_CACHE = $fakeLlamaCache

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

function Assert-CachePreserved {
    if (-not (Test-Path -LiteralPath $fakeHfFile -PathType Leaf)) {
        throw "Fake HF cache file was removed: $fakeHfFile"
    }
    if (-not (Test-Path -LiteralPath $fakeLlamaFile -PathType Leaf)) {
        throw "Fake llama.cpp cache file was removed: $fakeLlamaFile"
    }
    if ((Get-FileHash -LiteralPath $fakeHfFile -Algorithm SHA256).Hash -ne $expectedHfHash) {
        throw "Fake HF cache file was modified"
    }
    if ((Get-FileHash -LiteralPath $fakeLlamaFile -Algorithm SHA256).Hash -ne $expectedLlamaCacheHash) {
        throw "Fake llama.cpp cache file was modified"
    }
}

function Get-ShimTarget([string]$CommandName) {
    $shimFile = Join-Path $shims "$CommandName.shim"
    if (-not (Test-Path -LiteralPath $shimFile -PathType Leaf)) {
        throw "Missing shim file: $shimFile"
    }
    $line = Get-Content -LiteralPath $shimFile | Where-Object { $_ -match '^path\s*=' } | Select-Object -First 1
    if (-not $line) {
        throw "No path entry in shim file: $shimFile"
    }
    $target = ($line -replace '^path\s*=\s*', '').Trim().Trim('"')
    return $target
}

function Assert-CommandResolvesToShim([string]$CommandName, [string]$ExpectedAppDirFragment) {
    $cmds = @(Get-Command $CommandName -All -ErrorAction Stop)
    $expectedShimExe = Join-Path $shims "$CommandName.exe"
    if ($cmds[0].Source -ne $expectedShimExe) {
        throw "Command $CommandName resolved to $($cmds[0].Source), expected $expectedShimExe"
    }
    $target = Get-ShimTarget $CommandName
    if ($target -notlike "*$ExpectedAppDirFragment*") {
        throw "Shim $CommandName target '$target' does not point inside '$ExpectedAppDirFragment'"
    }
    $resolvedTarget = (Resolve-Path -LiteralPath $target).Path
    if (-not (Test-Path -LiteralPath $resolvedTarget -PathType Leaf)) {
        throw "Shim $CommandName target does not exist: $resolvedTarget"
    }
}

$manifestRel = 'bucket/llama-cpp-prism-cuda.json'
$candidateRaw = Get-Content -Raw -LiteralPath $manifestRel
$candidateJson = $candidateRaw | ConvertFrom-Json
$candidateVersion = $candidateJson.version
$previousTag = 'prism-b12220-41c86f7'
$previousVersion = 'b12220-41c86f7'

$testBucket = Join-Path $env:RUNNER_TEMP 'prism-test-bucket'
New-Item -ItemType Directory -Force -Path (Join-Path $testBucket 'bucket') | Out-Null
python -B scripts/update_llama_cpp_prism.py --tag $previousTag --output (Join-Path $testBucket $manifestRel)
git -C $testBucket init -b main
git -C $testBucket add -- $manifestRel
git -C $testBucket -c user.name=CI -c user.email=ci@example.invalid commit -m "Publish llama-cpp-prism-cuda $previousVersion"

scoop bucket add versions
scoop bucket add adil-adysh ([Uri]$testBucket).AbsoluteUri

# Install an unrelated package to prove unrelated packages stay untouched
scoop install main/jq
$jqBefore = (Get-FileHash -LiteralPath (Join-Path $env:SCOOP 'apps/jq/current/jq.exe') -Algorithm SHA256).Hash

$standardCommands = @(
    'llama-cli',
    'llama-server',
    'llama-bench',
    'llama-quantize',
    'llama-perplexity',
    'llama-imatrix',
    'llama-tokenize',
    'llama'
)

function Get-StandardSnapshot {
    $appCurrent = Join-Path $env:SCOOP 'apps/llama.cpp-cu13/current'
    $active = Get-Item -LiteralPath $appCurrent
    $hashes = @{}
    $shimTargets = @{}
    foreach ($cmd in $standardCommands) {
        $exePath = Join-Path $appCurrent "$cmd.exe"
        $hashes[$cmd] = (Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash
        $shimTargets[$cmd] = Get-ShimTarget $cmd
    }
    $installMetaPath = Join-Path $appCurrent 'install.json'
    if (-not (Test-Path -LiteralPath $installMetaPath)) {
        $installMetaPath = Join-Path $appCurrent 'scoop-install.json'
    }
    return @{
        LinkTarget  = $active.LinkTarget
        Hashes      = $hashes
        ShimTargets = $shimTargets
        InstallMeta = (Get-Content -Raw -LiteralPath $installMetaPath)
        CliVersion  = (Invoke-Captured (Join-Path $shims 'llama-cli.exe') @('--version')).Output
    }
}

function Assert-StandardUnchanged($Baseline) {
    $appCurrent = Join-Path $env:SCOOP 'apps/llama.cpp-cu13/current'
    $active = Get-Item -LiteralPath $appCurrent
    if ($active.LinkTarget -ne $Baseline.LinkTarget) {
        throw "Standard llama.cpp-cu13 LinkTarget changed: $($active.LinkTarget) != $($Baseline.LinkTarget)"
    }
    foreach ($cmd in $standardCommands) {
        Assert-CommandResolvesToShim $cmd 'apps\llama.cpp-cu13\current'
        $exePath = Join-Path $appCurrent "$cmd.exe"
        $hashNow = (Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash
        if ($hashNow -ne $Baseline.Hashes[$cmd]) {
            throw "Standard executable $cmd.exe hash changed!"
        }
        $targetNow = Get-ShimTarget $cmd
        if ($targetNow -ne $Baseline.ShimTargets[$cmd]) {
            throw "Standard shim $cmd target changed: $targetNow != $($Baseline.ShimTargets[$cmd])"
        }
        if (Get-ChildItem -LiteralPath $shims -Filter "$cmd.shim.*" -ErrorAction SilentlyContinue) {
            throw "Unexpected Scoop shim conflict backup found for $cmd"
        }
    }
    $installMetaPath = Join-Path $appCurrent 'install.json'
    if (-not (Test-Path -LiteralPath $installMetaPath)) {
        $installMetaPath = Join-Path $appCurrent 'scoop-install.json'
    }
    if ((Get-Content -Raw -LiteralPath $installMetaPath) -ne $Baseline.InstallMeta) {
        throw 'Standard llama.cpp-cu13 install metadata was modified!'
    }
    $cliVersionNow = (Invoke-Captured (Join-Path $shims 'llama-cli.exe') @('--version')).Output
    if ($cliVersionNow -ne $Baseline.CliVersion) {
        throw "Standard llama-cli --version output changed!"
    }
    $null = Invoke-Captured (Join-Path $shims 'llama-server.exe') @('--version')
    $jqAfter = (Get-FileHash -LiteralPath (Join-Path $env:SCOOP 'apps/jq/current/jq.exe') -Algorithm SHA256).Hash
    if ($jqAfter -ne $jqBefore) {
        throw 'Unrelated package jq was modified!'
    }
    Assert-CachePreserved
}

$prismCoreAliases = @(
    'llama-prism-cli',
    'llama-prism-server',
    'llama-prism-bench',
    'llama-prism-quantize',
    'llama-prism-perplexity',
    'llama-prism-imatrix',
    'llama-prism-tokenize',
    'llama-prism-embedding',
    'llama-prism'
)

function Assert-PrismInstall([string]$Version, [string[]]$ExpectedAliases) {
    $app = Join-Path $env:SCOOP "apps/llama-cpp-prism-cuda/$Version"
    $current = Join-Path $env:SCOOP 'apps/llama-cpp-prism-cuda/current'
    $active = Get-Item -LiteralPath $current
    if ($active.LinkTarget -ne $app) {
        throw "Expected active PrismML directory $app, got $($active.LinkTarget)"
    }
    foreach ($file in @(
        'llama-cli.exe',
        'llama-server.exe',
        'llama-bench.exe',
        'llama-quantize.exe',
        'llama-perplexity.exe',
        'llama-imatrix.exe',
        'llama-tokenize.exe',
        'llama-embedding.exe',
        'llama.exe',
        'ggml.dll',
        'ggml-base.dll',
        'ggml-cuda.dll',
        'llama.dll',
        'cudart64_13.dll',
        'cublas64_13.dll',
        'cublasLt64_13.dll'
    )) {
        if (-not (Test-Path -LiteralPath (Join-Path $app $file) -PathType Leaf)) {
            throw "Missing installed PrismML file $file in $app"
        }
    }
    foreach ($alias in $ExpectedAliases) {
        Assert-CommandResolvesToShim $alias 'apps\llama-cpp-prism-cuda\current'
    }
    $verOut = (Invoke-Captured (Join-Path $shims 'llama-prism-cli.exe') @('--version')).Output
    $buildPrefix = ($Version -split '-')[0].TrimStart('b')
    if ($verOut -notmatch "build $buildPrefix") {
        throw "Expected llama-prism-cli --version to report build $buildPrefix, got: $verOut"
    }
    $srvVerOut = (Invoke-Captured (Join-Path $shims 'llama-prism-server.exe') @('--version')).Output
    if ($srvVerOut -notmatch "build $buildPrefix") {
        throw "Expected llama-prism-server --version to report build $buildPrefix, got: $srvVerOut"
    }
    Write-Host "Verified llama-cpp-prism-cuda $Version"
}

Write-Host '=== Scenario A: Install standard llama.cpp-cu13 first ==='
scoop install versions/llama.cpp-cu13
$standardBaseline = Get-StandardSnapshot

Write-Host "=== Scenario A: Install PrismML $previousVersion ==="
scoop install adil-adysh/llama-cpp-prism-cuda
$prevManifest = Get-Content -Raw -LiteralPath (Join-Path $testBucket $manifestRel) | ConvertFrom-Json
$prevAliases = @($prevManifest.bin | ForEach-Object { $_[1] })
Assert-PrismInstall $previousVersion $prevAliases
Assert-StandardUnchanged $standardBaseline

Write-Host "=== Scenario A: Upgrade PrismML $previousVersion -> $candidateVersion ==="
Set-Content -LiteralPath (Join-Path $testBucket $manifestRel) -Value $candidateRaw -NoNewline -Encoding utf8
git -C $testBucket add -- $manifestRel
git -C $testBucket -c user.name=CI -c user.email=ci@example.invalid commit -m "Publish llama-cpp-prism-cuda $candidateVersion"
scoop update
scoop update llama-cpp-prism-cuda
$candAliases = @($candidateJson.bin | ForEach-Object { $_[1] })
Assert-PrismInstall $candidateVersion $candAliases
Assert-StandardUnchanged $standardBaseline

Write-Host '=== Verify CLI flags, PTQ1_0 support, and llama-prism-server isolation ==='
$cliHelp = (Invoke-Captured (Join-Path $shims 'llama-prism-cli.exe') @('--help')).Output
foreach ($flag in @('-hf', '-m,', '-ngl', '-c,', '-fa', '--temp', '--top-p', '--top-k', '--min-p')) {
    if ($cliHelp -notmatch [Regex]::Escape($flag)) {
        throw "Expected flag $flag in llama-prism-cli --help"
    }
}
$quantHelp = (Invoke-Captured (Join-Path $shims 'llama-prism-quantize.exe') @('--help')).Output
if ($quantHelp -notmatch 'PTQ1_0') {
    throw 'Expected PTQ1_0 support in llama-prism-quantize --help'
}

# Deterministic synthetic GGUF v3 fixture with tensor type 143 (PTQ1_0)
$syntheticPtq = Join-Path $env:RUNNER_TEMP 'synthetic_ptq1_0.gguf'
python -c "
import struct
def pack_str(s):
    b = s.encode('utf-8')
    return struct.pack('<Q', len(b)) + b
data = bytearray()
data += b'GGUF' + struct.pack('<IQQ', 3, 1, 1)
data += pack_str('general.architecture') + struct.pack('<I', 8) + pack_str('llama')
data += pack_str('output.weight') + struct.pack('<IQQIIQ', 2, 128, 1, 143, 0, 0)
while len(data) % 32 != 0:
    data.append(0)
data += b'\x00' * 64
open(r'$syntheticPtq', 'wb').write(data)
"
$stdPtqOut = (Invoke-Captured (Join-Path $shims 'llama-cli.exe') @('-m', $syntheticPtq, '-n', '1') -AllowNonZero).Output
if ($stdPtqOut -notmatch 'invalid ggml type 143') {
    throw "Expected standard llama-cli to reject type 143, got:`n$stdPtqOut"
}
$prismPtqOut = (Invoke-Captured (Join-Path $shims 'llama-prism-cli.exe') @('-m', $syntheticPtq, '-n', '1') -AllowNonZero).Output
if ($prismPtqOut -match 'invalid ggml type 143') {
    throw "PrismML llama-prism-cli unexpectedly rejected type 143:`n$prismPtqOut"
}
if ($prismPtqOut -notmatch 'llama\.context_length') {
    throw "Expected PrismML llama-prism-cli to parse PTQ1_0 tensor info and reach hyperparameter check, got:`n$prismPtqOut"
}
Write-Host 'Verified PTQ1_0 (ggml type 143) rejected by standard llama-cli and parsed by llama-prism-cli'

Write-Host (Invoke-Captured (Join-Path $shims 'llama-prism-cli.exe') @('--list-devices')).Output
$null = Invoke-Captured (Join-Path $shims 'llama-prism-bench.exe') @('--help')
$null = Invoke-Captured (Join-Path $shims 'llama-prism-perplexity.exe') @('--help')
$null = Invoke-Captured (Join-Path $shims 'llama-prism-imatrix.exe') @('--help')
$null = Invoke-Captured (Join-Path $shims 'llama-prism-tokenize.exe') @('--help')
$null = Invoke-Captured (Join-Path $shims 'llama-prism-embedding.exe') @('--help')
$null = Invoke-Captured (Join-Path $shims 'llama-prism.exe') @('--help')

# Start llama-prism-server in router mode on isolated localhost port and verify health, models, and DLL isolation
$serverProc = Start-Process -FilePath (Join-Path $env:SCOOP "apps/llama-cpp-prism-cuda/current/llama-server.exe") `
    -ArgumentList '--host', '127.0.0.1', '--port', '18081' -PassThru -NoNewWindow
try {
    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $health = Invoke-RestMethod 'http://127.0.0.1:18081/health' -TimeoutSec 2
            if ($health.status -eq 'ok') {
                $ready = $true
                break
            }
        } catch {
        }
    }
    if (-not $ready) {
        throw 'llama-prism-server did not become healthy on 127.0.0.1:18081'
    }
    $modelsResp = Invoke-RestMethod 'http://127.0.0.1:18081/v1/models' -TimeoutSec 5
    if ($modelsResp.object -ne 'list') {
        throw "Unexpected /v1/models response: $($modelsResp | ConvertTo-Json -Compress)"
    }
    $loadedModules = @(
        (Get-Process -Id $serverProc.Id).Modules |
            Where-Object { $_.FileName -match 'llama|ggml|cudart|cublas' } |
            Select-Object -ExpandProperty FileName
    )
    foreach ($mod in $loadedModules) {
        if ($mod -like '*llama.cpp-cu13*') {
            throw "PrismML server loaded DLL from standard llama.cpp-cu13: $mod"
        }
        if ($mod -notlike '*llama-cpp-prism-cuda*') {
            throw "PrismML server loaded unexpected DLL outside its Scoop dir: $mod"
        }
    }
    Write-Host ("Verified llama-prism-server DLL isolation ({0} modules)" -f $loadedModules.Count)
} finally {
    Stop-Process -Id $serverProc.Id -Force -ErrorAction SilentlyContinue
}

Write-Host '=== Scenario A: Reset PrismML ==='
scoop reset llama-cpp-prism-cuda
Assert-PrismInstall $candidateVersion $candAliases
Assert-StandardUnchanged $standardBaseline

Write-Host '=== Scenario A: Uninstall PrismML ==='
scoop uninstall llama-cpp-prism-cuda
foreach ($alias in $candAliases) {
    if (Get-ChildItem -LiteralPath $shims -Filter "$alias.*" -ErrorAction SilentlyContinue) {
        throw "Scoop left a shim behind for $alias after uninstall"
    }
}
if (Test-Path -LiteralPath (Join-Path $env:SCOOP 'apps/llama-cpp-prism-cuda/current')) {
    throw 'Scoop left active llama-cpp-prism-cuda installation after uninstall'
}
Assert-StandardUnchanged $standardBaseline

Write-Host '=== Scenario B: Reverse order (PrismML installed first, standard installed second) ==='
scoop uninstall llama.cpp-cu13
scoop install adil-adysh/llama-cpp-prism-cuda
Assert-PrismInstall $candidateVersion $candAliases
$prismCliHashBefore = (Get-FileHash -LiteralPath (Join-Path $env:SCOOP 'apps/llama-cpp-prism-cuda/current/llama-cli.exe') -Algorithm SHA256).Hash
$prismShimBefore = @{}
foreach ($alias in $prismCoreAliases) {
    $prismShimBefore[$alias] = Get-ShimTarget $alias
}

scoop install versions/llama.cpp-cu13
foreach ($alias in $prismCoreAliases) {
    Assert-CommandResolvesToShim $alias 'apps\llama-cpp-prism-cuda\current'
    if ((Get-ShimTarget $alias) -ne $prismShimBefore[$alias]) {
        throw "Standard llama.cpp-cu13 install altered PrismML shim target for $alias"
    }
    if (Get-ChildItem -LiteralPath $shims -Filter "$alias.shim.*" -ErrorAction SilentlyContinue) {
        throw "Unexpected Scoop shim conflict backup for $alias"
    }
}
$prismCliHashAfter = (Get-FileHash -LiteralPath (Join-Path $env:SCOOP 'apps/llama-cpp-prism-cuda/current/llama-cli.exe') -Algorithm SHA256).Hash
if ($prismCliHashAfter -ne $prismCliHashBefore) {
    throw 'Standard llama.cpp-cu13 install modified PrismML llama-cli.exe'
}
Assert-CommandResolvesToShim 'llama-cli' 'apps\llama.cpp-cu13\current'
Assert-CommandResolvesToShim 'llama-server' 'apps\llama.cpp-cu13\current'
Write-Host (Invoke-Captured (Join-Path $shims 'llama-cli.exe') @('--version')).Output
Write-Host (Invoke-Captured (Join-Path $shims 'llama-prism-cli.exe') @('--version')).Output
Assert-CachePreserved

scoop uninstall llama.cpp-cu13
scoop uninstall llama-cpp-prism-cuda
foreach ($alias in ($candAliases + $standardCommands)) {
    if (Get-ChildItem -LiteralPath $shims -Filter "$alias.*" -ErrorAction SilentlyContinue) {
        throw "Scoop left a shim behind for $alias after cleanup"
    }
}
Assert-CachePreserved
Write-Host 'All PrismML Scoop lifecycle and coexistence checks passed!'
