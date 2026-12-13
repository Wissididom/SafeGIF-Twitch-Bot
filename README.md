# SafeGIF Twitch Bot

A Twitch chat bot that helps protect viewers with photosensitive epilepsy. It
watches chat for animated emotes and cheermotes, checks each animation for
rapid flashing, and deletes any message that contains one that could trigger a
seizure. It can also whisper the sender to explain why the message was removed.

## How it works

1. The bot signs in to Twitch and connects to
   [EventSub over WebSocket](https://dev.twitch.tv/docs/eventsub/handling-websocket-events/),
   subscribing to `channel.chat.message` for every configured channel.
2. For each chat message, it looks at the message fragments:
   - **Emotes**: every animated format of the emote (light and dark theme) is
     downloaded and analysed.
   - **Cheermotes**: the animated light and dark images of every tier of the
     cheermote are analysed.
3. The analysis (`api.py`) walks through the animation frame by frame,
   converts each frame to greyscale and measures how much the pixels brighten
   and how much they darken compared to the previous frame, including the jump
   from the last frame back to the first. A transition counts when either
   direction reaches `FLASH_THRESHOLD` (22). A flash is a pair of opposing
   transitions (brighter then darker, or the reverse). If the animation has
   more than `MAX_FLASHES_PER_SECOND` (0.5) flashes per second of loop time,
   it is treated as unsafe.
4. If an animation is unsafe, the bot deletes the message and, if enabled,
   whispers the sender.

> [!NOTE]
> The thresholds were found by trial and error and are not based on a medical
> standard. The bot reduces risk but cannot guarantee that every harmful
> animation is caught.

## Requirements

- Python 3.12 or newer (required by the pinned `numpy` version)
- A Twitch application, created in the
  [Twitch Developer Console](https://dev.twitch.tv/console/apps)
- A Twitch account for the bot that is a **moderator** in every channel it
  should watch (it needs to delete messages there)

## Setup

```sh
git clone https://github.com/Wissididom/SafeGIF-Twitch-Bot.git
cd SafeGIF-Twitch-Bot
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp example.env .env
```

Then edit `.env`:

| Variable               | Description                                                                                                  |
| ---------------------- | ------------------------------------------------------------------------------------------------------------ |
| `TWITCH_CLIENT_ID`     | Client ID of your Twitch application. If unset, a built-in default client ID is used.                        |
| `TWITCH_CLIENT_SECRET` | Client secret of your Twitch application, used to refresh the access token.                                  |
| `INITIAL_CHANNELS`     | Comma-separated list of channel logins to watch, e.g. `channel_one,channel_two`. Asked for at start if unset. |
| `WHISPER_ON_DELETION`  | Whether to whisper the sender after deleting a message (`True`/`False`, default `True`).                    |
| `WHISPER_TEXT`         | Text of the whisper sent to the sender.                                                                      |

## Usage

```sh
python main.py
```

On the first start the bot uses Twitch's
[Device Code Flow](https://dev.twitch.tv/docs/authentication/getting-tokens-oauth/#device-code-grant-flow):
it prints a URL and a code. Open the URL, sign in with the **bot account** and
enter the code. The tokens are then saved to `.tokens.json` (git-ignored) and
reused on later starts. Delete that file to sign in again.

The bot requests these scopes:

- `user:read:chat` – read chat messages
- `user:write:chat` – write to chat
- `moderator:manage:chat_messages` – delete messages
- `user:manage:whispers` – whisper the sender

Stop the bot with <kbd>Ctrl</kbd>+<kbd>C</kbd>.

## Docker

```sh
docker build -t safegif-twitch-bot .
docker run -d --name safegif --restart unless-stopped \
  --env-file .env -v safegif-data:/data safegif-twitch-bot
docker logs -f safegif
```

- Set `INITIAL_CHANNELS` in `.env`: the container can't ask for it.
- On the first start, `docker logs` shows the URL and code to sign in with.
- The login is saved in the `safegif-data` volume, so it survives restarts and
  image updates. Remove the volume to sign in again.

## Testing

The tests check the detection against a set of known flashing and safe GIFs,
both local (`test_images/`) and remote, so they need internet access.

```sh
pip install pytest
pytest
```

For a readable table of expected versus actual results, run:

```sh
python test_epilepsy.py
```

## Building

The `Build` GitHub Actions workflow packages the bot with
[PyInstaller](https://pyinstaller.org/) on each push to `main` and each pull
request. To build locally:

```sh
pip install pyinstaller
pyinstaller main.py
```

The executable is written to `dist/main/`.
