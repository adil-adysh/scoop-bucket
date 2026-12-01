$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$env:SCOOP = Join-Path $env:RUNNER_TEMP 'audio-scoop'
$env:SCOOP_GLOBAL = Join-Path $env:RUNNER_TEMP 'audio-scoop-global'
$cacheDir = Join-Path $env:RUNNER_TEMP 'audio-scoop-cache'
& ./target/scoop-installer/install.ps1 -ScoopDir $env:SCOOP -ScoopGlobalDir $env:SCOOP_GLOBAL -ScoopCacheDir $cacheDir -RunAsAdmin
$shims = Join-Path $env:SCOOP 'shims'
$env:PATH = "$shims;$env:PATH"

$manifest = 'bucket/audio-cpp-cuda.json'
$candidate = Get-Content -Raw $manifest
$candidateVersion = ($candidate | ConvertFrom-Json).version
$testBucket = Join-Path $env:RUNNER_TEMP 'audio-test-bucket'
New-Item -Type Directory (Join-Path $testBucket 'bucket') | Out-Null
python -B scripts/update_audio_cpp.py --tag v0.9.6 --output (Join-Path $testBucket $manifest)
git -C $testBucket init -b main
git -C $testBucket add -- $manifest
git -C $testBucket -c user.name=CI -c user.email=ci@example.invalid commit -m 'Publish audio.cpp 0.9.6'

function Assert-AudioInstall([string]$Version) {
    $app = Join-Path $env:SCOOP "apps/audio-cpp-cuda/$Version"
    $current = Join-Path $env:SCOOP 'apps/audio-cpp-cuda/current'
    $active = Get-Item -LiteralPath $current
    if ($active.LinkTarget -ne $app) {
        throw "Expected active directory $app, got $($active.LinkTarget)"
    }
    foreach ($file in @('audiocpp_cli.exe', 'audiocpp_server.exe', 'ggml-cuda.dll', 'cudart64_13.dll', 'cublas64_13.dll', 'cublasLt64_13.dll', 'cufft64_12.dll')) {
        if (-not (Test-Path -LiteralPath (Join-Path $app $file) -PathType Leaf)) {
            throw "Missing installed file $file"
        }
    }
    & (Join-Path $shims 'audiocpp_cli.exe') --help
    & (Join-Path $shims 'audiocpp_server.exe') --help
    Write-Host "Verified audio-cpp-cuda $Version"
}

scoop bucket add adil-adysh ([Uri]$testBucket).AbsoluteUri
scoop install adil-adysh/audio-cpp-cuda
Assert-AudioInstall '0.9.6'

Set-Content -LiteralPath (Join-Path $testBucket $manifest) -Value $candidate -NoNewline -Encoding utf8
git -C $testBucket add -- $manifest
git -C $testBucket -c user.name=CI -c user.email=ci@example.invalid commit -m "Publish audio.cpp $candidateVersion"
scoop update
scoop update audio-cpp-cuda
Assert-AudioInstall $candidateVersion

scoop uninstall audio-cpp-cuda
foreach ($command in @('audiocpp_cli', 'audiocpp_server')) {
    if (Get-ChildItem -LiteralPath $shims -Filter "$command.*") {
        throw "Scoop left a shim for $command"
    }
}
if (Test-Path -LiteralPath (Join-Path $env:SCOOP 'apps/audio-cpp-cuda/current')) {
    throw 'Scoop left the active audio-cpp-cuda installation'
}
