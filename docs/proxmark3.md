# Cards and the Proxmark3

Cards works through a Proxmark3 and its own `proxmark3` program. Debian has no package for that program, so
`tools/build-proxmark3.sh` builds one for the CardputerZero.

Field Check is made with a Proxmark3 Easy and commit `da509461b` of the
[Iceman version](https://github.com/RfidResearchGroup/proxmark3). The program and the firmware have to be the same
version. Other versions word some answers differently, and Cards can miss a card because of that.

The Proxmark3 plugs into the big USB port next to the network jack, with the USB switch to the right (Host).

| Card | Printed on cards sold with a Proxmark3 | Where |
| --- | --- | --- |
| 125 kHz: HID Prox, EM4100, Indala, AWID | ID-4100, ID-5577 | on the big copper coil |
| 13.56 MHz: MIFARE, iCLASS, Seos | IC-S50, IC-UID, IC-CUID | on the other end |
