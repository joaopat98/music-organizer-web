# Music Organizer Web

A self-hosted upload and review interface for your music library. Upload audio or
ZIP archives, correct artist/album/title tags, then explicitly import the batch.
Files are organized as `Artist/Album/Artist - Title.ext`. Existing files are never
overwritten: identical content is skipped, and name collisions receive a suffix.

Supports MP3, FLAC, M4A, WAV, OGG and OPUS. Automatic ZIP cover selection uses
the ZIP image when it is larger than the embedded front cover; otherwise the
embedded artwork is retained. ZIP cover art is resized to at most 1000 pixels.
This is a tag-based organizer, not an automatic music
identification or metadata lookup service. Untagged tracks need manual review.

Each track previews the artwork selected for import, with its source, dimensions
and image byte size. The original file's embedded-art dimensions and byte size
are shown separately. Upload a JPEG, PNG or WebP replacement for one track or the
whole batch, or remove its cover. Explicit replacements override the old cover
even when smaller. Artwork is written only into staged copies during import.

Replacement uploads can keep their original dimensions or be resized to a
maximum side between 64 and 6000 pixels (1000 by default), preserving aspect
ratio without enlargement. Inputs are limited to 20 MiB and 40 million pixels.
Replacement art is stored as JPEG. Small preview thumbnails are served separately.
Embedding and removal work in all six supported audio formats. The original
source/download files are not edited. Cover changes preserve unsaved tag edits.

## Docker

The image is `ghcr.io/joaopat98/music-organizer-web:latest` (amd64 and arm64).
For reproducible deployments, pin a version tag. Build locally with
`docker build -t music-organizer-web .`.

The application **requires an authenticated reverse proxy** that supplies
`Remote-User`. Do not trust this header from untrusted clients: the proxy must
remove client-supplied identity headers and set its verified identity. There is
no built-in account database. The health endpoint is deliberately public.

Mount three existing directories:

| Container path | Contents | Suggested storage |
| --- | --- | --- |
| `/music` | Destination music library, writable | Main data disk |
| `/inbox` | Pending uploads, writable | SSD |
| `/data` | SQLite batch history, writable | SSD |
| `/soulseek` (optional) | slskd completed downloads, writable | SSD or main data disk |

Set `SECRET_KEY` to a random secret and `TRUSTED_HOSTS` to the hostname(s) used by
your proxy, comma separated. The container runs as UID/GID `1000:1000` by default;
override `user:` for your media permissions. HTTPS is required for the session
cookie. A private Docker network with no published app port is recommended.

See `compose.example.yml` for a generic deployment. The main `docker-compose.yml`
is the Obsidian Traefik/Authelia deployment: deployment directly under `/opt/music-organizer` (Compose, `.env`, `data/`, `uploads/`),
UID 992, media GID 1001, and no published port. `install.sh` is specific to that
server. It retires the native watcher only after the new container is healthy,
and saves its script/unit for recovery. Existing SMB-share files are left intact;
the new app does not require SMB or Nextcloud.

## Uploads and recovery

The browser sends 32 MiB chunks; total input is limited to 2 GiB per batch.
Archives may contain up to 5,000 entries and 10 GiB of expanded audio. Encrypted
archives and audio symlinks are rejected; non-audio entries are ignored except
cover images. Archive names cannot escape the staging folder.

Jobs require an explicit import action. Source uploads and extracted tracks are
retained on failure or restart. Successful imports remove the batch's staging
copies after publication. Unfinished batches can be discarded in the UI. No
automatic expiry or background deletion of pending batches is performed. Batch
history is shared by authenticated users; this is intended for a trusted private
library, not unrelated tenants.

The web app owns the full upload/review/import workflow in one container, with
no external watcher. It publishes each file atomically without overwriting an existing destination.
It does not edit existing library files. Back up the library and `/data` as usual.

## Soulseek downloads

Set `SOULSEEK_DOWNLOADS=/soulseek` and mount **only slskd's completed-downloads
directory** there. Do not mount its incomplete-downloads directory. The Obsidian
deployment uses `/opt/slskd/data/downloads`. Give both containers a shared group
with read/write access and setgid on that directory so new download folders
inherit the shared group. slskd should keep its group-writable umask (`0002`).

The Soulseek downloads section browses folders and adds a folder or individual
audio/ZIP file to the existing review workflow, with the same 500-file/2-GiB
input limits. Files are copied into a batch and checksummed before review.
Overlapping pending batches are rejected. Adding or discarding a batch does not
remove its source downloads. Only after the entire library import succeeds are
unchanged, checksummed source files removed. Files that changed or cannot be
removed are retained with a visible warning. Empty source subfolders are removed;
artwork, unsupported files and unrelated downloads are retained.

There is no automatic import, separate watcher, slskd API key or new public port.
The section stays hidden when `SOULSEEK_DOWNLOADS` is unset.

## Development

Python 3.12+, Node for JavaScript syntax checking, ffmpeg for generating a tiny
synthetic audio fixture in tests:

```sh
pip install -r requirements.txt
python -m unittest discover -s tests -v
node --check static/app.js
docker build -t music-organizer-web:test .
```

GitHub Actions runs checks on `dev`, `main` and pull requests. After checks pass
on `main`, it automatically creates the next patch release (starting at 0.1.0),
publishes versioned, commit and `latest` Docker tags for amd64/arm64, and creates
a GitHub release. Release jobs are serialized, and rerunning a published commit
reuses its version rather than creating another. Development branch pushes do
not publish releases.
