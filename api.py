import cv2
import numpy
import requests
import urllib.parse
from io import BytesIO
from PIL import Image

# These values are not backed by a standard. They were tuned on the images in
# test_epilepsy.py: every brightness-change threshold from 21 to 24 separates the
# safe from the unsafe images, so the values sit in the middle of that range.

# The minimum average brightness change (0-255) of the pixels between two frames
# for the transition to count as half of a flash. Brightening and darkening are
# measured separately, so motion (some pixels brighten while others darken)
# doesn't count as a flash.
FLASH_THRESHOLD = 22

# The maximum number of flashes per second for an animation not to be rejected.
# A flash is a pair of opposing changes (brighter then darker, or darker then
# brighter), as in WCAG. For example, an animation with a looping duration of
# 500ms and 2 flashes per loop has 4 flashes per second.
MAX_FLASHES_PER_SECOND = 0.5

# Seconds to wait for an image download before giving up
DOWNLOAD_TIMEOUT = 10


def is_url(string):
    # Parse the string as a URL
    parsed = urllib.parse.urlparse(string)

    # Check if the scheme is present
    return bool(parsed.scheme)


def get_luminance_changes(luminances, prev_luminances):
    # Returns the average brightening and the average darkening of the pixels
    brightening = numpy.average(cv2.subtract(luminances, prev_luminances))
    darkening = numpy.average(cv2.subtract(prev_luminances, luminances))
    return brightening, darkening


def count_flashes(transitions):
    # transitions: (brightening, darkening) per frame transition, in order, including
    # the transition from the last frame back to the first one, since animations loop.
    # Returns the number of flashes per loop: pairs of opposing changes.
    directions = []
    for brightening, darkening in transitions:
        if max(brightening, darkening) >= FLASH_THRESHOLD:
            directions.append(1 if brightening >= darkening else -1)
    if len(directions) < 2:
        return 0
    # Count the changes of direction around the loop; every flash has two of them
    direction_changes = sum(1 for i in range(len(directions)) if directions[i] != directions[i - 1])
    return direction_changes / 2


def open_image(gif_path):
    if is_url(gif_path):
        response = requests.get(gif_path, timeout=DOWNLOAD_TIMEOUT)
        response.raise_for_status()
        return Image.open(BytesIO(response.content))
    return Image.open(gif_path)


def process_gif(gif_path):
    with open_image(gif_path) as img:
        # Formats without animation support (e.g. JPEG) have no is_animated attribute
        if not getattr(img, 'is_animated', False):
            print("Image is not animated.")
            return False

        duration = 0
        frames = []
        print(f"Animated: {img.is_animated}; N-Frames: {img.n_frames}; Duration: {img.info.get('duration')} (URL: {gif_path})")
        for i in range(0, img.n_frames):
            img.seek(i)
            # Frames without a (usable) duration are shown for 100ms by most browsers
            imgDuration = img.info.get('duration') or 0
            if imgDuration <= 10:
                imgDuration = 100
            duration += imgDuration
            frames.append(cv2.cvtColor(numpy.array(img.convert('RGB')), cv2.COLOR_RGB2GRAY))

    # frames[-1] -> frames[0] is the transition back to the start of the loop
    transitions = [get_luminance_changes(frames[i], frames[i - 1]) for i in range(len(frames))]
    flashes_per_second = count_flashes(transitions) * (1000 / duration)
    print(f"Flashes per second: {flashes_per_second:.2f}")
    return flashes_per_second > MAX_FLASHES_PER_SECOND
