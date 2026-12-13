import unittest
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_output as o
from test_music_overlap import seg, rule


class MasterVolumeTests(unittest.TestCase):
    # The regular TXTP's master volume (auto by default) applies to overlap files too.
    def windows(self, **kw):
        return w.schedule([seg(**kw)], [rule()], True)

    def test_master_volume_adds_to_each_line(self):
        plain = w.txtp(self.windows(), 'out.txtp', True)
        self.assertNotIn('#v', plain)
        boosted = w.txtp(self.windows(), 'out.txtp', True, 3.0)
        self.assertGreater(boosted.count('#v 3dB'), 0)
        self.assertEqual(boosted.replace(' #v 3dB', ''), plain)

    def test_master_volume_combines_with_track_gain(self):
        text = w.txtp(self.windows(gain_db=-4), 'out.txtp', True, 1.0)
        self.assertIn('#v -3dB', text)
        self.assertNotIn('#v -4dB', text)
        self.assertNotIn('#v 1dB', text)

    def test_cancelled_gain_writes_no_volume(self):
        text = w.txtp(self.windows(gain_db=-2), 'out.txtp', True, 2.0)
        self.assertNotIn('#v', text)

    def test_bad_master_volume(self):
        for db in (float('nan'), float('inf'), 500.0):
            with self.assertRaises(ValueError):
                w.txtp(self.windows(), 'out.txtp', True, db)

    def test_master_volume_does_not_rename_duplicates(self):
        manifest = {'schema': 2, 'tree': {'id': 1}}
        self.assertEqual(o.manifest_digest(manifest), o.manifest_digest(dict(manifest, master_gain_db=4.0)))


if __name__ == '__main__':
    unittest.main()
