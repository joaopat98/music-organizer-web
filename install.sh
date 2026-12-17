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
docker compose pull
docker compose up -d
echo 'Music Organizer UI deployed at https://organizer.lindeza.pt behind Authelia.'
echo 'Uploads remain on RAID1; job history lives on the SSD. Existing SMB workflow retained.'
