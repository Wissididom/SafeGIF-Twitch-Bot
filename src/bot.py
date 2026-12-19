import json
import logging
import os
import socket
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, RLock, Thread

import rel
import requests
import websocket

import api as safegif
import third_party_emotes

logger = logging.getLogger(__name__)

class Bot:
    # Downloading and analysing images runs on these threads, so a slow image doesn't
    # hold up the EventSub connection (other chat messages, keepalives, reconnects)
    ANALYSIS_THREADS = 4
    analysis_pool = ThreadPoolExecutor(max_workers=ANALYSIS_THREADS, thread_name_prefix='analysis')

    def __init__(self, client_id: str, client_secret: str, scopes: str, initial_channels: list[str], whisper_on_deletion: bool,
                 whisper_text: str = None):
        self.client_id = client_id
        self.client_secret = client_secret
        self.scopes = scopes
        # Allow spaces around the names ("a, b") and ignore empty entries ("a,,b", trailing comma)
        self.initial_channels = [channel.strip().lower() for channel in initial_channels if channel.strip()]
        self.whisper_on_deletion = whisper_on_deletion
        self.whisper_text = whisper_text
        # The bot account's login; changed only while holding token_lock
        self.tokens = {'access_token': None, 'refresh_token': None, 'user_id': None}

    # The login is kept in this file (in the working directory) between runs
    TOKENS_FILE = '.tokens.json'

    def load_tokens(self) -> bool:
        if not os.path.isfile(self.TOKENS_FILE):
            return False
        with open(self.TOKENS_FILE) as token_file:
            saved = json.load(token_file)
        self.tokens = {key: saved.get(key) for key in self.tokens}
        return True

    def save_tokens(self):
        # Write to a temporary file readable only by the owner (it holds credentials), then
        # replace the old file, so a crash while writing can't leave a broken file behind
        temp_file = self.TOKENS_FILE + '.tmp'
        fd = os.open(temp_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as fp:
            json.dump(self.tokens, fp)
        os.replace(temp_file, self.TOKENS_FILE)

    def validation_loop(self):
        while True:
            time.sleep(60 * 60) # Sleep for one hour
            self.validate_token()

    def run(self) -> bool:
        if self.load_tokens():
            # Refreshes the token if needed, and signs in again if that fails
            if not self.validate_token():
                return False
        elif not self.device_code_flow():
            return False
        Thread(daemon = True, target = self.validation_loop).start()
        self.connect_eventsub()
        return True

    def device_code_flow(self) -> bool:
        # Signs in with Twitch's Device Code Flow and saves the tokens
        dcf_response = requests.post(f"https://id.twitch.tv/oauth2/device?client_id={self.client_id}&scopes={self.scopes}")
        dcf = None
        if dcf_response.ok:
            dcf = dcf_response.json()
        if dcf is None:
            logger.error(f"Starting the sign-in failed: {dcf_response.status_code}: {dcf_response.text}")
            return False
        # Printed rather than logged: it must be shown whatever the log level is
        print(f"Open {dcf['verification_uri']} and enter {dcf['user_code']} there!", flush=True)
        token_url = f"https://id.twitch.tv/oauth2/token?client_id={self.client_id}&scopes={self.scopes}&device_code={dcf['device_code']}&grant_type=urn:ietf:params:oauth:grant-type:device_code"
        interval = dcf.get('interval', 5)
        deadline = time.monotonic() + dcf.get('expires_in', 1800)
        token_response = requests.post(token_url)
        # Twitch answers 400 "authorization_pending" until the user has entered the code.
        # Any other error (expired or invalid code, denied access) ends the flow.
        while token_response.status_code == 400 and self.dcf_error(token_response) == 'authorization_pending':
            if time.monotonic() >= deadline:
                logger.error("The code expired before it was entered.")
                return False
            time.sleep(interval)
            token_response = requests.post(token_url)
        if not token_response.ok:
            logger.error(f"Getting the token failed: {token_response.status_code}: {token_response.text}")
            return False
        token_json = token_response.json()
        with self.token_lock:
            self.tokens['access_token'] = token_json['access_token']
            self.tokens['refresh_token'] = token_json['refresh_token']
            self.tokens['user_id'] = self.get_twitch_user()['id']
            self.save_tokens()
        return True

    @staticmethod
    def dcf_error(response) -> str | None:
        try:
            return response.json().get('message')
        except ValueError:
            return None

    EVENTSUB_URL = "wss://eventsub.wss.twitch.tv/ws"
    RECONNECT_DELAY = 5  # seconds
    KEEPALIVE_CHECK_INTERVAL = 1  # seconds
    KEEPALIVE_GRACE = 5  # seconds of delay to allow on top of keepalive_timeout_seconds

    def connect_eventsub(self):
        # websocket.enableTrace(True)
        # self.ws is the connection whose session holds the subscriptions.
        # self.pending_ws is the connection to the reconnect_url during a session_reconnect.
        self.ws = None
        self.pending_ws = None
        # Twitch sends a message at least every keepalive_timeout_seconds (from session_welcome)
        self.keepalive_timeout = None
        self.last_message_at = time.monotonic()
        rel.timeout(self.KEEPALIVE_CHECK_INTERVAL, self.check_keepalive)
        self.open_websocket(self.EVENTSUB_URL)
        rel.signal(2, rel.abort)  # Keyboard Interrupt
        rel.dispatch()

    def open_websocket(self, url: str):
        ws = websocket.WebSocketApp(url,
                              on_open=self.on_open,
                              on_message=self.on_message,
                              on_error=self.on_error,
                              on_close=self.on_close)
        # No automatic reconnect: a new connection is a new EventSub session without
        # subscriptions, so on_close opens one through session_welcome instead.
        ws.run_forever(dispatcher=rel, reconnect=0)
        return ws

    def reconnect_eventsub(self):
        logger.info("Reconnecting to EventSub...")
        self.open_websocket(self.EVENTSUB_URL)

    def on_open(self, ws):
        logger.info("EventSub connection established")

    def on_close(self, ws, close_status_code, close_msg):
        logger.warning(f"EventSub connection closed ({close_status_code}: {close_msg})")
        if ws is self.pending_ws:
            # The connection to the reconnect_url failed
            self.pending_ws = None
            if self.ws is None:
                self.schedule_reconnect()
        elif ws is self.ws:
            # The active connection was lost; a pending reconnect_url connection takes over if there is one
            self.ws = None
            if self.pending_ws is None:
                self.schedule_reconnect()
        elif self.ws is None and self.pending_ws is None:
            # A new connection closed before its session_welcome
            self.schedule_reconnect()
        # Otherwise it is the old connection we closed after a session_reconnect

    def schedule_reconnect(self):
        rel.timeout(self.RECONNECT_DELAY, self.reconnect_eventsub)

    def check_keepalive(self):
        # Runs every KEEPALIVE_CHECK_INTERVAL seconds on the event loop
        if self.ws is not None and self.keepalive_timeout is not None:
            silent_for = time.monotonic() - self.last_message_at
            if silent_for > self.keepalive_timeout + self.KEEPALIVE_GRACE:
                logger.warning(f"No message from EventSub for {silent_for:.0f} seconds, reconnecting...")
                self.keepalive_timeout = None
                # Shut the socket down so websocket-client handles it like a lost connection:
                # on_close then reconnects as usual
                try:
                    self.ws.sock.sock.shutdown(socket.SHUT_RDWR)
                except (AttributeError, OSError) as e:
                    logger.error(f"Failed to shut down the EventSub socket: {e}")
        return True  # keep the timer running

    def on_error(self, ws, error):
        logger.error(f"EventSub connection error: {error}")

    def on_message(self, ws, message) -> None:
        data = json.loads(message)
        message_type = data['metadata']['message_type']
        if ws is self.ws or message_type == 'session_welcome':
            self.last_message_at = time.monotonic()
        if message_type == 'session_welcome':
            logger.debug(f"session_welcome: {json.dumps(data)}")
            self.keepalive_timeout = data['payload']['session'].get('keepalive_timeout_seconds')
            if ws is self.pending_ws:
                # Reconnected through session_reconnect: the subscriptions moved with the session.
                old_ws = self.ws
                self.ws = ws
                self.pending_ws = None
                if old_ws is not None:
                    old_ws.close(timeout=0)  # don't block the event loop waiting for the close reply
                return
            # New session: it has no subscriptions yet
            self.ws = ws
            id = data['payload']['session']['id']
            for initial_channel in self.initial_channels:
                broadcaster = self.get_twitch_user(initial_channel)
                if broadcaster is None:
                    logger.error(f'Not watching {initial_channel}: no Twitch user with this name exists')
                    continue
                subscription = self.create_eventsub_subscription('channel.chat.message', '1', {'broadcaster_user_id': broadcaster['id'], 'user_id': self.tokens['user_id']}, id)
                if subscription.ok:
                    logger.info(f'Watching chat of {initial_channel}')
                else:
                    logger.error(f'Failed to watch chat of {initial_channel}: {subscription.status_code}: {subscription.text}')
        elif message_type == 'session_keepalive':
            logger.debug(f"session_keepalive: {json.dumps(data)}")
        elif message_type == 'session_reconnect':
            logger.info("EventSub asked to reconnect")
            logger.debug(f"session_reconnect: {json.dumps(data)}")
            # Keep the old connection open until the new one sends session_welcome
            self.pending_ws = self.open_websocket(data['payload']['session']['reconnect_url'])
        elif message_type == 'revocation':
            logger.warning(f"Twitch revoked a subscription: {json.dumps(data['payload'].get('subscription'))}")
        elif message_type != 'notification':
            logger.debug(f"EventSub data: {json.dumps(data)}")
        elif data['payload']['subscription']['type'] == 'channel.chat.message':
            logger.debug(f"channel.chat.message: {json.dumps(data)}")
            # https://dev.twitch.tv/docs/eventsub/eventsub-subscription-types/#channelchatmessage
            # https://dev.twitch.tv/docs/eventsub/eventsub-reference/#channel-chat-message-event
            self.analysis_pool.submit(self.check_message, data['payload']['event'])
        else:
            logger.debug(f"EventSub data: {json.dumps(data)}")

    def animated_image_urls(self, chat_message_event):
        # Yields the URLs of the animated emotes and cheermotes in a chat message
        for fragment in chat_message_event['message']['fragments']:
            if fragment['type'] == 'cheermote':
                # https://dev.twitch.tv/docs/api/reference/#get-cheermotes
                cheermotes = self.get_cheermote_list(chat_message_event['broadcaster_user_id'])
                for cheermote in cheermotes:
                    if cheermote['prefix'] != fragment['cheermote']['prefix']:
                        continue
                    for tier in cheermote['tiers']:
                        yield tier['dark']['animated']['4']
                        yield tier['light']['animated']['4']
            if fragment['type'] == 'text':
                # 7TV, BetterTTV and FrankerFaceZ emotes are plain text to Twitch
                yield from third_party_emotes.animated_emote_urls(chat_message_event['broadcaster_user_id'], fragment['text'])
            if fragment['type'] == 'emote':
                for fmt in fragment['emote']['format']:
                    if fmt == 'static':
                        continue
                    yield f"https://static-cdn.jtvnw.net/emoticons/v2/{fragment['emote']['id']}/{fmt}/light/3.0"
                    yield f"https://static-cdn.jtvnw.net/emoticons/v2/{fragment['emote']['id']}/{fmt}/dark/3.0"

    # Emote and cheermote images never change once published, so each URL's result is
    # remembered (up to RESULT_CACHE_SIZE URLs, least recently used ones are dropped)
    RESULT_CACHE_SIZE = 5000
    _result_cache = OrderedDict()
    _result_cache_lock = Lock()

    def is_unsafe(self, url: str) -> bool:
        with self._result_cache_lock:
            if url in self._result_cache:
                self._result_cache.move_to_end(url)
                return self._result_cache[url]
        # Analyse outside the lock so other threads aren't blocked; errors aren't cached
        unsafe = safegif.process_gif(url)
        with self._result_cache_lock:
            self._result_cache[url] = unsafe
            while len(self._result_cache) > self.RESULT_CACHE_SIZE:
                self._result_cache.popitem(last=False)
        return unsafe

    # A channel's cheermotes rarely change, so they are fetched at most once per CHEERMOTE_CACHE_SECONDS
    CHEERMOTE_CACHE_SECONDS = 60 * 60
    _cheermote_cache = {}  # broadcaster_id -> (fetched_at, cheermotes)
    _cheermote_cache_lock = Lock()

    def get_cheermote_list(self, broadcaster_id: str):
        with self._cheermote_cache_lock:
            cached = self._cheermote_cache.get(broadcaster_id)
            if cached is not None and time.monotonic() - cached[0] < self.CHEERMOTE_CACHE_SECONDS:
                return cached[1]
        cheermotes = self.get_cheermotes(broadcaster_id).json()['data']
        with self._cheermote_cache_lock:
            self._cheermote_cache[broadcaster_id] = (time.monotonic(), cheermotes)
        return cheermotes

    def handle_safegif(self, url: str, broadcaster_id: str, moderator_id: str, user_id: str, message_id: str) -> bool:
        # Returns True if the image is unsafe (whether or not the deletion worked)
        if not self.is_unsafe(url):
            logger.debug(f'Safe: {url}')
            return False
        logger.info(f'Unsafe image in message {message_id} from user {user_id}: {url}')
        response = self.delete_chat_message(broadcaster_id, moderator_id, message_id)
        if response.status_code == 204:
            logger.info(f'Deleted message {message_id}')
            if self.whisper_text is not None and self.whisper_on_deletion:
                response = self.send_whisper(moderator_id, user_id, self.whisper_text)
                if response.status_code == 204:
                    logger.info(f'Whispered user {user_id} (Twitch may drop whispers silently)')
                else:
                    logger.error(f'Failed to whisper user {user_id}: {response.status_code}: {response.text}')
        else:
            logger.error(f'Failed to delete message {message_id}: {response.status_code}: {response.text}')
        return True

    def get_cheermotes(self, broadcaster_id: str):
        return self.get(f'https://api.twitch.tv/helix/bits/cheermotes?broadcaster_id={broadcaster_id}')

    def get(self, url: str, firstTry: bool = True):
        access_token = self.tokens['access_token']
        response = requests.get(url, headers={'Client-ID': self.client_id, 'Authorization': f"Bearer {access_token}"})
        if response.status_code == 401 and firstTry:
            self.refresh_token(access_token)
            return self.get(url, False)
        return response

    def post(self, url: str, json = None, firstTry: bool = True):
        response = None
        access_token = self.tokens['access_token']
        if json is None:
            response = requests.post(url, headers={'Client-ID': self.client_id, 'Authorization': f"Bearer {access_token}"})
        else:
            response = requests.post(url, headers={'Client-ID': self.client_id, 'Authorization': f"Bearer {access_token}"}, json=json)
        if response.status_code == 401 and firstTry:
            self.refresh_token(access_token)
            return self.post(url, json, False)
        return response

    def delete(self, url: str, firstTry: bool = True):
        access_token = self.tokens['access_token']
        response = requests.delete(url, headers={'Client-ID': self.client_id, 'Authorization': f"Bearer {access_token}"})
        if response.status_code == 401 and firstTry:
            self.refresh_token(access_token)
            return self.delete(url, False)
        return response

    # Serialises refreshing, so threads that get a 401 at the same time don't each refresh
    # (refresh tokens of public clients can only be used once). Reentrant because signing
    # in again looks up the bot's user, which may call refresh_token again.
    token_lock = RLock()

    def refresh_token(self, expired_access_token: str = None):
        with self.token_lock:
            if expired_access_token is not None and self.tokens['access_token'] != expired_access_token:
                # Another thread already got a new token while this one waited
                return True
            # Call requests directly instead of self.post: self.post calls refresh_token on a 401,
            # which would recurse forever if the refresh itself is rejected.
            data = {
                'client_id': self.client_id,
                'grant_type': 'refresh_token',
                'refresh_token': self.tokens['refresh_token']
            }
            if self.client_secret:
                data['client_secret'] = self.client_secret
            refresh_result = requests.post('https://id.twitch.tv/oauth2/token', data=data)
            if refresh_result.ok:
                refresh_json = refresh_result.json()
                self.tokens['access_token'] = refresh_json['access_token']
                self.tokens['refresh_token'] = refresh_json['refresh_token']
                self.save_tokens()
                logger.info('Refreshed the Twitch login')
                return True
            # The refresh token expired or was revoked (e.g. unused for 30 days or the
            # connection was removed in the Twitch settings): sign in again
            logger.warning(f'Refreshing the Twitch login failed, signing in again: {refresh_result.status_code}: {refresh_result.text}')
            return self.device_code_flow()

    def validate_token(self):
        # self.get already refreshes the token and retries once on a 401
        res = self.get('https://id.twitch.tv/oauth2/validate')
        if res.ok:
            logger.debug('Validated the Twitch login')
            return True
        logger.error(f'Validating the Twitch login failed: {res.status_code}: {res.text}')
        return False

    def get_twitch_user(self, login: str = None):
        if login is None:
            return self.get('https://api.twitch.tv/helix/users').json()['data'][0]
        else:
            # None if no user with this login exists
            users = self.get(f'https://api.twitch.tv/helix/users?login={login}').json()['data']
            return users[0] if users else None

    def create_eventsub_subscription(self, subscription_type: str, version: str, condition, session_id: str):
        return self.post(
            'https://api.twitch.tv/helix/eventsub/subscriptions', {
                'type': subscription_type,
                'version': version,
                'condition': condition,
                'transport': {
                    'method': 'websocket',
                    'session_id': session_id
                }
            })

    def delete_chat_message(self, broadcaster_id: str, moderator_id: str, message_id: str):
        return self.delete(
            f'https://api.twitch.tv/helix/moderation/chat?broadcaster_id={broadcaster_id}&moderator_id={moderator_id}&message_id={message_id}')

    def send_whisper(self, from_user_id: str, to_user_id: str, message: str):
        return self.post(f'https://api.twitch.tv/helix/whispers?from_user_id={from_user_id}&to_user_id={to_user_id}', json={'message': message})

    # Twitch doesn't allow deleting messages of the broadcaster or of moderators
    EXEMPT_BADGES = {'broadcaster', 'moderator', 'lead_moderator'}

    def is_exempt(self, chat_message_event) -> bool:
        badges = {badge['set_id'] for badge in chat_message_event.get('badges') or []}
        return chat_message_event['chatter_user_id'] == chat_message_event['broadcaster_user_id'] or bool(badges & self.EXEMPT_BADGES)

    def check_message(self, chat_message_event):
        # Runs on an analysis thread
        if self.is_exempt(chat_message_event):
            fragments = chat_message_event['message']['fragments'] or []
            if any(fragment['type'] in ('emote', 'cheermote') for fragment in fragments):
                logger.info(f"Ignoring message {chat_message_event['message_id']} from {chat_message_event['chatter_user_login']}: "
                            f"messages of the broadcaster and moderators can't be deleted")
            return
        try:
            for url in self.animated_image_urls(chat_message_event):
                # Stop at the first unsafe image: one deletion and one whisper per message are enough
                if self.handle_safegif(url, chat_message_event['broadcaster_user_id'], self.tokens['user_id'], chat_message_event['chatter_user_id'], chat_message_event['message_id']):
                    break
        except Exception:
            # The pool would otherwise swallow the error silently
            logger.exception(f"Error checking message {chat_message_event.get('message_id')}")
