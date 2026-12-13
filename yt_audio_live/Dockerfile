# Build the pinned InnerTubeX JVM bridge; no Android SDK or browser required.
FROM eclipse-temurin:21-jdk-jammy AS inner-build
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip ca-certificates \
    && curl --fail --location --retry 2 -o /tmp/gradle.zip https://services.gradle.org/distributions/gradle-9.9.3-bin.zip \
    && echo "4f2135b741f272acc88c168a52202a0a63fceee0cd61ee753da79694cd2b1e4b  /tmp/gradle.zip" | sha256sum -c - \
    && unzip -q /tmp/gradle.zip -d /opt && rm /tmp/gradle.zip && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY innertubex/ /src/
RUN /opt/gradle-9.9.3/bin/gradle --no-daemon installDist \
    && build/install/ha-innertubex/bin/ha-innertubex --health

# Compile a dedicated localhost-only PO token provider. No host port is opened.
FROM node:22-bookworm-slim AS token-provider-build
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       git ca-certificates python3 make g++ pkg-config libcairo2-dev libpango1.0-dev \
       libjpeg-dev libgif-dev librsvg2-dev \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch 2.0.2 \
       https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git /opt/bgutil
WORKDIR /opt/bgutil/server
RUN npm ci && npx tsc && npm prune --omit=dev

FROM python:3.12-slim-bookworm
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        ffmpeg ca-certificates firefox-esr xvfb x11vnc novnc \
        fonts-dejavu-core dbus-x11 libcairo2 libpangocairo-1.0-0 libjpeg62-turbo libgif7 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --disable-pip-version-check \
       'yt-dlp[default,deno]==2026.12.12' 'bgutil-ytdlp-pot-provider==2.0.2' \
       'ytmusicapi>=1.12.4,<2' 'aiohttp>=3.9,<4' 'paho-mqtt>=2,<3'
COPY --from=token-provider-build /usr/local/bin/node /usr/local/bin/node
COPY --from=token-provider-build /opt/bgutil/server /opt/bgutil/server

COPY --from=inner-build /opt/java/openjdk /opt/java/openjdk
COPY --from=inner-build /src/build/install/ha-innertubex /opt/ha-innertubex
ENV JAVA_HOME=/opt/java/openjdk
ENV PATH=/opt/java/openjdk/bin:$PATH
WORKDIR /app
COPY inner_backend.py test_inner_backend.py /app/
COPY server.py music_catalog.py playback.py auth_ui.py mobile_preview.py yt_mqtt.py login_browser.py run.sh /app/
COPY test_playback_session.py audio_level.py test_audio_level.py /app/
RUN python -m unittest -q test_playback_session test_audio_level test_inner_backend && /opt/ha-innertubex/bin/ha-innertubex --health && chmod +x /app/run.sh
EXPOSE 8765 8766
CMD ["/app/run.sh"]
