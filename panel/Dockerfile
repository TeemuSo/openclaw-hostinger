FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates python3 git gh && rm -rf /var/lib/apt/lists/*
COPY --chmod=644 adapter.py /opt/adapter.py
COPY --chmod=644 automation.py /opt/automation.py
COPY --chmod=644 github_device.py /opt/github_device.py
COPY --chmod=644 panel.py /opt/panel.py
COPY --chmod=644 public/app.js /opt/public/app.js
COPY --chmod=644 public/index.html /opt/public/index.html
COPY --chmod=644 public/style.css /opt/public/style.css
COPY --chmod=644 server.py /opt/server.py
CMD ["python3","-B","/opt/panel.py"]
