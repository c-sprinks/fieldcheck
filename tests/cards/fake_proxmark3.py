"""Stands in for the proxmark3 program: installed as `proxmark3` by the `client` fixture and run by the app.

It copies what matters about the real one: a line longer than 255 characters is cut, anything typed while a
command runs is noticed, and `wiegand decode` prints the real program's columns. Files next to it say what happened."""

import os
import select
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent


def say(text):
    print(text, flush=True)


def typed(wait):
    """Did anything arrive while a command was running?"""
    return bool(select.select([sys.stdin], [], [], wait)[0])


def format_row(name, description, facility, card, parity=""):
    say(f"[+] [{name:<8}] {description:<32} FC: {facility}  CN: {card}{parity}")


def decode_wiegand(bits):
    if len(bits) == 26:
        data = bits[1:25]
        fits = bits[0] == str(data[:12].count("1") % 2) and bits[25] == str(1 - data[12:].count("1") % 2)
        parity = f"  parity ( {'ok' if fits else 'fail'} )"
        format_row("H10301", "HID H10301 26-bit", int(data[:8], 2), int(data[8:], 2), parity)
    elif len(bits) == 32:
        format_row("Kantech", "Indala/Kantech KFS 32-bit", int(bits[7:15], 2), int(bits[15:31], 2))
        format_row("WIE32", "Wiegand 32-bit", int(bits[4:16], 2), int(bits[16:], 2))


def slow_dump(sectors):
    """`hf mf dump`: hangs the board when something is typed before it is finished."""
    for sector in range(sectors):
        say(f"[=] sector {sector}")
        if typed(0.2):
            (HERE / "disturbed").touch()
            time.sleep(60)
    say("[+] Done!")


def check_passwords():
    """`lf t55xx chk`: stops at any key."""
    say("Press <Enter> to exit")
    for _ in range(5):
        if typed(0.1):
            sys.stdin.buffer.raw.readline()
            say("aborted via keyboard!")
            return
    say("found valid password [ 51243648 ]")
    say("time in check pwd 1 seconds")


def search_empty_coil():
    """`lf search` with nothing on the coil: its COTAG step stops at Enter and throws away what was typed."""
    say("[=] Press <Enter> to exit")
    if typed(20):
        os.read(sys.stdin.fileno(), 4096)
    say("[=] Stopping")
    say("[=] Done: 1 samples (1 bytes)")
    say("[=] Couldn't identify a chipset")


def main():
    if sys.argv[1] == "-c":
        decode_wiegand(sys.argv[2].split()[-1])
        return
    while line := sys.stdin.buffer.raw.readline(255).decode():
        command = line.strip()
        if command.startswith("rem "):
            say("remark: " + command[4:])
        elif command.startswith("hf mf dump"):
            slow_dump(int(command.split()[-1]))
        elif command.startswith("lf t55xx chk"):
            check_passwords()
        elif command == "lf search":
            search_empty_coil()
        elif command == "hf iclass sniff":
            (HERE / "sniffing").write_text(str(os.getpid()))
            time.sleep(20)


main()
