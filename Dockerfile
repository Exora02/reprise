# Reprise on a home server. Data (database, logins) lives in /data: mount a volume there.
# See the README, "Home server (Docker)", for the settings.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    REPRISE_HOME=/data \
    REPRISE_HOST=0.0.0.0 \
    REPRISE_PORT=8765

COPY . /src
RUN pip install /src && rm -rf /src \
    && useradd --create-home --uid 1000 reprise \
    && mkdir -p /data && chown reprise /data

USER reprise
VOLUME /data
EXPOSE 8765
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=4)"
ENTRYPOINT ["reprise", "--no-browser"]
