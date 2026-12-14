"""Check an installed ``av`` is LGPL-only. Run with the interpreter the wheel
was installed into (``python -I verify_av.py [--aiortc]``); exits non-zero on
any failure and prints what it checked.

Checks, all of which must pass:

* every FFmpeg library ``av`` loaded reports the licence
  ``LGPL version 2.1 or later`` (``av._core.library_meta[...]["license"]``);
* no library's configure line contains ``--enable-gpl``, ``--enable-nonfree``,
  ``--enable-version3``, ``libx264`` or ``libx265``;
* no GPL encoder is available (``libx264``, ``libx265``, ``libxvid``, ...);
* the codecs aiortc can negotiate for audio exist (opus, G.711, G.722);
* no bundled shared library is named after a GPL codec library;
* with ``--aiortc``: aiortc imports against this ``av`` and two in-process
  peers exchange a message over a WebRTC data channel (what the radio uses).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

EXPECTED_LICENSE = "LGPL version 2.1 or later"
FORBIDDEN_CONFIG = ("--enable-gpl", "--enable-nonfree", "--enable-version3", "libx264", "libx265")
GPL_ENCODERS = ("libx264", "libx264rgb", "libx265", "libxvid", "libxavs2", "libdavs2")
GPL_LIBRARY_NAMES = ("x264", "x265", "xvid", "postproc", "rubberband", "vidstab", "fdk")
AIORTC_AUDIO = {"encoder": ["libopus", "pcm_alaw", "pcm_mulaw", "g722"],
                "decoder": ["libopus", "pcm_alaw", "pcm_mulaw", "g722"]}


def _bundled_libraries(av_dir: str):
    """The shared libraries the repair tool bundled for av: av/.dylibs (delocate),
    av.libs next to av/ (auditwheel, delvewheel) — not av's own extension modules."""
    out = []
    for d in (os.path.join(av_dir, ".dylibs"), av_dir + ".libs", av_dir):
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if f.endswith((".dylib", ".dll")) or (".so." in f):
                out.append(os.path.join(d, f))
    return sorted(set(out))


def check_av() -> list:
    import av
    from av import _core
    from av.codec import Codec

    problems = []
    print(f"av {av.__version__} from {av.__file__}")
    print(f"ffmpeg {_core.ffmpeg_version_info}")
    for name, meta in sorted(_core.library_meta.items()):
        lic = meta["license"]
        conf = meta["configuration"]
        print(f"  {name} {'.'.join(map(str, meta['version']))}: licence {lic!r}")
        if lic != EXPECTED_LICENSE:
            problems.append(f"{name} licence is {lic!r}, expected {EXPECTED_LICENSE!r}")
        bad = [tok for tok in FORBIDDEN_CONFIG if tok in conf]
        if bad:
            problems.append(f"{name} configuration contains {bad}")
    print(f"  configuration: {_core.library_meta['libavcodec']['configuration']}")

    for enc in GPL_ENCODERS:
        try:
            Codec(enc, "w")
        except Exception:
            continue
        problems.append(f"GPL encoder {enc} is available")
    for mode, names in AIORTC_AUDIO.items():
        for n in names:
            try:
                Codec(n, "w" if mode == "encoder" else "r")
            except Exception as exc:  # UnknownCodecError
                problems.append(f"aiortc audio {mode} {n} missing: {exc}")
    av_dir = os.path.dirname(os.path.abspath(av.__file__))
    libs = _bundled_libraries(av_dir)
    print("  bundled libraries:")
    for p in sorted(libs):
        print(f"    {os.path.relpath(p, os.path.dirname(av_dir))}  {os.path.getsize(p)} bytes")
        low = os.path.basename(p).lower()
        if any(g in low for g in GPL_LIBRARY_NAMES):
            problems.append(f"bundled GPL library {p}")
    return problems


def check_aiortc() -> list:
    import asyncio

    import aiortc
    from aiortc import RTCPeerConnection

    print(f"aiortc {aiortc.__version__}: data-channel loopback")

    async def run():
        a, b = RTCPeerConnection(), RTCPeerConnection()
        got = asyncio.get_running_loop().create_future()

        @b.on("datachannel")
        def on_channel(ch):
            @ch.on("message")
            def on_message(msg):
                if not got.done():
                    got.set_result(msg)

        ch = a.createDataChannel("radio")

        @ch.on("open")
        def on_open():
            ch.send("hello radio")

        await a.setLocalDescription(await a.createOffer())
        await b.setRemoteDescription(a.localDescription)
        await b.setLocalDescription(await b.createAnswer())
        await a.setRemoteDescription(b.localDescription)
        try:
            return await asyncio.wait_for(got, 30)
        finally:
            await a.close()
            await b.close()

    msg = asyncio.run(run())
    print(f"  received {msg!r}")
    return [] if msg == "hello radio" else [f"data channel delivered {msg!r}"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    ap.add_argument("--aiortc", action="store_true", help="also run the aiortc data-channel smoke test")
    ap.add_argument("--json", help="write the result to this file")
    args = ap.parse_args(argv)
    problems = check_av()
    if args.aiortc:
        problems += check_aiortc()
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"ok": not problems, "problems": problems}, fh, indent=2)
    if problems:
        print("FAILED:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("OK: av is LGPL-only")
    return 0


if __name__ == "__main__":
    sys.exit(main())
