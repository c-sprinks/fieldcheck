"""What a camera's own pages say about it: brand, model, firmware and clock."""

from datetime import UTC, datetime

import pytest

from fieldcheck.cameras import facts

CAMERA = "192.168.0.90"


@pytest.fixture
def web_pages(monkeypatch):
    """What the maker's own pages answer, by the start of their path. asked = the paths asked for."""
    pages = {"asked": []}

    def fetch(url, login=None, **options):
        path = url.removeprefix(f"http://{CAMERA}")
        pages["asked"].append(path)
        return next((answer for start, answer in pages.items() if path.startswith(start)), (404, "", {}))

    monkeypatch.setattr(facts, "fetch", fetch)
    return pages


def test_axis_facts_from_its_own_pages(web_pages):
    web_pages["/axis-cgi/param.cgi"] = (
        200,
        "root.Brand.Brand=AXIS\nroot.Brand.ProdNbr=P3343\nroot.Properties.Firmware.Version=5.51\n",
        {},
    )
    web_pages["/axis-cgi/date.cgi"] = (200, "Jan 02, 2026 03:04:05\n", {})
    assert facts.web_info(CAMERA, "axis", "u", "p") == {
        "brand": "AXIS",
        "model": "P3343",
        "firmware": "5.51",
        "local": datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
    }


def test_refused_login_is_not_sent_to_the_next_page(web_pages):
    web_pages["/axis-cgi/"] = (401, "", {})
    facts.web_info(CAMERA, "axis", "u", "p")
    assert len(web_pages["asked"]) == 1


def test_facts_are_not_asked_once_the_phone_moved_on(web_pages):
    facts.web_info(CAMERA, "axis", "u", "p", is_wanted=lambda: False)
    assert web_pages["asked"] == []


@pytest.mark.parametrize("brand", ["hanwha", "uniview", "axis", "hikvision", "dahua"])
def test_unknown_clock_is_not_the_year_1900(monkeypatch, brand):
    monkeypatch.setattr(facts, "fetch", lambda *_, **__: (404, "", {}))
    assert "local" not in facts.web_info("192.168.1.9", brand, "user", "password")
