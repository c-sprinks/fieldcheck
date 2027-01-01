"""The package as a whole: one version everywhere, and every part can be opened."""

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import fieldcheck
from fieldcheck.screen import H, W

ROOT = Path(__file__).resolve().parents[1]
MODULES = sorted(
    ".".join(path.relative_to(ROOT / "src").with_suffix("").parts)
    for path in (ROOT / "src/fieldcheck").rglob("*.py")
    if path.name != "__init__.py"
)


def test_version_is_the_same_everywhere():
    store = json.loads((ROOT / "packaging/store/app-builder.json").read_text(encoding="utf-8"))
    changelog = (ROOT / "debian/changelog").read_text(encoding="utf-8")
    assert store["version"] == fieldcheck.__version__
    assert re.match(r"fieldcheck \((.+?)\)", changelog)[1] == fieldcheck.__version__


@pytest.mark.parametrize("module", MODULES)
def test_module_loads_on_its_own(module):
    """Imported first and alone, so an import cycle can't hide behind another module."""
    run = subprocess.run([sys.executable, "-c", f"import {module}"], cwd=ROOT / "src", capture_output=True, text=True)
    assert run.returncode == 0, run.stderr


def test_cards_does_not_load_the_network_checks():
    code = "import sys, fieldcheck.cards.app; print([m for m in sys.modules if m.startswith('fieldcheck.network')])"
    run = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "src", capture_output=True, text=True, check=True)
    assert run.stdout.strip() == "[]"


def test_folder_opens_in_isolated_mode():
    run = subprocess.run([sys.executable, "-I", "-B", ROOT / "src", "--version"], capture_output=True, text=True)
    assert run.stdout.strip() == fieldcheck.__version__


OPEN_ON_A_FILE = """
import os
import sys
from fieldcheck import paths

user = int(sys.argv.pop(1))
os.geteuid = lambda: user
paths.LOG_DIR = sys.argv.pop(1)
from fieldcheck import cli, screen

screen.FB_DEV = sys.argv.pop(1)
cli.main()
"""


# Set in the test, because CI runs the tests as root.
ORDINARY_USER = "1000"
PARTS = ["front", "network", "cameras", "cards"]


@pytest.mark.parametrize("part", PARTS)
def test_part_draws_its_screen_and_closes_when_told(part, tmp_path):
    """The launcher kills a part that is still open 3 seconds after TERM, before it has cleaned up."""
    picture = tmp_path / "screen"
    blank = bytes(W * H * 2)
    picture.write_bytes(blank)
    # No tools and no port, so that no part changes this machine's network or sends anything on it.
    environment = {
        **os.environ,
        "HOME": str(tmp_path),
        "PATH": "/nowhere",
        "FIELDCHECK_IFACE": "none",
        "PYTHONPATH": str(ROOT / "src"),
    }
    command = [sys.executable, "-c", OPEN_ON_A_FILE, ORDINARY_USER, tmp_path / "logs", picture, part]
    app = subprocess.Popen(command, env=environment, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 15
        while picture.read_bytes() == blank and app.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert picture.read_bytes() != blank, app.communicate(timeout=5)[1] if app.poll() is not None else "no picture"
        time.sleep(1)
        app.send_signal(signal.SIGTERM)
        _, errors = app.communicate(timeout=3)
        assert "Traceback" not in errors
    finally:
        app.kill()


@pytest.mark.parametrize("part", PARTS)
def test_root_is_refused(part, tmp_path):
    picture = tmp_path / "screen"
    picture.write_bytes(b"")
    command = [sys.executable, "-c", OPEN_ON_A_FILE, "0", tmp_path / "logs", picture, part]
    environment = {**os.environ, "PATH": "/nowhere", "FIELDCHECK_IFACE": "none", "PYTHONPATH": str(ROOT / "src")}
    app = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=15)
    assert app.returncode == 1
    assert app.stderr == "Run Field Check as an ordinary user, without sudo.\n"
    assert picture.read_bytes() == b""
    assert not (tmp_path / "logs").exists()
