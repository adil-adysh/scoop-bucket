# Windows CUDA 13 Build, Caching & Automated Release Infrastructure

This document describes the centralized Windows x64 CUDA 13 build, caching, packaging, validation, and release automation architecture used in `adil-adysh/scoop-bucket`.

---

## 1. Overview & Design Principles

The bucket adopts proven patterns from mainline [`ggml-org/llama.cpp`](https://github.com/ggml-org/llama.cpp) and shares them across `llama.cpp` forks and sibling CUDA engines (`llama-cpp-scion-cuda` and `strata`) via declarative configuration and reusable workflows:

- **Single source of truth for toolchain & package build definitions**: [`config/cuda-toolchain.json`](../config/cuda-toolchain.json) and [`config/packages.json`](../config/packages.json).
- **Generic CUDA 13 packaging**: One production CUDA 13 binary + CUDA runtime archive per applicable release (`-bin-win-cuda-13-x64.zip` + `cudart-llama-bin-win-cuda-13-x64.zip`) compiled with one pinned CUDA Toolkit (`13.5.0`), eliminating separate CUDA `13.1`/`13.2`/`13.3` package sprawl.
- **No blind rebuilds**: [`scripts/build_orchestrator.py`](../scripts/build_orchestrator.py) compares upstream commit SHA, `config_hash` (SHA-256 of resolved toolchain + CMake + dependencies), and published release metadata before launching any `windows-2022` build.
- **Three-tier shared caching inside the free 10 GB quota (< 8 GB target)**:
  1. **Shared CUDA Toolkit cache** (`cuda-toolkit-win-x64-13.5-<redist_hash>`): downloaded selectively via NVIDIA `redistrib_13.5.0.json`, SHA-256 verified, and reused across Scion and Strata.
  2. **Shared BoringSSL source cache** (`deps-boringssl-0.20261105.0-...`): SHA-256 verified source tarball injected via `-DFETCHCONTENT_SOURCE_DIR_BORINGSSL` so `cmake` never re-clones BoringSSL over the network.
  3. **Per-package compiler cache (`ccache`)** using upstream [`ggml-org/ccache-action@v1.2.24`](https://github.com/ggml-org/ccache-action) (`variant: ccache`, `max-size: 2.5G`, `evict-old-files: 1d`).
- **Safety gate before release promotion**: For Scoop-distributed forks (`llama-cpp-scion-cuda`), `publish-and-promote` only creates the GitHub release, SLSA/build provenance attestation, and Scoop manifest commit **after** Windows build smoke tests and Scoop install/upgrade/reset/coexistence/uninstall validation succeed.

---

## 2. Upstream Reference & Attribution

Infrastructure in `.github/actions/` and `.github/workflows/` is adapted from **`ggml-org/llama.cpp`** (MIT License) at commit:

```text
ee4671584cbb7da8a281e7ee846c61083fb63f58 (2026-12-02T17:46:17Z)
```

Recorded and monitored automatically by [`config/cuda-toolchain.json`](../config/cuda-toolchain.json) (`upstream_reference`) and [`.github/workflows/check-upstream-infra.yml`](../.github/workflows/check-upstream-infra.yml).

### Upstream Adoption vs. Intentional Deviations

| Component | Upstream (`ggml-org/llama.cpp`) | Bucket Adaptation & Reason |
|---|---|---|
| Runner image | `windows-2022` | **Adopted directly** (`windows-2022` with VS 2022 + `vcvarsall.bat x64`). |
| Generator & linker/compiler | `Ninja Multi-Config` + MSVC `vcvarsall.bat x64` | **Adopted directly** (`CMAKE_BUILD_TYPE=Release`, `CMAKE_CONFIGURATION_TYPES=Release`). |
| CUDA Toolkit provisioning | `.github/actions/windows-setup-cuda` (`13.5.37` redistrib JSON) | **Adapted**: keeps exact `13.5.0` manifest URL + 11 components, enforces SHA-256 verification and Zip-Slip checks in Python (`cuda_toolkit_provision.py`), and caches `${CUDA_ROOT}` across Scion and Strata. |
| Compiler caching | `ggml-org/ccache-action@v1.2.24` (`variant: ccache`, `max-size: 1G`) | **Adapted**: retains `ggml-org/ccache-action@v1.2.24` (Commit `f09c25b45002a07be2955cbe52e8cee55643f89d`), raises `max-size` to `2.5G` per package to accommodate multi-arch CUDA fatbins, adds `CMAKE_CUDA_COMPILER_LAUNCHER=ccache` with automatic fallback if `nvcc`+`ccache` fails, and pairs with upstream `.github/actions/ccache-clear`. |
| CUDA architectures | `75-virtual;80-virtual;86-real;89-real;90-virtual;103-real;120a-real;121a-real` | **Adopted directly** in `config/cuda-toolchain.json` for Scion (preserves native Blackwell `120a-real` SASS). Strata overrides to upstream Strata targets (`75-real;86-real;89-real;120-real;120-virtual`). |
| CUDA runtime DLLs & archive naming | `cudart64_13.dll`, `cublas64_13.dll`, `cublasLt64_13.dll` packaged as `llama-<tag>-bin-win-cuda-13.5-x64.zip` + `cudart-llama-bin-win-cuda-13.5-x64.zip` | **Adapted (generic CUDA 13 naming)**: bundles the exact same 3 CUDA 13.5.0 DLLs, but names archives `llama-scion-<version>-bin-win-cuda-13-x64.zip` and `cudart-llama-bin-win-cuda-13-x64.zip` so Scoop distributes one stable CUDA 13 package across minor toolkit updates. |
| Release attestation | `actions/attest@v4` | **Adopted directly** (`reusable-release-promote.yml`). |
| HTTPS support | Upstream uses OpenSSL or `-DLLAMA_OPENSSL=OFF` | **Intentional deviation for Scion**: bundles statically linked BoringSSL (`0.20261105.0`, `-DLLAMA_BUILD_BORINGSSL=ON`) so `llama-scion* -hf` works without external `libssl-3-x64.dll` / `libcrypto-3-x64.dll` runtime dependencies. |
| Release gate & Scoop promotion | Upstream publishes directly to draft/release | **Intentional extension**: validates built archives with Scoop lifecycle (`install` -> `upgrade` -> `reset` -> `uninstall`) and checks `BUILD-INFO.json` before release publish and `bucket/llama-cpp-scion-cuda.json` promotion. |
| Strata Engine validation | Upstream `llama.cpp` does not build Strata | **Intentional extension**: `build-strata-engine.yml` compiles `Niko1221/Strata` `engine/` with `-DSTRATA_KEEP_SYMBOLS=ON` (`/Z7` for `ccache` compatibility) as `validation_only`, never overriding Strata's Ed25519-signed runtime downloads. |

---

## 3. Centralized Configuration Architecture

```text
config/
  cuda-toolchain.json   # Shared CUDA 13.5.0 pin, components, runtime DLLs, BoringSSL pin, archs, action SHAs, cache budgets
  packages.json         # Per-package CMake flags, targets, required binaries, publish_mode, optional overrides
scripts/
  toolchain_config.py         # Resolves merged plan + deterministic config_hash + ccache_key
  cuda_toolkit_provision.py   # Downloads & SHA-256 verifies CUDA redistrib components cleanly (Zip-Slip safe)
  build_orchestrator.py       # Decides should_build, build_number, rebuild_number (-rN), provenance JSON
  package_build_artifacts.py  # Packs flat zips, checks forbidden PE imports, writes BUILD-INFO.json & SHA256SUMS.txt
  enforce_cache_budget.py     # Category-capped pruning keeping aggregate GitHub Actions cache <= 8.0 GB
  check_upstream_infra.py     # Detects ggml-org/llama.cpp build/CUDA workflow changes & toolkit bumps
```

### Package Policies

| Package (`config/packages.json`) | Source Repo / Subdir | `publish_mode` | `ccache` `max_size` | Architecture Override |
|---|---|---|---|---|
| `llama-cpp-scion-cuda` | `sky-is-green/loom-llama.cpp` (`.`, pinned `6e68e96`) | `release_and_scoop` | `2.5G` | Uses toolchain default (includes `120a-real`) |
| `strata` | `Niko1221/Strata` (`engine`) | `validation_only` | `2.5G` | `75-real;86-real;89-real;120-real;120-virtual` |

---

## 4. Generic CUDA 13 Packaging & NVIDIA Driver Compatibility

### Toolkit vs. Runtime vs. Driver Version

It is critical to separate these four versions:

1. **Build CUDA Toolkit (`13.5.0`)**: Pinned in `config/cuda-toolchain.json` (`cuda_nvcc`, `cuda_crt`, `cuda_nvrtc`, `cccl`, etc. at `13.5.37`). Matches mainline `ggml-org/llama.cpp`.
2. **Bundled CUDA Runtime (`13.x`)**: `cudart64_13.dll`, `cublas64_13.dll`, `cublasLt64_13.dll` from the exact `13.5.0` toolkit redistributable are packaged privately inside `cudart-llama-bin-win-cuda-13-x64.zip` alongside the application executables. End users **never** need to install the CUDA Toolkit.
3. **Installed Driver Maximum CUDA Version**: Reported by `nvidia-smi` (`CUDA Version: 13.x` / `CUDA UMD Version`). Because both toolkit (`13.5.0`, corresponding to NVIDIA R620 driver branch) and user drivers share CUDA major version `13`, NVIDIA's **CUDA 13.x Minor Version Compatibility** applies.
4. **Minimum Supported NVIDIA Driver**: Windows drivers from **R580 (`>= 580.65`)** onward implement CUDA 13 minor-version compatibility (`cuGetExportTable` ABI within major version 13). Starting with CUDA 13.0/13.1 on Windows, the display driver is no longer bundled in the toolkit and must be installed separately; drivers older than R580 cannot run CUDA 13 binaries.

| CUDA Toolkit | Corresponding Driver Branch | Minimum Driver (Minor-Version Compat) | Notes |
|---|---|---|---|
| `13.0` | R580 (`580.xx`) | `>= 580.65` | Baseline CUDA 13 family |
| `13.1` – `13.4` | R590 / R595 / R610 / R615 | `>= 580.65` | Minor-version compatible across 13.x |
| `13.5` (pinned) | R620 (`620.xx`) | `>= 580.65` (for native SASS) | Features or PTX JIT specific to 13.5 require R620+ |

### Native SASS vs. PTX Compatibility Limitations

Default `architectures` in `config/cuda-toolchain.json`:

- **Native SASS targets compiled directly (`*-real`)**: `86-real` (Ampere GA10x), `89-real` (Ada Lovelace), `103-real` (Blackwell datacenter B300), `120a-real` (Blackwell consumer RTX 50-series SM120a), `121a-real` (DGX Spark GB10). These GPUs execute native cubin SASS instructions without runtime PTX JIT and work under CUDA 13.x minor version compatibility across R580+ drivers (for example, validated locally on NVIDIA RTX 5060 Laptop GPU with driver `610.62` / CUDA `13.3` UMD).
- **Virtual PTX-only targets (`*-virtual`)**: `75-virtual` (Turing), `80-virtual` (Ampere A100), `90-virtual` (Hopper H100/H200). Because PTX embedded by `nvcc 13.5` carries the PTX ISA of CUDA `13.5`, a Turing/A100/H100 GPU relying purely on PTX JIT may require a driver whose PTX JIT supports CUDA 13.5 (or a driver >= CUDA 13.5 UMD) if forward-compatible JIT fails on older R580/13.0-13.3 drivers. We document this explicitly rather than claiming universal PTX JIT across every CUDA 13.x driver release.

---

## 5. Cache Layout & < 8 GB Budget Enforcement

GitHub Actions gives free repositories **10 GB** of cache storage before LRU eviction starts randomly deleting caches. Our target ceiling is **`8.0 GB`** across all managed caches via [`scripts/enforce_cache_budget.py`](../scripts/enforce_cache_budget.py):

| Cache Key Prefix | Category (`budgets_gb`) | Cap (`budgets_gb`) | Keep Policy | Notes |
|---|---|---|---|---|
| `cuda-toolkit-win-x64-13.5-...` | `shared_cuda` | `2.0 GB` | Keep newest 1 | Shared across Scion & Strata (`~1.1-1.3 GB` compressed). |
| `deps-boringssl-...` | `shared_deps` | `0.5 GB` | Keep newest 1 | BoringSSL `0.20261105.0` source tree (`~75 MB`). |
| `ccache-scion-*` / `ccache-strata-*` | `scion_ccache`, `strata_ccache` | `2.5 GB` each | Keep newest 1 per prefix + category cap | Upstream `ccache-clear` runs before budget pruning; LRU + oldest eviction respects budget. |
| Test model / Scoop fixtures | `test_fixtures` | `0.5 GB` | Keep newest | Test GGUF fixtures / Scoop staging cache. |
| All other repo caches | *untouched* | — | **Never pruned** | Unrelated caches are ignored by `enforce_cache_budget.py`. |

When `config_hash` changes (e.g., CUDA Toolkit upgrade or CMake flag change), a new cache key is generated cleanly, warm C/C++/compatible objects or fresh cold build populate the new cache, and older generations are automatically swept by `ccache-clear` + `enforce_cache_budget.py`.

---

## 6. Workflows & Operations Guide

### Manual & Scheduled Workflows

- **Scion Build & Release Pipeline** ([`.github/workflows/build-llama-cpp-scion.yml`](../.github/workflows/build-llama-cpp-scion.yml)):
  - Dispatch inputs: `upstream_ref`, `publish` (`true`/`false`), `force_rebuild`, `clean_build`, `save_cache`, `toolkit_override`.
  - Runs `check` -> `reusable-cuda-windows-build.yml` -> `reusable-scoop-lifecycle.yml` (candidate staging validation) -> `reusable-release-promote.yml`.
- **Scion Automated Upstream Tracker** ([`.github/workflows/update-llama-cpp-scion.yml`](../.github/workflows/update-llama-cpp-scion.yml)):
  - Runs daily (`06:00 UTC`) + `workflow_dispatch`. Evaluates the configured `revision_policy` ref (currently pinned to `6e68e96` on `sky-is-green/loom-llama.cpp`, formerly `scion-llama.cpp`/`scion-base`):
    - If ahead of `bucket/llama-cpp-scion-cuda.json` and no release exists -> automatically invokes `build-llama-cpp-scion.yml` pipeline cleanly on `main`.
    - If existing GitHub release already covers that commit (with `config_hash` match) -> updates manifest cleanly or skips cleanly with zero unnecessary compilation.
- **Strata Engine Validation Build** ([`.github/workflows/build-strata-engine.yml`](../.github/workflows/build-strata-engine.yml)):
  - Compiles `Niko1221/Strata` `engine/` CUDA backend (`publish_mode: validation_only`) using the exact same shared CUDA `13.5.0` cache + `reusable-cuda-windows-build.yml`, verifying compatibility without disturbing upstream signed Control/Engine downloads.
- **Infrastructure & Regression Tests**:
  - [`.github/workflows/test-cuda-infra.yml`](../.github/workflows/test-cuda-infra.yml): runs `scripts/test_cuda_infra.py` and `actionlint` on infrastructure changes.
  - [`.github/workflows/check-upstream-infra.yml`](../.github/workflows/check-upstream-infra.yml): runs weekly + manually via `scripts/check_upstream_infra.py` to detect workflow/action/CUDA toolkit changes in `ggml-org/llama.cpp`.

### Triggering Clean Rebuilds & Toolchain Upgrades

- **Force rebuild at same upstream commit** (creates `<version>-r1`, `<version>-r2`, ...):
  ```powershell
  gh workflow run build-llama-cpp-scion.yml -f force_rebuild=true -f publish=true
  ```
- **Clean cold build bypassing caches** (diagnostic verification):
  ```powershell
  gh workflow run build-llama-cpp-scion.yml -f force_rebuild=true -f clean_build=true -f save_cache=false -f publish=false
  ```
- **Upgrading pinned CUDA Toolkit** (e.g. `13.5.0` -> `13.6.0`):
  1. Test first via `toolkit_override="13.6.0"` with `publish=false` (automatically skips manifest promotion due to override safety check).
  2. Verify NVIDIA `redistrib_<version>.json` component names/versions match.
  3. Update `config/cuda-toolchain.json` (`cuda.toolkit_version` and `cuda.redistrib_components`), commit on PR -> CI automatically detects the `config_hash` change, computes `-r1`, runs cold cache miss -> populates new toolkit & `ccache` caches -> validates -> promotes release on merge.

### Onboarding Additional llama.cpp Forks

1. Add an entry under `<package_id>` in [`config/packages.json`](../config/packages.json) specifying `upstream_repo`, `upstream_branch`, `source_subdir`, `tag_prefix`, `publish_mode`, `cmake_options`, `required_core_exes`, `required_bin_dlls`, and `ccache`.
2. Add a thin caller workflow `.github/workflows/build-<fork>.yml` calling `reusable-cuda-windows-build.yml` (plus optionally `reusable-scoop-lifecycle.yml` and `reusable-release-promote.yml`).
3. Add a category cap in `config/cuda-toolchain.json` -> `cache.budgets_gb` and mapping in `scripts/enforce_cache_budget.py` if adding another large `ccache` consumer.

---

## 7. Measured Caching Benchmarks & Hardware Validation

Measured on `windows-2022` GitHub Actions runners (`MSVC 19.44.35230`, `Ninja Multi-Config`, CUDA Toolkit `13.5.0`, `ccache 4.13.6`):

| Package | Build Mode / Run | Total Build Job | Configure + Compile | `ccache` Hits / Calls | C/C++ Hits | CUDA (`nvcc`) Hits | `ccache` Size |
|---|---|---|---|---|---|---|---|
| `llama-cpp-scion-cuda` | Baseline (partial 84 MB cache) (`46935635783`) | `1h 22m 36s` | `1h 19m 59s` | `129 / 666` (`19.4%`) | — | — | `217.5 MiB` |
| `llama-cpp-scion-cuda` | Warm cache (`46953847562`) | **`3m 23s`** (`24.4x` faster) | **`51s`** (`94x` faster) | **`666 / 666` (`100.0%`)** | `516 / 516` (`C=8, CXX=508`) | `150 / 150` | `217.5 MiB` (`9.3%` of `2.5 GB`) |
| `strata` (`engine/`) | Partial cold (`46935639209`, 0 CUDA cached) | `38m 03s` | `35m 21s` | `85 / 174` (`48.9%`) | `85 / 86` | `0 / 88` | `269.6 MiB` |
| `strata` (`engine/`) | Warm cache (`46954979948`) | **`2m 54s`** (`13.1x` faster) | **`~45s`** | **`174 / 174` (`100.0%`)** | `86 / 86` | `88 / 88` | `269.6 MiB` (`11.5%` of `2.5 GB`) |

- **Shared Dependency Reuse**: `cuda-toolkit-win-x64-13.5.0-3a11a8adf5439b8a-v1` (`801.0 MiB` compressed) and `deps-boringssl-0.20261105.0-2df2b287f340-v1` (`49.6 MiB` compressed) restore in `19–31s` and `3–4s`, respectively.
- **Total Managed Cache Footprint**: `1,402,656,189 bytes` (`1.31 GiB` across 6 active caches vs `8.0 GiB` target / `10.0 GiB` free limit).
- **Local Hardware Verification (`NVIDIA GeForce RTX 5060 Laptop GPU`, driver `610.62`, CUDA UMD `13.3`)**:
  - `scion-b12397-6c727e0-r1` (`llama-cli.exe --list-devices` + `llama-completion.exe -ngl 99 -fa on`): initialized `CUDA0` (`ARCHS = 750,800,860,890,900,1030,1200,1210`, `BLACKWELL_NATIVE_FP4 = 1`), executed custom Scion GGUF (`142/143/147`) and `LFM2.5-24B-A2B-UD-Q4_K_XL.gguf` (`-ngl 99 -ncmoe 25 -fa on`) on GPU.
  - `strata-engine-b9381-03bb4f4` (`strata.exe`): loaded `Qwen3.6-35B-A3B` (`753` tensors, `2.09 GiB` + `2.72 GiB` hybrid experts on GPU) and generated tokens at `35.1 tok/s`.
