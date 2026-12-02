[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$ManifestPath = (Join-Path (Split-Path -Parent $PSScriptRoot) 'bucket\llama-cpp-scion-cuda.json'),
    [string]$PreviousTag = 'scion-b12389-2089cd1',
    [string]$CandidateArtifactDir = '',
    [string]$TestRoot = (Join-Path ([System.IO.Path]::GetTempPath()) "scoop-scion-test-$([guid]::NewGuid().ToString('N').Substring(0, 8))")
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Invoke-Captured {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [switch]$AllowFailure
    )
    $outFile = [System.IO.Path]::GetTempFileName()
    $errFile = [System.IO.Path]::GetTempFileName()
    try {
        $quotedArgs = @(
            $Arguments | ForEach-Object {
                if ($_ -eq '') { '""' }
                elseif ($_ -match '[\s"]') { '"' + ($_ -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"' }
                else { $_ }
            }
        )
        $proc = Start-Process -FilePath $FilePath -ArgumentList $quotedArgs -NoNewWindow -Wait -PassThru `
            -RedirectStandardOutput $outFile -RedirectStandardError $errFile
        $stdout = if (Test-Path $outFile) { Get-Content -LiteralPath $outFile -Raw } else { '' }
        $stderr = if (Test-Path $errFile) { Get-Content -LiteralPath $errFile -Raw } else { '' }
        $combined = (($stdout + "`n" + $stderr).Trim())
        if (-not $AllowFailure -and $proc.ExitCode -ne 0) {
            throw "Command '$FilePath $($Arguments -join ' ')' exited with code $($proc.ExitCode):`n$combined"
        }
        return [pscustomobject]@{
            ExitCode = $proc.ExitCode
            Output   = $combined
        }
    }
    finally {
        Remove-Item -LiteralPath $outFile, $errFile -Force -ErrorAction SilentlyContinue
    }
}

function Get-CacheSnapshot {
    param([string[]]$Paths)
    $snap = @{}
    foreach ($p in $Paths) {
        if ($p -and (Test-Path -LiteralPath $p)) {
            $items = Get-ChildItem -LiteralPath $p -Recurse -File -ErrorAction SilentlyContinue |
                Sort-Object FullName |
                ForEach-Object { "$($_.FullName)|$($_.Length)|$($_.LastWriteTimeUtc.Ticks)" }
            $snap[$p] = ($items -join "`n")
        }
        else {
            $snap[$p] = '<missing>'
        }
    }
    return $snap
}

function Assert-CachePreserved {
    param($Before, $After)
    foreach ($key in $Before.Keys) {
        if ($Before[$key] -ne $After[$key]) {
            throw "Cache mutation detected under '$key'!"
        }
    }
}

function Assert-ShimInIsolatedRoot {
    param(
        [Parameter(Mandatory = $true)][string]$CommandName,
        [Parameter(Mandatory = $true)][string]$ShimsDir,
        [string]$ExpectedTargetSubstring
    )
    $cmd = Get-Command $CommandName -ErrorAction SilentlyContinue
    if (-not $cmd) {
        throw "Expected Scoop shim '$CommandName' was not found on PATH."
    }
    $resolved = $cmd.Source
    if (-not $resolved.StartsWith($ShimsDir, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Command '$CommandName' resolved outside isolated shims dir ($ShimsDir): $resolved"
    }
    if ($ExpectedTargetSubstring) {
        $shimPs1 = Join-Path $ShimsDir "$CommandName.ps1"
        $shimCmd = Join-Path $ShimsDir "$CommandName.cmd"
        $shimShim = Join-Path $ShimsDir "$CommandName.shim"
        $content = ''
        foreach ($f in @($shimPs1, $shimCmd, $shimShim)) {
            if (Test-Path -LiteralPath $f) {
                $content += (Get-Content -LiteralPath $f -Raw)
            }
        }
        if ($content -notlike "*$ExpectedTargetSubstring*") {
            throw "Shim '$CommandName' does not point to expected target '$ExpectedTargetSubstring'. Content: $content"
        }
    }
}

function New-SyntheticScionGguf {
    param([Parameter(Mandatory = $true)][string]$OutputPath)
    $pyScript = @'
import struct, sys

def pad(buf, align=32):
    r = len(buf) % align
    return buf + (b"\x00" * (align - r if r else 0))

def pack_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("<Q", len(b)) + b

def kv_str(k: str, v: str) -> bytes:
    return pack_str(k) + struct.pack("<I", 8) + pack_str(v)

def kv_u32(k: str, v: int) -> bytes:
    return pack_str(k) + struct.pack("<II", 4, v)

def kv_f32(k: str, v: float) -> bytes:
    return pack_str(k) + struct.pack("<If", 6, v)

def kv_str_arr(k: str, vs: list[str]) -> bytes:
    return pack_str(k) + struct.pack("<IIQ", 9, 8, len(vs)) + b"".join(pack_str(v) for v in vs)

def kv_f32_arr(k: str, vs: list[float]) -> bytes:
    return pack_str(k) + struct.pack("<IIQ", 9, 6, len(vs)) + struct.pack(f"<{len(vs)}f", *vs)

def kv_i32_arr(k: str, vs: list[int]) -> bytes:
    return pack_str(k) + struct.pack("<IIQ", 9, 5, len(vs)) + struct.pack(f"<{len(vs)}i", *vs)

tokens = ["<unk>", "<s>", "</s>", "h", "i"] + [f"t{i}" for i in range(59)]
tok_types = [3, 3, 3, 1, 1] + [1] * 59
tok_scores = [0.0] * 64
kvs = [
    kv_str("general.architecture", "llama"),
    kv_str("general.name", "tiny-scion-probe"),
    kv_u32("llama.block_count", 1),
    kv_u32("llama.context_length", 128),
    kv_u32("llama.embedding_length", 128),
    kv_u32("llama.feed_forward_length", 128),
    kv_u32("llama.attention.head_count", 2),
    kv_u32("llama.attention.head_count_kv", 2),
    kv_f32("llama.attention.layer_norm_rms_epsilon", 1e-5),
    kv_str("tokenizer.ggml.model", "gpt2"),
    kv_str("tokenizer.ggml.pre", "gpt-2"),
    kv_str_arr("tokenizer.ggml.tokens", tokens),
    kv_f32_arr("tokenizer.ggml.scores", tok_scores),
    kv_str_arr("tokenizer.ggml.merges", []),
    kv_i32_arr("tokenizer.ggml.token_type", tok_types),
    kv_u32("tokenizer.ggml.bos_token_id", 1),
    kv_u32("tokenizer.ggml.eos_token_id", 2),
    kv_u32("tokenizer.ggml.unknown_token_id", 0),
    kv_str("tokenizer.chat_template", "{% for m in messages %}{{ m.content }}{% endfor %}"),
]

f32_one = struct.pack("<f", 0.01)
tensors = [
    ("token_embd.weight", [128, 64], 0, f32_one * (128 * 64)),
    ("output_norm.weight", [128], 0, struct.pack("<f", 1.0) * 128),
    ("output.weight", [128, 64], 0, f32_one * (128 * 64)),
    ("blk.0.attn_norm.weight", [128], 0, struct.pack("<f", 1.0) * 128),
    ("blk.0.attn_q.weight", [128, 128], 0, f32_one * (128 * 128)),
    ("blk.0.attn_k.weight", [128, 128], 0, f32_one * (128 * 128)),
    ("blk.0.attn_v.weight", [128, 128], 0, f32_one * (128 * 128)),
    ("blk.0.attn_output.weight", [128, 128], 0, f32_one * (128 * 128)),
    ("blk.0.ffn_norm.weight", [128], 0, struct.pack("<f", 1.0) * 128),
    # Exercise all 3 Scion custom GGUF tensor types: 142 (Q2_0_G128), 143 (TQ1_0_G128), 147 (Q4_0_G128)
    ("blk.0.ffn_gate.weight", [128, 128], 142, (b"\x00\x3c" + b"\x55" * 32) * 128),
    ("blk.0.ffn_up.weight", [128, 128], 143, (b"\x00\x3c" + b"\x00" * 26) * 128),
    ("blk.0.ffn_down.weight", [128, 128], 147, (b"\x00\x3c" + b"\x88" * 64) * 128),
]

data_chunks = []
offset = 0
infos = []
for name, dims, dtype, raw in tensors:
    info = pack_str(name) + struct.pack("<I", len(dims))
    for d in dims:
        info += struct.pack("<Q", d)
    info += struct.pack("<IQ", dtype, offset)
    infos.append(info)
    padded = pad(raw, 32)
    data_chunks.append(padded)
    offset += len(padded)

header = struct.pack("<4sIQQ", b"GGUF", 3, len(tensors), len(kvs)) + b"".join(kvs) + b"".join(infos)
blob = pad(header, 32) + b"".join(data_chunks)
with open(sys.argv[1], "wb") as f:
    f.write(blob)
'@
    $pyFile = [System.IO.Path]::GetTempFileName() + '.py'
    try {
        Set-Content -LiteralPath $pyFile -Value $pyScript -Encoding utf8
        $res = Invoke-Captured -FilePath 'python' -Arguments @($pyFile, $OutputPath)
        if (-not (Test-Path -LiteralPath $OutputPath)) {
            throw "Failed to create synthetic GGUF: $($res.Output)"
        }
    }
    finally {
        Remove-Item -LiteralPath $pyFile -Force -ErrorAction SilentlyContinue
    }
}

$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path
$ManifestPath = (Resolve-Path -LiteralPath $ManifestPath).Path
$manifestData = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
$TargetVersion = $manifestData.version

$origEnv = @{
    SCOOP       = $env:SCOOP
    SCOOP_GLOBAL = $env:SCOOP_GLOBAL
    SCOOP_CACHE = $env:SCOOP_CACHE
    PATH        = $env:PATH
}
$origUserPath = if ($env:GITHUB_ACTIONS -ne 'true') {
    [Environment]::GetEnvironmentVariable('PATH', 'User')
} else { $null }
$scoopConfigPath = Join-Path $HOME '.config\scoop\config.json'
$origScoopConfig = if ($env:GITHUB_ACTIONS -ne 'true' -and (Test-Path -LiteralPath $scoopConfigPath)) {
    Get-Content -LiteralPath $scoopConfigPath -Raw
} else { $null }

$targetManifestFile = $ManifestPath
if ($CandidateArtifactDir) {
    $candBuildInfoPath = Join-Path $CandidateArtifactDir 'BUILD-INFO.json'
    if (-not (Test-Path -LiteralPath $candBuildInfoPath)) {
        throw "Candidate artifact BUILD-INFO.json not found under $CandidateArtifactDir"
    }
    $candInfo = Get-Content -LiteralPath $candBuildInfoPath -Raw | ConvertFrom-Json
    $candBinZip = Get-ChildItem -LiteralPath $CandidateArtifactDir -Filter "llama-scion-$($candInfo.version)-bin-win-cuda-*.zip" | Select-Object -First 1
    $candCudartZip = Get-ChildItem -LiteralPath $CandidateArtifactDir -Filter "cudart-llama-bin-win-cuda-*.zip" | Select-Object -First 1
    if (-not $candBinZip -or -not $candCudartZip) {
        throw "Missing candidate binary or cudart zip in $CandidateArtifactDir"
    }
    $candManifestObj = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
    $candManifestObj.version = $candInfo.version
    $candManifestObj.architecture.'64bit'.url = @(
        ([uri]::new($candBinZip.FullName)).AbsoluteUri,
        ([uri]::new($candCudartZip.FullName)).AbsoluteUri
    )
    $candManifestObj.architecture.'64bit'.hash = @(
        (Get-FileHash -LiteralPath $candBinZip.FullName -Algorithm SHA256).Hash.ToLower(),
        (Get-FileHash -LiteralPath $candCudartZip.FullName -Algorithm SHA256).Hash.ToLower()
    )
    $stagedCandidateManifest = Join-Path $TestRoot 'candidate-llama-cpp-scion-cuda.json'
    New-Item -ItemType Directory -Force -Path $TestRoot | Out-Null
    $candManifestObj | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $stagedCandidateManifest -Encoding utf8
    $targetManifestFile = $stagedCandidateManifest
    $TargetVersion = $candInfo.version
}

$cacheDirs = @(
    $(if ($env:HF_HOME) { $env:HF_HOME } else { Join-Path $HOME '.cache\huggingface' }),
    $env:HUGGINGFACE_HUB_CACHE,
    $(if ($env:LLAMA_CACHE) { $env:LLAMA_CACHE } else { Join-Path $HOME 'AppData\Local\llama.cpp' })
) | Where-Object { $_ } | Select-Object -Unique
$cacheBefore = Get-CacheSnapshot -Paths $cacheDirs

$serverProc = $null

try {
    $scoopRoot = Join-Path $TestRoot 'scoop'
    $scoopGlobal = Join-Path $TestRoot 'scoop-global'
    $scoopCache = Join-Path $TestRoot 'scoop-cache'
    $tempBucket = Join-Path $TestRoot 'test-bucket'
    New-Item -ItemType Directory -Force -Path $scoopRoot, $scoopGlobal, $scoopCache, (Join-Path $tempBucket 'bucket') | Out-Null

    # Create a scratch git-backed bucket copy containing the previous Scion manifest so
    # scoop install + scoop update exercises the authentic Scoop bucket upgrade path.
    $prevManifestPath = Join-Path $tempBucket 'bucket\llama-cpp-scion-cuda.json'
    if ($CandidateArtifactDir) {
        # Upgrade from current production manifest -> newly built candidate manifest
        Copy-Item -LiteralPath $ManifestPath -Destination $prevManifestPath -Force
        $prevShortSha = ($manifestData.version.Split('-'))[1]
        $initialVersionPattern = [regex]::Escape($prevShortSha)
    }
    else {
        Invoke-Captured -FilePath 'python' -Arguments @(
            '-B', (Join-Path $RepoRoot 'scripts\update_llama_cpp_scion.py'),
            '--tag', $PreviousTag,
            '--output', $prevManifestPath
        ) | Out-Null
        $initialVersionPattern = '12389|2089cd1'
    }
    Invoke-Captured -FilePath 'git' -Arguments @('-C', $tempBucket, 'init', '-b', 'main') | Out-Null
    Invoke-Captured -FilePath 'git' -Arguments @('-C', $tempBucket, 'config', 'user.name', 'Test') | Out-Null
    Invoke-Captured -FilePath 'git' -Arguments @('-C', $tempBucket, 'config', 'user.email', 'test@example.com') | Out-Null
    Invoke-Captured -FilePath 'git' -Arguments @('-C', $tempBucket, 'add', '.') | Out-Null
    Invoke-Captured -FilePath 'git' -Arguments @('-C', $tempBucket, 'commit', '-m', "Initial $PreviousTag") | Out-Null

    $env:SCOOP = $scoopRoot
    $env:SCOOP_GLOBAL = $scoopGlobal
    $env:SCOOP_CACHE = $scoopCache
    # Strip any host Scoop shims so install.ps1 runs strictly in isolated TestRoot
    $cleanPathParts = ($env:PATH -split ';') | Where-Object { $_ -and ($_ -notmatch '(?i)\\scoop\\shims') }
    $env:PATH = $cleanPathParts -join ';'

    $installerRepo = Join-Path $RepoRoot 'target\scoop-installer\install.ps1'
    if (Test-Path -LiteralPath $installerRepo) {
        Write-Host "Bootstrapping isolated Scoop from $installerRepo..."
        & $installerRepo -ScoopDir $scoopRoot -ScoopGlobalDir $scoopGlobal -NoProxy | Out-Null
    }
    else {
        $dlInstaller = Join-Path $TestRoot 'install-scoop.ps1'
        Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/ScoopInstaller/Install/1e2f334083d609986d8c8bc9e31ae8e87c39fab4/install.ps1' -OutFile $dlInstaller
        & $dlInstaller -ScoopDir $scoopRoot -ScoopGlobalDir $scoopGlobal -NoProxy | Out-Null
    }

    $shimsDir = Join-Path $scoopRoot 'shims'
    $env:PATH = "$shimsDir;$($cleanPathParts -join ';')"
    $scoopCmd = Join-Path $shimsDir 'scoop.ps1'
    if (-not (Test-Path -LiteralPath $scoopCmd)) {
        $scoopCmd = Join-Path $shimsDir 'scoop.cmd'
    }

    function Invoke-Scoop {
        param([string[]]$ScoopArgs, [switch]$AllowFailure)
        Write-Host "> scoop $($ScoopArgs -join ' ')"
        if ($scoopCmd.EndsWith('.ps1')) {
            return Invoke-Captured -FilePath 'pwsh' -Arguments (@('-NoProfile', '-File', $scoopCmd) + $ScoopArgs) -AllowFailure:$AllowFailure
        }
        return Invoke-Captured -FilePath $scoopCmd -Arguments $ScoopArgs -AllowFailure:$AllowFailure
    }

    # Ensure Scoop has buckets (install.ps1 pre-adds 'main')
    Invoke-Scoop @('config', 'use_external_7zip', 'false') | Out-Null
    if (-not (Test-Path -LiteralPath (Join-Path $scoopRoot 'buckets\main'))) {
        Invoke-Scoop @('bucket', 'add', 'main') | Out-Null
    }
    if (-not (Test-Path -LiteralPath (Join-Path $scoopRoot 'buckets\versions'))) {
        Invoke-Scoop @('bucket', 'add', 'versions') | Out-Null
    }
    Invoke-Scoop @('bucket', 'add', 'adil-adysh', ([uri]::new($tempBucket).AbsoluteUri)) | Out-Null

    Write-Host '=== Scenario A: Coexistence with standard llama.cpp-cu13 + jq, install older release, upgrade, synthetic GGUF, server, reset, uninstall ==='
    Invoke-Scoop @('install', 'main/jq', 'versions/llama.cpp-cu13') | Out-Null
    Assert-ShimInIsolatedRoot -CommandName 'jq' -ShimsDir $shimsDir -ExpectedTargetSubstring 'apps\jq'
    Assert-ShimInIsolatedRoot -CommandName 'llama-cli' -ShimsDir $shimsDir -ExpectedTargetSubstring 'apps\llama.cpp-cu13'

    $stdVersionOut = (Invoke-Captured -FilePath 'llama-cli' -Arguments @('--version')).Output
    $jqVerBefore = (Invoke-Captured -FilePath 'jq' -Arguments @('--version')).Output

    # Install previous Scion release first to exercise real Scoop upgrade
    Invoke-Scoop @('install', 'adil-adysh/llama-cpp-scion-cuda') | Out-Null

    $prevVerOut = (Invoke-Captured -FilePath 'llama-scion-cli' -Arguments @('--version')).Output
    if ($prevVerOut -notmatch $initialVersionPattern) {
        throw "Expected previous Scion version matching '$initialVersionPattern', got: $prevVerOut"
    }

    # Verify persist/models survives upgrade
    $persistModelsDir = Join-Path $scoopRoot 'persist\llama-cpp-scion-cuda\models'
    New-Item -ItemType Directory -Force -Path $persistModelsDir | Out-Null
    $markerFile = Join-Path $persistModelsDir 'persist-marker.txt'
    Set-Content -LiteralPath $markerFile -Value 'keep-across-upgrade' -Encoding utf8

    # Advance tempBucket to target manifest and run real scoop update + upgrade
    Copy-Item -LiteralPath $targetManifestFile -Destination $prevManifestPath -Force
    Invoke-Captured -FilePath 'git' -Arguments @('-C', $tempBucket, 'add', 'bucket/llama-cpp-scion-cuda.json') | Out-Null
    Invoke-Captured -FilePath 'git' -Arguments @('-C', $tempBucket, 'commit', '-m', "Update to $TargetVersion") | Out-Null
    Invoke-Scoop @('update') | Out-Null
    Invoke-Scoop @('update', 'llama-cpp-scion-cuda') | Out-Null
    $curVerOut = (Invoke-Captured -FilePath 'llama-scion-cli' -Arguments @('--version')).Output
    if ($curVerOut -notmatch [regex]::Escape($TargetVersion.Split('-')[1])) {
        throw "Expected upgraded Scion version ($TargetVersion), got: $curVerOut"
    }
    if ((Get-Content -LiteralPath $markerFile -Raw).Trim() -ne 'keep-across-upgrade') {
        throw "Persist marker was lost or corrupted during upgrade!"
    }

    # Verify required aliases and absence of unaliased collisions in shims dir
    $expectedAliases = @(
        'llama-scion',
        'llama-scion-cli',
        'llama-scion-server',
        'llama-scion-bench',
        'llama-scion-quantize',
        'llama-scion-perplexity',
        'llama-scion-imatrix',
        'llama-scion-tokenize',
        'llama-scion-embedding',
        'llama-scion-rpc-server',
        'llama-scion-gemv-bench'
    )
    foreach ($alias in $expectedAliases) {
        Assert-ShimInIsolatedRoot -CommandName $alias -ShimsDir $shimsDir -ExpectedTargetSubstring 'apps\llama-cpp-scion-cuda'
    }

    # Confirm standard llama-cli still resolves to llama.cpp-cu13, and no stray DLLs or unprefixed Scion EXEs live in shims
    Assert-ShimInIsolatedRoot -CommandName 'llama-cli' -ShimsDir $shimsDir -ExpectedTargetSubstring 'apps\llama.cpp-cu13'
    $strayShims = Get-ChildItem -LiteralPath $shimsDir -File | Where-Object {
        $_.Name -like '*.dll' -or $_.Name -match '^scion-gemv-bench'
    }
    if ($strayShims) {
        throw "Unexpected DLL or unaliased Scion shim leaked into shims dir: $($strayShims.Name -join ', ')"
    }

    # Confirm BoringSSL HTTPS (-hf) compiled in and unrelated tools work
    $helpOut = (Invoke-Captured -FilePath 'llama-scion-cli' -Arguments @('--help')).Output
    if ($helpOut -notmatch '-hf') {
        throw "llama-scion-cli --help does not advertise -hf (BoringSSL HTTPS download support)!"
    }
    Invoke-Captured -FilePath 'llama-scion-bench' -Arguments @('--help') | Out-Null
    $quantHelp = Invoke-Captured -FilePath 'llama-scion-quantize' -Arguments @('--help') -AllowFailure
    if ($quantHelp.Output -notmatch 'allowed quantization types') {
        throw "llama-scion-quantize --help did not print expected usage:`n$($quantHelp.Output)"
    }
    $devRes = Invoke-Captured -FilePath 'llama-scion-cli' -Arguments @('--list-devices')
    Write-Host "Scion --list-devices:`n$($devRes.Output)"

    # Confirm BUILD-INFO.json present inside installed current dir
    $scionCurrent = Join-Path $scoopRoot 'apps\llama-cpp-scion-cuda\current'
    $buildInfoPath = Join-Path $scionCurrent 'BUILD-INFO.json'
    if (-not (Test-Path -LiteralPath $buildInfoPath)) {
        throw "BUILD-INFO.json missing from $scionCurrent"
    }
    $buildInfo = Get-Content -LiteralPath $buildInfoPath -Raw | ConvertFrom-Json
    if ($buildInfo.version -ne $TargetVersion) {
        throw "BUILD-INFO.json version mismatch: $($buildInfo.version) != $TargetVersion"
    }
    if ($CandidateArtifactDir -and [string]$buildInfo.cuda_major -ne '13') {
        throw "Candidate BUILD-INFO.json expected cuda_major=13, got: $($buildInfo.cuda_major)"
    }

    # Synthetic GGUF test with custom Scion types 142 (Q2_0_G128), 143 (TQ1_0_G128), 147 (Q4_0_G128)
    $tinyGguf = Join-Path $TestRoot 'tiny-scion-types.gguf'
    New-SyntheticScionGguf -OutputPath $tinyGguf
    $scionOut = (& llama-scion-completion -m $tinyGguf -ngl 0 -c 128 -n 2 -p 'hi' --no-conversation 2>&1 | Out-String)
    $scionCode = $LASTEXITCODE
    if ($scionCode -ne 0 -or $scionOut -notmatch 'common_perf_print') {
        $directExe = Join-Path $scionCurrent 'llama-completion.exe'
        $directOut = (& $directExe -m $tinyGguf -ngl 0 -c 128 -n 2 -p 'hi' --no-conversation --verbose 2>&1 | Out-String)
        $directCode = $LASTEXITCODE
        throw "llama-scion-completion did not complete inference (shim exit=$scionCode, direct exit=$directCode):`n--- SHIM ---`n$scionOut`n--- DIRECT ---`n$directOut"
    }
    $stdReject = Invoke-Captured -FilePath 'llama-completion' -Arguments @('-m', $tinyGguf, '-ngl', '0', '-c', '128', '-n', '1', '-p', 'hi', '--no-conversation') -AllowFailure
    if ($stdReject.ExitCode -eq 0) {
        throw "Expected standard llama-completion to reject Scion custom tensor types 142/143/147, but it exited 0."
    }

    # Start llama-scion-server on synthetic GGUF and verify /health, /v1/models, /v1/chat/completions, and DLL isolation
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = ($listener.LocalEndpoint).Port
    $listener.Stop()

    $srvExe = Join-Path $scionCurrent 'llama-server.exe'
    $srvLog = Join-Path $TestRoot 'scion-server.log'
    $srvErr = Join-Path $TestRoot 'scion-server.err'
    $serverProc = Start-Process -FilePath $srvExe -ArgumentList @('-m', $tinyGguf, '--host', '127.0.0.1', '--port', "$port", '-ngl', '0', '-c', '128') -NoNewWindow -PassThru -RedirectStandardOutput $srvLog -RedirectStandardError $srvErr

    $ready = $false
    for ($i = 0; $i -lt 40; $i++) {
        if ($serverProc.HasExited) {
            $errText = if (Test-Path $srvErr) { Get-Content $srvErr -Raw } else { '' }
            throw "llama-scion-server exited early ($($serverProc.ExitCode)):`n$errText"
        }
        try {
            $h = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 2
            if ($h.status -eq 'ok') {
                $ready = $true
                break
            }
        }
        catch {
            Start-Sleep -Milliseconds 250
        }
    }
    if (-not $ready) {
        throw "llama-scion-server failed to report /health ok on port $port"
    }

    $modelsResp = Invoke-RestMethod -Uri "http://127.0.0.1:$port/v1/models" -TimeoutSec 5
    if (-not $modelsResp.data -or $modelsResp.data.Count -lt 1) {
        throw "Unexpected /v1/models response from llama-scion-server"
    }

    $chatBody = @{
        model      = $modelsResp.data[0].id
        messages   = @(@{ role = 'user'; content = 'hi' })
        max_tokens = 3
    } | ConvertTo-Json -Depth 4
    $chatResp = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/v1/chat/completions" -ContentType 'application/json' -Body $chatBody -TimeoutSec 10
    if (-not $chatResp.choices -or $chatResp.choices.Count -lt 1) {
        throw "Unexpected /v1/chat/completions response from llama-scion-server"
    }

    # Verify loaded DLL isolation for Scion server process
    $resolvedScionCurrent = (Resolve-Path -LiteralPath $scionCurrent).Path
    $badModules = $serverProc.Modules | Where-Object {
        ($_.ModuleName -match '^(ggml|llama|mtmd|cudart|cublas)') -and
        (-not $_.FileName.StartsWith($resolvedScionCurrent, [System.StringComparison]::OrdinalIgnoreCase))
    }
    if ($badModules) {
        throw "DLL isolation failure! llama-scion-server loaded external runtime DLLs: $($badModules.FileName -join ', ')"
    }

    Stop-Process -Id $serverProc.Id -Force
    $serverProc.WaitForExit()
    $serverProc = $null

    # Confirm standard llama.cpp-cu13 and jq untouched
    if (((Invoke-Captured -FilePath 'llama-cli' -Arguments @('--version')).Output) -ne $stdVersionOut) {
        throw "Standard llama-cli version changed unexpectedly!"
    }
    if (((Invoke-Captured -FilePath 'jq' -Arguments @('--version')).Output) -ne $jqVerBefore) {
        throw "jq version changed unexpectedly!"
    }

    # Test scoop reset + uninstall
    Invoke-Scoop @('reset', 'llama-cpp-scion-cuda') | Out-Null
    Invoke-Scoop @('reset', 'llama.cpp-cu13') | Out-Null
    Assert-ShimInIsolatedRoot -CommandName 'llama-scion-cli' -ShimsDir $shimsDir -ExpectedTargetSubstring 'apps\llama-cpp-scion-cuda'
    Assert-ShimInIsolatedRoot -CommandName 'llama-cli' -ShimsDir $shimsDir -ExpectedTargetSubstring 'apps\llama.cpp-cu13'

    Invoke-Scoop @('uninstall', 'llama-cpp-scion-cuda') | Out-Null
    if (Get-Command 'llama-scion-cli' -ErrorAction SilentlyContinue) {
        throw "llama-scion-cli shim remained after scoop uninstall!"
    }
    Assert-ShimInIsolatedRoot -CommandName 'llama-cli' -ShimsDir $shimsDir -ExpectedTargetSubstring 'apps\llama.cpp-cu13'
    Assert-ShimInIsolatedRoot -CommandName 'jq' -ShimsDir $shimsDir -ExpectedTargetSubstring 'apps\jq'

    Write-Host '=== Scenario B: Reverse install order (Scion first, then standard llama.cpp-cu13) ==='
    Invoke-Scoop @('uninstall', 'llama.cpp-cu13') | Out-Null
    Invoke-Scoop @('install', 'adil-adysh/llama-cpp-scion-cuda') | Out-Null
    Invoke-Scoop @('install', 'versions/llama.cpp-cu13') | Out-Null
    Assert-ShimInIsolatedRoot -CommandName 'llama-scion-cli' -ShimsDir $shimsDir -ExpectedTargetSubstring 'apps\llama-cpp-scion-cuda'
    Assert-ShimInIsolatedRoot -CommandName 'llama-cli' -ShimsDir $shimsDir -ExpectedTargetSubstring 'apps\llama.cpp-cu13'

    Write-Host 'All Scion Scoop lifecycle, synthetic GGUF (142/143/147), server isolation, and coexistence checks passed!'
}
finally {
    if ($serverProc -and -not $serverProc.HasExited) {
        Stop-Process -Id $serverProc.Id -Force -ErrorAction SilentlyContinue
    }
    $env:SCOOP = $origEnv.SCOOP
    $env:SCOOP_GLOBAL = $origEnv.SCOOP_GLOBAL
    $env:SCOOP_CACHE = $origEnv.SCOOP_CACHE
    $env:PATH = $origEnv.PATH
    if ($null -ne $origUserPath -or ($env:GITHUB_ACTIONS -ne 'true')) {
        [Environment]::SetEnvironmentVariable('PATH', $origUserPath, 'User')
    }
    if ($null -ne $origScoopConfig) {
        Set-Content -LiteralPath $scoopConfigPath -Value $origScoopConfig -Encoding utf8
    }
    $cacheAfter = Get-CacheSnapshot -Paths $cacheDirs
    Assert-CachePreserved -Before $cacheBefore -After $cacheAfter
    Remove-Item -LiteralPath $TestRoot -Recurse -Force -ErrorAction SilentlyContinue
}
