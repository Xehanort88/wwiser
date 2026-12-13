"""Music overlap path fields keep their own folders (wwiser.ini)."""
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

try:
    from wwiser import wgui
except ImportError:  # no tkinter
    wgui = None


class Field(object):
    def __init__(self, value=''):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class Cfg(object):
    def __init__(self, **values):
        self.values = dict(values)
        self.updates = 0

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        if '%' in value:
            raise ValueError('invalid interpolation syntax')
        self.values[key] = value

    def update(self):
        self.updates += 1


def gui(cfg, **values):
    g = MagicMock()
    g.OVERLAP_PATHS = wgui.Gui.OVERLAP_PATHS
    g.cfg = cfg
    g._fields = {f: Field(values.get(f, '')) for f in wgui.Gui.OVERLAP_PATHS}
    g._get_item = lambda name: g._fields[name].get()
    for name in ('_overlap_initialdir', '_restore_overlap_paths', '_remember_overlap_paths'):
        setattr(g, name, getattr(wgui.Gui, name).__get__(g))
    return g


@unittest.skipIf(wgui is None, 'tkinter unavailable')
class OverlapPathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.music = os.path.join(root, 'music')
        self.tools = os.path.join(root, 'tools')
        os.mkdir(self.music); os.mkdir(self.tools)
        self.cli = os.path.join(self.tools, 'vgmstream-cli.exe')
        open(self.cli, 'w').close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_field_opens_in_its_own_folder(self):
        g = gui(Cfg(), overlap_media_dir=self.music, overlap_decoder=self.cli)
        self.assertEqual(g._overlap_initialdir('overlap_media_dir'), self.music)
        self.assertEqual(g._overlap_initialdir('overlap_decoder'), self.tools)
        self.assertIsNone(g._overlap_initialdir('overlap_resampler'))

    def test_empty_field_uses_its_remembered_path(self):
        g = gui(Cfg(overlap_decoder=self.cli))
        self.assertEqual(g._overlap_initialdir('overlap_decoder'), self.tools)
        self.assertIsNone(g._overlap_initialdir('overlap_media_dir'))

    def test_paths_are_remembered_and_restored(self):
        cfg = Cfg()
        gui(cfg, overlap_media_dir=self.music, overlap_decoder=self.cli)._remember_overlap_paths()
        self.assertEqual((cfg.get('overlap_media_dir'), cfg.get('overlap_decoder')), (self.music, self.cli))
        self.assertEqual(cfg.updates, 1)
        g = gui(cfg)
        g._restore_overlap_paths()
        self.assertEqual(g._get_item('overlap_media_dir'), self.music)
        self.assertEqual(g._get_item('overlap_decoder'), self.cli)
        self.assertEqual(g._get_item('overlap_resampler'), '')

    def test_missing_or_unstorable_paths(self):
        g = gui(Cfg(overlap_media_dir=os.path.join(self.music, 'gone')))
        g._restore_overlap_paths()
        self.assertEqual(g._get_item('overlap_media_dir'), '')
        cfg = Cfg()
        gui(cfg, overlap_media_dir=self.music + '%x', overlap_decoder=self.cli)._remember_overlap_paths()
        self.assertIsNone(cfg.get('overlap_media_dir'))
        self.assertEqual(cfg.get('overlap_decoder'), self.cli)

    def test_browse_passes_the_folder_and_remembers(self):
        cfg = Cfg()
        g = gui(cfg, overlap_decoder=self.cli)
        g.root = None
        chosen = os.path.join(self.tools, 'other-cli.exe')
        with patch.object(wgui.filedialog, 'askopenfilename', return_value=chosen) as ask:
            wgui.Gui._browse_overlap(g, 'overlap_decoder', False)
        self.assertEqual(ask.call_args.kwargs['initialdir'], self.tools)
        self.assertEqual(cfg.get('overlap_decoder'), chosen)


if __name__ == '__main__':
    unittest.main()
