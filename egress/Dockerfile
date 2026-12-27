FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates python3  && rm -rf /var/lib/apt/lists/*
COPY --chmod=644 egress.py /opt/egress.py
CMD ["python3","-B","/opt/egress.py"]
