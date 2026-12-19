# Animated emotes from 7TV, BetterTTV and FrankerFaceZ. To Twitch these are plain
# text, so they are found by matching the words of a chat message against the
# emote names of the channel and the global emote sets of these services.
import logging
import os
import threading
import time

import requests

logger = logging.getLogger(__name__)

# Seconds before a channel's (or the global) emote list is fetched again
REFRESH_INTERVAL = 10 * 60
REQUEST_TIMEOUT = 10

_lock = threading.Lock()
_cache = {}  # broadcaster_id (or None for global) -> (fetched_at, {name: url})


def enabled():
    # Read when used, so it works no matter when the .env file is loaded
    return os.getenv('THIRD_PARTY_EMOTES', 'True').strip().lower() in ('true', '1', 'yes', 'on')


def _get_json(url):
    # None if the channel doesn't use the service (404) or the request fails
    try:
        response = requests.get(url, timeout=REQUEST_TIMEOUT)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError) as e:
        logger.warning(f'Failed to get third-party emotes from {url}: {e}')
        return None


def _seventv(emotes):
    # https://7tv.io/v3: the CDN URL is protocol-relative ("//cdn.7tv.app/emote/<id>")
    return {emote['name']: f"https:{emote['data']['host']['url']}/2x.webp"
            for emote in emotes or [] if emote.get('data', {}).get('animated')}


def _bttv(emotes):
    return {emote['code']: f"https://cdn.betterttv.net/emote/{emote['id']}/2x"
            for emote in emotes or [] if emote.get('animated')}


def _ffz(sets):
    result = {}
    for emote_set in sets:
        for emote in emote_set.get('emoticons', []):
            animated = emote.get('animated') or {}
            url = animated.get('2') or animated.get('1') or animated.get('4')
            if url:
                result[emote['name']] = url
    return result


def _fetch_global():
    emotes = {}
    seventv = _get_json('https://7tv.io/v3/emote-sets/global')
    emotes.update(_seventv(seventv.get('emotes') if seventv else None))
    emotes.update(_bttv(_get_json('https://api.betterttv.net/3/cached/emotes/global')))
    ffz = _get_json('https://api.frankerfacez.com/v1/set/global')
    if ffz:
        emotes.update(_ffz(ffz['sets'][str(set_id)] for set_id in ffz.get('default_sets', []) if str(set_id) in ffz['sets']))
    return emotes


def _fetch_channel(broadcaster_id):
    emotes = {}
    seventv = _get_json(f'https://7tv.io/v3/users/twitch/{broadcaster_id}')
    if seventv and seventv.get('emote_set'):
        emotes.update(_seventv(seventv['emote_set'].get('emotes')))
    bttv = _get_json(f'https://api.betterttv.net/3/cached/users/twitch/{broadcaster_id}')
    if bttv:
        emotes.update(_bttv(bttv.get('channelEmotes', []) + bttv.get('sharedEmotes', [])))
    ffz = _get_json(f'https://api.frankerfacez.com/v1/room/id/{broadcaster_id}')
    if ffz:
        emotes.update(_ffz(ffz.get('sets', {}).values()))
    return emotes


def _emotes(key, fetch):
    with _lock:
        cached = _cache.get(key)
        if cached is None or time.monotonic() - cached[0] >= REFRESH_INTERVAL:
            cached = (time.monotonic(), fetch())
            _cache[key] = cached
        return cached[1]


def animated_emote_urls(broadcaster_id, text):
    # URLs of the animated third-party emotes used in a piece of chat text
    if not enabled():
        return []
    channel_emotes = _emotes(broadcaster_id, lambda: _fetch_channel(broadcaster_id))
    global_emotes = _emotes(None, _fetch_global)
    urls = []
    for word in set(text.split()):
        # Channel emotes take precedence over global emotes with the same name
        url = channel_emotes.get(word) or global_emotes.get(word)
        if url:
            urls.append(url)
    return urls
