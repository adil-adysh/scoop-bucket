# scoop-bucket

Personal Scoop bucket for CLI tools published by [@adil-adysh](https://github.com/adil-adysh), including `git-explain` and `audio-cpp-cuda`.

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

## Maintainer Automation

The manifests in this bucket are managed and kept up to date automatically:
- **`git-explain` Updater**: A scheduled GitHub Actions workflow runs daily (and can be triggered manually via `workflow_dispatch`) to detect new stable GitHub releases (`vX.Y.Z`).
- **Integrity & Verification**: Before updating `bucket/git-explain.json`, the automation validates release metadata (ignoring drafts and prereleases), verifies allowlisted archive URLs, checks SHA256 checksums from `SHA256SUMS.txt`, downloads and verifies the archive digest, and performs an atomic update to prevent downgrades or broken manifests.
- **Continuous Integration**: Every push, pull request, and manual dispatch runs:
  - Automated test suites (`scripts/test_update_git_explain.py`) verifying manifest metadata, strict semver parsing, error handling, failure preservation, and workflow linting via `actionlint`.
  - An automated disposable Windows runner job (`windows-latest`) that bootstraps Scoop in an isolated runner temporary directory, registers the local bucket checkout, installs `adil-adysh/git-explain` (honoring the Git dependency), verifies both `git-explain -h` and `git explain -h` execution against the generated shim, and confirms clean uninstallation and shim removal.
