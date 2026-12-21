# scoop-bucket

Personal Scoop bucket for CLI tools published by [@adil-adysh](https://github.com/adil-adysh), including `git-explain`, `audio-cpp-cuda`, `llama-cpp-prism-cuda`, and `strata`.

## Add the Bucket

For a fresh setup, add the bucket using the standard `adil-adysh` alias:

```powershell
scoop bucket add adil-adysh https://github.com/adil-adysh/scoop-bucket
```

If you previously added `https://github.com/adil-adysh/scoop-bucket` under the
local alias `hashnode-cli` (check with `scoop bucket list`), `scoop bucket add adil-adysh ...`
will warn that the repository is already registered. Keep your existing
`hashnode-cli` bucket as-is so existing installs stay intact, refresh it with
`scoop update`, and substitute `hashnode-cli/<package>` (or just `<package>` when
the name is unique across your buckets) wherever `adil-adysh/<package>` is shown
below.

## Available Packages

### git-explain

Accessible local explanations for changed source code.

```powershell
# Fresh setup (adil-adysh bucket alias)
scoop install adil-adysh/git-explain

# Existing hashnode-cli bucket alias
scoop install hashnode-cli/git-explain

# Update git-explain
scoop update
scoop update git-explain
```

Once installed, Scoop creates a shim for `git-explain.exe`, allowing you to run:

```powershell
git-explain
# or as a git subcommand
git explain
```

### audio-cpp-cuda (Windows NVIDIA GPU)

The package is built from the official audio.cpp Windows CUDA 13.3 release, with
the matching CUDA runtime archive installed alongside the application. The
manifest updater checks the downloaded archives against GitHub's SHA-256
digests and verifies that the executables and CUDA DLLs are at the archive roots.

Fresh setup (`adil-adysh` bucket alias):

```powershell
scoop bucket add adil-adysh https://github.com/adil-adysh/scoop-bucket
scoop install adil-adysh/audio-cpp-cuda
audiocpp_cli --help
audiocpp_server --ui --ui-management --backend cuda
```

Existing bucket registered as `hashnode-cli`:

```powershell
scoop update
scoop install hashnode-cli/audio-cpp-cuda
# or, if audio-cpp-cuda is unambiguous across your buckets:
scoop install audio-cpp-cuda
audiocpp_cli --help
audiocpp_server --ui --ui-management --backend cuda
```

Upgrading after a new release manifest is published (works for both `adil-adysh`
and `hashnode-cli` setups, since Scoop records the source bucket at install time):

```powershell
scoop update
scoop update audio-cpp-cuda
```

The GGUF model files are downloaded separately and should be kept outside the
Scoop versioned application directory. This package requires an appropriate
NVIDIA GPU and recent driver. The `update-audio-cpp.yml` workflow checks for stable releases daily and on
manual dispatch. Run `scoop update` to refresh the bucket before updating the
package if Scoop has not picked up a new release yet.

### llama-cpp-prism-cuda (PrismML llama.cpp, Windows x64 CUDA 13.3)

[PrismML-Eng/llama.cpp](https://github.com/PrismML-Eng/llama.cpp) is the PrismML fork of `llama.cpp` with support for PrismML's custom low-bit ternary and binary quantization formats (`PTQ1_0`, `PQ2_0`, `PQ1_0`). Standard mainline `llama.cpp` builds fail to load `PTQ1_0` GGUF models with an error such as:

```text
gguf_init_from_reader: tensor 'output.weight' has invalid ggml type 143. should be in [0, 44)
gguf_init_from_reader: failed to read tensor info
llama_model_load: error loading model
```

`llama-cpp-prism-cuda` packages the official upstream PrismML Windows x64 CUDA 13.3 release alongside its matching CUDA 13.3 runtime archive (`cudart64_13.dll`, `cublas64_13.dll`, `cublasLt64_13.dll`) inside its own isolated Scoop directory, and exposes every executable exclusively through `llama-prism*` shims so it coexists cleanly with standard Scoop-managed `llama.cpp` packages.

#### Requirements & Compatibility

- **OS / Architecture**: Windows 10/11 x64 (`64bit`).
- **GPU / CUDA Variant**: NVIDIA CUDA 13.3 build (`sm_75` Turing through `sm_120a`/`sm_121a` Blackwell, including GeForce RTX 5060 Laptop GPU).
- **NVIDIA Driver**: Requires an NVIDIA driver supporting CUDA 13.3 (e.g., R590+/R610+). A system-wide CUDA Toolkit installation is **not** required because the CUDA runtime DLLs are bundled inside the package directory.

#### Install, Update, Reset, and Uninstall

Fresh setup (`adil-adysh` bucket alias):

```powershell
scoop bucket add adil-adysh https://github.com/adil-adysh/scoop-bucket
scoop install adil-adysh/llama-cpp-prism-cuda
```

If you previously registered this bucket as `hashnode-cli`:

```powershell
scoop update
scoop install hashnode-cli/llama-cpp-prism-cuda
```

Lifecycle management:

```powershell
# Update to a newer PrismML release
scoop update
scoop update llama-cpp-prism-cuda

# Reset junctions and shims
scoop reset llama-cpp-prism-cuda

# Uninstall PrismML without affecting standard llama.cpp or cached models
scoop uninstall llama-cpp-prism-cuda
```

#### Coexistence & Namespaced Aliases

All PrismML binaries are exposed exclusively with the `llama-prism*` prefix so standard `llama.cpp` shims (`llama-cli`, `llama-server`, etc.) and DLLs are never overwritten or modified:

| Standard llama.cpp | PrismML llama.cpp | Upstream Executable |
|---|---|---|
| `llama-cli` | `llama-prism-cli` | `llama-cli.exe` |
| `llama-server` | `llama-prism-server` | `llama-server.exe` |
| `llama-bench` | `llama-prism-bench` | `llama-bench.exe` |
| `llama-quantize` | `llama-prism-quantize` | `llama-quantize.exe` |
| `llama-perplexity` | `llama-prism-perplexity` | `llama-perplexity.exe` |
| `llama-imatrix` | `llama-prism-imatrix` | `llama-imatrix.exe` |
| `llama-tokenize` | `llama-prism-tokenize` | `llama-tokenize.exe` |
| `llama-embedding` | `llama-prism-embedding` | `llama-embedding.exe` |
| `llama` | `llama-prism` | `llama.exe` |

Additional tools in the upstream archive (such as `llama-fit-params.exe`, `llama-mtmd-cli.exe`, `ggml-rpc-server.exe`, etc.) follow the same `llama-prism-*` naming convention.

Verify independent command resolution and GPU detection:

```powershell
# Standard llama.cpp
llama-cli --version
llama-server --version

# PrismML llama.cpp
llama-prism-cli --version
llama-prism-server --version
llama-prism-cli --list-devices
```

#### Running PTQ1_0 Models (CLI & Cached GGUFs)

Run directly from Hugging Face (using Bonsai 2.5's recommended thinking sampling settings; note that PrismML `llama-cli` runs interactively by default and uses `-st` / `--single-turn` rather than `-cnv`):

```powershell
llama-prism-cli `
    -hf AtomicChat/Ternary-Bonsai-2.5-27B-Uncensored-GGUF:PTQ1_0 `
    -ngl 99 `
    -c 4096 `
    -fa on `
    --temp 1.0 `
    --top-p 0.95 `
    --top-k 20 `
    --min-p 0
```

Run an already-downloaded GGUF from your existing Hugging Face cache without re-downloading:

```powershell
$model = "$HOME\.cache\huggingface\hub\models--AtomicChat--Ternary-Bonsai-2.5-27B-Uncensored-GGUF\snapshots\500fdfc33ca0baaa2e59230b8d20a9062ab188fa\Ternary-Bonsai-2.5-27B-Uncensored-PTQ1_0.gguf"

llama-prism-cli -m $model -ngl 99 -c 4096 -fa on --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0
```

#### Inference Server

Start the PrismML OpenAI-compatible HTTP server bound to localhost on a dedicated port (for example `8081` to avoid conflicting with a standard `llama-server` instance) with `-np 1` to keep KV cache memory bounded on 8 GB GPUs:

```powershell
llama-prism-server `
    -hf AtomicChat/Ternary-Bonsai-2.5-27B-Uncensored-GGUF:PTQ1_0 `
    -ngl 99 `
    -c 4096 `
    -np 1 `
    --host 127.0.0.1 `
    --port 8081
```

#### Known Limitations & Troubleshooting

- **8 GB VRAM Budget (e.g., RTX 5060 Laptop GPU)**: Although `Ternary-Bonsai-2.5-27B-Uncensored-PTQ1_0.gguf` is 5.99 GB on disk, runtime compute buffers, KV cache, and Windows desktop GPU usage can push total VRAM usage near or past 8 GB—especially in server mode where automatic parallelism (`-np -1`) defaults to multiple slots, or with large `-c` context sizes. Pass `-np 1` to `llama-prism-server`, keep `-c` moderate (e.g., `4096`), or use `llama-prism-fit-params -m <model> -c 4096 -fa on -np 1` to compute a safe `-ngl` layer count.
- **No GPU listed by `--list-devices`**: Confirm your NVIDIA driver supports CUDA 13.3 (`nvidia-smi`), and run `scoop reset llama-cpp-prism-cuda` if shims/junctions were disturbed.
- **Model cache location**: Keep downloaded GGUF files in your Hugging Face cache or outside Scoop's versioned app directory so `scoop update`, `scoop reset`, and `scoop uninstall` never touch them.

### llama-cpp-scion-cuda (Scion llama.cpp, Windows x64 CUDA 13)

`llama-cpp-scion-cuda` packages the [`sky-is-green/loom-llama.cpp`](https://github.com/sky-is-green/loom-llama.cpp) (formerly `scion-llama.cpp`) inference runtime — currently pinned to the final `scion-base` commit `6e68e96` (`b12399-6e68e96`) after upstream rewrote `loom-base` history — with custom Scion GGUF tensor types (`Q2_0_G128` = 142, `TQ1_0_G128` = 143, `Q4_0_G128` = 147), correction tensor support (`.lora_a`/`.lora_b`), MTP speculative decoding, FlashAttention, BoringSSL HTTPS (`-hf` downloads), and native NVIDIA Blackwell (`sm_120a`, `sm_121a`, `sm_103`) + Ampere/Ada (`sm_86`, `sm_89`) + PTX forward-compatible (`sm_75`, `sm_80`, `sm_90`) CUDA 13 support.

Upstream `scion-v1.0.0` only ships a CUDA 12.4 preview archive that omits `libssl-3-x64.dll` / `libcrypto-3-x64.dll` (`0xC0000135` on clean Windows), targets `sm_75..sm_89` without native `sm_120a`, and disables FlashAttention. This package distributes clean, patch-free builds compiled against pinned CUDA `13.5.0` via [`.github/workflows/build-llama-cpp-scion.yml`](.github/workflows/build-llama-cpp-scion.yml) using generic CUDA 13 archives (`llama-scion-*-bin-win-cuda-13-x64.zip` + `cudart-llama-bin-win-cuda-13-x64.zip`) with `BUILD-INFO.json` and `SHA256SUMS.txt` provenance. See [docs/CUDA_BUILD_INFRASTRUCTURE.md](docs/CUDA_BUILD_INFRASTRUCTURE.md) for toolchain and driver compatibility details.

#### Requirements & Compatibility

- Windows x64 (`x86_64`)
- NVIDIA GPU with an R580+ driver (`>= 580.65`) supporting CUDA 13 minor-version compatibility (CUDA runtime DLLs `cudart64_13.dll`, `cublas64_13.dll`, and `cublasLt64_13.dll` are bundled privately inside the Scoop app directory; see [docs/CUDA_BUILD_INFRASTRUCTURE.md](docs/CUDA_BUILD_INFRASTRUCTURE.md) for native SASS vs. PTX JIT caveats).

#### Install, Update, Reset, and Uninstall

```powershell
# Install Scion alongside standard llama.cpp-cu13 or llama-cpp-prism-cuda
scoop install adil-adysh/llama-cpp-scion-cuda

# Update to a newer release
scoop update llama-cpp-scion-cuda

# Reset junctions and shims
scoop reset llama-cpp-scion-cuda

# Uninstall without affecting standard llama.cpp, PrismML, Strata, or HF caches
scoop uninstall llama-cpp-scion-cuda
```

#### Coexistence & Namespaced Aliases

All Scion executables are exposed strictly under the `llama-scion*` namespace (49 tools including `llama-scion`, `llama-scion-cli`, `llama-scion-server`, `llama-scion-bench`, `llama-scion-quantize`, `llama-scion-perplexity`, `llama-scion-imatrix`, `llama-scion-tokenize`, `llama-scion-embedding`, `llama-scion-rpc-server`, and `llama-scion-gemv-bench`) so `llama-*` (`llama.cpp-cu13`), `llama-prism*` (`llama-cpp-prism-cuda`), and `strata` coexist cleanly:

```powershell
llama-cli --version        # Standard llama.cpp
llama-prism-cli --version  # PrismML llama.cpp
llama-scion-cli --version  # Scion llama.cpp
strata --version           # Strata Control CLI
```

#### Running Scion Models & Known GGUF Compatibility

- Native Scion GGUFs with types `142` (`Q2_0_G128`), `143` (`TQ1_0_G128`), and `147` (`Q4_0_G128`) run directly on GPU/CPU, e.g. on 8 GB VRAM laptops using `-ncmoe 25` or `--cpu-moe`:
  ```powershell
  llama-scion-cli -m path\to\Scion-35B-A3B.gguf -ngl 99 -ncmoe 25 -fa on -c 4096 -st -p "Hello"
  ```
- Optional MTP speculative decoding uses `-md path\to\Scion-35B-A3B-mtp-drafter.gguf`.
- **Legacy type 43 note**: Older `Scion-35B-A3B-PQ2_0-corr.gguf` uploads store `.lora_a`/`.lora_b` correction tensors as legacy GGUF type `43`, which upstream `scion-base` reassigned to `F8_E4M3`. Retype them losslessly (`43 -> 142`) with upstream [`scripts/scion/retype_gguf.py`](https://github.com/sky-is-green/loom-llama.cpp/blob/6e68e96ae39fe31eb5680cd020bf1320e9a4d31e/scripts/scion/retype_gguf.py) before running.

#### Inference Server

```powershell
llama-scion-server -m path\to\Scion-35B-A3B.gguf -ngl 99 -ncmoe 25 -fa on --host 127.0.0.1 --port 8082
```

Exposes `/health`, `/v1/models`, and OpenAI-compatible `/v1/chat/completions`.

### strata (Strata Control CLI, Windows x64)

[Strata](https://github.com/Niko1221/Strata) is a local AI inference runtime and orchestration CLI supporting hardware-specific CUDA/HIP/SYCL/Metal engines, hybrid CPU/GPU MoE execution, speculative decoding (DFlash2 / Native MTP), and OpenAI/Anthropic-compatible serving.

`strata` in this bucket packages the official upstream Windows x64 Control CLI archive (`strata-control-*-windows-x86_64.zip`, with its private bundled Python 3.12 runtime) and exposes the `strata` Scoop shim while keeping internal engine binaries and Python helpers out of global `PATH`.

#### Ownership & Self-Update Boundary

- **Scoop owns the `strata` Control CLI**: `scoop install`, `scoop update strata`, `scoop reset strata`, and `scoop uninstall strata` manage the CLI version inside Scoop's app directory.
- **Strata owns inference engines and models**: Strata downloads, cryptographically verifies (Ed25519 signed feed + per-file SHA-256), and test-starts hardware-specific engines (`strata-engine`, `strata-hy4`, `strata-inkling`) into `%LOCALAPPDATA%\Strata\components\engine`.
- **Self-handover and CLI self-update prevention**: The Scoop wrapper (`bin\strata-scoop.cmd`) sets `STRATA_NO_HANDOVER=1` for each invocation so `components\control\active.json` never hijacks the Scoop-managed CLI, and passes `--no-control` to `strata update` / `strata components update` so Strata updates only engine components while Scoop handles Control CLI upgrades. Engine signature verification remains fully enabled.

#### Requirements & Compatibility

- **OS / Architecture**: Windows 10/11 x64 (`64bit`).
- **GPU / CUDA Variant**: On NVIDIA GPUs, Strata detects the GPU and driver and selects either `cuda-cuda13` (`sm_75` through Blackwell `sm_120`/`compute_120`, requires NVIDIA driver `>= 580.65`) or `cuda-cuda12`. No system-wide CUDA Toolkit installation is required.
- **Standalone / Desktop Coexistence**: If you previously installed Strata via upstream `install.ps1` (`%LOCALAPPDATA%\Strata\terminal\current\bin` on user `PATH`), verify command precedence with `Get-Command strata -All`. Scoop never overwrites `%LOCALAPPDATA%\Strata\terminal`.

#### Install, Update, Reset, and Uninstall

```powershell
# Install
scoop bucket add adil-adysh https://github.com/adil-adysh/scoop-bucket
scoop install adil-adysh/strata

# Update Control CLI via Scoop
scoop update
scoop update strata

# Reset Scoop junctions and shim
scoop reset strata

# Uninstall Control CLI (preserves %LOCALAPPDATA%\Strata and %APPDATA%\Strata)
scoop uninstall strata
```

#### Component Management, Hardware Detection, and Inference

```powershell
# Check CLI version and component health
strata --version
strata doctor

# Inspect hardware detection and available signed engine updates (read-only)
strata update --check

# Install or update the signed GPU engine component (Control CLI remains Scoop-managed)
strata update --yes
strata components engines

# Plan or launch a model (example: cached Qwen3.6-35B-A3B GGUF on port 8083)
strata launch --plan --family qwen36 --model-path "<path-to-Qwen3.6-35B-A3B.gguf>" --context 4096 --vision off
strata launch --family qwen36 --model-path "<path-to-Qwen3.6-35B-A3B.gguf>" --context 4096 --vision off --tune skip --port 8083 --yes --no-tui

# Check running server status and stop cleanly
strata launch --status
strata launch --stop
```

#### Persistent Data & Cache Locations

| Category | Location | Owner / Lifecycle |
|---|---|---|
| Control CLI & bundled Python | `%USERPROFILE%\scoop\apps\strata\<version>` | Scoop (`update`, `reset`, `uninstall`) |
| Downloaded engine components & `.updates` | `%LOCALAPPDATA%\Strata\components` (`STRATA_COMPONENTS_DIR`) | Strata (`strata update`, `strata components ...`); preserved across Scoop operations |
| Models & launch data | `%LOCALAPPDATA%\Strata\Strata-data` (`STRATA_DATA_DIR`), `%LOCALAPPDATA%\Strata\install` | User / Strata; preserved across Scoop operations |
| Settings, profiles & presets | `%APPDATA%\Strata\settings.json`, `profiles\`, `launch-presets\` | User / Strata; preserved across Scoop operations |
| Runtime logs & state | `%LOCALAPPDATA%\Strata\launch`, `runtime\`, `tuning\` | Strata; preserved across Scoop operations |

Existing Hugging Face (`%USERPROFILE%\.cache\huggingface`) and `llama.cpp` model caches are never moved, modified, or deleted by `strata`.

#### Known Limitations & Troubleshooting

- **Scion GGUF format incompatibility**: Official upstream `Niko1221/Strata` defines GGML type IDs `143` (`PTQ1_0`) and `147` (`TQP5`) for Agention trellis models and does not support Scion's `Q2_0_G128` (`142`), `TQ1_0_G128` (`143`), or `Q4_0_G128` (`147`) GGUF models. Use `llama-cpp-scion-cuda` for Scion models.
- **No engine installed yet**: `strata launch` or `strata update` downloads and verifies the GPU engine on first use (~513 MB download / 764 MB unpacked for `windows-x86_64-cuda-cuda13`).

## Maintainer Automation

The manifests in this bucket are managed and kept up to date automatically:
- **`git-explain` Updater**: A scheduled GitHub Actions workflow runs daily (and can be triggered manually via `workflow_dispatch`) to detect new stable GitHub releases (`vX.Y.Z`).
- **Integrity & Verification**: Before updating `bucket/git-explain.json`, the automation validates release metadata (ignoring drafts and prereleases), verifies allowlisted archive URLs, checks SHA256 checksums from `SHA256SUMS.txt`, downloads and verifies the archive digest, and performs an atomic update to prevent downgrades or broken manifests.
- **Continuous Integration**: Every push, pull request, and manual dispatch runs:
  - Automated test suites (`scripts/test_update_git_explain.py`) verifying manifest metadata, strict semver parsing, error handling, failure preservation, and workflow linting via `actionlint`.
  - An automated disposable Windows runner job (`windows-latest`) that bootstraps Scoop in an isolated runner temporary directory, registers the local bucket checkout, installs `adil-adysh/git-explain` (honoring the Git dependency), verifies both `git-explain -h` and `git explain -h` execution against the generated shim, and confirms clean uninstallation and shim removal.
- **`llama-cpp-prism-cuda` Updater & CI**: `.github/workflows/update-llama-cpp-prism.yml` runs daily via `scripts/update_llama_cpp_prism.py` to track stable `PrismML-Eng/llama.cpp` releases (`prism-b<build>-<sha>`), verify paired Windows x64 CUDA 13.3 binary and `cudart` archives and SHA-256 digests, and enforce `llama-prism*` alias namespacing. `.github/workflows/test-llama-cpp-prism.yml` runs `scripts/test_update_llama_cpp_prism.py` and `scripts/test_llama_cpp_prism_scoop.ps1` on `windows-latest` to validate install, upgrade, reset, uninstall, and bidirectional coexistence with `versions/llama.cpp-cu13`.
- **`llama-cpp-scion-cuda` Builder, Updater & CI**: See [docs/CUDA_BUILD_INFRASTRUCTURE.md](docs/CUDA_BUILD_INFRASTRUCTURE.md) for the full upstream-aligned (`ggml-org/llama.cpp`) CUDA 13 build, caching, and release design. Centralized configuration lives in [config/cuda-toolchain.json](config/cuda-toolchain.json) and [config/packages.json](config/packages.json). `.github/workflows/build-llama-cpp-scion.yml` runs [`reusable-cuda-windows-build.yml`](.github/workflows/reusable-cuda-windows-build.yml) with pinned CUDA `13.5.0`, `ggml-org/ccache-action@v1.2.24`, shared verified BoringSSL + CUDA redistrib caches (< 8 GB repo budget), generic CUDA 13 archives (`llama-scion-*-bin-win-cuda-13-x64.zip` + `cudart-llama-bin-win-cuda-13-x64.zip`), `BUILD-INFO.json` + `SHA256SUMS.txt` provenance, and [`reusable-scoop-lifecycle.yml`](.github/workflows/reusable-scoop-lifecycle.yml) staging verification before releasing or promoting `bucket/llama-cpp-scion-cuda.json`.
- **`strata` Engine Validation, Updater & CI**: `.github/workflows/update-strata.yml` runs daily via `scripts/update_strata.py` to track stable `Niko1221/Strata` releases (`vX.Y.Z`), cross-verify `install-manifest.txt`, `SHA256SUMS.txt`, and GitHub release digests, and validate the Control archive layout and `--no-control` / `STRATA_NO_HANDOVER` protocol invariants. `.github/workflows/test-strata.yml` validates the Scoop lifecycle (`install` -> upgrade -> reset -> uninstall) on `windows-latest`, and `.github/workflows/build-strata-engine.yml` validates building `Niko1221/Strata` `engine/` against the shared CUDA 13.5.0 toolchain cache (`validation_only`, preserving upstream Ed25519-signed runtime downloads).
- **Upstream Infrastructure Monitor & Self-Tests**: `.github/workflows/check-upstream-infra.yml` tracks workflow/action/CUDA changes in `ggml-org/llama.cpp`, and `.github/workflows/test-cuda-infra.yml` verifies `scripts/test_cuda_infra.py` and `actionlint`.
