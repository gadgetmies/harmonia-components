## Context

harmonia's `packaging/desktop/pyav/build_pyav.py` builds the wheel today, on each release machine or in `build-desktop.yml`, and the result is passed around in a `wheels/` folder. harmonia-components already publishes the FFmpeg development package (`ffmpeg-dev-<ffmpeg version>-<n>`: workflow `ffmpeg-dev.yml`, `SHA256SUMS`, attestation) that `build_pyav.py` downloads by pin.

## Decisions

### D1. The build logic moves here; the workflow does not check out harmonia
The harmonia repository is private, so a workflow here could check it out only with a token (an owner-created secret), and the wheel's provenance would depend on a second repository's commit. `build_pyav.py` also imports harmonia's older copy of the components recipes. Instead this repository gets a prebuilt-package-only builder (`pyav_wheel.py`, about 300 lines): no source-FFmpeg path, no static-library build, no nasm. It uses this repository's own `fetch`, `guard`, `archive` and `recipes`, so "package flags equal the recipe" is an equality with the code in the same commit. Cost: the wheel-repair and notice steps and `verify_av.py` exist in both repositories; harmonia's copy stays for local development (see the paired change). The two are not required to be identical; the published wheel is what is verified.

### D2. Tag series `pyav-wheel-<pyav version>-ffmpeg-<ffmpeg version>-<n>`
Same shape as `ffmpeg-dev-<ffmpeg version>-<n>`; both versions are in the name because a wheel is a function of PyAV and FFmpeg versions. `+` is left out of the tag (the wheel's own filename keeps `+lgpl`, required by the wheel format and by harmonia's check) so tags and release URLs need no escaping. The workflow checks the tag against `versions.toml`; the date tags of component releases never match `pyav-wheel-*`.

### D3. Targets: linux-x86_64 and windows-x86_64
Those two have an FFmpeg development package. macOS has none (macOS PyAV links the AudioToolbox framework, and the package staging handles `.so` and `.dll` only), so macOS stays on `build_pyav.py` in harmonia. Moving macOS needs a macOS development package (`ffmpeg-dev` `-2` for arm64 and x86_64, relocation with `install_name_tool`) and `delocate`; it is a follow-up change, not part of this one.

### D4. Verification inside the build, attestation at publish
`verify_av.py` runs in a fresh venv for each wheel; a failure stops the job and nothing is published. `publish` runs only when both wheels exist, refuses an existing release, checksums, attests (`actions/attest-build-provenance`, as `ffmpeg-dev.yml`) and releases. A last step lists the real asset names, because GitHub may rewrite the `+`; harmonia pins the URL read from the release.

### D5. The smoke test's dependency versions are pinned here
`build_pyav.py` constrains aiortc's dependencies to the app lock. This repository cannot read harmonia's locks, so `[pyav_wheel].smoke_constraints` copies the versions (cryptography 50.0.2, ...). A harmonia lock change that moves them does not affect the published wheel; the smoke test only needs a combination that works.

## Risks

- Duplicate verification code (D1): mitigated by the published wheel being checked by harmonia again at use (`+lgpl` label, METADATA version, GPL file scan, sha256).
- A wheel release is immutable: a fix is a new `<n>`, and harmonia's pin moves with it.
