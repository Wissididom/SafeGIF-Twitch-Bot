# Pinned to a digest; Dependabot updates it
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

# opencv-python needs these system libraries
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src/ ./

# The bot keeps its Twitch login in .tokens.json in the working directory:
# keep /data on a volume so the login survives restarts
RUN useradd --create-home bot && mkdir /data && chown bot /data
USER bot
WORKDIR /data
VOLUME /data

# Print the sign-in code right away instead of buffering it
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/main.py"]
