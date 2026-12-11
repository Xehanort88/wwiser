"""Explicit local copy of a structurally validated wrapped modern Wwise bank."""
import argparse
import shutil
import struct
from pathlib import Path

SCAN_LIMIT = 4096
CHUNKS = {b'BKHD', b'HIRC', b'DATA', b'FXPR', b'ENVS', b'STID', b'STMG',
          b'DIDX', b'PLAT', b'INIT'}


def _valid_chain(stream, start, size, endian):
    pos = start
    seen = set()
    while pos < size:
        stream.seek(pos)
        header = stream.read(8)
        if len(header) != 8:
            return False
        tag, length = struct.unpack(endian + '4sI', header)
        if tag not in CHUNKS or length > size-pos-8 or (tag == b'BKHD' and pos != start):
            return False
        if pos == start:
            if tag != b'BKHD' or length < 8 or length > 4096:
                return False
            version, = struct.unpack(endian + 'I', stream.read(4))
            if not 34 <= version <= 1000:
                return False
        if tag == b'HIRC' and length < 4:
            return False
        if tag == b'DIDX' and length % 12:
            return False
        seen.add(tag)
        pos += 8 + length
    return pos == size and b'HIRC' in seen


def payload_offset(stream):
    """Require a unique complete supported chunk chain within the bounded scan."""
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(0)
    prefix = stream.read(SCAN_LIMIT+4)
    if prefix.startswith((b'BKHD', b'AKBK')):
        raise ValueError('already a raw Wwise bank; no unwrap needed')
    candidates = []
    pos = prefix.find(b'BKHD', 1)
    while 0 < pos <= SCAN_LIMIT:
        for endian in ('<', '>'):
            if _valid_chain(stream, pos, size, endian):
                candidates.append(pos)
        pos = prefix.find(b'BKHD', pos+1)
    if len(candidates) != 1:
        raise ValueError('no unique complete supported Wwise bank payload found')
    return candidates[0]


def unwrap(source, destination):
    """Never rewrite input or overwrite any existing destination."""
    source, destination = Path(source), Path(destination)
    with source.open('rb') as infile:
        offset = payload_offset(infile)
        infile.seek(offset)
        with destination.open('xb') as outfile:
            try:
                shutil.copyfileobj(infile, outfile)
            except BaseException:
                outfile.close()
                destination.unlink()
                raise
    return offset


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        offset = unwrap(args.source, args.destination)
    except (OSError, ValueError) as exc:
        parser.exit(2, str(exc)+'\n')
    print('Copied validated bank payload at offset %d to %s' % (offset, args.destination))


if __name__ == '__main__':
    main()
