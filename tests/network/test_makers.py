"""Which group and maker a found device is filed under."""

import pytest

from fieldcheck.network.arp import maker_of_mac
from fieldcheck.network.makers import CLASSIFY_ORDER, KINDS, brand_for, kind_for, kind_of
from fieldcheck.network.report import is_net_gear


@pytest.mark.parametrize(
    "text, maker, kind",
    [
        ("VCS Video Communication Systems AG", "Bosch", "Cameras"),
        ("Bosch Security Systems", "Bosch", "Cameras"),
        ("MSC Servers (MAC004084010203)", "Mercury / Pro-Watch", "Access control"),
        ("ALERTON TECHNOLOGIES, INC. MSC Servers (MAC00602D010203)", "Mercury / Pro-Watch", "Access control"),
        ("MERCURY SECURITY CORPORATION", "Mercury / Pro-Watch", "Access control"),
        ("Siklu Communication", "", "Wireless links"),
        ("Proxim Wireless", "", "Wireless links"),
        ("PROXIMA CORPORATION", "", "Other"),
        ("Communication Networks, LLC", "", "Network gear"),
        ("Talent Communication Networks Inc.", "", "Other"),
        ("Brocade Communications Systems LLC", "", "Network gear"),
        ("Lantronix", "", "Network gear"),
        ("Dell Inc.", "", "Servers / PCs"),
        ("Universal Global Scientific Industrial Co., Ltd.", "", "Servers / PCs"),
        ("Modelleisenbahn GmbH", "", "Other"),
        ("Nexsan Technologies, Ltd.", "", "Servers / PCs"),
        ("TOA Corporation", "", "Intercom / paging"),
        ("TVT CO.,LTD", "", "Cameras"),
    ],
)
def test_device_is_filed_under_its_maker(text, maker, kind):
    brand = brand_for(text)
    assert (brand["name"], kind_for(brand, text)) == (maker, kind)


def test_no_word_is_covered_by_one_that_is_matched_before_it():
    """Such a word can never change the kind of a device."""
    kinds, earlier, covered = dict(KINDS), [], []
    for kind in CLASSIFY_ORDER:
        for word in kinds[kind]:
            others = earlier + [other for other in kinds[kind] if other != word]
            covered += [word for other in others if other in word]
        earlier += kinds[kind]
    assert covered == []


def test_lantronix_switches_are_known_by_their_own_make():
    assert maker_of_mac("00:c0:f2:00:00:01") == "Transition Networks"
    assert is_net_gear("00:c0:f2:00:00:01")


@pytest.mark.parametrize("mac, name", [("00:07:5f:00:00:01", "Bosch"), ("00:40:48:00:00:01", "Hikvision")])
def test_camera_registered_to_another_company_goes_by_its_own_maker(mac, name):
    maker = maker_of_mac(mac)
    assert kind_of(maker) == "Cameras"
    assert brand_for(maker)["name"] == name
