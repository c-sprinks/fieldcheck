"""Open the front page or one of the three parts."""

import argparse
import os
import sys

from fieldcheck import __version__


def main():
    parser = argparse.ArgumentParser(prog="fieldcheck")
    parser.add_argument("part", nargs="?", default="front", choices=("front", "network", "cameras", "cards"))
    parser.add_argument("--tile", type=int, default=1, help="front page: the tile to start on")
    parser.add_argument("--problem", default="", help="front page: a message to show first")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.exit(1, "Run Field Check as an ordinary user, without sudo.\n")

    if args.part == "network":
        from fieldcheck.network import app

        sys.exit(app.main())
    if args.part == "cards":
        from fieldcheck.cards import app

        sys.exit(app.main())
    if args.part == "cameras":
        from fieldcheck.cameras import app

        sys.exit(app.main())
    from fieldcheck import front

    sys.exit(front.main(args.tile - 1, args.problem))
