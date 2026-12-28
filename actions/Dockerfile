FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates python3 python3-jwt python3-cryptography && rm -rf /var/lib/apt/lists/*
COPY --chmod=644 app.py /opt/app.py
COPY --chmod=644 ci.yml /opt/ci.yml
COPY --chmod=644 controller.py /opt/controller.py
COPY --chmod=644 memory_history.py /opt/memory_history.py
COPY --chmod=644 memory_stats.py /opt/memory_stats.py
COPY --chmod=644 projects.py /opt/projects.py
COPY --chmod=644 release.py /opt/release.py
WORKDIR /app
CMD ["python3","-B","/opt/controller.py"]
