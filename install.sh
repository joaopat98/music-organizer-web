#!/bin/bash
set -euo pipefail
cd /home/joao/music-organizer-web-staging
mountpoint -q /mnt/raid1
test "$(id -u music-organizer)" = 992
test "$(getent group media | cut -d: -f3)" = 1001
install -d -o joao -g media -m 2775 /opt/music-organizer/web
install -d -o music-organizer -g media -m 2770 /opt/music-organizer/web-data /mnt/raid1/media/music-organizer-inbox
cp -a app.py Dockerfile requirements.txt docker-compose.yml static /opt/music-organizer/web/
chown -R joao:media /opt/music-organizer/web
if [ ! -e /opt/music-organizer/web/.env ]; then
    umask 077
    printf 'SECRET_KEY=%s\n' "$(python3 -c 'import secrets; print(secrets.token_hex(32))')" > /opt/music-organizer/web/.env
    chown joao:media /opt/music-organizer/web/.env
fi
cd /opt/music-organizer/web
docker compose config --quiet
docker compose up -d --build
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
    cp -a /opt/music-organizer/music-organizer.py "$recovery/"
    systemctl disable --now music-organizer.service
    rm /etc/systemd/system/music-organizer.service
    systemctl daemon-reload
    systemctl reset-failed music-organizer.service 2>/dev/null || true
    echo "Legacy watcher retired. Recovery configuration: $recovery"
fi
echo 'Music Organizer UI deployed at https://organizer.lindeza.pt behind Authelia.'
echo 'Upload, review and import now run in one container. No separate watcher is needed.'
echo 'Uploads remain on RAID1; job history lives on the SSD. Existing music-drop files were not moved or deleted.'
