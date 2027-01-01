"""What Cameras says when no camera answers: some were heard, or part of the search didn't work."""

import pytest

from fieldcheck.cameras import finder, search
from fieldcheck.cameras import worker as worker_module
from fieldcheck.cameras.finder import SearchResult, Sweep
from fieldcheck.cameras.status import Stage, page_status, short_text

from .samples import ON_ANOTHER_CABLE, ON_THIS_CABLE

BROKEN = "Part of the search didn't work, so a camera may be missing. Tap Look for more cameras to try again."


@pytest.fixture
def empty(worker, monkeypatch):
    """No camera has been found, and none ever is."""
    monkeypatch.setattr(worker_module, "find", lambda: SearchResult([], is_complete=True))
    monkeypatch.setattr(worker_module, "find_out_net", lambda: None)
    monkeypatch.setattr(worker, "start_search", lambda sweep: None)
    worker.stage = Stage.NO_CAMERA
    return worker


def test_silent_cameras_point_to_the_switch_port(empty):
    empty.note_silent(ON_THIS_CABLE, 5)
    assert empty.message == (
        "5 cameras were heard, but none answer. Try another port on the switch, or have this one checked."
    )
    assert short_text(empty) == "heard, no answer"


def test_message_stays_while_the_search_goes_on(empty):
    empty.note_silent(ON_THIS_CABLE, 1)
    empty.search_first()
    assert empty.message.startswith("1 camera was heard, but it doesn't answer.")


def test_message_goes_when_they_answer_after_all(empty):
    empty.note_silent(ON_THIS_CABLE, 5)
    empty.note_silent(ON_THIS_CABLE, 0)
    assert (empty.message, short_text(empty)) == ("", "none found yet")


def test_count_from_another_cable_is_ignored(empty):
    empty.note_silent(ON_ANOTHER_CABLE, 5)
    assert empty.message == ""


def test_new_cable_forgets_the_silent_cameras(empty):
    empty.note_silent(ON_THIS_CABLE, 5)
    empty.forget_cable()
    assert empty.search.silent_count == 0


@pytest.mark.parametrize("broken", ["onvif_probe", "mdns_devices"])
def test_lookup_that_broke_is_not_taken_for_no_cameras(empty, monkeypatch, broken):
    def fail(_):
        raise ValueError("bad answer")

    monkeypatch.setattr(finder, "onvif_probe", lambda seconds: {})
    monkeypatch.setattr(finder, "mdns_devices", lambda seconds: [])
    monkeypatch.setattr(finder, broken, fail)
    monkeypatch.setattr(worker_module, "find", finder.find)
    empty.search_first()
    assert page_status(empty)["msg"] == BROKEN


def finish_search(worker):
    """Run a background search here and now, and the jobs it leaves."""
    worker.search.run(Sweep.FULL, worker.cable, [])
    while job := worker.jobs.next(timeout=0.01):
        worker.run_job(job)


def test_background_search_that_broke_says_so_until_one_works(empty, monkeypatch, errors_file):
    def fail(*args, **options):
        raise ValueError("bad answer")

    monkeypatch.setattr(search, "find", fail)
    finish_search(empty)
    empty.search_first()
    assert empty.message == BROKEN
    assert "camera search" in errors_file.read_text()
    monkeypatch.setattr(search, "find", lambda *args, **options: SearchResult([], is_complete=True))
    finish_search(empty)
    assert empty.message == ""
