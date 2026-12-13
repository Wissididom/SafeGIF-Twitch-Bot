import os
import sys
import urllib.parse

from dotenv import load_dotenv

from bot import Bot

load_dotenv()

TWITCH_CLIENT_ID = os.getenv('TWITCH_CLIENT_ID', 'byvo5xr9mepepi9km69nfab44jbglk')
TWITCH_CLIENT_SECRET = os.getenv('TWITCH_CLIENT_SECRET', None)
INITIAL_CHANNELS = os.getenv('INITIAL_CHANNELS')
WHISPER_ON_DELETION = os.getenv('WHISPER_ON_DELETION', 'True').strip().lower() in ('true', '1', 'yes', 'on')
WHISPER_TEXT = os.getenv('WHISPER_TEXT',
                         'Your message included an emote that could be triggering epilepsy so it was deleted')
SCOPES = urllib.parse.quote('user:read:chat user:write:chat moderator:manage:chat_messages user:manage:whispers')


def main():
    global TWITCH_CLIENT_ID, TWITCH_CLIENT_SECRET, INITIAL_CHANNELS, SCOPES, WHISPER_ON_DELETION, WHISPER_TEXT
    if INITIAL_CHANNELS is None:
        try:
            INITIAL_CHANNELS = input(
                "Please enter the name of the channels you want the bot to monitor (separated by comma): ").strip()
        except EOFError:
            # No input available, e.g. in a container
            print("\nNo channels given: set INITIAL_CHANNELS in the environment or the .env file.")
            sys.exit(1)
    bot = Bot(TWITCH_CLIENT_ID, TWITCH_CLIENT_SECRET, SCOPES, INITIAL_CHANNELS.split(','), WHISPER_ON_DELETION, WHISPER_TEXT)
    if not bot.run():
        sys.exit(1)


if __name__ == '__main__':
    main()
