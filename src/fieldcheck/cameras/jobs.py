"""Work for the camera thread, in the order it has to be done."""

import itertools
import queue
import threading
from collections.abc import Callable
from typing import NamedTuple

ASK_WAIT_S = 45  # how long a phone waits until its order is done


class Job(NamedTuple):
    """The lowest priority comes first, and then the lowest number."""

    priority: int
    number: int
    work: Callable
    arguments: tuple
    done: threading.Event

    @property
    def name(self):
        return self.work.__name__


class JobQueue:
    def __init__(self):
        self.queue = queue.PriorityQueue()
        self.numbers = itertools.count(1)

    def ask(self, work, *arguments):
        """From the page: queue a job and wait until it is done. These go before the background ones."""
        job = Job(0, next(self.numbers), work, arguments, threading.Event())
        self.queue.put(job)
        job.done.wait(ASK_WAIT_S)

    def later(self, work, *arguments):
        """Queue a background job."""
        self.queue.put(Job(1, next(self.numbers), work, arguments, threading.Event()))

    def next(self, timeout):
        """The next job, or None when there is none for that many seconds."""
        try:
            return self.queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def clear(self):
        while not self.queue.empty():
            self.queue.get().done.set()
