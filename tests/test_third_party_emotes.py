# Offline tests for third_party_emotes.py with mocked API responses
from unittest import mock

import pytest
import requests

import third_party_emotes

RESPONSES = {
    'https://7tv.io/v3/emote-sets/global': {'emotes': [
        {'name': 'GlobalAnimated', 'data': {'animated': True, 'host': {'url': '//cdn.7tv.app/emote/g1'}}},
        {'name': 'Shadowed', 'data': {'animated': True, 'host': {'url': '//cdn.7tv.app/emote/global'}}},
    ]},
    'https://api.betterttv.net/3/cached/emotes/global': [],
    'https://api.frankerfacez.com/v1/set/global': {'default_sets': [3], 'sets': {'3': {'emoticons': []}}},
    'https://7tv.io/v3/users/twitch/42': {'emote_set': {'emotes': [
        {'name': 'SevenAnimated', 'data': {'animated': True, 'host': {'url': '//cdn.7tv.app/emote/s1'}}},
        {'name': 'SevenStatic', 'data': {'animated': False, 'host': {'url': '//cdn.7tv.app/emote/s2'}}},
        {'name': 'Shadowed', 'data': {'animated': True, 'host': {'url': '//cdn.7tv.app/emote/channel'}}},
    ]}},
    'https://api.betterttv.net/3/cached/users/twitch/42': {
        'channelEmotes': [{'id': 'b1', 'code': 'BttvAnimated', 'animated': True}],
        'sharedEmotes': [{'id': 'b2', 'code': 'BttvStatic', 'animated': False}],
    },
    # The channel doesn't use FrankerFaceZ
    'https://api.frankerfacez.com/v1/room/id/42': None,
}


def fake_get(url, timeout):
    response = mock.Mock()
    body = RESPONSES[url]
    response.status_code = 404 if body is None else 200
    response.json.return_value = body
    response.raise_for_status.side_effect = None if body is not None else requests.HTTPError()
    return response


@pytest.fixture(autouse=True)
def mocked(monkeypatch):
    monkeypatch.setattr(third_party_emotes, '_cache', {})
    monkeypatch.delenv('THIRD_PARTY_EMOTES', raising=False)
    with mock.patch('requests.get', side_effect=fake_get) as get:
        yield get


def test_finds_animated_emotes_only():
    urls = third_party_emotes.animated_emote_urls('42', 'hi SevenAnimated SevenStatic BttvAnimated BttvStatic GlobalAnimated')
    assert sorted(urls) == sorted([
        'https://cdn.7tv.app/emote/s1/2x.webp',
        'https://cdn.betterttv.net/emote/b1/2x',
        'https://cdn.7tv.app/emote/g1/2x.webp',
    ])


def test_channel_emote_takes_precedence():
    assert third_party_emotes.animated_emote_urls('42', 'Shadowed') == ['https://cdn.7tv.app/emote/channel/2x.webp']


def test_emote_lists_are_cached(mocked):
    third_party_emotes.animated_emote_urls('42', 'a')
    calls = mocked.call_count
    third_party_emotes.animated_emote_urls('42', 'b')
    assert mocked.call_count == calls


def test_can_be_disabled(monkeypatch, mocked):
    monkeypatch.setenv('THIRD_PARTY_EMOTES', 'False')
    assert third_party_emotes.animated_emote_urls('42', 'SevenAnimated') == []
    assert mocked.call_count == 0
