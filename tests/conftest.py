import pytest
from PIL import ImageDraw

from fieldcheck import errors
from fieldcheck.screen import H, W
from fieldcheck.ui import UI


@pytest.fixture(autouse=True)
def errors_file(tmp_path, monkeypatch):
    """Unexpected errors go to a file of the test, not to the home folder."""
    path = tmp_path / "errors.txt"
    monkeypatch.setattr(errors, "ERRORS", str(path))
    monkeypatch.setattr(errors, "SAVED", set())
    return path


@pytest.fixture(autouse=True)
def text_stays_on_the_screen(monkeypatch):
    """Fails a test that draws text past the left or right edge."""
    draw_text = ImageDraw.ImageDraw.text
    outside = set()

    def watched(self, xy, text, *args, font=None, **kwargs):
        if self.im.size == (W, H) and not 0 <= xy[0] <= W - font.getlength(text):
            outside.add(text)
        return draw_text(self, xy, text, *args, font=font, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", watched)
    yield
    assert not outside


@pytest.fixture(autouse=True)
def buttons_do_not_overlap(monkeypatch):
    """Fails a test that draws a button over another one, or past the right edge."""
    draw_button = UI.button
    clashes = []

    def watched(self, d, x, y, width, key, words, **kwargs):
        right = x + width
        d.buttons = getattr(d, "buttons", [])
        clashes.extend((key, other) for other, y2, x2, right2 in d.buttons if y == y2 and x <= right2 and x2 <= right)
        if right > W or width < self.button_width(key, words, 2):
            clashes.append((key, "edge"))
        d.buttons.append((key, y, x, right))
        return draw_button(self, d, x, y, width, key, words, **kwargs)

    monkeypatch.setattr(UI, "button", watched)
    yield
    assert not clashes
