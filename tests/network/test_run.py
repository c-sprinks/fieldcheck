"""One check at a time, and nothing left behind afterwards."""

from fieldcheck.network import run
from fieldcheck.network.loan import LOAN
from fieldcheck.network.progress import BUSY
from fieldcheck.screen import BAD


def test_clean_up_removes_only_our_own_addresses(zero):
    given = "inet 10.9.9.9/24 scope global eth0"
    zero.addresses = [
        "inet 192.168.0.250/24 scope link eth0:dc",
        "inet 192.168.250.1/24 scope global proto 0xfa eth0",
        "inet 169.254.250.250/16 scope link eth0:ll",
        given,
    ]
    run.clean_up()
    assert zero.addresses == [given]


def test_clean_up_ends_our_servers_and_scans(zero):
    run.clean_up()
    kills = " ".join(command for command in zero.commands if "pkill" in command)
    assert "fieldcheck-leases" in kills and "rp-scan" in kills and "map -Pn" in kills


def test_second_check_is_refused_while_one_runs(zero):
    ran = []
    inner = run.run_alone(lambda: run.run_alone(lambda: ran.append("second")))
    assert inner == BUSY
    assert ran == []


def test_next_check_may_start_after_the_first(zero):
    assert run.run_alone(lambda: "first") == "first"
    assert run.run_alone(lambda: "second") == "second"


def test_crashed_check_gives_its_address_back(zero):
    zero.already_checked()

    def crash():
        LOAN.take("192.168.0.90")
        raise ValueError("no such thing")

    assert run._safe(crash) == [(BAD, "Error: ValueError"), (None, "no such thing")]
    assert zero.borrowed and not zero.still_borrowing


def test_unexpected_error_keeps_its_traceback(zero, errors_file):
    def broken():
        raise KeyError("ac:cc")

    run._safe(broken)
    assert "in broken" in errors_file.read_text()


def test_nothing_is_run_when_the_lock_cannot_be_opened(zero, tmp_path, errors_file):
    zero.replace(run, "LOCK", str(tmp_path / "no such folder" / "fieldcheck.lock"))
    ran = []
    assert run.run_alone(lambda: ran.append("check"))[0][0] == BAD
    assert ran == []
    assert "network lock" in errors_file.read_text()
