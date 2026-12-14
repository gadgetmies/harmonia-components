## Why

A stale PyPI `av` wheel left in a local `wheels/` folder ended up in the published Linux 0.1.6 installers. PyPI's `av` wheels bundle GPL libx264 and libx265, and Harmonia is a closed-source commercial app, so it may ship only its own LGPL-only `av-<version>+lgpl` build. Guards now catch a wrong wheel, but the release path still starts from "whatever wheel is in a folder". The LGPL wheel should be built once on GitHub, attested, and consumed by hash like the FFmpeg development package.

## What Changes

- **harmonia-components** gains a third kind of release, the *PyAV wheel*: `av-<pyav version>+lgpl-cp311-abi3-<platform>.whl` for `linux-x86_64` (`manylinux_2_34_x86_64`, built in Ubuntu 22.04, tagged for glibc 2.34 like Harmonia's Linux lock) and `windows-x86_64` (`win_amd64`, MSVC), with `SHA256SUMS`, all with build-provenance attestations. Tag series `pyav-wheel-<pyav version>-ffmpeg-<ffmpeg version>-<n>`, own workflow `pyav-wheel.yml`, never "latest", not in the signed manifest.
- The wheel is built from the pinned FFmpeg development package and the pinned PyAV sdist (both sha256-checked in `versions.toml` `[pyav_wheel]`). The build re-runs the LGPL guards on the package, repairs the wheel, and verifies it in a fresh venv (`verify_av.py`) before anything is published.
- The build logic (`build_pyav_wheel.py`, `harmonia_components/pyav_wheel.py`, `verify_av.py`) lives in this repository, not in Harmonia's.
- No change to the signed component manifest, the app components or the FFmpeg development package.

## Capabilities

### New Capabilities
- `pyav-wheel`: the published LGPL-only PyAV wheel: what it is built from, how it is verified, released and attested.

### Modified Capabilities
None.

## Impact

- harmonia-components: `versions.toml` (`[pyav_wheel]`), `harmonia_components/pyav_wheel.py`, `build_pyav_wheel.py`, `verify_av.py`, `ci/pyav-wheel-linux.sh`, `.github/workflows/pyav-wheel.yml`, `tests/test_pyav_wheel.py`, README, MAINTAINERS. This repository had no `openspec/` directory; this change adds one.
- Paired change `pyav-wheel-release` in harmonia: pins the published wheels and removes local wheel-folder reuse for `av`.
- Cross-repo order: this change merges and its first release is published first; harmonia's pin names that release.
- Owner actions (no secrets needed): push the tag; nothing else.
