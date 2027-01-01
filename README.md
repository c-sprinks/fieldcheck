# Field Check

I install and service access control and cameras, and I got tired of getting the laptop out just to check a port, find a
camera or read a badge. Field Check does those jobs on a
[CardputerZero](https://docs.m5stack.com/en/CardputerZero).

![Field Check on a CardputerZero, plugged into a switch](docs/images/zero.jpg)

![A tour of Field Check](docs/images/tour.gif)

The home screen in the tour is [my version of M5Stack's launcher](https://github.com/c-sprinks/launcher).

## Network

Plug into a port to see if it's live, which switch and port it is, and what's on the wire. Field Check finds the
devices on the cable and their addresses, and can hand an address to one that is waiting for it.

![Find devices](docs/images/find-devices.png)

## Cameras

Finds the cameras on the cable and plays their live video in your phone's browser. Scan the code on the screen; there
is no app to install.

![Cameras, with the code for your phone](docs/images/cameras.png)

## Cards

Reads badges, tests readers and the wires to the panel, and copies cards. This part needs a
[Proxmark3](docs/proxmark3.md). Copying is experimental: use blanks you can afford to lose, and keep the original.

![A badge that was read](packaging/store/screenshots/6-card.png)

## Install

You need a CardputerZero running M5Stack's Debian 13 image. Download the package from the releases page, then:

    sudo apt install ./fieldcheck_*_arm64.deb

Field Check then appears in the launcher.

This is a beta. If something goes wrong, open an issue and say what gear you were on.

[How it behaves on a live network](docs/safety.md) · [Changes](CHANGELOG.md)

## Credits

Designed by Chris Sprinkles, a licensed low-voltage technician. Built together with Claude.

GPL-3.0-only, see [LICENSE](LICENSE). The package includes [go2rtc](https://github.com/AlexxIT/go2rtc) (MIT).
