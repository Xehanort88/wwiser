"""Every GUI option is remembered in wwiser.ini."""
import os
import tempfile
import unittest
from unittest.mock import MagicMock

try:
    from wwiser import wgui
except ImportError:  # no tkinter
    wgui = None
from wwiser.tools import wconfigini


class Var(object):
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class Combo(Var):
    def __init__(self, value, values):
        Var.__init__(self, value)
        self.values = values

    def cget(self, key):
        return self.values


class Cfg(object):
    def __init__(self, **values):
        self.values = dict(values)
        self.updates = 0

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value

    def update(self):
        self.updates += 1


def gui(cfg, fields):
    g = MagicMock()
    g.OVERLAP_PATHS = wgui.Gui.OVERLAP_PATHS
    g.SETTINGS_SKIPPED = wgui.Gui.SETTINGS_SKIPPED
    g.cfg = cfg
    g._fields = fields
    g._get_item = lambda name: g._fields[name].get()
    for name in ('_setting_fields', '_restore_settings', '_remember_settings'):
        setattr(g, name, getattr(wgui.Gui, name).__get__(g))
    return g


def fields(**over):
    f = dict(txtp_volume=Var('*'), txtp_outdir=Var('txtp/'), txtp_filter=Var(''),
             txtp_dupes=Var(False), log=Var(False), music_overlap_auto=Var(False),
             bank_repeat=Combo('', ['', 'skip', 'use']), txtp_lang=Combo('', ['', 'English(US)']),
             overlap_decoder=Var(''))
    f.update(over)
    return f


@unittest.skipIf(wgui is None, 'tkinter unavailable')
class SettingsTests(unittest.TestCase):
    def test_round_trip(self):
        cfg = Cfg()
        f = fields(txtp_volume=Var('0dB'), txtp_filter=Var('Wwise_ProEar* -Sfx%'), txtp_dupes=Var(True),
                   music_overlap_auto=Var(True), bank_repeat=Combo('skip', ['', 'skip', 'use']))
        gui(cfg, f)._remember_settings()
        self.assertEqual(cfg.updates, 1)
        self.assertEqual(cfg.get('txtp_volume'), '0dB')
        self.assertEqual(cfg.get('txtp_dupes'), 'true')
        self.assertEqual(cfg.get('log'), 'false')
        # the language and the overlap paths are not part of these settings
        self.assertIsNone(cfg.get('txtp_lang'))
        self.assertIsNone(cfg.get('overlap_decoder'))

        g = gui(cfg, fields())
        g._restore_settings()
        got = {k: v.get() for k, v in g._fields.items()}
        self.assertEqual(got['txtp_volume'], '0dB')
        self.assertEqual(got['txtp_filter'], 'Wwise_ProEar* -Sfx%')
        self.assertIs(got['txtp_dupes'], True)
        self.assertIs(got['music_overlap_auto'], True)
        self.assertIs(got['log'], False)
        self.assertEqual(got['bank_repeat'], 'skip')
        self.assertEqual(got['txtp_outdir'], 'txtp/')
        g._change_log.assert_not_called()

    def test_defaults_kept_without_saved_values(self):
        g = gui(Cfg(), fields())
        g._restore_settings()
        self.assertEqual(g._fields['txtp_volume'].get(), '*')
        self.assertEqual(g._fields['txtp_outdir'].get(), 'txtp/')

    def test_unknown_choice_and_saved_log(self):
        g = gui(Cfg(bank_repeat='gone', log='true'), fields())
        g._restore_settings()
        self.assertEqual(g._fields['bank_repeat'].get(), '')
        self.assertIs(g._fields['log'].get(), True)
        g._change_log.assert_called_once_with()


class ConfigIniTests(unittest.TestCase):
    def test_percent_values_survive_the_file(self):
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                cfg = wconfigini.ConfigIni()
                cfg.set('txtp_filter', '100% music')
                cfg.set('txtp_volume', '0dB')
                cfg.update()
                again = wconfigini.ConfigIni()
                self.assertEqual(again.get('txtp_filter'), '100% music')
                self.assertEqual(again.get('txtp_volume'), '0dB')
            finally:
                os.chdir(old)
