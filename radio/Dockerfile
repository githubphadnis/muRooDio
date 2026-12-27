FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY radio/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY common ./common
COPY config ./config
COPY radio/radio_app ./radio_app

ENV RADIO_PORT=8091 \
    RADIO_LIBRARY_DIR=/music \
    RADIO_JINGLES_DIR=/music/jingles \
    RADIO_JINGLES_PLAYLIST=/music/jingles/playlist.m3u \
    RADIO_DATA_DIR=/data/radio \
    LOG_LEVEL=INFO

EXPOSE 8091
CMD ["uvicorn", "radio_app.main:app", "--host", "0.0.0.0", "--port", "8091"]
