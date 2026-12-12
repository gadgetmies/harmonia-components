#!/usr/bin/env python3
"""Build the FFmpeg development package (shared LGPL FFmpeg for the PyAV wheel).

    python build_ffmpeg_dev.py --platform linux-x86_64 --out DIST
    python build_ffmpeg_dev.py --sources-only --out DIST

Writes ``ffmpeg-dev-<version>-<platform>.tar.gz`` and (unless ``--no-sources``)
``ffmpeg-dev-<version>-source.tar.gz``. Windows: run from an MSYS2 MINGW64 shell
with the MSVC environment loaded (FFmpeg's configure needs ``lib.exe`` to write
the import libraries). Linux: ``ci/linux-container-build.sh`` (Debian bullseye).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harmonia_components import builder, config, platforms  # noqa: E402

NAME = "ffmpeg-dev"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", help="target platform id (default: this machine)")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--work", type=Path, help="build tree (default: <out>/../work)")
    ap.add_argument("--cache", type=Path, help="download cache (default: <out>/../cache)")
    ap.add_argument("--jobs", type=int, default=builder.default_jobs())
    ap.add_argument("--sources-only", action="store_true")
    ap.add_argument("--no-sources", action="store_true")
    args = ap.parse_args(argv)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = (args.work or out.parent / "work").resolve()
    cache = (args.cache or out.parent / "cache").resolve()
    if not args.sources_only:
        platform = platforms.validate(args.platform) if args.platform else platforms.current_platform()
        if platform not in config.PACKAGE_PLATFORMS[NAME]:
            ap.error(f"{NAME} is built for {', '.join(config.PACKAGE_PLATFORMS[NAME])}, not {platform}")
        if platform != platforms.current_platform():
            ap.error(f"cross builds are not supported: this machine is {platforms.current_platform()}, asked for {platform}")
        builder.build_component(NAME, platform, out, work, cache, args.jobs)
    if not args.no_sources:
        builder.build_source_archive(NAME, out, work, cache)
    return 0


if __name__ == "__main__":
    sys.exit(main())
