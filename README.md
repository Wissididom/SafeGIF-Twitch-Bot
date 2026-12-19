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
   - **7TV, BetterTTV and FrankerFaceZ emotes**: to Twitch these are plain
     text, so the words of the message are matched against the channel's and
     the global emotes of these services, which are fetched every 10 minutes.
     Animated matches are analysed. Set `THIRD_PARTY_EMOTES=False` to turn this
     off.
3. The analysis (`src/api.py`) walks through the animation frame by frame,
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
> The default thresholds were found by trial and error and are not based on a
> medical standard. In either mode, the bot reduces risk but cannot guarantee
> that every harmful animation is caught.

### WCAG mode

With `FOLLOW_WCAG=True`, animations are judged by the thresholds of
[WCAG 2.2 success criterion 2.3.1](https://www.w3.org/WAI/WCAG22/Understanding/three-flashes-or-below-threshold.html)
instead: an animation is unsafe if it has more than 3 general flashes or more
than 3 red flashes in any one second while looping.

- A general flash is a pair of opposing changes in relative luminance of 10%
  or more, where the darker state is below 0.8.
- A red flash is a pair of opposing transitions to or from a saturated red
  (R/(R+G+B) ≥ 0.8) with a chromaticity change of more than 0.2 in CIE 1976
  u′v′.
- WCAG only counts flashes that cover a quarter of a 10° visual field
  (341×256 px), which an emote in chat never reaches. The bot instead counts a
  change once it covers a quarter of the emote's own pixels, which is stricter
  than WCAG.

WCAG mode is more lenient than the default: some animations the default
blocks (for example 1–3 flashes per second) pass under WCAG.

## Nightly builds

Ready-to-run builds for Windows, Linux and macOS (Apple Silicon) of the latest
`main` are published as the
[`nightly` pre-release](https://github.com/Wissididom/SafeGIF-Twitch-Bot/releases/tag/nightly)
on every push to `main`. Unzip the file for your system and run
`SafeGIF-Twitch-Bot` (`SafeGIF-Twitch-Bot.exe` on Windows) with a `.env` file
next to it, as described below. These are development builds and may contain
unfinished changes.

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
| `THIRD_PARTY_EMOTES`   | `False` to stop checking 7TV, BetterTTV and FrankerFaceZ emotes (default `True`).                            |
| `WHISPER_ON_DELETION`  | Whether to whisper the sender after deleting a message (`True`/`False`, default `True`).                    |
| `WHISPER_TEXT`         | Text of the whisper sent to the sender.                                                                      |
| `FOLLOW_WCAG`          | `True` to judge animations by the WCAG 2.2 flash thresholds instead of the bot's stricter default (see below). |
| `LOG_LEVEL`            | How much to log: `DEBUG` (every EventSub message and analysis), `INFO` (default), `WARNING` or `ERROR`. |

## Usage

```sh
python src/main.py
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

```sh
pip install -r requirements-ci.txt
pytest -m "not network"
```

These tests generate their own animations, so they run offline. The tests
marked `network` check the detection against flashing and safe GIFs from other
websites, and need internet access:

```sh
pytest -m network
```

For a readable table of expected versus actual results for those images, run:

```sh
PYTHONPATH=src python tests/test_epilepsy.py
```

## Building

The `Build` GitHub Actions workflow packages the bot with
[PyInstaller](https://pyinstaller.org/) for Windows, Linux and macOS on each
push to `main` and each pull request. To build locally:

```sh
pip install -r requirements-ci.txt
pyinstaller src/main.py --name SafeGIF-Twitch-Bot
```

The executable is written to `dist/SafeGIF-Twitch-Bot/`.

## License

[MIT](LICENSE)
