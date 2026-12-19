# Offline tests for the default detection. The animations are generated here, so no
# third-party images are needed and the tests don't depend on other websites.
import pytest
from PIL import Image

import api as safegif


@pytest.fixture(autouse=True)
def default_mode(monkeypatch):
    # Test the default thresholds, not the WCAG mode
    monkeypatch.delenv('FOLLOW_WCAG', raising=False)


def save_gif(tmp_path, frames, duration_ms, name='test.gif'):
    path = tmp_path / name
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=duration_ms, loop=0)
    return str(path)


def solid(color, size=(32, 32)):
    return Image.new('RGB', size, color)


def stripes(offset, size=(32, 32), width=4):
    # Vertical black/white stripes shifted by offset pixels: motion, not flashing
    image = Image.new('RGB', size, 'black')
    for x in range(size[0]):
        if ((x + offset) // width) % 2 == 0:
            image.paste((255, 255, 255), (x, 0, x + 1, size[1]))
    return image


def fade(steps=20):
    # Slow fade from black to white and back
    levels = [round(255 * i / steps) for i in range(steps)] + [round(255 * i / steps) for i in range(steps, 0, -1)]
    return [solid((v, v, v)) for v in levels]


@pytest.mark.parametrize('frames, duration_ms, unsafe', [
    # Black/white flashing: 5 and 1 flashes per second
    ([solid('black'), solid('white')], 100, True),
    ([solid('black'), solid('white')], 500, True),
    # One flash every 4 seconds
    ([solid('black')] * 39 + [solid('white')], 100, False),
    # Motion: brightening and darkening at the same time
    ([stripes(offset) for offset in range(0, 8, 2)], 100, False),
    # Slow fade: each step is too small to count
    (fade(), 100, False),
    # Identical frames
    ([solid('grey'), solid('grey')], 100, False),
])
def test_animations(tmp_path, frames, duration_ms, unsafe):
    assert safegif.process_gif(save_gif(tmp_path, frames, duration_ms)) is unsafe


def test_not_animated(tmp_path):
    for name in ('still.png', 'still.jpg', 'still.gif'):
        path = tmp_path / name
        solid('white').save(path)
        assert safegif.process_gif(str(path)) is False


def test_frames_without_duration(tmp_path):
    # Treated as 100ms per frame: 5 flashes per second
    path = tmp_path / 'no-duration.gif'
    solid('black').save(path, save_all=True, append_images=[solid('white')])
    assert safegif.process_gif(str(path)) is True
