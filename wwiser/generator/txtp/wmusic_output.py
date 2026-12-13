"""Independent, bounded filenames and reports for experimental recipes."""
import hashlib
import json
import os
import re
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    allow_nan=False).encode('utf-8')).hexdigest()[:16]


def safe_stem(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .') or 'music'
    if name.split('.')[0].upper() in {'CON','PRN','AUX','NUL', *('COM%d'%i for i in range(1,10)), *('LPT%d'%i for i in range(1,10))}:
        name = '_' + name
    return name


def sidecar(legacy, suffix, windows=None):
    """Preserve conventional names unless shortening is needed. Reserve suffix."""
    legacy = Path(legacy)
    windows = os.name == 'nt' if windows is None else windows
    stem = safe_stem(legacy.stem)
    marker = '~' + digest(legacy.name)
    def fits(name):
        return len(name.encode('utf-8')) <= 240 and (not windows or
            len(str(legacy.parent.resolve() / name).encode('utf-16-le'))//2 <= 240)
    if fits(stem + suffix):
        return legacy.with_name(stem + suffix)
    while stem and not fits(stem + marker + suffix):
        stem = stem[:-1]
    if not fits(stem + marker + suffix):
        raise ValueError('overlap output path too long; select a shorter TXTP directory')
    return legacy.with_name(stem + marker + suffix)


# Derived from the legacy rendering of the same tree, not part of its identity.
# Recorded from the legacy writer, not authored: excluded from duplicate names.
DERIVED_KEYS = ('legacy_single_sound', 'master_gain_db')


def manifest_digest(manifest):
    return digest({k: v for k, v in manifest.items() if k not in DERIVED_KEYS})


def duplicate_base(directory, name, manifest):
    """Distinct authored trees must not share the legacy audio-only hash."""
    return Path(directory) / (safe_stem(name) + '~' + manifest_digest(manifest) + '.txtp')


def existing_recipes(legacy):
    legacy = Path(legacy)
    marker = '~' + digest(legacy.name) + '.overlap'
    prefix = safe_stem(legacy.stem) + '.overlap'
    if not legacy.parent.is_dir():
        return []
    return sorted(p.name for p in legacy.parent.iterdir() if p.suffix == '.txtp'
                  and (p.name.startswith(prefix) or marker in p.name))


def report(path, value):
    """Write only tool-owned JSON reports; keep incomplete writes out of sight."""
    import tempfile
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     prefix='.overlap-', suffix='.tmp', delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(value, f, indent=2, allow_nan=False)
        except BaseException:
            f.close(); tmp.unlink(); raise
    try:
        os.replace(tmp, path)
    finally:
        if tmp.exists(): tmp.unlink()
