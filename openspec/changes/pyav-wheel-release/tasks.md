## 1. harmonia-components (worktree harmonia-components-pyav-wheel-release, branch pyav-wheel-release)

- [x] 1.1 `versions.toml` `[pyav_wheel]`: PyAV sdist pin, `+lgpl` label, tool pins, smoke pins, the pinned `ffmpeg-dev` assets per platform; loader `pyav_wheel.load_pins` checks them against `[packages.ffmpeg-dev]`
- [x] 1.2 `harmonia_components/pyav_wheel.py`: download and safe extraction of the package, the LGPL guards and equality checks, notices, wheel-name and content checks, the build (venv, setup.py, auditwheel / delvewheel, notices, verify)
- [x] 1.3 `build_pyav_wheel.py`, `verify_av.py`, `ci/pyav-wheel-linux.sh`
- [x] 1.4 `.github/workflows/pyav-wheel.yml`: tag check, unit tests, both platforms, publish with attestation and `SHA256SUMS`
- [x] 1.5 `tests/test_pyav_wheel.py` (pins, tag, guards, unsafe archive, notices, name and content checks, workflow shape); CI already runs the whole suite
- [x] 1.6 README and MAINTAINERS: the wheel, the tag series, how to cut and verify one
- [ ] 1.7 Dry run on GitHub (`publish=false`), fix until both platforms pass, then publish `pyav-wheel-17.1.0-ffmpeg-8.1.3-1` (owner go)
- [ ] 1.8 Follow-up change: macOS wheels (needs a macOS FFmpeg development package first)
