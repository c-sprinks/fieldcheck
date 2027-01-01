"""The Proxmark3 client, kept open and driven through its command prompt.

Never use `hf 14a reader` on the open connection: it eats the next command and hangs.
"""

import os
import re
import select
import shutil
import subprocess
import time

PORT = "/dev/ttyACM0"
START_S = 5  # extra time for the first command, while the client starts
# Some steps can be stopped with Enter and throw away everything typed so far, also the marker of PM3.run(). `lf search`
# has one when the coil is empty: it looks for a COTAG card. The line after this one means that the step is over.
ATE_THE_MARKER = re.compile(r"Stopping\n.*\n")


def without_colours(text):
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def plain(data):
    """The client's output without colour codes, with every line ending in a newline."""
    return without_colours(data.decode(errors="replace")).replace("\r", "\n")


class PM3:
    """One proxmark3 client, kept open because every fresh start costs over a second.

    Commands that end by themselves go through run(). Commands that keep going until Enter are started with
    start(), read with feed() and stopped with finish().
    """

    def __init__(self):
        self.p = None
        self.n = 0
        self.rest = ""  # the line feed() has only seen part of
        # True while `hf iclass sniff` runs. Only the Proxmark's own button stops it; killing the client leaves the
        # board stuck until it is unplugged.
        self.sniffing = False

    def close(self):
        if self.p:
            self.p.kill()
            self.p.wait()
            self.p = None

    def open_client(self):
        self.p = subprocess.Popen(
            ["proxmark3", PORT],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=os.path.expanduser("~"),
            start_new_session=True,  # so the launcher's kill can't cut a card write short
        )
        os.set_blocking(self.p.stdout.fileno(), False)

    def type(self, text):
        """Send text to the client. False = it is gone."""
        if self.p is None:
            return False
        try:
            self.p.stdin.write(text.encode())
            self.p.stdin.flush()
        except OSError:
            self.close()
            return False
        return True

    def run(self, command, timeout=12):
        """Output of one command, or None when the Proxmark isn't answering."""
        if not os.path.exists(PORT):
            self.close()
            return None
        if self.p is None or self.p.poll() is not None:
            if not shutil.which("proxmark3"):
                return None
            self.open_client()
            timeout += START_S
        # A remark sent behind the command is echoed when the command is done.
        self.n += 1
        marker = f"rem CC{self.n}\n"
        mark = f"remark: CC{self.n}\n".encode()
        out = b""
        repeats = 0
        end = time.monotonic() + timeout
        if not self.type(f"{command}\n{marker}"):
            return None
        while mark not in out:
            if time.monotonic() > end or self.p.poll() is not None:
                self.close()
                return None
            if select.select([self.p.stdout], [], [], 0.2)[0]:
                out += self.p.stdout.read() or b""
            if len(ATE_THE_MARKER.findall(plain(out))) > repeats:
                repeats += 1
                if not self.type(marker):
                    return None
        return plain(out)

    def start(self, command):
        """Start a command that runs until Enter and return at once. False = the Proxmark isn't answering."""
        if self.run("rem") is None:
            return False
        self.rest = ""
        return self.type(f"{command}\n")

    def feed(self, wait=0.0):
        """New whole lines since the last call; None = the client died."""
        # The client stays alive when the Proxmark is unplugged, so look at the port too.
        if self.p is None or self.p.poll() is not None or not os.path.exists(PORT):
            self.close()
            return None
        if select.select([self.p.stdout], [], [], wait)[0]:
            self.rest += plain(self.p.stdout.read() or b"")
        *lines, self.rest = self.rest.split("\n")
        return [line.strip() for line in lines if line.strip()]

    def finish(self, waits=("Done!",), timeout=6):
        """Press Enter once per text in waits, then make sure the prompt is back. Returns the lines seen."""
        got = []
        for text in waits:
            if not self.type("\n"):
                return got
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                new = self.feed(0.2)
                if new is None:
                    return got
                got += new
                if any(text in line for line in new):
                    break
        self.run("rem", 4)  # no answer closes the client, and the next command opens a fresh one
        return got
