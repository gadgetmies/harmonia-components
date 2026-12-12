"""The FFmpeg development package: recipe, guards, staging helpers, layout. No network, no builds."""
import tempfile
import unittest
from pathlib import Path

from tests import _util  # noqa: F401  (sys.path)
from harmonia_components import archive, config, ffmpeg_dev, ffmpeg_features, guard, recipes

PLATFORMS = ("windows-x86_64", "linux-x86_64")


class ConfigTest(unittest.TestCase):
    def test_package_is_not_an_app_component(self):
        self.assertEqual(sorted(config.load()), sorted(config.COMPONENT_NAMES))
        self.assertNotIn("ffmpeg-dev", config.load())
        pkg = config.load_packages()["ffmpeg-dev"]
        self.assertEqual(pkg.version, "8.1.3")
        self.assertEqual([s.id for s in pkg.sources], ["ffmpeg8", "lame", "opus", "libogg", "libvorbis"])
        self.assertEqual(pkg.archive_name("linux-x86_64"), "ffmpeg-dev-8.1.3-linux-x86_64.tar.gz")
        self.assertEqual(pkg.source_archive_name, "ffmpeg-dev-8.1.3-source.tar.gz")
        self.assertEqual(config.get("ffmpeg-dev"), pkg)

    def test_release_workflow_ignores_package_tags(self):
        text = (config.COMPONENTS_DIR / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn('"[0-9][0-9][0-9][0-9].[0-9][0-9].[0-9][0-9].*"', text)
        self.assertNotIn("ffmpeg-dev", text)


class RecipeTest(unittest.TestCase):
    def test_shared_lgpl_flags(self):
        for p in PLATFORMS:
            with self.subTest(p=p):
                argv = recipes.ffmpeg_dev_configure(p)
                for flag in ("--enable-shared", "--disable-static", "--disable-programs", "--disable-everything",
                             "--disable-autodetect", "--disable-network", "--enable-libmp3lame", "--enable-libopus",
                             "--enable-libvorbis"):
                    self.assertIn(flag, argv)
                for forbidden in guard.FORBIDDEN_FLAGS:
                    self.assertNotIn(forbidden, argv)
                self.assertIn("--enable-w32threads" if p.startswith("windows") else "--enable-pthreads", argv)

    def test_feature_set_is_the_components_set_plus_aiortc_codecs(self):
        lists = ffmpeg_features.shared_lists()
        self.assertNotIn("ametadata", lists["filter"])
        self.assertIn("ametadata", ffmpeg_features.AUDIO_FILTERS)
        for name in ("pcm_alaw", "pcm_mulaw", "adpcm_g722"):
            self.assertIn(name, lists["encoder"])
        self.assertIn("adpcm_g722", lists["decoder"])
        self.assertNotIn("libx264", " ".join(recipes.ffmpeg_dev_configure("linux-x86_64")))

    def test_normalised_flags_drop_machine_paths(self):
        argv = recipes.ffmpeg_dev_configure("linux-x86_64")
        rendered = [a.format_map({"src_ffmpeg8": "/a/b", "inst": "/i", "prefix": "/p"}) for a in argv]
        flags = recipes.normalised_flags(rendered)
        self.assertEqual(flags, recipes.normalised_flags(argv[:2] + [a.replace("{prefix}", "/q") for a in argv[2:]]))
        self.assertIn("--extra-cflags=-O2 -fPIC", flags)
        self.assertIn("--extra-ldflags=-static-libgcc", flags)
        self.assertFalse([f for f in flags if f.startswith("--prefix") or "/p" in f.split("=", 1)[0]])

    def test_steps_build_deps_then_ffmpeg_in_its_own_build_dir(self):
        titles = [s.title for s in recipes.steps_for("ffmpeg-dev", "linux-x86_64")]
        self.assertEqual(titles[-3:], ["ffmpeg-dev: configure (shared, LGPL)", "ffmpeg-dev: build", "ffmpeg-dev: install"])
        self.assertTrue(titles[0].startswith("lame"))
        configure = recipes.steps_for("ffmpeg-dev", "linux-x86_64")[-3]
        self.assertEqual(configure.cwd, "{build_ffmpeg8}")
        self.assertEqual(configure.env, {"PKG_CONFIG_PATH": "{prefix}/lib/pkgconfig"})

    def test_configure_txt_covers_only_the_package_platforms(self):
        txt = recipes.render_configure_txt("ffmpeg-dev", "8.1.3", list(config.PACKAGE_PLATFORMS["ffmpeg-dev"]))
        self.assertIn("## windows-x86_64", txt)
        self.assertIn("## linux-x86_64", txt)
        self.assertNotIn("macos", txt)


class GuardTest(unittest.TestCase):
    def test_config_macros(self):
        h = "#define CONFIG_GPL 0\n#define CONFIG_NONFREE 0\n#define CONFIG_VERSION3 0\n"
        macros = ffmpeg_dev.parse_config_macros(h)
        ffmpeg_dev.check_config_macros(macros)
        with self.assertRaises(guard.LicenseGuardError) as cm:
            ffmpeg_dev.check_config_macros(ffmpeg_dev.parse_config_macros(h.replace("GPL 0", "GPL 1")))
        self.assertIn("CONFIG_GPL", str(cm.exception))
        with self.assertRaises(guard.LicenseGuardError):
            ffmpeg_dev.parse_config_macros("#define CONFIG_GPL 0\n")

    def test_glibc_ceiling(self):
        text = "0000 g DF .text 0 GLIBC_2.2.5 memcpy\n0000 g DF .text 0 GLIBC_2.31 x\n0000 g DF .text 0 GLIBC_2.4 y\n"
        self.assertEqual(ffmpeg_dev.highest_glibc(text), (2, 31))
        self.assertGreater(ffmpeg_dev.highest_glibc(text + "GLIBC_2.34 z"), ffmpeg_dev.GLIBC_CEILING)
        self.assertEqual(ffmpeg_dev.highest_glibc("nothing"), (0, 0))

    def test_pc_prefix_is_relocatable(self):
        pc = "prefix=/tmp/work/inst\nlibdir=/tmp/work/inst/lib\nincludedir=/tmp/work/inst/include\nName: libavcodec\nLibs: -L${libdir} -lavcodec\n"
        out = ffmpeg_dev.rewrite_pc_prefix(pc)
        self.assertIn("prefix=${pcfiledir}/../..\n", out)
        self.assertIn("libdir=${prefix}/lib\nincludedir=${prefix}/include\n", out)
        self.assertNotIn("/tmp/work", out)
        with self.assertRaises(RuntimeError):
            ffmpeg_dev.rewrite_pc_prefix("Name: x\n")


class LayoutTest(unittest.TestCase):
    def make(self, platform, drop=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "stage"
        files = ["BUILD-INFO.txt", "configure.json", "licenses/ffmpeg-COPYING.txt"]
        for lib in archive.DEV_LIBRARIES:
            files += [f"lib/pkgconfig/lib{lib}.pc", f"include/lib{lib}/{lib}.h"]
            files += ([f"bin/{lib}-62.dll", f"lib/{lib}.lib"] if platform.startswith("windows")
                      else [f"lib/lib{lib}.so.62.1.0"])
        for f in files:
            if f != drop:
                (root / f).parent.mkdir(parents=True, exist_ok=True)
                (root / f).write_text("x")
        if platform.startswith("linux"):
            for lib in archive.DEV_LIBRARIES:
                (root / f"lib/lib{lib}.so").symlink_to(f"lib{lib}.so.62.1.0")
        out = Path(tmp.name) / "p.tar.gz"
        archive.make_tar_gz(root, out)
        return archive.members(out)

    def test_complete_packages_pass(self):
        for p in PLATFORMS:
            archive.check_dev_layout(p, self.make(p))

    def test_missing_pieces_fail(self):
        for p, drop in (("windows-x86_64", "lib/avcodec.lib"), ("windows-x86_64", "bin/avutil-62.dll"),
                        ("linux-x86_64", "lib/libavcodec.so.62.1.0"), ("linux-x86_64", "lib/pkgconfig/libavutil.pc"),
                        ("linux-x86_64", "configure.json"), ("linux-x86_64", "licenses/ffmpeg-COPYING.txt")):
            with self.subTest(p=p, drop=drop), self.assertRaises(archive.LayoutError):
                archive.check_dev_layout(p, self.make(p, drop))


if __name__ == "__main__":
    unittest.main()
