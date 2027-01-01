# Contributing

The tests run with `pytest` and need no hardware or network. Code style is checked with `ruff`. The package is built
with `dpkg-buildpackage`; [ci.yml](.github/workflows/ci.yml) has the packages that takes.

Code that touches a network or a card:

- Keep to the search pace in `network/sweep.py`. A switch may shut a port that asks too fast.
- Never use an address without asking the network for it first: see `network/loan.py`.
- Never guess a login. A camera locks out after a few wrong tries.
- Only the Copy screen writes to a card, after its question, and it reads the card first.
