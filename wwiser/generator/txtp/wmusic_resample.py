"""Opt-in local resampled copies of audible media of another sample rate.

vgmstream does not resample: a joined or layered TXTP entry of another rate
is played sample for sample at the output rate (faster and higher). When
the caller supplies an ffmpeg executable, audible media whose rate differs
from the highest audible rate in an arrangement is decoded with the
selected vgmstream CLI and resampled into a local WAV copy beside the
recipes. Nothing is written unless resampling was requested; existing files
that this module did not write are never replaced.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from . import wmusic_overlap as overlap, wmusic_output as output

FOLDER = 'overlap-resampled'
SCHEMA = 1
# High-quality swresample settings available in every ffmpeg build. Its
# output keeps the source timeline (no added delay) and length.
FILTER = 'aresample=%d:filter_size=64:phase_shift=10:cutoff=0.97'


def plan(segments, media):
    """Target rate and the audible media keys to resample (highest rate wins)."""
    clips = [c for s in segments for c in overlap.segment_clips(s)]
    audible = {overlap.media_key(c) for c in clips if not c.get('silent')}
    rates = {media[k]['rate'] for k in audible}
    if len(rates) < 2 or len({media[k]['channels'] for k in audible}) != 1:
        return None, []
    target = max(rates)
    return target, sorted((k for k in audible if media[k]['rate'] != target), key=str)


class Resampler:
    def __init__(self, ffmpeg, decoder):
        self.ffmpeg = Path(ffmpeg).resolve()
        if not self.ffmpeg.is_file():
            raise ValueError('select a local ffmpeg executable for resampling')
        self.decoder = Path(decoder).resolve()
        self.done = {}

    def apply(self, segments, media, out_dir):
        """Return media with resampled copies and (source, copy) notes."""
        target, keys = plan(segments, media)
        out, notes = dict(media), []
        for k in keys:
            out[k] = self.copy(media[k], target, Path(out_dir))
            notes.append((media[k], out[k]))
        return out, notes

    def copy(self, m, target, out_dir):
        if m['rate'] <= 0 or m['samples'] <= 0 or not 0 < target <= 384000:
            raise ValueError('invalid media metadata for resampling')
        src = Path(m['path']).resolve()
        folder = out_dir / FOLDER
        name = output.safe_stem(src.name) + '.%d.wav' % target
        wav, meta = folder / name, folder / (name + '.json')
        st = src.stat()
        key = dict(schema=SCHEMA, source=str(src), size=st.st_size, mtime_ns=st.st_mtime_ns,
                   source_rate=m['rate'], source_samples=m['samples'], channels=m['channels'],
                   rate=target, filter=FILTER % target)
        cache = (str(wav), json.dumps(key, sort_keys=True))
        if cache in self.done:
            return self.done[cache]
        expected = round(m['samples'] * target / m['rate'])
        if meta.exists() or wav.exists():
            try:
                old = json.loads(meta.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                old = None
            if not isinstance(old, dict) or old.get('schema') != SCHEMA or old.get('source') != key['source']:
                raise ValueError('%s/%s was not written for this media; move it' % (FOLDER, name))
            if old == key and wav.is_file():
                info = self.check(wav, m, target, expected)
                self.done[cache] = info
                return info
        folder.mkdir(exist_ok=True)
        # Intermediate files live in a new private directory created here,
        # so cleanup can never touch a file this run did not create.
        work = Path(tempfile.mkdtemp(prefix='.resample-', dir=folder))
        decoded = work / 'decoded.wav'
        part = work / 'part.wav'
        try:
            self.run([str(self.decoder), '-i', '-o', str(decoded), str(src)])
            got = overlap.probe(self.decoder, decoded)
            if (got['rate'], got['channels'], got['samples']) != (m['rate'], m['channels'], m['samples']):
                raise ValueError('decoded media differs from its probe')
            self.run([str(self.ffmpeg), '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
                      '-i', str(decoded), '-af', FILTER % target, '-c:a', 'pcm_s16le', str(part)])
            self.check(part, m, target, expected)
            os.replace(part, wav)
            meta.write_text(json.dumps(key, sort_keys=True, indent=1) + '\n', encoding='utf-8')
        finally:
            shutil.rmtree(work, ignore_errors=True)
        info = self.check(wav, m, target, expected)
        self.done[cache] = info
        return info

    def check(self, path, m, target, expected):
        info = overlap.probe(self.decoder, path)
        if (info['rate'], info['channels']) != (target, m['channels']) or abs(info['samples'] - expected) > 1:
            raise ValueError('resampled copy has unexpected format or length')
        return dict(info, resampled_from=m['rate'])

    @staticmethod
    def run(cmd):
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=600)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError('resampling failed: %s' % exc) from None
