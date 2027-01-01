"""Saving the network checks' results."""

from fieldcheck.keys import K_N
from fieldcheck.logs import Logs, name_run
from fieldcheck.network.device_list import DeviceList, needs_list
from fieldcheck.network.link import IFACE
from fieldcheck.network.progress import BUSY
from fieldcheck.network.wire import RAW
from fieldcheck.paths import LOG_DIR
from fieldcheck.screen import BAD


class NetworkLogs(Logs):
    def open_run(self, ui, keys, every, run):
        """A run with many devices opens as a list, like it did when it was new."""
        path, when, what = run
        lines = self.read(path)
        if not needs_list(lines):
            return super().open_run(ui, keys, every, run)

        def rename():
            name_run(ui, keys, path)
            return next((words for saved, _, words in self.list() if saved == path), what)

        DeviceList(ui, keys, what, lines, when, {K_N: ("Name", rename)}).run()
        return self.list()


KINDS = {
    "Quick": "^quick",
    "Switch": "^switch",
    "Find": "^find|^scan$",
    "Direct": "^direct",
    "DHCP": "^hand-out",
    "Maker": "^try-",
    "Other": "",
}
LOGS = NetworkLogs(f"{LOG_DIR}/network", "Network", "12-23   dec 23   switch   axis   172 28", KINDS)


def keep_log(name, lines):
    """Save a finished check. Returns its path, or "" when there was nothing to keep or it couldn't be written."""
    if lines:
        no_link = lines[0][0] == BAD and lines[0][1].startswith("Link: ")
        if no_link or lines[0] == BUSY[0]:
            return ""
    try:
        return LOGS.save(name, lines, f" — iface {IFACE}", RAW)
    except OSError:
        return ""
    finally:
        RAW.clear()
