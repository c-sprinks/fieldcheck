"""A question to the network that runs beside a check."""

import threading

from fieldcheck.errors import save_error


class Lookup(threading.Thread):
    """Runs work(*arguments) in the background, from the moment it is made."""

    def __init__(self, name, work, *arguments):
        super().__init__(name=name, daemon=True)
        self.work, self.arguments = work, arguments
        self.found, self.failed = None, False
        self.start()

    def run(self):
        try:
            self.found = self.work(*self.arguments)
        except Exception as error:
            self.failed = True
            save_error(f"lookup: {self.name}", error)

    def result(self, default, timeout=None):
        """Wait for the answer. default = what to return when it failed or takes longer than timeout seconds.

        Check failed as well: a lookup that broke is not the same as a network that didn't answer.
        """
        self.join(timeout)
        return default if self.failed or self.is_alive() else self.found
