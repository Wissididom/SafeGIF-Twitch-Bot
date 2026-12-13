FROM python:3.13-slim

# opencv-python needs these system libraries
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./

# The bot keeps its Twitch login in .tokens.json in the working directory:
# keep /data on a volume so the login survives restarts
RUN useradd --create-home bot && mkdir /data && chown bot /data
USER bot
WORKDIR /data
VOLUME /data

# Print the sign-in code right away instead of buffering it
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/main.py"]
