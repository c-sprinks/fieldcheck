"""Running commands. These start real ones."""

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from fieldcheck import shell

from .zero import wait_until

SRC = Path(__file__).resolve().parents[2] / "src"
UNUSED_PORT = "fctest0"  # keeps the clean-up away from a real Field Check on this machine

needs_pkill = pytest.mark.skipif(not shutil.which("pkill"), reason="needs pkill (package procps)")


def start_python(code, *words, **options):
    environment = {**os.environ, "PYTHONPATH": str(SRC), "FIELDCHECK_IFACE": UNUSED_PORT}
    return subprocess.Popen([sys.executable, "-B", "-c", code, *words], env=environment, text=True, **options)


def is_running(command):
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            if path.read_bytes().rstrip(b"\0").replace(b"\0", b" ").decode() == command:
                return True
        except OSError:
            continue
    return False


def test_page_that_is_not_utf8_is_still_read():
    assert shell.sh(r"printf 'Caf\351 menu'") == "Caf\N{REPLACEMENT CHARACTER} menu"


def test_timeout_ends_everything_the_command_started():
    nap = f"sleep 41.{os.getpid()}"
    shell.sh(f"{nap} & {nap}; echo done", timeout=0.3)
    wait_until(lambda: not is_running(nap))


def test_killed_app_takes_its_running_scan_along():
    scan = f"sleep 47.{os.getpid()}"
    code = """
import signal, sys, threading, time
from fieldcheck import shell
from fieldcheck.network import run

def scan_again_and_again():
    while True:
        shell.sh(sys.argv[1])

run.clean_up = lambda: time.sleep(0.3)
run.RUNNING["on"] = True
signal.signal(signal.SIGTERM, run.killed)
threading.Thread(target=scan_again_and_again, daemon=True).start()
time.sleep(20)
"""
    app = start_python(code, scan)
    try:
        wait_until(lambda: is_running(scan))
        app.send_signal(signal.SIGTERM)
        assert app.wait(8) == 128 + signal.SIGTERM
        time.sleep(0.2)
        assert not is_running(scan)
    finally:
        app.kill()


@needs_pkill
def test_start_stops_only_scans_an_earlier_copy_left():
    def pretend_scan(options):
        return subprocess.Popen(["bash", "-c", f"exec -a 'arp-scan -I {UNUSED_PORT} {options}' sleep 48"])

    ours, somebody_elses = pretend_scan("--arpspa=0.0.0.0 -x -g"), pretend_scan("-l")
    try:
        wait_until(lambda: is_running(f"arp-scan -I {UNUSED_PORT} -l 48"))
        wait_until(lambda: is_running(f"arp-scan -I {UNUSED_PORT} --arpspa=0.0.0.0 -x -g 48"))
        assert start_python("from fieldcheck.network import run; run.clean_up()").wait(10) == 0
        assert ours.wait(3) == -signal.SIGTERM
        assert somebody_elses.poll() is None
    finally:
        ours.kill()
        somebody_elses.kill()


@pytest.mark.parametrize("checking, clean_ups", [(True, 2), (False, 1)])
def test_ctrl_c_cleans_up_after_a_running_check(tmp_path, checking, clean_ups):
    """Once at the start for what an earlier copy left, and once more only if a check was running."""
    code = """
import os, sys, time
from pathlib import Path
from fieldcheck.network import app, run

os.environ["PATH"] = "/nowhere"  # main() finds no tool to change this machine with

folder, checking = Path(sys.argv[1]), sys.argv[2] == "True"

def clean_up():
    with open(folder / "clean-ups", "a") as f:
        f.write("x")

def menu_loop():
    run.RUNNING["on"] = checking
    print("ready", flush=True)
    time.sleep(15)

run.LOCK = str(folder / "lock")
app.clean_up = run.clean_up = clean_up
app.menu_loop = menu_loop
app.main()
"""
    program = start_python(code, str(tmp_path), str(checking), stdout=subprocess.PIPE)
    try:
        assert program.stdout.readline() == "ready\n"
        program.send_signal(signal.SIGINT)
        assert program.wait(8) == 128 + signal.SIGINT
    finally:
        program.kill()
        program.stdout.close()
    assert len((tmp_path / "clean-ups").read_text()) == clean_ups
