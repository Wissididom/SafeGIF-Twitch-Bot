import logging
import math
import os

import cv2
import numpy
import requests
import urllib.parse
from io import BytesIO
from PIL import Image

logger = logging.getLogger(__name__)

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


# WCAG 2.2 mode (FOLLOW_WCAG=True), following SC 2.3.1 "Three Flashes or Below Threshold"
# https://www.w3.org/WAI/WCAG22/Understanding/three-flashes-or-below-threshold.html
# A general flash is a pair of opposing changes in relative luminance of 10% or more,
# where the darker state is below 0.8. A red flash is a pair of opposing transitions
# to or from a saturated red (R/(R+G+B) >= 0.8) with a chromaticity change of more than
# 0.2 in CIE 1976 u'v'. More than 3 general or 3 red flashes in any one second fail.
# WCAG only counts flashes covering 25% of a 10 degree visual field (341x256 px),
# which an emote in chat never reaches. Instead, a transition counts here when 25% of
# the emote's own pixels change together: stricter than WCAG.
WCAG_LUMINANCE_CHANGE = 0.1
WCAG_MAX_DARKER_LUMINANCE = 0.8
WCAG_SATURATED_RED_RATIO = 0.8
WCAG_MIN_RED_CHROMATICITY_CHANGE = 0.2
WCAG_MIN_AREA = 0.25
WCAG_MAX_FLASHES_PER_ONE_SECOND = 3

# sRGB 8 bit -> linear 0-1, as in the WCAG definition of relative luminance
_SRGB_TO_LINEAR = numpy.array([c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
                               for c in (numpy.arange(256) / 255)])
_RGB_TO_XYZ = numpy.array([[0.4124564, 0.3575761, 0.1804375],
                           [0.2126729, 0.7151522, 0.0721750],
                           [0.0193339, 0.1191920, 0.9503041]])


def follow_wcag_enabled():
    # Read when used, so it works no matter when the .env file is loaded
    return os.getenv('FOLLOW_WCAG', 'False').strip().lower() in ('true', '1', 'yes', 'on')


def wcag_frame_state(rgb_frame):
    # Relative luminance, u'v' chromaticity and saturated red flag of every pixel
    linear = _SRGB_TO_LINEAR[rgb_frame]
    xyz = linear @ _RGB_TO_XYZ.T
    luminance = xyz[..., 1]  # Y is the relative luminance (0.2126 R + 0.7152 G + 0.0722 B)
    with numpy.errstate(divide='ignore', invalid='ignore'):
        denominator = xyz[..., 0] + 15 * xyz[..., 1] + 3 * xyz[..., 2]
        u = 4 * xyz[..., 0] / denominator  # NaN for black, which has no chromaticity
        v = 9 * xyz[..., 1] / denominator
        saturated_red = linear[..., 0] / linear.sum(axis=-1) >= WCAG_SATURATED_RED_RATIO
    return luminance, u, v, saturated_red


def wcag_direction(increase, decrease):
    # +1/-1 if enough of the image changes in one direction, else 0
    increase_area, decrease_area = numpy.mean(increase), numpy.mean(decrease)
    if max(increase_area, decrease_area) < WCAG_MIN_AREA:
        return 0
    return 1 if increase_area >= decrease_area else -1


def wcag_transition(prev_state, state):
    prev_luminance, prev_u, prev_v, prev_red = prev_state
    luminance, u, v, red = state
    darker_ok = numpy.minimum(prev_luminance, luminance) < WCAG_MAX_DARKER_LUMINANCE
    general = wcag_direction((luminance - prev_luminance >= WCAG_LUMINANCE_CHANGE) & darker_ok,
                             (prev_luminance - luminance >= WCAG_LUMINANCE_CHANGE) & darker_ok)
    with numpy.errstate(invalid='ignore'):
        chromaticity_change = numpy.hypot(u - prev_u, v - prev_v) > WCAG_MIN_RED_CHROMATICITY_CHANGE
    red_flash = wcag_direction(chromaticity_change & red, chromaticity_change & prev_red & ~red)
    return general, red_flash


def max_flashes_in_one_second(directions, start_times, loop_duration):
    # directions[i]: +1/-1/0 for the transition into frame i (i = 0 is the loop back to the start),
    # which happens at start_times[i]. Returns the most flashes (pairs of opposing transitions)
    # in any one-second window while the animation loops.
    events = [(start_times[i], d) for i, d in enumerate(directions) if d != 0]
    if len(events) < 2:
        return 0
    # Unroll enough loops to fit every one-second window, then keep the transitions
    # that oppose the one before them
    loops = math.ceil(1000 / loop_duration) + 1
    unrolled = [(t + k * loop_duration, d) for k in range(loops) for t, d in events]
    previous = events[-1][1]
    opposing = []
    for t, d in unrolled:
        if d != previous:
            opposing.append(t)
        previous = d
    most = 0
    for start in opposing:
        transitions = sum(1 for t in opposing if start <= t < start + 1000)
        most = max(most, transitions / 2)
    return most


def process_wcag(rgb_frames, durations, gif_path=None):
    states = [wcag_frame_state(frame) for frame in rgb_frames]
    general, red = zip(*(wcag_transition(states[i - 1], states[i]) for i in range(len(states))))
    start_times = [sum(durations[:i]) for i in range(len(durations))]
    loop_duration = sum(durations)
    general_flashes = max_flashes_in_one_second(general, start_times, loop_duration)
    red_flashes = max_flashes_in_one_second(red, start_times, loop_duration)
    logger.debug(f"{gif_path}: at most {general_flashes:.1f} general and {red_flashes:.1f} red flashes in one second (WCAG)")
    return general_flashes > WCAG_MAX_FLASHES_PER_ONE_SECOND or red_flashes > WCAG_MAX_FLASHES_PER_ONE_SECOND


def open_image(gif_path):
    if is_url(gif_path):
        response = requests.get(gif_path, timeout=DOWNLOAD_TIMEOUT)
        response.raise_for_status()
        return Image.open(BytesIO(response.content))
    return Image.open(gif_path)


def process_gif(gif_path, follow_wcag=None):
    if follow_wcag is None:
        follow_wcag = follow_wcag_enabled()
    with open_image(gif_path) as img:
        # Formats without animation support (e.g. JPEG) have no is_animated attribute
        if not getattr(img, 'is_animated', False):
            logger.debug(f"{gif_path}: not animated")
            return False

        durations = []
        frames = []
        logger.debug(f"{gif_path}: {img.n_frames} frames")
        for i in range(0, img.n_frames):
            img.seek(i)
            # Frames without a (usable) duration are shown for 100ms by most browsers
            imgDuration = img.info.get('duration') or 0
            if imgDuration <= 10:
                imgDuration = 100
            durations.append(imgDuration)
            frames.append(numpy.array(img.convert('RGB')))

    if follow_wcag:
        return process_wcag(frames, durations, gif_path)

    frames = [cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY) for frame in frames]
    # frames[-1] -> frames[0] is the transition back to the start of the loop
    transitions = [get_luminance_changes(frames[i], frames[i - 1]) for i in range(len(frames))]
    flashes_per_second = count_flashes(transitions) * (1000 / sum(durations))
    logger.debug(f"{gif_path}: {flashes_per_second:.2f} flashes per second")
    return flashes_per_second > MAX_FLASHES_PER_SECOND
