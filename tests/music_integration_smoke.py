"""Full-checkout synthetic parser, renderer and default-output regression smoke test.

Run on either baseline or experimental checkout; all fixture bytes are synthetic.
"""
import argparse
import json
import struct
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS


def main():
    p = argparse.ArgumentParser()
    p.add_argument('checkout', type=Path)
    p.add_argument('--experimental', action='store_true')
    args = p.parse_args()
    sys.path.insert(0, str(args.checkout.resolve()))
    from wwiser.parser import wparser
    from wwiser.generator.wtxtp_cache import TxtpCache
    from wwiser.generator.txtp.hnode_misc import NodeConfig, NodeSound
    from wwiser.generator.txtp.wtxtp_tree import TxtpNode
    from wwiser.generator.txtp.wtxtp_printer import TxtpPrinter

    def chunk(tag, data):
        return struct.pack('<4sI', tag, len(data)) + data

    with tempfile.TemporaryDirectory() as tmp:
        bank = Path(tmp) / 'synthetic.bnk'
        bank.write_bytes(chunk(b'BKHD', struct.pack('<IIIII', 134, 123, 0, 0, 0))
                         + chunk(b'HIRC', struct.pack('<I', 0)))
        parser = wparser.Parser()
        assert parser.parse_bank(str(bank)), 'synthetic bank failed to parse'
        parsed, = parser.get_banks()
        assert parsed.get_root().get_id() == 123
        assert parsed.get_root().get_version() == 134
        assert parsed.get_error_count() == 0

    cache = TxtpCache()
    cache.locator = NS(find_wem_path=lambda *a: '')
    root = TxtpNode(None, NodeConfig())
    playlist_config = NodeConfig()
    playlist_config.playlist_id = 9
    playlist_config.bank_id = 123
    fade = NS(time=0, offset=0, curve=4)
    rule = NS(src_ids=[-1], dst_ids=[-1], rsrc=NS(type=7, play=1, fade=fade),
              rdst=NS(type=0, play=1, fade=fade), rtrn=None, selectors={})
    playlist_config.rules = NS(get_rules=lambda: [rule])
    playlist = TxtpNode(root, playlist_config)
    playlist.single()
    root.append(playlist)
    config = NodeConfig()
    config.segment_id = 11
    config.bank_id = 123
    config.duration = 120
    config.entry = 10
    config.exit = 100
    segment = TxtpNode(playlist, config)
    segment.layer()
    playlist.append(segment)
    sound = NodeSound()
    sound.clip = True
    sound.fsd = 120
    sound.source = NS(tid=7, nsrc=parsed, extension='wem', extension_alt='wem',
                      version=134, plugin_id=None, plugin_external=False,
                      plugin_wmid=False, plugin_ignorable=False, internal=False,
                      localized=False)
    segment.append(TxtpNode(segment, NodeConfig(), sound=sound))
    if args.experimental:
        from wwiser.generator.txtp import wmusic_overlap as overlap
        data = overlap.capture(root)
        rules, segments = overlap.select(data, 9, [11])
        assert segments[0]['clips'][0]['bank'] == 123
        assert segments[0]['clips'][0]['media'] == 7
        media = {(123, 7): dict(path='7.wem', rate=1000, channels=2, samples=120)}
        prepared = overlap.prepare(segments[0], media)
        assert (prepared['t'], prepared['e'], prepared['x']) == (120, 10, 100)
        assert overlap.schedule([prepared], rules, True)
    txtp = NS(txtpcache=cache, external_path=None, selected=None)
    printer = TxtpPrinter(txtp, root)
    printer.prepare()
    assert printer.has_sounds()
    text = printer.generate()
    assert '7.wem' in text
    print(json.dumps(text, ensure_ascii=True))


if __name__ == '__main__':
    main()
