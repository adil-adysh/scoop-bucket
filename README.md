# scoop-bucket

Personal Scoop bucket for CLI tools published by [@adil-adysh](https://github.com/adil-adysh), including `git-explain`, `audio-cpp-cuda`, and `llama-cpp-prism-cuda`.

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

### llama-cpp-scion-cuda (Scion llama.cpp, Windows x64 CUDA 13.3)

`llama-cpp-scion-cuda` packages the [`sky-is-green/scion-llama.cpp`](https://github.com/sky-is-green/scion-llama.cpp) inference runtime (`scion-base` branch) with custom Scion GGUF tensor types (`Q2_0_G128` = 142, `TQ1_0_G128` = 143, `Q4_0_G128` = 147), correction tensor support (`.lora_a`/`.lora_b`), MTP speculative decoding, FlashAttention, BoringSSL HTTPS (`-hf` downloads), and native NVIDIA Blackwell (`sm_120a`) + Ampere/Ada (`sm_86`, `sm_89`) + PTX forward-compatible (`sm_75`, `sm_80`, `sm_90`) CUDA 13.3 support.

Upstream `scion-v1.0.0` only ships a CUDA 12.4 preview archive that omits `libssl-3-x64.dll` / `libcrypto-3-x64.dll` (`0xC0000135` on clean Windows), targets `sm_75..sm_89` without native `sm_120a`, and disables FlashAttention. This package distributes clean, patch-free builds from pinned upstream commits generated via [`.github/workflows/build-llama-cpp-scion.yml`](.github/workflows/build-llama-cpp-scion.yml) with `BUILD-INFO.json` and `SHA256SUMS.txt` provenance.

#### Requirements & Compatibility

- Windows x64 (`x86_64`)
- NVIDIA GPU with a driver supporting CUDA 13.3 (CUDA runtime DLLs `cudart64_13.dll`, `cublas64_13.dll`, and `cublasLt64_13.dll` are bundled privately inside the Scoop app directory)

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
```

#### Running Scion Models & Known GGUF Compatibility

- Native Scion GGUFs with types `142` (`Q2_0_G128`), `143` (`TQ1_0_G128`), and `147` (`Q4_0_G128`) run directly on GPU/CPU, e.g. on 8 GB VRAM laptops using `-ncmoe 25` or `--cpu-moe`:
  ```powershell
  llama-scion-cli -m path\to\Scion-35B-A3B.gguf -ngl 99 -ncmoe 25 -fa on -c 4096 -st -p "Hello"
  ```
- Optional MTP speculative decoding uses `-md path\to\Scion-35B-A3B-mtp-drafter.gguf`.
- **Legacy type 43 note**: Older `Scion-35B-A3B-PQ2_0-corr.gguf` uploads store `.lora_a`/`.lora_b` correction tensors as legacy GGUF type `43`, which upstream `scion-base` reassigned to `F8_E4M3`. Retype them losslessly (`43 -> 142`) with upstream [`scripts/scion/retype_gguf.py`](https://github.com/sky-is-green/scion-llama.cpp/blob/scion-base/scripts/scion/retype_gguf.py) before running.

#### Inference Server

```powershell
llama-scion-server -m path\to\Scion-35B-A3B.gguf -ngl 99 -ncmoe 25 -fa on --host 127.0.0.1 --port 8082
```

Exposes `/health`, `/v1/models`, and OpenAI-compatible `/v1/chat/completions`.

## Maintainer Automation
- **`.github/workflows/build-llama-cpp-scion.yml` & `.github/workflows/update-llama-cpp-scion.yml`**: Clean CUDA 13.3 (`sm_120a` + BoringSSL) artifact builder and daily manifest updater (`scripts/update_llama_cpp_scion.py`).

The manifests in this bucket are managed and kept up to date automatically:
- **`git-explain` Updater**: A scheduled GitHub Actions workflow runs daily (and can be triggered manually via `workflow_dispatch`) to detect new stable GitHub releases (`vX.Y.Z`).
- **Integrity & Verification**: Before updating `bucket/git-explain.json`, the automation validates release metadata (ignoring drafts and prereleases), verifies allowlisted archive URLs, checks SHA256 checksums from `SHA256SUMS.txt`, downloads and verifies the archive digest, and performs an atomic update to prevent downgrades or broken manifests.
- **Continuous Integration**: Every push, pull request, and manual dispatch runs:
  - Automated test suites (`scripts/test_update_git_explain.py`) verifying manifest metadata, strict semver parsing, error handling, failure preservation, and workflow linting via `actionlint`.
  - An automated disposable Windows runner job (`windows-latest`) that bootstraps Scoop in an isolated runner temporary directory, registers the local bucket checkout, installs `adil-adysh/git-explain` (honoring the Git dependency), verifies both `git-explain -h` and `git explain -h` execution against the generated shim, and confirms clean uninstallation and shim removal.
- **`llama-cpp-prism-cuda` Updater & CI**: `.github/workflows/update-llama-cpp-prism.yml` runs daily via `scripts/update_llama_cpp_prism.py` to track stable `PrismML-Eng/llama.cpp` releases (`prism-b<build>-<sha>`), verify paired Windows x64 CUDA 13.3 binary and `cudart` archives and SHA-256 digests, and enforce `llama-prism*` alias namespacing. `.github/workflows/test-llama-cpp-prism.yml` runs `scripts/test_update_llama_cpp_prism.py` and `scripts/test_llama_cpp_prism_scoop.ps1` on `windows-latest` to validate install, upgrade, reset, uninstall, and bidirectional coexistence with `versions/llama.cpp-cu13`.
