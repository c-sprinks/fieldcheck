"""What we know about the makers: factory addresses and logins, how to recognise their gear, and the address ranges
new equipment comes in."""

import re

from fieldcheck.screen import ACC_LINE, BAD, OK, WARN

# The pages of "Maker defaults". "try" and "mask" are the factory address to test; a maker without them has no single
# address that is safe to try.
BRANDS = [
    {
        "group": "Camera",
        "name": "Axis",
        "try": "192.168.0.90",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— Address when new or reset —"),
            (OK, "Network gives it one (DHCP)"),
            (OK, "No DHCP, OS 11 or older: 192.168.0.90"),
            (OK, "No DHCP, OS 12 or newer: 169.254.x.x"),
            (ACC_LINE, "— Login —"),
            (None, "No password: make an admin at first login"),
            (None, "  before OS 11.5 that user is root"),
            (ACC_LINE, "— Finding it —"),
            (None, "PC app: AXIS IP Utility"),
            (None, "Says its name on the network (Bonjour)"),
            (None, "ONVIF search is off on OS 12.1 and newer"),
        ],
    },
    {
        "group": "Camera",
        "name": "Hikvision",
        "try": "192.168.1.64",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— Address when new or reset —"),
            (OK, "192.168.1.64"),
            (WARN, "Some models use DHCP (list not published)"),
            (ACC_LINE, "— Login —"),
            (None, "User admin, no password until you set one"),
            (None, "  set it first, that activates the camera"),
            (ACC_LINE, "— Finding it —"),
            (None, "PC app: SADP"),
            (None, "ONVIF and UPnP off, firmware 5.5.0 and up"),
        ],
    },
    {
        "group": "Camera",
        "name": "Hanwha",
        "try": "192.168.1.100",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— Address when new or reset —"),
            (OK, "Network gives it one (DHCP)"),
            (OK, "No DHCP: 192.168.1.100"),
            (WARN, "  mask not published, try /24"),
            (ACC_LINE, "— Login —"),
            (None, "User admin, set password at first login"),
            (ACC_LINE, "— Finding it —"),
            (None, "PC app: Wisenet Device Manager"),
            (None, "UPnP and Bonjour are off"),
        ],
    },
    {
        "group": "Camera",
        "name": "Honeywell",
        "try": "192.168.1.108",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— Address when new or reset —"),
            (OK, "Network gives it one (DHCP)"),
            (OK, "No DHCP, 30 Series: 192.168.1.108"),
            (WARN, "No DHCP, other series: not published"),
            (ACC_LINE, "— Login —"),
            (None, "Performance, 30, equIP: admin / 1234"),
            (None, "60 and 35 Series: set at first login"),
            (ACC_LINE, "— Finding it —"),
            (None, "PC app: Unified Tool or ConfigTool"),
            (None, "Performance: ONVIF and Bonjour are on"),
            (WARN, "2010 equIP: no Honeywell document found"),
        ],
    },
    {
        "group": "Camera",
        "name": "Bosch",
        "try": "192.168.0.1",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— Address when new or reset —"),
            (OK, "Network gives it one (DHCP)"),
            (OK, "No DHCP, firmware 6.32 up: 169.254.x.x"),
            (OK, "No DHCP, older: 192.168.0.1"),
            (WARN, "  mask not published"),
            (ACC_LINE, "— Login —"),
            (None, "Users service, user, live: no passwords"),
            (None, "  set the service password first"),
            (ACC_LINE, "— Finding it —"),
            (None, "PC app: Configuration Manager"),
            (None, "ONVIF search is on"),
        ],
    },
    {
        "group": "Access",
        "name": "Mercury / Pro-Watch",
        "try": "192.168.0.251",
        "mask": 16,
        "lines": [
            (ACC_LINE, "— Address for setup —"),
            (OK, "DIP switch 2 on: 192.168.0.251 /16"),
            (WARN, "  in this mode a reboot loses its setup"),
            (ACC_LINE, "— Login —"),
            (None, "DIP switch 1 on: factory login for 5 min"),
            (ACC_LINE, "— Finding it —"),
            (None, "Says its name on the network (mDNS)"),
            (None, "Host port 3001"),
            (None, "MAC may show as Honeywell"),
            (None, "Boards: PW6K, PW7K, LP, MP, EP"),
        ],
    },
    {
        "group": "Access",
        "name": "HID VertX / Edge",
        "try": "169.254.242.121",
        "mask": 16,
        "lines": [
            (ACC_LINE, "— Address —"),
            (OK, "Network gives it one (DHCP)"),
            (OK, "Also always on 169.254.242.121"),
            (ACC_LINE, "— Finding it —"),
            (None, "PC app: HID Discovery GUI"),
            (None, "3 Find devices asks for HID (UDP 4070)"),
            (None, "Aero: says its name (mDNS) instead"),
            (ACC_LINE, "— Watch out —"),
            (WARN, "EVO: needs firmware 3.3.1.1168+ and patch"),
        ],
    },
    {
        "group": "Access",
        "name": "Innometriks Cheetah",
        "try": "192.168.0.100",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— Address when new or reset —"),
            (OK, "192.168.0.100"),
            (ACC_LINE, "— Finding it —"),
            (None, "Web page: https, titled Reader Admin"),
            (None, "Its certificate says Innometriks"),
            (None, "MAC shows as Texas Instruments"),
        ],
    },
    {
        "group": "Access",
        "name": "Hirsch SNIB3",
        "lines": [
            (ACC_LINE, "— Address —"),
            (OK, "Gives itself 169.254.x.x (from its MAC)"),
            (ACC_LINE, "— Finding it —"),
            (None, "On the Zero: 3 Find devices, Full"),
            (None, "Velocity finds it: UDP 19002"),
            (None, "  it replies on UDP 19001"),
        ],
    },
    {
        "group": "Access",
        "name": "Genetec Cloud Link",
        "try": "172.16.20.11",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— Address —"),
            (OK, "Always on 172.16.20.11"),
            (None, "  even after it is set up"),
            (ACC_LINE, "— Finding it —"),
            (None, "Says its name on the network (mDNS)"),
        ],
    },
    {
        "group": "Intercom",
        "name": "Bogen Nyquist",
        "try": "192.168.1.10",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— Controller address —"),
            (OK, "Port A: 192.168.1.10"),
            (OK, "Port B: network gives it one (DHCP)"),
            (ACC_LINE, "— Finding it —"),
            (None, "MAC may show as Jetway (board maker)"),
        ],
    },
    {
        "group": "Intercom",
        "name": "2N",
        "lines": [
            (ACC_LINE, "— Address when new or reset —"),
            (OK, "Network gives it one (DHCP)"),
            (OK, "After the static reset: 192.168.1.100"),
            (ACC_LINE, "— Finding it —"),
            (None, "MAC starts with 7c:1e:b3"),
        ],
    },
    {
        "group": "Intercom",
        "name": "Barix",
        "lines": [
            (ACC_LINE, "— Address when new or reset —"),
            (OK, "Network gives it one (DHCP)"),
            (OK, "No DHCP: 169.254.x.x"),
            (ACC_LINE, "— Finding it —"),
            (None, "Announces itself at power-up (syslog)"),
            (None, "  4 Direct device can hear that"),
        ],
    },
    {
        "group": "Power/fire",
        "name": "Altronix LINQ / NetWay",
        "try": "192.168.168.168",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— Address when new or reset —"),
            (OK, "192.168.168.168"),
            (ACC_LINE, "— Models —"),
            (None, "LINQ2, LINQ8, NetWay8"),
        ],
    },
    {
        "group": "Power/fire",
        "name": "LifeSafety Power",
        "try": "192.168.1.9",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— NetLink address —"),
            (OK, "Network gives it one (DHCP)"),
            (OK, "No DHCP after about 90 s: 192.168.1.9"),
            (ACC_LINE, "— Login —"),
            (BAD, "3 wrong logins lock it for 24 hours"),
            (WARN, "  don't guess passwords"),
        ],
    },
    {
        "group": "Power/fire",
        "name": "Notifier NFN gateway",
        "try": "192.168.1.2",
        "mask": 24,
        "lines": [
            (ACC_LINE, "— NFN-GW-EM-3 address —"),
            (OK, "192.168.1.2"),
            (None, "  fixed, it does not use DHCP"),
            (ACC_LINE, "— Finding it —"),
            (None, "PC app: VeriFire Tools (TCP 5000)"),
        ],
    },
    {
        "group": "Power/fire",
        "name": "Siemens Cerberus PRO",
        "lines": [
            (ACC_LINE, "— Address —"),
            (OK, "The panel gives YOUR device one (DHCP)"),
            (None, "  1 Quick check shows it"),
            (ACC_LINE, "— Finding it —"),
            (None, "Engineering tool uses UDP 51000"),
        ],
    },
    {
        "group": "Cloud",
        "name": "Cloud devices",
        "lines": [
            (ACC_LINE, "— Which ones —"),
            (None, "Verkada, Brivo, Openpath,"),
            (None, "ButterflyMX, pdk, Isonas"),
            (ACC_LINE, "— Address —"),
            (OK, "Only from the network (DHCP)"),
            (WARN, "Silent, except for calling the cloud"),
            (None, "On the Zero: 5 Hand out IPs gives it one"),
        ],
    },
]

# What a maker's gear calls itself, in its name or its MAC's registered owner, when that isn't the name in BRANDS.
MAKER_WORDS = {
    "Mercury / Pro-Watch": ("mercury", "honeywell", "msc servers"),
    "HID VertX / Edge": ("hid global", "hid corporation", "vertx"),
    "Innometriks Cheetah": ("innometriks", "cheetah", "texas instruments"),
    "Genetec Cloud Link": ("genetec",),
    "Bogen Nyquist": ("bogen", "nyquist", "jetway"),
    "Altronix LINQ / NetWay": ("altronix",),
    "LifeSafety Power": ("lifesafety", "life safety power"),
    "Notifier NFN gateway": ("notifier",),
    "Hanwha": ("hanwha", "samsung techwin", "wisenet"),
    "Bosch": ("bosch", "vcs video communication"),
}

# The /24s most equipment is found in, the most common first.
COMMON_NETS = ("192.168.0", "192.168.1", "192.168.2", "10.0.0", "10.1.1", "172.16.0")

# More /24s that factory addresses are in, and what uses them.
FACTORY_NETS = (
    "192.168.0",  # .100 Innometriks Cheetah, .251 Mercury and Pro-Watch
    "192.168.1",  # .10 Bogen Nyquist
    "192.168.2",
    "192.168.154",  # .1 Viking intercoms after a reset
    "192.168.207",  # .1 Brivo panels, on their service port
    "192.168.254",  # .254 Orban
    "172.16.20",  # .11 Genetec Cloud Link
    "10.10.10",  # .10 CyberData speakers and intercoms
    "10.90.90",  # .90 D-Link switches
    "192.0.0",  # .65 Hikvision door stations
    "192.168.168",  # .168 Altronix LINQ and NetWay
)

# Parts of names, in lower case, that tell which group a device belongs to. The space after "2n" and "utc" keeps them
# from matching inside other words.
CAMERA_MAKERS = (
    "axis",
    "hikvision",
    "hanwha",
    "samsung techwin",
    "dahua",
    "uniview",
    "honeywell video",  # ACUIX cameras; plain "honeywell" is access control
    "bosch security",
    "vcs video communication",  # the registered owner of Bosch's older MACs
    "avigilon",
    "vivotek",
    "illustra",
    "tyco",
    "johnson controls",
    "sony",
    "i-pro",
    "mobotix",
    "pelco",
    "flir",
    "verkada",
    "milesight",
    "amcrest",
    "tvt co",
)

ACCESS_MAKERS = (
    "hid global",
    "hid corporation",
    "mercury",
    "msc servers",  # what Mercury boards announce, "MSC Servers (MAC...)"
    "honeywell",
    "identiv",
    "hirsch",
    "software house",
    "genetec",
    "kantech",
    "gallagher",
    "paxton",
    "keri",
    "isonas",
    "brivo",
    "openpath",
    "innometriks",
    "cheetah",
    "amag",
    "lenel",
    "suprema",
    "zkteco",
    "salto",
    "assa abloy",
    "pw6k",
    "pw7k",
    "texas instruments",
    "security door controls",
)

INTERCOM_MAKERS = (
    "2n ",
    "aiphone",
    "bogen",
    "jetway",
    "valcom",
    "barix",
    "algo",
    "cyberdata",
    "atlasied",
    "atlas sound",
    "commend",
    "zenitel",
    "doorbird",
    "bird home",
    "akuvox",
    "fanvil",
    "yealink",
    "grandstream",
    "viking",
    "comelit",
    "toa corporation",
)

POWER_FIRE_MAKERS = (
    "altronix",
    "lifesafety",
    "life safety",
    "notifier",
    "siemens building",
    "napco",
    "digital monitoring",
    "simplex",
    "edwards",
    "utc ",
    "carrier",
    "mircom",
    "hochiki",
    "potter",
    "paradox",
    "inner range",
    "elk products",
    "silent knight",
    "sierra monitor",
    "telular",
    "kidde",
    "honeywell fire",
    "digital security controls",
)

NET_GEAR = (
    "ubiquiti",
    "cisco",
    "netgear",
    "tp-link",
    "aruba",
    "hewlett",
    "juniper",
    "d-link",
    "mikrotik",
    "ruckus",
    "extreme networks",
    "fortinet",
    "meraki",
    "zyxel",
    "arris",
    "communication networks, llc",  # ComNet
    "transition networks",
    "brocade",
)

WIRELESS_LINKS = (
    "siklu",
    "proxim wireless",
    "cambium",
    "ceragon",
    "bridgewave",
    "mimosa networks",
)

COMPUTER_MAKERS = (
    "dell inc",
    "dell emc",
    "lenovo",
    "super micro",
    "vmware",
    "microsoft",
    "intel corporate",
    "asustek",
    "giga-byte",
    "micro-star",
    "universal global scientific",
    "nexsan",
    "synology",
    "qnap",
    "avocent",  # KVM switches
)

# In the order the groups are shown.
KINDS = [
    ("Cameras", CAMERA_MAKERS),
    ("Access control", ACCESS_MAKERS),
    ("Intercom / paging", INTERCOM_MAKERS),
    ("Power / fire / intrusion", POWER_FIRE_MAKERS),
    # Lantronix boards are also inside other makers' panels, so NET_GEAR, which a search looks past, leaves them out.
    ("Network gear", (*NET_GEAR, "lantronix")),
    ("Wireless links", WIRELESS_LINKS),
    ("Servers / PCs", COMPUTER_MAKERS),
]

# In the order they are matched: fire before access control, so "Honeywell Life Safety" isn't filed under access control
# (plain "Honeywell" is Pro-Watch).
CLASSIFY_ORDER = [
    "Cameras",
    "Power / fire / intrusion",
    "Intercom / paging",
    "Access control",
    "Wireless links",
    "Network gear",
    "Servers / PCs",
]


def camera_subnets():
    """The /24s that factory addresses are in, for all makers and not only cameras."""
    addresses = [brand["try"] for brand in BRANDS if "try" in brand]
    nets = {ip.rsplit(".", 1)[0] for ip in addresses if not ip.startswith("169.254.")}
    return sorted(nets | set(FACTORY_NETS))


def maker_words(brand):
    """What this maker's gear calls itself."""
    return MAKER_WORDS.get(brand["name"], (brand["name"].lower(),))


def kind_of(text):
    """Which group a device goes in, by its name or maker."""
    text = (text or "").lower()
    kinds = dict(KINDS)
    for kind in CLASSIFY_ORDER:
        if any(word in text for word in kinds[kind]):
            return kind
    return "Other"


def kind_for(brand, text):
    return "Cameras" if brand["group"] == "Camera" else kind_of(text)


def brand_for(text, ips=(), camera=False):
    """The BRANDS entry a found device belongs to (for its factory default), else a nameless one."""
    camera = camera or kind_of(text) == "Cameras"
    best, best_score = None, (False, 0)
    for brand in BRANDS:
        hits = sum(bool(re.search(r"\b" + re.escape(word) + r"\b", text, re.I)) for word in maker_words(brand))
        score = (brand.get("try") in ips, hits)
        if hits and (brand["group"] == "Camera") == camera and score > best_score:
            best, best_score = brand, score
    return best or {"name": "", "group": "Camera" if camera else "", "try": ""}


def clean_name(name):
    """Without the "· Web page" that mdns_devices adds."""
    return re.sub(r" · (Web page|RTSP video|axis-video)$", "", name)
