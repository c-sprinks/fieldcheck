# How Field Check behaves on a network

**Pace.** Network asks for about 10 addresses a second and Cameras about 7. Cisco's Dynamic ARP Inspection shuts a
port at 15 a second by default.

**On a network that gives out addresses** Field Check uses the address it was given and searches only that range.

**Without an address** its searches carry none. To test a device it borrows a free address for as long as the check
runs, following RFC 5227: it asks three times whether anyone has the address, keeps listening, and lets go if someone
else turns up with it.

**If an address server is there but gave nothing**, nothing is borrowed.

**Handing out addresses** always asks first, and refuses on a network that already has an address server. A second one
can knock devices offline. It also refuses when a device may have 192.168.250.1, the address the Zero uses for this, and
keeps addresses already in use for the devices that have them. The Zero marks that address when it takes it, and only
removes it with that mark, so one that you set on the port yourself stays. A device that took an address keeps it until it is
power-cycled.

**Cameras** answers on Wi-Fi and Tailscale only, never on the cable. The page needs the PIN on the screen, and a new PIN
is made every time the app opens. A phone that stayed away for an hour has to sign in again. Camera logins are typed on
the phone, kept in memory, and dropped when the cable is unplugged. A login that a camera refuses goes to it once over
ONVIF and once for the video, and not again until the cable is unplugged. A camera that only takes its password
unencrypted gets it after you tick a box at its login. The page is plain HTTP.

**Permissions.** Field Check refuses to start as root. `starter/starter.c` opens Network and Cameras as the ordinary user
with three network capabilities. The package also lets users in the group `netdev` change network connections without a
password, as administrators may on M5Stack's newer images.
