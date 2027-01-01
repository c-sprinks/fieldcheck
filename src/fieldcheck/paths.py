"""Folders and files the app uses on the CardputerZero."""

import os
import pwd

ME = pwd.getpwuid(os.getuid())
LOG_DIR = f"{ME.pw_dir}/fieldcheck-logs"
RUN_DIR = f"/run/user/{os.getuid()}"
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
GO2RTC = "/usr/lib/fieldcheck/go2rtc"
