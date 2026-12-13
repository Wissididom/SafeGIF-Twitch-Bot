# Tests for the WCAG mode (FOLLOW_WCAG). The animations are generated here, so no
# third-party images are needed and the tests run offline.
import pytest
from PIL import Image

import api as safegif


def make_gif(tmp_path, frames, duration_ms):
    path = tmp_path / 'test.gif'
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=duration_ms, loop=0)
    return str(path)


def solid(color, size=(32, 32)):
    return Image.new('RGB', size, color)


def partly_flashing(fraction, color, size=(40, 40)):
    image = Image.new('RGB', size, 'black')
    image.paste(Image.new('RGB', (size[0], int(size[1] * fraction)), color), (0, 0))
    return image


@pytest.mark.parametrize('frames, duration_ms, unsafe', [
    # Black/white alternating: 5, 3.3 and 2.5 flashes per second
    ([solid('black'), solid('white')], 100, True),
    ([solid('black'), solid('white')], 150, True),
    ([solid('black'), solid('white')], 200, False),
    # Saturated red <-> grey of the same luminance: only a red flash
    ([solid((255, 0, 0)), solid((127, 127, 127))], 100, True),
    # Luminance change below 10%
    ([solid((120, 120, 120)), solid((135, 135, 135))], 100, False),
    # Darker state not below 0.8 relative luminance
    ([solid((255, 255, 255)), solid((240, 240, 240))], 100, False),
    # 30% of the image flashing is enough, 10% isn't
    ([partly_flashing(0.3, 'black'), partly_flashing(0.3, 'white')], 100, True),
    ([partly_flashing(0.1, 'black'), partly_flashing(0.1, 'white')], 100, False),
])
def test_wcag(tmp_path, frames, duration_ms, unsafe):
    assert safegif.process_gif(make_gif(tmp_path, frames, duration_ms), follow_wcag=True) is unsafe


def test_follow_wcag_env(monkeypatch):
    monkeypatch.setenv('FOLLOW_WCAG', 'True')
    assert safegif.follow_wcag_enabled()
    monkeypatch.setenv('FOLLOW_WCAG', 'false')
    assert not safegif.follow_wcag_enabled()
    monkeypatch.delenv('FOLLOW_WCAG')
    assert not safegif.follow_wcag_enabled()
