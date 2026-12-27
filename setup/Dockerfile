FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates python3 python3-bcrypt && rm -rf /var/lib/apt/lists/*
COPY --chmod=644 Caddyfile /opt/Caddyfile
COPY --chmod=644 init.py /opt/init.py
CMD ["python3","-B","/opt/init.py"]
