#!/usr/bin/env python3
"""Unit and smoke tests for scripts/record-demo.py."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).with_name("record-demo.py")
spec = importlib.util.spec_from_file_location("record_demo", SCRIPT)
assert spec is not None and spec.loader is not None
rd = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = rd
spec.loader.exec_module(rd)


def assert_eq(got, want, msg: str) -> None:
    if got != want:
        raise AssertionError(f"{msg}: expected {want!r}, got {got!r}")


def test_terminal_screen_basics_and_sgr() -> None:
    replies: list[bytes] = []
    scr = rd.TerminalScreen(cols=40, rows=6, reply_cb=replies.append)

    # Split UTF-8 across feed() boundaries + SGR styles
    raw = "\x1b[1;36m~/demo\x1b[0m \x1b[32m❯\x1b[0m \x1b[3;2mthinking…\x1b[0m".encode("utf-8")
    scr.feed(raw[:13])
    scr.feed(raw[13:20])
    scr.feed(raw[20:])
    assert_eq(scr.visible_text(), "~/demo ❯ thinking…", "split UTF-8 text")
    assert_eq(scr.grid[0][0].style.bold, True, "bold style set")
    assert_eq(scr.grid[0][0].style.fg, rd.ANSI_16[6], "cyan fg")
    assert_eq(scr.grid[0][7].style.fg, rd.ANSI_16[2], "green prompt glyph")
    assert_eq(scr.grid[0][9].style.italic, True, "italic thinking")
    assert_eq(scr.grid[0][9].style.dim, True, "dim thinking")

    # 256-color and 24-bit truecolor SGR + reset
    scr.feed(b"\r\n\x1b[38;5;208mA\x1b[38;2;10;20;30;48;2;40;50;60mB\x1b[39;49mC")
    assert_eq(scr.grid[1][0].style.fg, rd.xterm256_color(208), "256-color fg")
    assert_eq(scr.grid[1][1].style.fg, (10, 20, 30), "truecolor fg")
    assert_eq(scr.grid[1][1].style.bg, (40, 50, 60), "truecolor bg")
    assert_eq(scr.grid[1][2].style.fg, None, "default fg restored")
    assert_eq(scr.grid[1][2].style.bg, None, "default bg restored")

    # Live spinner in-place line erase (\r\x1b[2K) & cursor visibility (?25l / ?25h)
    scr.feed("\r\n\x1b[?25l⠋ thinking…".encode("utf-8"))
    assert_eq(scr.cursor_visible, False, "cursor hidden during spinner")
    assert "⠋ thinking…" in scr.visible_text(), "spinner visible"
    scr.feed("\r\x1b[2K\x1b[?25h⏺ bash · ok".encode("utf-8"))
    assert_eq(scr.cursor_visible, True, "cursor restored")
    assert "⠋ thinking…" not in scr.visible_text(), "spinner line cleared"
    assert "⏺ bash · ok" in scr.visible_text(), "settled tool row shown"

    # Inline Select dialog in-place redraw using DECSC (\x1b7) / DECRC (\x1b8) + ED (\x1b[J)
    scr.feed("\r\n\x1b7? Pick:\r\n  ❯ one\r\n    two".encode("utf-8"))
    assert "❯ one" in scr.visible_text(), "initial select choice"
    scr.feed("\x1b8\x1b[J? Pick:\r\n    one\r\n  ❯ two".encode("utf-8"))
    txt = scr.visible_text()
    assert "❯ two" in txt and "❯ one" not in txt, f"select redraw failed: {txt!r}"

    # Wide CJK characters occupy 2 cells cleanly
    scr2 = rd.TerminalScreen(cols=10, rows=3)
    scr2.feed("漢字a".encode("utf-8"))
    assert_eq(scr2.grid[0][0].ch, "漢", "first wide char")
    assert_eq(scr2.grid[0][1].wide_cont, True, "first wide cont")
    assert_eq(scr2.grid[0][2].ch, "字", "second wide char")
    assert_eq(scr2.grid[0][4].ch, "a", "ascii after wide chars")
    assert_eq(scr2.visible_text(), "漢字a", "wide visible text")

    # Alternate screen buffer resets cleanly on TerminalScreen.reset()
    scr3 = rd.TerminalScreen(cols=20, rows=4)
    scr3.feed(b"old-chapter\x1b[?1049hALT")
    scr3.reset()
    scr3.feed(b"new-chapter\x1b[?1049l")
    assert "new-chapter" in scr3.visible_text() and "old-chapter" not in scr3.visible_text(), "alt screen cleared on reset"

    # DSR (\x1b[6n) and OSC 11 (\x1b]11;?\x07) replies
    scr.feed(b"\x1b[6n\x1b]11;?\x07")
    assert any(r.startswith(b"\x1b[") and r.endswith(b"R") for r in replies), "DSR reply sent"
    assert any(b"]11;rgb:" in r for r in replies), "OSC 11 reply sent"


def test_asciinema_cast_writer() -> None:
    with tempfile.TemporaryDirectory(prefix="prefaix-cast-test-") as td:
        cast_path = os.path.join(td, "demo.cast")
        raw_glyph = "⏺ ok\r\n".encode("utf-8")
        rd.write_asciinema_cast(
            cast_path,
            80,
            24,
            [
                (0.0, "chapter", b"Intro"),
                (0.1, "clear", b""),
                (0.2, "data", raw_glyph[:2]),
                (0.25, "data", raw_glyph[2:]),
            ],
        )
        lines = Path(cast_path).read_text(encoding="utf-8").splitlines()
        assert_eq(len(lines), 3, "header + clear + joined split UTF-8 event")
        header = json.loads(lines[0])
        assert_eq(header["version"], 2, "asciinema v2")
        assert_eq(header["width"], 80, "cast width")
        assert_eq(header["height"], 24, "cast height")
        ev1 = json.loads(lines[1])
        ev2 = json.loads(lines[2])
        assert_eq(ev1[1], "o", "clear output event")
        assert_eq(ev2, [0.25, "o", "⏺ ok\r\n"], "split UTF-8 data event decoded cleanly")


def test_cli_smoke_against_binary() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    prefaix_bin = repo_root / "build" / "prefaix"
    if not (prefaix_bin.is_file() and os.access(prefaix_bin, os.X_OK)):
        print("skip: build/prefaix not built; skipped live PTY smoke")
        return

    has_video_deps = shutil.which("ffmpeg") is not None
    if has_video_deps:
        try:
            import PIL  # noqa: F401, PLC0415
        except ImportError:
            has_video_deps = False

    with tempfile.TemporaryDirectory(prefix="prefaix-record-smoke-") as td:
        cast_path = os.path.join(td, "quick.cast")
        mp4_path = os.path.join(td, "quick.mp4")
        png_path = os.path.join(td, "quick.png")

        cmd = [
            sys.executable,
            str(SCRIPT),
            "--bin",
            str(prefaix_bin),
            "--suite",
            "quick",
            "--shell",
            "zsh",
            "--fps",
            "15",
            "--cast",
            cast_path,
        ]
        if has_video_deps:
            cmd.extend(["--out", mp4_path, "--filmstrip", png_path])
        else:
            cmd.append("--no-video")

        env_with_pi = os.environ.copy()
        env_with_pi["PREFAIX_AGENT_BACKEND"] = "pi"
        res = subprocess.run(cmd, env=env_with_pi, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            raise AssertionError(f"record-demo.py quick suite failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        assert "visual/PTY assertions passed" in res.stdout, f"unexpected stdout: {res.stdout!r}"
        assert Path(cast_path).stat().st_size > 100, "cast file non-empty"

        if has_video_deps:
            mp4_bytes = Path(mp4_path).read_bytes()
            assert len(mp4_bytes) > 4096 and b"ftyp" in mp4_bytes[:32], "valid MP4 container"
            png_bytes = Path(png_path).read_bytes()
            assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n"), "valid PNG filmstrip"

        # Declarative custom scenario JSON file test (2 turns with same needle + pause mark)
        scenario_path = os.path.join(td, "custom.json")
        Path(scenario_path).write_text(
            json.dumps(
                {
                    "chapters": [
                        {
                            "title": "Custom multi-turn scenario",
                            "fresh_daemon": True,
                            "env": {"PREFAIX_FAKE_SCENARIO": "hello", "PREFAIX_FAKE_PACING_MS": "40"},
                            "steps": [
                                {"action": "type_line", "text": ": first", "char_delay_s": 0.01},
                                {"action": "wait_for_prompt", "needle": "Hello from the fake backend."},
                                {"action": "type_line", "text": ": second", "char_delay_s": 0.01},
                                {"action": "wait_for_prompt", "needle": "Hello from the fake backend."},
                                {"action": "assert", "contains": [": first", ": second", "Hello from the fake backend."], "cursor_visible": True},
                                {"action": "pause", "seconds": 0.2},
                            ],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        res2 = subprocess.run(
            [sys.executable, str(SCRIPT), "--bin", str(prefaix_bin), "--scenario-file", scenario_path, "--no-video"],
            env=env_with_pi,
            capture_output=True,
            text=True,
            timeout=45,
        )
        if res2.returncode != 0:
            raise AssertionError(f"custom scenario failed:\nSTDOUT:\n{res2.stdout}\nSTDERR:\n{res2.stderr}")

        # Scenario attempting to override backend away from fake must be rejected.
        bad_scenario = os.path.join(td, "bad-backend.json")
        Path(bad_scenario).write_text(
            json.dumps(
                {
                    "chapters": [
                        {
                            "title": "Forbidden live backend",
                            "env": {"PREFAIX_AGENT_BACKEND": "pi"},
                            "steps": [],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        res3 = subprocess.run(
            [sys.executable, str(SCRIPT), "--bin", str(prefaix_bin), "--scenario-file", bad_scenario, "--no-video"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert res3.returncode != 0 and "only permits fake backend" in res3.stderr, (
            f"expected live backend override to fail cleanly, got rc={res3.returncode} stderr={res3.stderr!r}"
        )


def main() -> None:
    test_terminal_screen_basics_and_sgr()
    test_asciinema_cast_writer()
    test_cli_smoke_against_binary()
    print("ok: scripts/record-demo.py checks passed")


if __name__ == "__main__":
    main()
