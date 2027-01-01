import importlib
import os
import pkgutil
import sys
from pathlib import Path

import pytest

import fieldcheck.cards
from fieldcheck import keys
from fieldcheck.cards import records

from .fakes import FakeScanner, RecordingApp
from .samples import FACTORY_KEY


@pytest.fixture
def replace(monkeypatch):
    """replace(name, value) in every Cards module that has the name, because they import names from each other."""

    def replace(name, value):
        modules = [
            importlib.import_module(f"fieldcheck.cards.{module.name}")
            for module in pkgutil.iter_modules(fieldcheck.cards.__path__)
        ]
        having = [module for module in modules if hasattr(module, name)]
        assert having, f"no Cards module has {name}"
        for module in having:
            monkeypatch.setattr(module, name, value)

    return replace


@pytest.fixture(autouse=True)
def blanks(tmp_path, monkeypatch, replace):
    """The folder with card backups and the undo record. Nothing is ever written to the real home folder."""
    folder = tmp_path / "blanks"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(records.LOGS, "folder", str(tmp_path / "logs"))
    replace("BLANKS", str(folder))
    return folder


@pytest.fixture(autouse=True)
def no_sound(replace):
    replace("beep", lambda kind: None)


@pytest.fixture(autouse=True)
def no_reader_thread(monkeypatch):
    monkeypatch.setattr("fieldcheck.cards.app.Scanner", FakeScanner)


@pytest.fixture
def app():
    return RecordingApp()


@pytest.fixture
def key_file(blanks):
    """Makes a MIFARE key file: the same key for all 16 sectors, A and B."""

    def write(name="card", key=FACTORY_KEY):
        path = blanks / f"{name}-key.bin"
        path.write_bytes(key * 32)
        return str(path)

    return write


@pytest.fixture
def keypad(monkeypatch, replace):
    """keypad(presses, ...): what each look at the keypad returns, then nothing."""

    def script(*looks):
        waiting = list(looks)

        def read_keys(fds, timeout=0.2):
            return waiting.pop(0) if waiting else []

        monkeypatch.setattr(keys, "read_keys", read_keys)
        monkeypatch.setattr("fieldcheck.ui.read_keys", read_keys)
        replace("read_keys", read_keys)

    return script


class Client:
    """The pretend proxmark3 program and the port its board is on."""

    def __init__(self, folder):
        self.folder = folder
        self.port = folder / "port"

    def happened(self, name):
        return (self.folder / name).exists()


@pytest.fixture
def client(tmp_path, monkeypatch, replace):
    folder = tmp_path / "client"
    folder.mkdir()
    program = folder / "proxmark3"
    source = Path(__file__).with_name("fake_proxmark3.py").read_text(encoding="utf-8")
    program.write_text(f"#!{sys.executable}\n{source}", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    client = Client(folder)
    client.port.touch()
    replace("PORT", str(client.port))
    return client
