#!/bin/bash
set -euo pipefail
cd /home/joao/music-organizer-web-staging
mountpoint -q /mnt/raid1
test "$(id -u music-organizer)" = 992
test "$(getent group media | cut -d: -f3)" = 1001
test -d /opt/slskd/data/downloads
chgrp media /opt/slskd/data/downloads
chmod g+rws /opt/slskd/data/downloads
install -d -o joao -g media -m 2775 /opt/music-organizer
install -d -o music-organizer -g media -m 2770 /opt/music-organizer/data /opt/music-organizer/uploads
install -o joao -g media -m 644 docker-compose.yml /opt/music-organizer/docker-compose.yml
if [ ! -e /opt/music-organizer/.env ]; then
    umask 077
    printf 'MUSIC_ORGANIZER_TAG=0.1.5\nSECRET_KEY=%s\n' "$(python3 -c 'import secrets; print(secrets.token_hex(32))')" > /opt/music-organizer/.env
    chown joao:media /opt/music-organizer/.env
fi
cd /opt/music-organizer
docker compose config --quiet
docker compose pull
docker compose up -d --no-build
healthy=false
for attempt in $(seq 1 30); do
    if [ "$(docker inspect --format '{{.State.Health.Status}}' music-organizer-web)" = healthy ]; then
        healthy=true
        break
    fi
    sleep 2
done
if [ "$healthy" != true ]; then
    echo 'New web app did not become healthy. Legacy watcher was left unchanged.'
    docker compose logs --tail=30
    exit 1
fi
if [ -f /etc/systemd/system/music-organizer.service ]; then
    recovery="$(mktemp -d /root/music-organizer-before-web-XXXXXXXX)"
    cp -a /etc/systemd/system/music-organizer.service "$recovery/"
    systemctl disable --now music-organizer.service
    rm /etc/systemd/system/music-organizer.service
    for old in /opt/music-organizer/music-organizer.py /opt/music-organizer/music-organizer.log /opt/music-organizer/music_organizer.log; do
        if [ -e "$old" ]; then mv -- "$old" "$recovery/"; fi
    done
    systemctl daemon-reload
    systemctl reset-failed music-organizer.service 2>/dev/null || true
    echo "Legacy watcher retired. Recovery configuration: $recovery"
fi
echo 'Music Organizer UI deployed at https://organizer.lindeza.pt behind Authelia.'
echo 'Upload, review and import now run in one container. No separate watcher is needed.'
echo 'Pending uploads and job history live on the SSD; imported music stays on RAID1. Existing music-drop files were not moved or deleted.'
