"""The FFmpeg development package: shared, LGPL-only FFmpeg libraries, headers,
import libraries and pkg-config files for building the PyAV wheel.

A build input, not an app component: it is published in its own release series
(``ffmpeg-dev-<ffmpeg version>-<n>``) and is never in the signed manifest. See
README.md "FFmpeg development package".
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Tuple

from . import archive, depcheck, ffmpeg_features, guard, recipes
from .builder import Build, _log, _posix
from .platforms import os_of

NAME = "ffmpeg-dev"
# FFmpeg's config.h must say these are 0 (the guard on the finished build).
LICENCE_MACROS = ("CONFIG_GPL", "CONFIG_NONFREE", "CONFIG_VERSION3")
# The Linux libraries must run wherever the PyAV wheel is built (Ubuntu 22.04,
# glibc 2.35); they are built on Debian bullseye (glibc 2.31).
GLIBC_CEILING = (2, 31)


def parse_config_macros(config_h: str) -> Dict[str, int]:
    out = {}
    for macro in LICENCE_MACROS:
        m = re.search(rf"^#define {macro} (\d+)\s*$", config_h, re.M)
        if not m:
            raise guard.LicenseGuardError(f"FFmpeg config.h has no '#define {macro} <n>'")
        out[macro] = int(m.group(1))
    return out


def check_config_macros(macros: Dict[str, int]) -> None:
    bad = sorted(k for k, v in macros.items() if v != 0)
    if bad:
        raise guard.LicenseGuardError(f"FFmpeg config.h enables {', '.join(bad)}: not an LGPL-only build")


def highest_glibc(objdump_text: str) -> Tuple[int, int]:
    versions = [tuple(int(x) for x in m.groups()) for m in re.finditer(r"GLIBC_(\d+)\.(\d+)", objdump_text)]
    return max(versions) if versions else (0, 0)


def rewrite_pc_prefix(text: str) -> str:
    """Make a pkg-config file relocatable: ``prefix`` becomes the package root and
    ``libdir`` / ``includedir`` follow it."""
    out, seen = [], False
    for line in text.splitlines():
        if line.startswith("prefix="):
            line, seen = "prefix=${pcfiledir}/../..", True
        elif line.startswith("libdir="):
            line = "libdir=${prefix}/lib"
        elif line.startswith("includedir="):
            line = "includedir=${prefix}/include"
        out.append(line)
    if not seen:
        raise RuntimeError("pkg-config file without a prefix= line")
    return "\n".join(out) + "\n"


class DevBuild(Build):
    def pre_checks(self) -> None:
        configure = _posix(self.srcdirs["ffmpeg8"] / "configure")
        available = {}
        for kind, listing in ffmpeg_features.KINDS.items():
            out = subprocess.run(["sh", configure, f"--list-{listing}"], check=True, capture_output=True, text=True,
                                 cwd=str(self.work))
            available[kind] = out.stdout.split()
        bad = {}
        for kind, names in ffmpeg_features.shared_lists().items():
            missing = [n for n in names if n not in set(available.get(kind, []))]
            if missing:
                bad[kind] = missing
        if bad:
            raise RuntimeError(f"feature names unknown to this ffmpeg's configure: {bad}")

    def check_layout(self, dest: Path) -> None:
        archive.check_dev_layout(self.platform, archive.members(dest))

    # ---------------------------------------------------------------- staging
    def stage(self) -> Path:
        stage, inst = self.work / "stage", self.work / "inst"
        osname = os_of(self.platform)
        (stage / "lib").mkdir(parents=True)
        shutil.copytree(inst / "include", stage / "include", symlinks=True)
        if osname == "windows":
            (stage / "bin").mkdir()
            # FFmpeg's configure (with lib.exe on PATH) writes the MSVC import
            # libraries next to the DLLs; PyAV's setup.py links from lib/.
            for p in sorted((inst / "bin").glob("*.dll")):
                shutil.copy2(p, stage / "bin" / p.name)
            for p in sorted((inst / "bin").glob("*.lib")) + sorted((inst / "lib").glob("*.lib")):
                shutil.copy2(p, stage / "lib" / p.name)
            if not (stage / "lib" / "avcodec.lib").exists():
                found = sorted(_posix(p.relative_to(inst)) for p in inst.rglob("*") if p.suffix in (".lib", ".a", ".def"))
                raise RuntimeError("no avcodec.lib import library: the MSVC environment (vcvars64) must be loaded so "
                                   f"FFmpeg's configure finds lib.exe; found {found}")
            payload = sorted((stage / "bin").glob("*.dll"))
            self._ship_winpthreads(stage)
        else:
            payload = []
            for p in sorted((inst / "lib").glob("lib*.so*")):
                dst = stage / "lib" / p.name
                if p.is_symlink():
                    os.symlink(os.readlink(p), dst)
                else:
                    shutil.copy2(p, dst)
                    payload.append(dst)
        pc_dir = stage / "lib" / "pkgconfig"
        pc_dir.mkdir()
        for pc in sorted((inst / "lib" / "pkgconfig").glob("*.pc")):
            (pc_dir / pc.name).write_text(rewrite_pc_prefix(pc.read_text(encoding="utf-8")), encoding="utf-8")
        for p in payload:
            self._strip(p)
        self._licenses(stage)
        self._configure_json(stage)
        return stage

    def _ship_winpthreads(self, stage: Path) -> None:
        """libavutil-60.dll imports libwinpthread-1.dll (mingw-w64's winpthreads, MIT / ZPL)
        although FFmpeg is configured with w32threads. Ship it next to the FFmpeg DLLs, as the
        from-source build does through delvewheel, with its licence and origin."""
        # shutil.which would skip it on Windows: .dll is not in PATHEXT.
        dll = next((str(Path(d) / "libwinpthread-1.dll") for d in os.environ.get("PATH", "").split(os.pathsep)
                    if d and (Path(d) / "libwinpthread-1.dll").is_file()), None)
        if not dll:
            raise RuntimeError("libwinpthread-1.dll is not on PATH (MSYS2 MINGW64: mingw-w64-x86_64-libwinpthread)")
        shutil.copy2(dll, stage / "bin" / "libwinpthread-1.dll")
        pkg = "mingw-w64-x86_64-libwinpthread"
        version = subprocess.run(["pacman", "-Q", pkg], check=True, capture_output=True, text=True).stdout.strip()
        files = subprocess.run(["pacman", "-Ql", pkg], check=True, capture_output=True, text=True).stdout.splitlines()
        # `pacman -Ql` prints MSYS2 paths (/mingw64/share/licenses/...); resolve them next to the DLL.
        root = Path(dll).resolve().parent.parent
        lic = [root / f.split(" ", 1)[1].split("/", 2)[2] for f in files
               if "/share/licenses/" in f and not f.endswith("/")]
        lic = [p for p in lic if p.is_file()]
        if not lic:
            raise RuntimeError(f"no licence file in the MSYS2 package {pkg}: {files}")
        (stage / "licenses").mkdir(exist_ok=True)
        for p in lic:
            shutil.copy2(p, stage / "licenses" / f"winpthreads-{p.name}")
        self.extra_notes = (f"bin/libwinpthread-1.dll is mingw-w64's winpthreads (MIT / ZPL-2.1), shipped unmodified from the\n"
                            f"MSYS2 package {version}; its licence is licenses/winpthreads-*. Source: mingw-w64 (mingw-w64.org),\n"
                            f"https://github.com/msys2/MINGW-packages (the package recipe).\n")

    def _licenses(self, stage: Path) -> None:
        super()._licenses(stage)
        note = getattr(self, "extra_notes", "")
        if note:
            with open(stage / "licenses" / "SOURCE.txt", "a", encoding="utf-8") as fh:
                fh.write("\n" + note)

    def _configure_json(self, stage: Path) -> None:
        argv = recipes.ffmpeg_dev_configure(self.platform)
        placeholders = recipes._Placeholders()
        macros = parse_config_macros((self.work / "build" / "ffmpeg8" / "config.h").read_text(encoding="utf-8", errors="replace"))
        check_config_macros(macros)
        doc = {
            "schema": "harmonia-ffmpeg-dev-1",
            "package": NAME,
            "ffmpeg_version": self.comp.version,
            "platform": self.platform,
            "argv": [a.format_map(placeholders) for a in argv],
            "flags": recipes.normalised_flags(argv),
            "sources": {s.id: s.sha256 for s in self.comp.sources},
            "config": macros,
        }
        (stage / "configure.json").write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # ---------------------------------------------------------------- checks
    def post_checks(self, stage: Path) -> None:
        osname = os_of(self.platform)
        libs = sorted(p for p in (stage / ("bin" if osname == "windows" else "lib")).iterdir()
                      if p.is_file() and not p.is_symlink() and (p.suffix == ".dll" or ".so" in p.name))
        own = {p.name for p in stage.rglob("*") if "licenses" not in p.parts}
        for f in libs:
            deps = depcheck.check(self.platform, f, own=own)
            _log(f"{f.name}: links {', '.join(deps) or '(nothing)'}")
            if osname == "linux":
                dyn = subprocess.run(["objdump", "-T", str(f)], check=True, capture_output=True, text=True).stdout
                top = highest_glibc(dyn)
                if top > GLIBC_CEILING:
                    raise RuntimeError(f"{f.name} needs GLIBC_{top[0]}.{top[1]}, above the ceiling "
                                       f"GLIBC_{GLIBC_CEILING[0]}.{GLIBC_CEILING[1]}")
        guard.check_flags(json.loads((stage / "configure.json").read_text(encoding="utf-8"))["argv"])
        _log("ffmpeg-dev licence guard: no gpl/nonfree/version3 flag, config.h macros are 0")
