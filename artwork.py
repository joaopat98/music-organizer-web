"""Read, preview and edit cover artwork without touching source downloads."""
import base64
import hashlib
from io import BytesIO

from mutagen import File, MutagenError
from mutagen.flac import Picture
from mutagen.id3 import APIC, ID3
from mutagen.mp4 import MP4Cover
from PIL import Image, ImageOps

MAX_BYTES = 20 * 1024**2


def image_data(raw, max_side=None):
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError('Choose an image up to 20 MB.')
    with Image.open(BytesIO(raw)) as opened:
        if opened.format not in {'JPEG', 'PNG', 'WEBP'}:
            raise ValueError('Choose a JPEG, PNG or WebP image.')
        if opened.width * opened.height > 40_000_000:
            raise ValueError('Artwork must contain at most 40 million pixels.')
        image = ImageOps.exif_transpose(opened).convert('RGB')
    if max_side is not None:
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return image


def store(folder, raw, max_side=None):
    image = image_data(raw, max_side)
    name = hashlib.sha256(raw + b'\0' + str(max_side).encode()).hexdigest()[:32] + '.jpg'
    if not (folder / name).exists():
        image.save(folder / name, 'JPEG', quality=92)
    width, height = image.size
    image.thumbnail((320, 320), Image.Resampling.LANCZOS)
    if not (folder / (name[:-4] + '-preview.jpg')).exists():
        image.save(folder / (name[:-4] + '-preview.jpg'), 'JPEG', quality=85)
    return dict(cover=name, cover_width=width, cover_height=height,
                cover_bytes=(folder / name).stat().st_size)


def embedded(path):
    audio = File(path)
    if audio is None:
        return None
    candidates = []
    if hasattr(audio, 'pictures'):
        candidates.extend((p.type, p.data) for p in audio.pictures)
    if isinstance(audio.tags, ID3):
        candidates.extend((p.type, p.data) for p in audio.tags.getall('APIC'))
    elif audio.tags:
        candidates.extend((3, bytes(p)) for p in audio.tags.get('covr', []))
        for value in audio.tags.get('metadata_block_picture', []):
            try:
                pic = Picture(base64.b64decode(value, validate=True))
                candidates.append((pic.type, pic.data))
            except (ValueError, TypeError, MutagenError):
                continue
        for value in audio.tags.get('coverart', []):
            try:
                candidates.append((3, base64.b64decode(value, validate=True)))
            except (ValueError, TypeError):
                continue
    valid = []
    for kind, raw in candidates:
        try:
            image = image_data(raw)
            valid.append((kind == 3, image.width * image.height, raw))
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return max(valid, key=lambda p: p[:2])[1:] if valid else None


def select(folder, path, candidate=None):
    current = embedded(path)
    original = dict(file_cover_width=None, file_cover_height=None, file_cover_bytes=0)
    if current:
        image = image_data(current[1])
        original.update(file_cover_width=image.width, file_cover_height=image.height,
                        file_cover_bytes=len(current[1]))
    if candidate:
        with Image.open(folder / candidate) as image:
            width, height = image.size
        if current is None or width * height > current[0]:
            # ZIP covers are already normalized by the archive reader.
            return dict(**original, cover=candidate, cover_width=width, cover_height=height,
                        cover_bytes=(folder / candidate).stat().st_size,
                        cover_source='ZIP cover', cover_action='replace')
    if current:
        details = store(folder, current[1])
        details.update(cover_source='Embedded artwork', cover_action='keep')
        return {**original, **details}
    return dict(**original, cover=None, cover_source=None, cover_action='keep')


def write(path, cover=None):
    audio = File(path)
    if audio is None:
        raise ValueError('Cannot read audio artwork: ' + path.name)
    raw = cover.read_bytes() if cover else None
    if path.suffix.lower() in {'.mp3', '.wav'}:
        if audio.tags is None:
            audio.add_tags()
        audio.tags.delall('APIC')
        if raw:
            audio.tags.add(APIC(encoding=3, mime='image/jpeg', type=3, desc='Cover', data=raw))
    elif path.suffix.lower() == '.flac':
        audio.clear_pictures()
        if raw:
            pic = Picture(); pic.type = 3; pic.mime = 'image/jpeg'; pic.data = raw
            with Image.open(BytesIO(raw)) as image:
                pic.width, pic.height = image.size
            audio.add_picture(pic)
    elif path.suffix.lower() == '.m4a':
        if audio.tags is None:
            audio.add_tags()
        audio.tags.pop('covr', None)
        if raw:
            audio.tags['covr'] = [MP4Cover(raw, imageformat=MP4Cover.FORMAT_JPEG)]
    else:  # Vorbis and Opus use the FLAC picture block convention.
        for key in ['metadata_block_picture', 'coverart', 'coverartmime']:
            audio.pop(key, None)
        if raw:
            pic = Picture(); pic.type = 3; pic.mime = 'image/jpeg'; pic.data = raw
            with Image.open(BytesIO(raw)) as image:
                pic.width, pic.height = image.size
            audio['metadata_block_picture'] = [base64.b64encode(pic.write()).decode('ascii')]
    audio.save()
