"""Overlap files listed in !tags.m3u with the regular ones."""
import os
import tempfile
import unittest
from unittest.mock import MagicMock

from wwiser.generator import wtags


class TagNameTests(unittest.TestCase):
    def test_full_name_of_a_written_txtp(self):
        tags = wtags.Tags([])
        tags.add_tag_names('bank-00001.txtp', 'Music_Play (State=A)')
        self.assertEqual(tags.get_tag_name('bank-00001.txtp'), 'Music_Play (State=A)')
        # Without shorter names the file name is the full name.
        self.assertEqual(tags.get_tag_name('Music_Play (State=B).txtp'), 'Music_Play (State=B)')

    def test_overlap_entries_are_written(self):
        with tempfile.TemporaryDirectory() as root:
            locator = MagicMock()
            locator.get_txtp_rootpath.return_value = root
            tags = wtags.Tags([], locator=locator)
            tags.set_make_event(True)
            tags.add_tag_names('bank-00001.txtp', 'Music_Play')
            tags.add_tag_names('bank-00001.overlap-candidate.txtp', 'Music_Play [overlap]')
            tags.make()
            with open(os.path.join(root, '!tags.m3u'), encoding='utf-8') as f:
                text = f.read()
            self.assertIn('# %TITLE    Music_Play [overlap]\nbank-00001.overlap-candidate.txtp\n', text)
            self.assertIn('# %TITLE    Music_Play\nbank-00001.txtp\n', text)


if __name__ == '__main__':
    unittest.main()
