FROM ubuntu:24.04 AS cli
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates python3 curl && rm -rf /var/lib/apt/lists/*
COPY --chmod=755 prepare.sh /opt/prepare.sh
RUN /opt/prepare.sh
FROM ghcr.io/openclaw/openclaw@sha256:b7b3b1d31b11ac556fc10304c24690829fbb125223cac919fbd43a13bf421a65
# Keep the upstream user, gateway, plugin catalog, entrypoint and command.
# prepare.sh sets mode 0555 before COPY. Classic Docker works without BuildKit.
COPY --from=cli /opt/claude /usr/local/bin/claude
ENV CLAUDE_CONFIG_DIR=/home/node/.claude \
    DISABLE_AUTOUPDATER=1
LABEL ai.openclaw.overlay.claude.version="2.1.352"

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates python3 git && rm -rf /var/lib/apt/lists/*
COPY --chmod=755 gateway /opt/gateway
COPY --chmod=644 vuoro/accounts.py /opt/vuoro/accounts.py
COPY --chmod=644 vuoro/bridge.py /opt/vuoro/bridge.py
COPY --chmod=644 vuoro/broker.py /opt/vuoro/broker.py
COPY --chmod=644 vuoro/ci_claude.py /opt/vuoro/ci_claude.py
COPY --chmod=644 vuoro/connections.py /opt/vuoro/connections.py
COPY --chmod=644 vuoro/models.py /opt/vuoro/models.py
COPY --chmod=644 vuoro/readiness.cjs /opt/vuoro/readiness.cjs
COPY --chmod=644 vuoro/workspace.cjs /opt/vuoro/workspace.cjs
USER node
ENTRYPOINT ["tini","-s","--","/opt/gateway"]
CMD []
