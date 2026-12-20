"""Completed-download intake; no slskd credentials or background watcher."""
import hashlib
import os
from pathlib import Path
import stat
import uuid


def location(root, relative):
    if not isinstance(relative, str) or '\\' in relative:
        raise ValueError('Invalid download path.')
    parts = Path(relative).parts
    if Path(relative).is_absolute() or any(p in {'.', '..'} for p in parts):
        raise ValueError('Invalid download path.')
    target = root
    for part in parts:
        target = target / part
        if target.is_symlink():
            raise ValueError('Symbolic links are not supported in downloads.')
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError('Download is outside the completed-downloads folder.')
    return target


def fingerprint(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode):
        raise ValueError('Only regular download files can be added.')
    return dict(device=s.st_dev, inode=s.st_ino, size=s.st_size, modified=s.st_mtime_ns)


def listing(root, relative, extensions):
    folder = location(root, relative)
    if not folder.is_dir():
        raise ValueError('Download folder is unavailable.')
    entries = []
    for p in folder.iterdir():
        if p.name.startswith('.') or p.is_symlink():
            continue
        if p.is_dir() or (p.is_file() and p.suffix.lower() in extensions):
            entries.append(dict(name=p.name, path=p.relative_to(root).as_posix(),
                                folder=p.is_dir(), size=None if p.is_dir() else p.stat().st_size))
        if len(entries) > 2000:
            raise ValueError('This folder has too many entries; split it into smaller folders.')
    return sorted(entries, key=lambda e: (not e['folder'], e['name'].casefold()))


def manifest(root, relative, extensions):
    if not relative:
        raise ValueError('Choose an album folder or an individual file.')
    selected = location(root, relative)
    found = []
    visited = 0
    total = 0
    candidates = [selected]
    while candidates:
        p = candidates.pop()
        visited += 1
        if visited > 10000:
            raise ValueError('Folder contains too many entries.')
        if p.is_symlink():
            raise ValueError('Symbolic links are not supported in downloads.')
        if p.is_dir():
            candidates.extend(c for c in p.iterdir() if not c.name.startswith('.'))
        elif p.suffix.lower() in extensions:
            snapshot = fingerprint(p)
            if not 0 < snapshot['size'] <= 2 * 1024**3:
                raise ValueError('Each download file must be nonempty and at most 2 GB.')
            total += snapshot['size']
            found.append(dict(path=p.relative_to(root).as_posix(), snapshot=snapshot))
            if len(found) > 500 or total > 2 * 1024**3:
                raise ValueError('Choose at most 500 files and 2 GB per batch.')
    if not found:
        raise ValueError('No supported audio files or ZIP archives found.')
    return sorted(found, key=lambda item: item['path'])


def stage(root, folder, files):
    uploads = folder / 'uploads'
    uploads.mkdir(parents=True, exist_ok=True)
    for item in files:
        source = location(root, item['path'])
        if fingerprint(source) != item['snapshot']:
            raise ValueError('A download changed. Discard this batch and add it again.')
        destination = uploads / (uuid.uuid4().hex + '-' + source.name)
        # O_NOFOLLOW also rejects a final-component symlink swapped after validation.
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as src, destination.open('xb') as dst:
            checksum = hashlib.sha256()
            while block := src.read(1024 * 1024):
                checksum.update(block)
                dst.write(block)
        with destination.open('rb') as stream:
            copied = hashlib.file_digest(stream, 'sha256').hexdigest()
        if fingerprint(source) != item['snapshot'] or copied != checksum.hexdigest():
            raise ValueError('A download changed during copying; its original was retained.')
        item['sha256'] = copied


def cleanup(root, files):
    if root is None:
        return [item['path'] for item in files]
    retained = []
    for item in files:
        try:
            source = location(root, item['path'])
            if not source.exists():
                continue
            if fingerprint(source) != item['snapshot'] or not item.get('sha256'):
                raise ValueError('Download changed')
            fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as stream:
                checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
            if checksum != item['sha256'] or fingerprint(source) != item['snapshot']:
                raise ValueError('Download changed')
            source.unlink()
            parent = source.parent
            while parent != root:
                try:
                    parent.rmdir()
                except OSError:
                    break  # Other tracks, artwork and unrelated files stay.
                parent = parent.parent
        except (OSError, ValueError):
            retained.append(item['path'])
    return retained
