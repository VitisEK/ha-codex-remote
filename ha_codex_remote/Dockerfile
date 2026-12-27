FROM node:22-bookworm-slim
ARG TARGETARCH
ARG CODEX_VERSION=0.177.1
ARG PLAYWRIGHT_MCP_VERSION=0.0.73
ARG TTYD_VERSION=1.7.7
ENV DEBIAN_FRONTEND=noninteractive
ENV PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash ca-certificates curl git jq python3 tini procps util-linux bubblewrap libseccomp2 \
    nginx chromium fonts-liberation fonts-dejavu-core xvfb xauth x11-utils \
    openbox x11vnc novnc websockify tmux && \
    rm -rf /var/lib/apt/lists/* && \
    case "${TARGETARCH:-$(dpkg --print-architecture)}" in \
      amd64) asset=ttyd.x86_64 ;; arm64) asset=ttyd.aarch64 ;; *) exit 1 ;; \
    esac && \
    cd /tmp && curl -fsSLo "$asset" "https://github.com/tsl0922/ttyd/releases/download/${TTYD_VERSION}/$asset" && \
    curl -fsSLo SHA256SUMS "https://github.com/tsl0922/ttyd/releases/download/${TTYD_VERSION}/SHA256SUMS" && \
    grep -E "[[:space:]]\*?$asset$" SHA256SUMS | sha256sum -c - && \
    install -m755 "$asset" /usr/local/bin/ttyd && rm "$asset" SHA256SUMS && \
    npm install --global "@openai/codex@${CODEX_VERSION}" "@playwright/mcp@${PLAYWRIGHT_MCP_VERSION}" && \
    npm cache clean --force && \
    codex remote-control pair --help >/dev/null && codex login --help | grep -q -- --device-auth && \
    playwright-mcp --help | grep -q -- --cdp-endpoint && \
    ttyd --version && \
    groupadd --gid 10000 codexagent && useradd --uid 10000 --gid 10000 --no-create-home --shell /bin/bash codexagent && \
    groupadd --gid 10001 codexbrowser && useradd --uid 10001 --gid 10001 --no-create-home --shell /bin/bash codexbrowser
RUN apt-get update && apt-get install -y --no-install-recommends qrencode && rm -rf /var/lib/apt/lists/*
COPY rootfs/ /
RUN groupadd --gid 10002 codexterm && usermod --append --groups codexterm www-data && \
    chmod +x /opt/ha-codex/start.py && mkdir -p /run/ha-codex && install -d -m0700 /run/ha-config-private
WORKDIR /data
ENTRYPOINT ["/usr/bin/setpriv","--no-new-privs","/usr/bin/python3","-I","/opt/ha-codex/isolate.py","--container-init"]
