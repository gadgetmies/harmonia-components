"""The LGPL-only PyAV wheel: pins, the guards on the FFmpeg development package it
links against, the notices that go into the wheel, and the build itself.

A build input of the Harmonia desktop installer, not an app component: published
in its own release series (``pyav-wheel-<pyav version>-ffmpeg-<ffmpeg version>-<n>``)
and never in the signed manifest. See README.md "PyAV wheel".

Everything fails loudly (``PyAVWheelError`` / ``SystemExit``): a wrong hash, an
unsafe archive member, a flag difference, a GPL macro, a wheel without the
``+lgpl`` label. There is no fallback and no reuse of a wheel built earlier.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from . import archive, config, guard, platforms, recipes
from .config import Source
from .fetch import fetch, sha256_file

try:  # Python 3.11+
    import tomllib as _toml
except ModuleNotFoundError:  # pragma: no cover - bullseye's 3.9
    import tomli as _toml  # type: ignore

TARGETS = ("linux-x86_64", "windows-x86_64")
TAG_PREFIX = "pyav-wheel-"
SCHEMA = "harmonia-ffmpeg-dev-1"
LICENCE_MACROS = ("CONFIG_GPL", "CONFIG_NONFREE", "CONFIG_VERSION3")
# Library files that mean a GPL codec or filter library is bundled.
GPL_FILE_NAMES = ("x264", "x265", "xvid", "postproc")
FFMPEG_LIBS = ("avcodec", "avformat", "avutil", "swresample")


class PyAVWheelError(RuntimeError):
    pass


def log(msg: str) -> None:
    print(f"[pyav-wheel] {msg}", flush=True)


def posix(p: Path) -> str:
    return Path(p).as_posix()


# --------------------------------------------------------------------------- pins


@dataclass(frozen=True)
class Pins:
    pyav: Source
    label: str
    python: str
    ffmpeg_dev_release: str
    ffmpeg_version: str
    manylinux: str
    build_tools: List[str]
    repair_tools: Dict[str, List[str]]
    smoke_packages: List[str]
    smoke_constraints: List[str]
    ffmpeg_dev: Dict[str, Source]  # platform -> the pinned development package archive

    @property
    def wheel_version(self) -> str:
        return f"{self.pyav.version}+{self.label}"

    def tag_pattern(self) -> "re.Pattern[str]":
        return re.compile(rf"^{re.escape(self.tag_stem())}-[0-9]+$")

    def tag_stem(self) -> str:
        return f"{TAG_PREFIX}{self.pyav.version}-ffmpeg-{self.ffmpeg_version}"

    def source_archive_url(self, platform: str) -> str:
        """The complete-source archive of the pinned FFmpeg development package."""
        url = self.ffmpeg_dev[platform].url
        suffix = f"-{platform}.tar.gz"
        if not url.endswith(suffix):
            raise PyAVWheelError(f"ffmpeg-dev pin {url} does not end with {suffix}")
        return url[: -len(suffix)] + "-source.tar.gz"


def _hex64(value: str, what: str) -> str:
    value = value.lower()
    if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise PyAVWheelError(f"{what}: sha256 must be 64 hex characters")
    return value


def load_pins(path: Path = config.VERSIONS_FILE) -> Pins:
    data = _toml.loads(Path(path).read_text(encoding="utf-8"))
    w = data["pyav_wheel"]
    pyav = Source("pyav", w["version"], w["url"], _hex64(w["sha256"], "pyav_wheel"), list(w.get("license_files", [])))
    dev: Dict[str, Source] = {}
    for platform, entry in w["ffmpeg_dev"].items():
        if platform not in TARGETS:
            raise PyAVWheelError(f"[pyav_wheel.ffmpeg_dev.{platform}] is not a wheel target {TARGETS}")
        if not str(entry["url"]).startswith("https://"):
            raise PyAVWheelError(f"[pyav_wheel.ffmpeg_dev.{platform}] url must be https")
        dev[platform] = Source(f"ffmpeg-dev-{platform}", w["ffmpeg_version"], entry["url"],
                               _hex64(entry["sha256"], f"ffmpeg_dev.{platform}"))
    missing = [t for t in TARGETS if t not in dev]
    if missing:
        raise PyAVWheelError(f"[pyav_wheel.ffmpeg_dev] has no pin for {missing}")
    pins = Pins(pyav, w["label"], w["python"], w["ffmpeg_dev_release"], w["ffmpeg_version"], w["manylinux"],
                list(w["build_tools"]), {"linux": list(w["repair_tools_linux"]), "windows": list(w["repair_tools_windows"])},
                list(w["smoke_packages"]), list(w["smoke_constraints"]), dev)
    package = config.load_packages(path)["ffmpeg-dev"]
    if package.version != pins.ffmpeg_version:
        raise PyAVWheelError(f"[pyav_wheel] ffmpeg_version {pins.ffmpeg_version} differs from "
                             f"[packages.ffmpeg-dev] {package.version}")
    stem = f"ffmpeg-dev-{pins.ffmpeg_version}-"
    if not pins.ffmpeg_dev_release.startswith(stem):
        raise PyAVWheelError(f"[pyav_wheel] ffmpeg_dev_release {pins.ffmpeg_dev_release} must start with {stem}")
    for platform, src in dev.items():
        if f"/{pins.ffmpeg_dev_release}/" not in src.url:
            raise PyAVWheelError(f"[pyav_wheel.ffmpeg_dev.{platform}] url is not an asset of {pins.ffmpeg_dev_release}")
    return pins


def check_tag(tag: str, pins: Pins) -> None:
    """The release tag must be ``pyav-wheel-<pyav>-ffmpeg-<ffmpeg>-<n>`` of the pinned versions."""
    if not pins.tag_pattern().match(tag):
        raise PyAVWheelError(f"tag {tag!r} is not {pins.tag_stem()}-<n> (the versions in versions.toml)")


def wheel_filename_ok(name: str, platform: str, pins: Pins) -> Optional[str]:
    """Why ``name`` is not the wheel this release publishes for ``platform``, or None."""
    m = re.match(r"^av-([^-]+)-cp311-abi3-(.+)\.whl$", name)
    if not m:
        return f"{name} is not av-<version>-cp311-abi3-<platform>.whl"
    if m.group(1) != pins.wheel_version:
        return f"{name} has version {m.group(1)}, expected {pins.wheel_version}"
    tag = m.group(2)
    want = pins.manylinux if platform.startswith("linux") else "win_amd64"
    if tag != want:
        return f"{name} has platform tag {tag}, expected {want}"
    return None


# --------------------------------------------------------------------------- the FFmpeg development package


def download_package(pins: Pins, platform: str, cache: Path) -> Path:
    """The pinned development package, hash-checked (``fetch.fetch`` refuses any other hash)."""
    return fetch(pins.ffmpeg_dev[platform], cache)


def extract_package(archive_path: Path, dest: Path, platform: str) -> Path:
    with tarfile.open(archive_path, "r:gz") as tar:
        members = tar.getmembers()
        try:
            archive.check_dev_layout(platform, members)
        except archive.LayoutError as exc:
            raise PyAVWheelError(f"{archive_path.name}: {exc}")
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        if hasattr(tarfile, "data_filter"):
            tar.extractall(dest, filter="data")
        else:  # pragma: no cover - Python < 3.9.17
            tar.extractall(dest)
    return dest


def check_package(package: Path, platform: str, pins: Pins) -> Dict:
    """The LGPL guards and equality checks on an extracted package. Raises
    ``guard.LicenseGuardError`` for a GPL / nonfree / version3 flag and ``PyAVWheelError`` otherwise."""
    cfg_path = package / "configure.json"
    if not cfg_path.is_file():
        raise PyAVWheelError("the FFmpeg package has no configure.json")
    doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    problems: List[str] = []
    if doc.get("schema") != SCHEMA:
        problems.append(f"schema is {doc.get('schema')!r}, expected {SCHEMA!r}")
    if doc.get("platform") != platform:
        problems.append(f"platform is {doc.get('platform')!r}, expected {platform!r}")
    if doc.get("ffmpeg_version") != pins.ffmpeg_version:
        problems.append(f"FFmpeg version is {doc.get('ffmpeg_version')!r}, versions.toml pins {pins.ffmpeg_version!r}")
    guard.check_flags(doc.get("argv", []))
    macros = doc.get("config", {})
    for macro in LICENCE_MACROS:
        if macros.get(macro) != 0:
            problems.append(f"{macro} is {macros.get(macro)!r}, must be 0")
    want = recipes.normalised_flags(recipes.ffmpeg_dev_configure(platform))
    if list(doc.get("flags", [])) != want:
        problems.append("configure flags differ from recipes.ffmpeg_dev_configure of this repository")
    expected_sources = {s.id: s.sha256 for s in config.get("ffmpeg-dev").sources}
    if doc.get("sources") != expected_sources:
        problems.append("the package was built from different upstream sources than versions.toml pins")
    if problems:
        raise PyAVWheelError("the FFmpeg package is not acceptable:\n  " + "\n  ".join(problems))
    return doc


# --------------------------------------------------------------------------- notices


def build_info(pins: Pins, platform: str, doc: Dict) -> str:
    pkg = pins.ffmpeg_dev[platform]
    lines = [
        f"PyAV {pins.wheel_version} built against FFmpeg {pins.ffmpeg_version} (shared, LGPL-2.1-or-later)",
        f"target: {platform}",
        f"FFmpeg: development package {pins.ffmpeg_dev_release}, {pkg.url}",
        f"  sha256 {pkg.sha256}; complete source: {pins.source_archive_url(platform)}",
        "",
        "FFmpeg configure line ($SRC = the FFmpeg tarball, $INST = install dir, $PREFIX = static deps):",
        " ".join(doc["argv"]),
        "",
        "Upstream sources of the package (sha256):",
    ]
    lines += [f"  {sid}  {sha}" for sid, sha in sorted(doc["sources"].items())]
    return "\n".join(lines) + "\n"


def source_notice(pins: Pins, platform: str) -> str:
    return (
        "This wheel contains the FFmpeg libraries (libavcodec, libavformat, libavutil,\n"
        "libavfilter, libavdevice, libswscale, libswresample) under the GNU Lesser General\n"
        "Public License version 2.1 or later, built without any GPL or nonfree part, as\n"
        "separate shared libraries that can be replaced by a modified build.\n"
        "libavcodec statically contains LAME (LGPL-2.0-or-later), Opus, libogg and\n"
        "libvorbis (BSD-3-Clause).\n\n"
        "The complete corresponding source code of the FFmpeg libraries -- the unmodified\n"
        "upstream release tarballs, the build scripts and the exact configure line in\n"
        "FFMPEG-BUILD.txt -- is the source archive of the FFmpeg development package:\n"
        f"  {pins.source_archive_url(platform)}\n"
        "The PyAV source is the unmodified upstream release below (the only change is the\n"
        f"version label +{pins.label} in av/about.py); the scripts that built this wheel are the\n"
        "harmonia-components repository at the release tag.\n\n"
        f"  {pins.pyav.filename}  sha256 {pins.pyav.sha256}  {pins.pyav.url}\n"
    )


def wheel_contents_problems(names: List[str]) -> List[str]:
    problems = []
    gpl = [n for n in names if any(b in n.rsplit("/", 1)[-1].lower() for b in GPL_FILE_NAMES)]
    if gpl:
        problems.append(f"wheel contains GPL library files: {gpl}")
    libs = [n for n in names if n.endswith((".dylib", ".dll")) or ".so" in n.rsplit("/", 1)[-1]]
    for want in FFMPEG_LIBS:
        if not any(want in n for n in libs):
            problems.append(f"wheel does not bundle lib{want} as a separate file")
    return problems


# --------------------------------------------------------------------------- the build


class WheelBuild:
    def __init__(self, platform: str, out: Path, work: Path, cache: Path, smoke: bool = True):
        if platform not in TARGETS:
            raise PyAVWheelError(f"{platform} is not a wheel target {TARGETS}")
        self.platform = platform
        self.osname = platforms.os_of(platform)
        self.out, self.cache, self.smoke = out, cache, smoke
        self.root = work / platform
        self.pins = load_pins()
        self.log_path = self.root / "build.log"
        self.env = dict(os.environ)
        self.env.setdefault("UV_CACHE_DIR", posix(work / "uv-cache"))
        self.inst = self.root / "ffmpeg"
        self.doc: Dict = {}

    # ------------------------------------------------------------ helpers
    def run(self, title: str, argv: List[str], cwd: Path, env: Optional[Dict[str, str]] = None) -> None:
        cwd.mkdir(parents=True, exist_ok=True)
        full_env = dict(self.env)
        full_env.update(env or {})
        log(title)
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(f"\n### {title}\n$ (cd {cwd}) {' '.join(argv)}\n")
            fh.flush()
            proc = subprocess.run(argv, cwd=str(cwd), env=full_env, stdout=fh, stderr=subprocess.STDOUT)
        if proc.returncode != 0:
            tail = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
            print("\n".join(tail), file=sys.stderr)
            raise SystemExit(f"[pyav-wheel] {title} failed (exit {proc.returncode}); full log: {self.log_path}")

    def uv(self) -> str:
        found = shutil.which("uv", path=self.env["PATH"])
        if not found:
            raise SystemExit("[pyav-wheel] uv not found on PATH")
        return found

    def venv_python(self, venv: Path) -> Path:
        return venv / ("Scripts/python.exe" if self.osname == "windows" else "bin/python")

    def venv_bin(self, venv: Path, name: str) -> str:
        return posix(venv / ("Scripts" if self.osname == "windows" else "bin") / name)

    def make_venv(self, venv: Path, packages: List[str], constraints: Optional[Path] = None) -> Path:
        shutil.rmtree(venv, ignore_errors=True)
        self.run(f"venv {venv.name}", [self.uv(), "venv", "--python", self.pins.python, posix(venv)], self.root)
        py = self.venv_python(venv)
        cargs = ["-c", posix(constraints)] if constraints else []
        self.run(f"{venv.name}: install {' '.join(packages)}",
                 [self.uv(), "pip", "install", "--python", posix(py)] + cargs + packages, self.root)
        return py

    def check_host(self) -> None:
        here = platforms.current_platform()
        if here != self.platform:
            raise SystemExit(f"[pyav-wheel] target {self.platform} must be built on that platform; host is {here}")
        if self.osname == "windows" and sysconfig.get_platform() != "win-amd64":
            raise SystemExit(f"[pyav-wheel] a x64 CPython is needed on Windows (this one is {sysconfig.get_platform()})")

    # ------------------------------------------------------------ steps
    def fetch_package(self) -> None:
        log(f"FFmpeg development package {self.pins.ffmpeg_dev_release} ({self.platform})")
        archive_path = download_package(self.pins, self.platform, self.cache)
        extract_package(archive_path, self.inst, self.platform)
        try:
            self.doc = check_package(self.inst, self.platform, self.pins)
        except (PyAVWheelError, guard.LicenseGuardError) as exc:
            raise SystemExit(f"[pyav-wheel] {exc}")
        log(f"package checked: sha256 {self.pins.ffmpeg_dev[self.platform].sha256}, LGPL guards and flag equality passed")

    def fetch_pyav(self) -> Path:
        from .builder import _extract
        return _extract(fetch(self.pins.pyav, self.cache), self.root / "src")

    def build_wheel(self, sdist: Path) -> Path:
        tools = self.pins.build_tools + self.pins.repair_tools[self.osname]
        py = self.make_venv(self.root / "venv-build", tools)
        about = sdist / "av" / "about.py"
        version = self.pins.pyav.version
        text = about.read_text(encoding="utf-8")
        if f'"{version}"' not in text:
            raise SystemExit(f"[pyav-wheel] {about} does not carry version {version}")
        about.write_text(text.replace(f'"{version}"', f'"{self.pins.wheel_version}"'), encoding="utf-8")
        raw = self.root / "raw-wheel"
        shutil.rmtree(raw, ignore_errors=True)
        shutil.rmtree(sdist / "build", ignore_errors=True)
        env = {"LD_LIBRARY_PATH": posix(self.inst / "lib")} if self.osname == "linux" else {}
        self.run("pyav: build wheel", [posix(py), "setup.py", f"--ffmpeg-dir={posix(self.inst)}", "bdist_wheel",
                                       "-d", posix(raw)], sdist, env)
        (raw_wheel,) = self._one(raw, "raw wheel")
        return self.repair(py, raw_wheel)

    def _one(self, directory: Path, what: str) -> List[Path]:
        wheels = list(directory.glob("*.whl"))
        if len(wheels) != 1:
            raise SystemExit(f"[pyav-wheel] expected one {what} in {directory}, got {wheels}")
        return wheels

    def repair(self, py: Path, raw_wheel: Path) -> Path:
        venv = self.root / "venv-build"
        fixed = self.root / "repaired"
        shutil.rmtree(fixed, ignore_errors=True)
        fixed.mkdir(parents=True)
        if self.osname == "linux":
            # The venv's bin/ first, so auditwheel finds the pinned patchelf.
            # --only-plat: the wheel carries exactly the pinned tag; without it
            # auditwheel adds the lowest glibc it detects (a compound tag such as
            # manylinux_2_31_x86_64.manylinux_2_34_x86_64), which changes the
            # file name Harmonia pins.
            path = posix(venv / "bin") + os.pathsep + self.env["PATH"]
            self.run("auditwheel", [self.venv_bin(venv, "auditwheel"), "repair", "--plat", self.pins.manylinux,
                                    "--only-plat",
                                    "-w", posix(fixed), posix(raw_wheel)], self.root,
                     {"LD_LIBRARY_PATH": posix(self.inst / "lib"), "PATH": path})
        else:
            # --no-mangle-all keeps the FFmpeg DLL names stable, so a user can
            # drop in a rebuilt avcodec-62.dll (LGPL relinking).
            self.run("delvewheel", [self.venv_bin(venv, "delvewheel"), "repair", "--no-mangle-all",
                                    "--add-path", posix(self.inst / "bin"), "-w", posix(fixed), posix(raw_wheel)],
                     self.root)
        (wheel,) = self._one(fixed, "repaired wheel")
        return self.add_notices(py, wheel)

    def add_notices(self, py: Path, wheel: Path) -> Path:
        """Licence texts, the configure line and the source notice into .dist-info/licenses, RECORD regenerated."""
        unpack = self.root / "unpacked"
        shutil.rmtree(unpack, ignore_errors=True)
        self.run("wheel unpack", [posix(py), "-m", "wheel", "unpack", "-d", posix(unpack), posix(wheel)], self.root)
        (tree,) = list(unpack.iterdir())
        (dist_info,) = list(tree.glob("*.dist-info"))
        lic = dist_info / "licenses"
        lic.mkdir(exist_ok=True)
        for f in sorted((self.inst / "licenses").iterdir()):
            shutil.copy2(f, lic / f.name)
        (lic / "FFMPEG-BUILD.txt").write_text(build_info(self.pins, self.platform, self.doc), encoding="utf-8")
        (lic / "SOURCE-OFFER.txt").write_text(source_notice(self.pins, self.platform), encoding="utf-8")
        final_dir = self.root / "final"
        shutil.rmtree(final_dir, ignore_errors=True)
        final_dir.mkdir(parents=True)
        self.run("wheel pack", [posix(py), "-m", "wheel", "pack", "-d", posix(final_dir), posix(tree)], self.root)
        (final,) = list(final_dir.glob("*.whl"))
        return final

    # ------------------------------------------------------------ verification
    def verify(self, wheel: Path) -> None:
        problem = wheel_filename_ok(wheel.name, self.platform, self.pins)
        if problem:
            raise SystemExit(f"[pyav-wheel] {problem}")
        with zipfile.ZipFile(wheel) as zf:
            problems = wheel_contents_problems(zf.namelist())
        if problems:
            raise SystemExit("[pyav-wheel] " + "; ".join(problems))
        constraints = None
        pkgs = [posix(wheel)]
        if self.smoke:
            constraints = self.root / "verify-constraints.txt"
            constraints.write_text("\n".join(self.pins.smoke_constraints) + "\n", encoding="utf-8")
            pkgs += self.pins.smoke_packages
        py = self.make_venv(self.root / "venv-verify", pkgs, constraints)
        argv = [posix(py), "-I", posix(config.COMPONENTS_DIR / "verify_av.py"), "--json", posix(self.root / "verify.json")]
        if self.smoke:
            argv.append("--aiortc")
        log("verify (fresh venv)")
        proc = subprocess.run(argv, cwd=str(self.root), env=self.env, capture_output=True, text=True)
        print(proc.stdout + proc.stderr, flush=True)
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write("\n### verify\n" + proc.stdout + proc.stderr)
        if proc.returncode != 0:
            raise SystemExit(f"[pyav-wheel] verification FAILED (exit {proc.returncode})")

    def run_all(self) -> Path:
        self.check_host()
        self.root.mkdir(parents=True, exist_ok=True)
        self.log_path.write_text("", encoding="utf-8")
        self.fetch_package()
        wheel = self.build_wheel(self.fetch_pyav())
        self.verify(wheel)
        self.out.mkdir(parents=True, exist_ok=True)
        dest = self.out / wheel.name
        shutil.copy2(wheel, dest)
        log(f"wrote {dest} ({dest.stat().st_size} bytes, sha256 {sha256_file(dest)})")
        return dest
