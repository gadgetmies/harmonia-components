"""The LGPL PyAV wheel: pins, tag, the guards on the FFmpeg development package, notices,
wheel-name and content checks, the workflow. No network, no builds."""
import io
import json
import re
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests import _util  # noqa: F401  (sys.path)
from harmonia_components import archive, config, guard, pyav_wheel, recipes

WORKFLOW = config.COMPONENTS_DIR / ".github" / "workflows" / "pyav-wheel.yml"
PLATFORMS = ("linux-x86_64", "windows-x86_64")


def fake_package(root: Path, plat: str, **override) -> Path:
    """An extracted ffmpeg-dev package's configure.json as the build writes it."""
    argv = [a.format_map(recipes._Placeholders()) for a in recipes.ffmpeg_dev_configure(plat)]
    doc = {
        "schema": "harmonia-ffmpeg-dev-1", "package": "ffmpeg-dev", "ffmpeg_version": "8.1.3", "platform": plat,
        "argv": argv, "flags": recipes.normalised_flags(recipes.ffmpeg_dev_configure(plat)),
        "sources": {s.id: s.sha256 for s in config.get("ffmpeg-dev").sources},
        "config": {"CONFIG_GPL": 0, "CONFIG_NONFREE": 0, "CONFIG_VERSION3": 0},
    }
    doc.update(override)
    root.mkdir(parents=True, exist_ok=True)
    (root / "configure.json").write_text(json.dumps(doc), encoding="utf-8")
    return root


class PinsTest(unittest.TestCase):
    def setUp(self):
        self.pins = pyav_wheel.load_pins()

    def test_pins(self):
        self.assertEqual(self.pins.wheel_version, "17.1.0+lgpl")
        self.assertEqual(self.pins.ffmpeg_version, config.get("ffmpeg-dev").version)
        self.assertEqual(sorted(self.pins.ffmpeg_dev), sorted(PLATFORMS))
        for platform, src in self.pins.ffmpeg_dev.items():
            self.assertIn(f"/{self.pins.ffmpeg_dev_release}/", src.url)
            self.assertTrue(src.url.endswith(f"ffmpeg-dev-{self.pins.ffmpeg_version}-{platform}.tar.gz"))
        self.assertEqual(self.pins.pyav.filename, "av-17.1.0.tar.gz")

    def test_ffmpeg_dev_platforms_match_the_wheel_targets(self):
        self.assertEqual(sorted(config.PACKAGE_PLATFORMS["ffmpeg-dev"]), sorted(pyav_wheel.TARGETS))

    def test_tag(self):
        pyav_wheel.check_tag("pyav-wheel-17.1.0-ffmpeg-8.1.3-1", self.pins)
        pyav_wheel.check_tag("pyav-wheel-17.1.0-ffmpeg-8.1.3-12", self.pins)
        for bad in ("pyav-wheel-17.1.0-ffmpeg-8.1.2-1", "pyav-wheel-17.0.0-ffmpeg-8.1.3-1", "pyav-wheel-17.1.0-ffmpeg-8.1.3",
                    "pyav-17.1.0+lgpl-ffmpeg8.1.3-1", "ffmpeg-dev-8.1.3-1", "2026.12.14.1"):
            with self.subTest(tag=bad), self.assertRaises(pyav_wheel.PyAVWheelError):
                pyav_wheel.check_tag(bad, self.pins)

    def test_a_bad_pin_is_refused(self):
        text = config.VERSIONS_FILE.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            for old, new in (('sha256 = "eaff281f', 'sha256 = "zzff281f'),
                             ('ffmpeg_version = "8.1.3"', 'ffmpeg_version = "8.1.2"'),
                             ('ffmpeg_dev_release = "ffmpeg-dev-8.1.3-1"', 'ffmpeg_dev_release = "ffmpeg-dev-8.1.3-2"')):
                self.assertIn(old, text)
                p = Path(tmp) / "versions.toml"
                p.write_text(text.replace(old, new, 1), encoding="utf-8")
                with self.subTest(change=new), self.assertRaises(pyav_wheel.PyAVWheelError):
                    pyav_wheel.load_pins(p)

    def test_wheel_names(self):
        ok = pyav_wheel.wheel_filename_ok
        self.assertIsNone(ok("av-17.1.0+lgpl-cp311-abi3-manylinux_2_34_x86_64.whl", "linux-x86_64", self.pins))
        self.assertIsNone(ok("av-17.1.0+lgpl-cp311-abi3-win_amd64.whl", "windows-x86_64", self.pins))
        # the PyPI wheel, a wrong platform, a wrong version
        self.assertIn("expected 17.1.0+lgpl", ok("av-17.1.0-cp311-abi3-manylinux_2_34_x86_64.whl", "linux-x86_64", self.pins))
        self.assertIn("platform tag", ok("av-17.1.0+lgpl-cp311-abi3-win_amd64.whl", "linux-x86_64", self.pins))
        self.assertIn("platform tag", ok("av-17.1.0+lgpl-cp311-abi3-manylinux_2_17_x86_64.whl", "linux-x86_64", self.pins))
        self.assertIn("not av-", ok("sphn-0.2.0-cp311-cp311-win_amd64.whl", "windows-x86_64", self.pins))


class PackageGuardTest(unittest.TestCase):
    def setUp(self):
        self.pins = pyav_wheel.load_pins()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def test_the_recorded_package_passes(self):
        for p in PLATFORMS:
            with self.subTest(p=p):
                doc = pyav_wheel.check_package(fake_package(self.tmp / p, p), p, self.pins)
                self.assertEqual(doc["platform"], p)

    def test_a_gpl_flag_is_refused(self):
        argv = [a.format_map(recipes._Placeholders()) for a in recipes.ffmpeg_dev_configure("linux-x86_64")] + ["--enable-gpl"]
        with self.assertRaises(guard.LicenseGuardError):
            pyav_wheel.check_package(fake_package(self.tmp, "linux-x86_64", argv=argv), "linux-x86_64", self.pins)

    def test_each_difference_is_named(self):
        cases = {
            "CONFIG_GPL is 1": {"config": {"CONFIG_GPL": 1, "CONFIG_NONFREE": 0, "CONFIG_VERSION3": 0}},
            "FFmpeg version is '8.0.0'": {"ffmpeg_version": "8.0.0"},
            "platform is 'windows-x86_64'": {"platform": "windows-x86_64"},
            "schema is": {"schema": "other"},
            "configure flags differ": {"flags": ["--enable-shared"]},
            "different upstream sources": {"sources": {"ffmpeg8": "0" * 64}},
        }
        for needle, override in cases.items():
            with self.subTest(needle=needle):
                d = fake_package(self.tmp / re.sub(r"\W", "", needle), "linux-x86_64", **override)
                with self.assertRaisesRegex(pyav_wheel.PyAVWheelError, re.escape(needle)):
                    pyav_wheel.check_package(d, "linux-x86_64", self.pins)

    def test_a_package_without_configure_json_is_refused(self):
        with self.assertRaisesRegex(pyav_wheel.PyAVWheelError, "no configure.json"):
            pyav_wheel.check_package(self.tmp, "linux-x86_64", self.pins)

    def test_extract_refuses_an_unsafe_or_incomplete_archive(self):
        bad = self.tmp / "bad.tar.gz"
        with tarfile.open(bad, "w:gz") as tar:
            info = tarfile.TarInfo("../evil")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        with self.assertRaises(pyav_wheel.PyAVWheelError):
            pyav_wheel.extract_package(bad, self.tmp / "out", "linux-x86_64")
        self.assertFalse((self.tmp / "evil").exists())
        thin = self.tmp / "thin.tar.gz"
        with tarfile.open(thin, "w:gz") as tar:
            info = tarfile.TarInfo("configure.json")
            info.size = 2
            tar.addfile(info, io.BytesIO(b"{}"))
        with self.assertRaisesRegex(pyav_wheel.PyAVWheelError, "missing"):
            pyav_wheel.extract_package(thin, self.tmp / "out2", "linux-x86_64")


class NoticesTest(unittest.TestCase):
    def test_notices_name_the_source_and_the_configure_line(self):
        pins = pyav_wheel.load_pins()
        doc = {"argv": ["sh", "$SRC/configure", "--enable-shared"], "sources": {"ffmpeg8": "ab" * 32}}
        info = pyav_wheel.build_info(pins, "linux-x86_64", doc)
        self.assertIn("PyAV 17.1.0+lgpl built against FFmpeg 8.1.3", info)
        self.assertIn(pins.ffmpeg_dev["linux-x86_64"].sha256, info)
        self.assertIn("--enable-shared", info)
        notice = pyav_wheel.source_notice(pins, "windows-x86_64")
        self.assertIn("ffmpeg-dev-8.1.3-source.tar.gz", notice)
        self.assertIn(pins.pyav.sha256, notice)
        self.assertIn("Lesser General", notice)

    def test_wheel_content_scan(self):
        good = ["av/_core.abi3.so", "av.libs/libavcodec-1a2b.so.62", "av.libs/libavformat-1.so.62",
                "av.libs/libavutil-1.so.60", "av.libs/libswresample-1.so.6"]
        self.assertEqual(pyav_wheel.wheel_contents_problems(good), [])
        self.assertTrue(pyav_wheel.wheel_contents_problems(good + ["av.libs/libx264-164.so"]))
        self.assertTrue(pyav_wheel.wheel_contents_problems(good[:3]))


class VerifyStepTest(unittest.TestCase):
    def test_verify_refuses_a_pypi_named_wheel_before_installing_anything(self):
        with tempfile.TemporaryDirectory() as tmp:
            build = pyav_wheel.WheelBuild("linux-x86_64", Path(tmp) / "out", Path(tmp) / "work", Path(tmp) / "cache")
            wheel = Path(tmp) / "av-17.1.0-cp311-abi3-manylinux_2_34_x86_64.whl"
            with zipfile.ZipFile(wheel, "w"):
                pass
            with mock.patch.object(build, "make_venv") as venv, self.assertRaisesRegex(SystemExit, "expected 17.1.0\\+lgpl"):
                build.verify(wheel)
            venv.assert_not_called()

    def test_the_linux_repair_gives_the_wheel_exactly_the_pinned_platform_tag(self):
        # auditwheel otherwise names the wheel with a compound tag and the
        # file name no longer matches Harmonia's pin.
        with tempfile.TemporaryDirectory() as tmp:
            build = pyav_wheel.WheelBuild("linux-x86_64", Path(tmp) / "out", Path(tmp) / "work", Path(tmp) / "cache")
            build.osname = "linux"
            build.env = {"PATH": "/usr/bin"}
            with mock.patch.object(build, "run") as run, mock.patch.object(build, "only_wheel", create=True):
                try:
                    build.repair(Path(tmp) / "py", Path(tmp) / "raw.whl")
                except SystemExit:
                    pass
            argv = run.call_args_list[0].args[1]
            self.assertEqual(argv[argv.index("--plat") + 1], build.pins.manylinux)
            self.assertIn("--only-plat", argv)

    def test_a_wheel_target_must_be_built_on_that_platform(self):
        with tempfile.TemporaryDirectory() as tmp:
            build = pyav_wheel.WheelBuild("windows-x86_64", Path(tmp), Path(tmp), Path(tmp))
            with mock.patch("harmonia_components.platforms.current_platform", return_value="linux-x86_64"), \
                    self.assertRaisesRegex(SystemExit, "must be built on that platform"):
                build.check_host()

    def test_macos_is_not_a_wheel_target_yet(self):
        with self.assertRaises(pyav_wheel.PyAVWheelError):
            pyav_wheel.WheelBuild("macos-arm64", Path("o"), Path("w"), Path("c"))


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_tag_series_is_separate_from_releases(self):
        self.assertIn('"pyav-wheel-*"', self.text)
        release = (config.COMPONENTS_DIR / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertNotIn("pyav-wheel", release)
        self.assertNotIn("pyav-wheel", (config.COMPONENTS_DIR / ".github" / "workflows" / "ffmpeg-dev.yml").read_text(encoding="utf-8"))

    def test_workflow_tests_attests_and_never_marks_latest(self):
        self.assertIn("unittest discover", self.text)
        self.assertIn("attest-build-provenance", self.text)
        self.assertIn("release/*.whl", self.text)
        self.assertIn("SHA256SUMS", self.text)
        self.assertIn('make_latest: "false"', self.text)
        self.assertIn("pyav_wheel.check_tag", self.text)
        self.assertNotIn("secrets.", self.text)

    def test_builds_every_wheel_target_and_publishes_only_with_both(self):
        for p in pyav_wheel.TARGETS:
            self.assertIn(f"platform: {p}", self.text)
        self.assertIn("manylinux_2_34_x86_64.whl", self.text)
        self.assertIn("win_amd64.whl", self.text)
        self.assertIn("exactly two wheels", self.text)

    def test_every_action_is_pinned_to_a_commit(self):
        for line in re.findall(r"uses: (\S+)", self.text):
            self.assertRegex(line, r"@[0-9a-f]{40}$")

    def test_linux_script_is_present_and_runs_the_builder(self):
        script = (config.COMPONENTS_DIR / "ci" / "pyav-wheel-linux.sh").read_text(encoding="utf-8")
        self.assertIn("build_pyav_wheel.py\" --platform linux-x86_64", script)
        self.assertIn("ubuntu:22.04", self.text)


if __name__ == "__main__":
    unittest.main()
