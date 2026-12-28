FROM node:22-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends \
    libicu72 libkrb5-3 libssl3 python3 unzip zip zstd jq \
    && rm -rf /var/lib/apt/lists/*
COPY --chmod=644 egress.py /opt/egress.py
COPY --chmod=755 listen /opt/listen
COPY --chmod=644 memory_stats.py /opt/memory_stats.py
COPY --chmod=644 relay.py /opt/relay.py
COPY --chmod=755 report.sh /opt/report.sh
COPY --chmod=644 supervise.py /opt/supervise.py
COPY --chmod=755 worker /opt/worker
WORKDIR /
ENTRYPOINT ["/opt/worker"]
