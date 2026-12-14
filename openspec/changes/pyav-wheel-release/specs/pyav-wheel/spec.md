## ADDED Requirements

### Requirement: The PyAV wheel is built on GitHub Actions from pinned inputs
harmonia-components SHALL build, on GitHub Actions, one LGPL-only PyAV wheel per target `linux-x86_64` and `windows-x86_64`, named `av-<pyav version>+lgpl-cp311-abi3-<manylinux_2_34_x86_64|win_amd64>.whl`, from the PyAV sdist and the FFmpeg development package whose URLs and sha256 values are pinned in `versions.toml`. The build MUST refuse a download whose sha256 differs and MUST NOT use a wheel or FFmpeg build from anywhere else.

#### Scenario: A pinned input changes under us
- **WHEN** the downloaded sdist or development package has a different sha256 than `versions.toml` pins
- **THEN** the build fails naming the file and both hashes, and no wheel is produced

### Requirement: The FFmpeg package is guarded before use
Before building, the build MUST refuse a package whose recorded configure line has `--enable-gpl`, `--enable-nonfree` or `--enable-version3`, whose `config.h` macros `CONFIG_GPL`, `CONFIG_NONFREE` or `CONFIG_VERSION3` are not 0, whose FFmpeg version, platform, upstream source hashes or configure flags differ from `versions.toml` and `recipes.ffmpeg_dev_configure`, or whose archive has an unsafe member or an incomplete layout.

#### Scenario: A GPL package
- **WHEN** the package's `configure.json` records `--enable-gpl`
- **THEN** the build fails with the licence guard's message before PyAV is compiled

### Requirement: Every published wheel is verified LGPL-only
Each wheel SHALL be verified in a fresh virtual environment before it is published: its file name MUST be the expected one for the pinned versions and platform, it MUST bundle the FFmpeg libraries as separate files and no library file named after x264, x265, xvid or postproc, every FFmpeg library MUST report "LGPL version 2.1 or later", no configure line MAY contain a GPL, nonfree or version3 flag, and two in-process aiortc peers MUST exchange a message over a data channel. The wheel's `.dist-info/licenses` SHALL hold the licence texts, the exact configure line and a source notice naming the package's complete-source archive.

#### Scenario: A GPL library in the wheel
- **WHEN** the repaired wheel contains `libx264-164.so`
- **THEN** the build fails and nothing is published

### Requirement: Wheels are published as an immutable, attested release series
The release workflow SHALL publish the wheels and a `SHA256SUMS` file as a GitHub Release tagged `pyav-wheel-<pyav version>-ffmpeg-<ffmpeg version>-<n>`, never marked latest, never in the signed component manifest, with a build-provenance attestation for every asset. It MUST refuse a tag whose versions differ from `versions.toml`, MUST refuse an existing release, and MUST publish only when both wheels were built and verified. A dry run (`publish=false`) SHALL publish nothing.

#### Scenario: A wrong tag
- **WHEN** the tag is `pyav-wheel-17.0.0-ffmpeg-8.1.3-1` while `versions.toml` pins PyAV 17.1.0
- **THEN** the prepare job fails before any build starts

#### Scenario: One platform fails
- **WHEN** the Windows build fails verification
- **THEN** the publish job does not run and the Linux wheel is only a workflow artifact
