FROM python:3.12-slim

WORKDIR /app

# tzdata: schedules and sunset automation run on local time (set TZ, e.g. TZ=America/Los_Angeles)
# iputils-ping: used for the online/offline bulb indicator (slim images don't ship ping)
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata iputils-ping \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py shows.py music.py songmap.py layout.html setup.html studio.html ./
COPY assets/ assets/

# Persistent config/data lives in /data (mount a volume here)
ENV PRISMLUME_DATA_DIR=/data
# fixed port so the healthcheck below always matches (otherwise the app may pick 8814+)
ENV PORT=8813
ENV TZ=UTC
# no desktop in a container: don't try to open a browser or a tray icon
ENV PRISMLUME_NO_BROWSER=1 PRISMLUME_NO_TRAY=1
VOLUME /data

EXPOSE 8813
EXPOSE 4001/udp 4002/udp 4003/udp

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8813/ping', timeout=3)" || exit 1

# Run as an ordinary user, not root. The container starts as root only long enough to make
# /data writable for that user (so existing volumes created by older images keep working),
# then drops privileges with setpriv.
RUN useradd --system --uid 1000 --home /app --shell /usr/sbin/nologin prismlume \
 && chown -R prismlume:prismlume /app
CMD ["sh", "-c", "mkdir -p /data && chown -R 1000:1000 /data && exec setpriv --reuid=1000 --regid=1000 --init-groups python app.py"]
