"""scripts/redact_captures.py on HAR and text captures."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/redact_captures.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=False)  # noqa: S603


def test_har_redaction(tmp_path: Path) -> None:
    har = {
        "log": {
            "entries": [
                {
                    "request": {"url": "http://h/?code=7&asyn=0&id=!", "headers": []},
                    "response": {"content": {"text": "KEY123\r\nTABLEABC\r\n"}},
                },
                {
                    "request": {"url": "http://h/?code=7&asyn=0&id=ScRaMbLeD", "headers": []},
                    "response": {"content": {"text": "00000\r\nTOKEN99\r\n"}},
                },
                {
                    "request": {
                        "url": "http://h/?code=2&asyn=0&id=TOKEN99",
                        "headers": [{"name": "Cookie", "value": "a=b"}],
                        "postData": {"text": "33|2,1,0"},
                    },
                    "response": {
                        "content": {
                            "text": "00000\r\nid 33|2,1,0\r\nbEnable 1\r\ncPskSecret SuperSecret\r\n"
                            "cUsrPIN 12345670\r\nmac AA:BB:CC:11:22:33\r\n"
                        }
                    },
                },
            ]
        }
    }
    raw = tmp_path / "raw"
    raw.mkdir()
    src = raw / "session.har"
    src.write_text(json.dumps(har))
    out_dir = tmp_path / "out"
    assert _run(str(src), "-o", str(out_dir)).returncode == 0
    text = (out_dir / "session.har").read_text()
    for secret in (
        "KEY123",
        "TABLEABC",
        "ScRaMbLeD",
        "TOKEN99",
        "SuperSecret",
        "12345670",
        "a=b",
        "11:22:33",
    ):
        assert secret not in text
    assert "bEnable 1" in text
    assert _run("--check", str(out_dir)).returncode == 0
    assert _run("--check", str(src)).returncode == 1


def test_check_flags_text(tmp_path: Path) -> None:
    bad = tmp_path / "notes.txt"
    bad.write_text("cPskSecret RealKey123\n")
    result = _run("--check", str(tmp_path))
    assert result.returncode == 1 and "cPskSecret" in result.stdout


def test_repository_docs_are_clean() -> None:
    assert _run("--check", str(ROOT / "docs")).returncode == 0
