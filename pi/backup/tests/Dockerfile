# Test bench for pi/backup: Debian trixie arm64 = the Pi's userland, with the same tools.
FROM debian:trixie-slim
RUN apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
      age zstd python3 python3-venv sqlite3 rsync dosfstools fdisk e2fsprogs util-linux mount ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/mesher/venv && /opt/mesher/venv/bin/pip install -q "rns==1.5.7"
RUN groupadd --system --gid 985 mesher && useradd --system --uid 999 --gid mesher --home /var/lib/mesher mesher \
    && groupadd --gid 1000 admin && useradd --uid 1000 --gid admin admin
WORKDIR /work
