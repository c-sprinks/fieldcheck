"""Looking for more cameras beside the worker, so a tap never waits for it."""

import threading

from fieldcheck.cameras.finder import SearchResult, Sweep, find
from fieldcheck.errors import save_error
from fieldcheck.network.progress import DIRECT_GO, DIRECT_STATE, left_text
from fieldcheck.network.run import clean_up


class BackgroundSearch:
    """One search at a time. What it finds goes to the worker as jobs, and what it learned beside that is kept here."""

    def __init__(self, worker):
        self.worker = worker
        self.sweep = None  # the one that is running, or None
        self.wants_full = False  # the user asked for more while one was running
        self.silent_count = 0  # cameras heard on this cable that don't answer
        # Part of the last search in the background, or of the worker's own first one, didn't work. Two fields, because
        # the first search is repeated every few seconds and must not take back what the background one said.
        self.is_broken = False
        self.is_first_broken = False

    def start(self, sweep, cable, known_ips):
        if self.sweep:
            self.wants_full = self.wants_full or sweep is Sweep.FULL
            return
        self.sweep = sweep
        threading.Thread(target=self.run, args=(sweep, cable, known_ips), daemon=True).start()

    def run(self, sweep, cable, known_ips):
        worker, jobs = self.worker, self.worker.jobs
        result = SearchResult([], is_complete=False)
        try:
            result = find(
                sweep,
                known_ips,
                is_wanted=lambda: cable == worker.cable and not worker.closing.is_set(),
                on_cameras=lambda cameras: jobs.later(worker.add_cameras, cable, cameras),
                on_silent=lambda count: jobs.later(worker.note_silent, cable, count),
            )
        except Exception as error:
            save_error("camera search", error)
        self.sweep = None
        jobs.later(worker.add_cameras, cable, result.cameras)
        jobs.later(worker.note_search_end, cable, result.is_complete)
        if self.wants_full and cable == worker.cable:
            jobs.later(worker.start_search, Sweep.FULL)
        self.wants_full = False

    def new_cable(self):
        """Forget what was learned, and end a search that is running: it must not go on into the next network."""
        self.silent_count, self.is_broken, self.is_first_broken = 0, False, False
        if self.sweep:
            DIRECT_GO.set()
            clean_up()

    def progress(self):
        """What it is doing, for the page; "" = not searching."""
        if not self.sweep:
            return ""
        if self.sweep is Sweep.NONE:
            return "Looking..."
        if DIRECT_STATE["phase"] == "listen":
            doing = "Listening"
        else:
            doing = (DIRECT_STATE["note"] or "searching").replace("   ", ", ").capitalize()
        return f"{doing} ({left_text()})"

    def no_camera_note(self):
        """What to say when no camera answers, or "" for the page's own words."""
        notes = []
        if self.silent_count == 1:
            notes.append("1 camera was heard, but it doesn't answer.")
        elif self.silent_count:
            notes.append(f"{self.silent_count} cameras were heard, but none answer.")
        if self.silent_count:
            notes.append("Try another port on the switch, or have this one checked.")
        if self.is_broken or self.is_first_broken:
            notes.append("Part of the search didn't work, so a camera may be missing.")
            notes.append("Tap Look for more cameras to try again.")
        return " ".join(notes)
