"""GUI window for the manual music overlap auditions (experimental).

The window only collects values and runs the existing command-line tools
(wmusic_overlap and wmusic_nextbeat) with an argument list, so their own
validation, refusals and exclusive-create output rules still apply. The
argument builders below do not need Tk and are unit tested.
"""
import contextlib
import io
import json
import logging
import shlex
import threading
from pathlib import Path

FADE_MODELS = ('', 'split', 'end', 'start')
CURVE_MODELS = ('interpolation', 'legacy')
NEXTBEAT_FADE_MODELS = ('end', 'start')
CLOCKS = ('entry-bpm', 'entry-quarter')
BEAT_PHASES = ('', 'restart', 'continuous')
REPEAT_FADE_MODELS = ('', 'end', 'start')
OVERLAP_MODELS = ('', 'tails', 'live', 'running')
NEXTBEAT_SUFFIX = '-nextbeat-candidate.txtp'
MANIFEST_SUFFIX = '.txtp.overlap.json'


def _text(values, key):
    return str(values.get(key) or '').strip()


def _int(values, key, label, required=True, minimum=None):
    text = _text(values, key)
    if not text:
        if required:
            raise ValueError('%s is required' % label)
        return None
    try:
        number = int(text)
    except ValueError:
        raise ValueError('%s must be a whole number' % label) from None
    if minimum is not None and number < minimum:
        raise ValueError('%s must be at least %d' % (label, minimum))
    return number


def _path(values, key, label, required=True):
    text = _text(values, key)
    if not text and required:
        raise ValueError('%s is required' % label)
    return text


def _ids(text, label):
    parts = text.replace(',', ' ').split()
    if not parts:
        raise ValueError('%s: enter one or more IDs' % label)
    try:
        return [str(int(p)) for p in parts]
    except ValueError:
        raise ValueError('%s: IDs must be whole numbers' % label) from None


def with_suffix(output, suffix):
    """Make the output name end with the suffix the tool requires."""
    path = Path(output)
    name = path.name
    if name.endswith(suffix):
        return str(path)
    if name.lower().endswith('.txtp'):
        name = name[:-5]
    return str(path.with_name(name + suffix))


def overlap_suffix(values):
    if values.get('bridge_order'):
        return '-bridge-candidate.txtp'
    if _text(values, 'fade_model'):
        return '-fade-candidate.txtp'
    return '.txtp'


def default_output(manifest, suffix):
    """Suggested output beside the manifest, never the legacy TXTP itself."""
    path = Path(manifest)
    name = path.name
    if name.endswith(MANIFEST_SUFFIX):
        name = name[:-len(MANIFEST_SUFFIX)]
    else:
        name = path.stem
    return str(path.with_name(name + '.audition' + suffix))


def shared_args(values):
    args = ['--media-dir', _path(values, 'media_dir', 'Extracted music folder'),
            '--cli', _path(values, 'cli', 'vgmstream CLI')]
    media_map = _path(values, 'media_map', 'Media ID map', required=False)
    if media_map:
        args += ['--media-map', media_map]
    return args


def overlap_args(values):
    """Argument list for wmusic_overlap.main from GUI values."""
    args = [_path(values, 'manifest', 'Manifest (.txtp.overlap.json)')]
    playlist = _int(values, 'playlist', 'Playlist ID', required=False)
    if playlist is not None:
        args += ['--playlist', str(playlist)]
    if values.get('mode') == 'body':
        body = _text(values, 'body') or 'loop'
        if body != 'loop':
            body = str(_int(values, 'body', 'Body cycles', minimum=1))
        args += ['--playlist-body', body]
    else:
        args += ['--segments'] + _ids(_text(values, 'segments'), 'Segments')
        if values.get('loop'):
            args.append('--loop')
            loop_from = _int(values, 'loop_from', 'Loop from', required=False, minimum=1)
            if loop_from is not None:
                args += ['--loop-from', str(loop_from)]
    fade = _text(values, 'fade_model')
    if fade:
        if fade not in FADE_MODELS:
            raise ValueError('unknown fade offset model')
        args += ['--fade-offset-model', fade]
        curve = _text(values, 'curve_model') or CURVE_MODELS[0]
        if curve not in CURVE_MODELS:
            raise ValueError('unknown fade curve model')
        args += ['--fade-curve-model', curve]
    if values.get('bridge_order'):
        if fade:
            raise ValueError('choose either a fade offset model or the zero-fade bridge order')
        args += ['--bridge-rule-order', 'last-serialized']
    records = _path(values, 'bridge_records', 'Bridge records', required=False)
    if records:
        args += ['--bridge-records', records]
    output = _path(values, 'output', 'Output .txtp')
    args += shared_args(values) + ['--output', with_suffix(output, overlap_suffix(values))]
    return args


def nextbeat_args(values, inspect=False):
    """Argument list for wmusic_nextbeat.main; inspect writes no file."""
    args = [_path(values, 'bank', 'Bank (.bnk)'),
            '--switch', str(_int(values, 'switch', 'Switch container ID')),
            '--rule-index', str(_int(values, 'rule_index', 'Switch rule index', minimum=0)),
            '--source-item', str(_int(values, 'source_item', 'Source playlist item ID')),
            '--request-frame', str(_int(values, 'request_frame', 'Request frame', minimum=0)),
            '--ready-delay-frames', str(_int(values, 'ready_delay', 'Ready delay frames', minimum=0)),
            '--clock', _text(values, 'clock') or CLOCKS[0],
            '--fade-offset-model', _text(values, 'fade_model') or NEXTBEAT_FADE_MODELS[0]]
    repeat = (_int(values, 'repeat_rule', 'Repeat rule index', required=False, minimum=0),
              _text(values, 'beat_phase'), _text(values, 'repeat_fade_model'),
              _text(values, 'overlap_model'))
    if any(v not in (None, '') for v in repeat):
        if any(v in (None, '') for v in repeat):
            raise ValueError('repeat: set the rule index, beat phase, repeat fade offset '
                             'and overlap model together (or leave all empty)')
        args += ['--repeat-rule-index', str(repeat[0]), '--beat-phase', repeat[1],
                 '--repeat-fade-offset-model', repeat[2], '--overlap-model', repeat[3]]
    args += shared_args(values)
    if not inspect:
        output = _path(values, 'output', 'Output .txtp')
        args += ['--output', with_suffix(output, NEXTBEAT_SUFFIX)]
    return args


def command_line(module, args):
    return 'python -m %s %s' % (module, ' '.join(shlex.quote(a) for a in args))


def run_tool(main, args):
    """Run a tool's main(argv); return (exit code, captured text)."""
    out = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            main(args)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        except Exception as exc:  # never take the GUI down
            out.write('Unexpected error: %s\n' % exc)
            code = 1
    return code, out.getvalue()


def describe_manifest(path):
    """Playlists and their segment IDs in tree order, for the form."""
    manifest = json.loads(Path(path).read_text(encoding='utf-8'))
    found = []

    def walk(node, current):
        if node.get('playlist') is not None:
            current = [node['playlist'], []]
            found.append(current)
        if node.get('segment') is not None and current and node['segment'] not in current[1]:
            current[1].append(node['segment'])
        for child in node.get('children', []):
            walk(child, current)
    walk(manifest['tree'], None)
    return [(pid, ids) for pid, ids in found]


TOOLS = {
    'overlap': 'wwiser.generator.txtp.wmusic_overlap',
    'nextbeat': 'wwiser.generator.txtp.wmusic_nextbeat',
}


def _tool_main(kind):
    if kind == 'overlap':
        from .generator.txtp import wmusic_overlap as module
    else:
        from .generator.txtp import wmusic_nextbeat as module
    return module.main


class MusicAuditions(object):
    """Toplevel window; `shared` returns the main window's overlap fields."""

    def __init__(self, root, style, shared):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.style = style
        self.shared = shared
        self.fields = {}
        self.worker = None
        self.result = None

        win = tk.Toplevel(root)
        win.title('Music overlap: manual auditions (experimental)')
        self.win = win

        top = ttk.Frame(win)
        top.pack(side=tk.TOP, fill=tk.X, padx=8, pady=6)
        ttk.Label(top, style='Info.TLabel', text=(
            'Explicit listening hypotheses, not confirmed game behaviour. Output files are '
            'new candidates beside the normal TXTP; existing files are never replaced.')
        ).pack(side=tk.TOP, anchor=tk.W)

        media = ttk.Labelframe(win, text='Media (from the main window)')
        media.pack(side=tk.TOP, fill=tk.X, padx=8, pady=4)
        for row, (key, label, folder) in enumerate((
                ('media_dir', 'Extracted music folder:', True),
                ('cli', 'vgmstream CLI:', False),
                ('media_map', 'Media ID map (optional):', False))):
            self._entry(media, row, key, label, browse='dir' if folder else 'open', width=60)
        values = shared()
        for key in ('media_dir', 'cli', 'media_map'):
            self.fields[key].set(values.get(key) or '')

        book = ttk.Notebook(win)
        book.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=4)
        self._playlist_tab(book)
        self._nextbeat_tab(book)

        bottom = ttk.Frame(win)
        bottom.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=4)
        ttk.Label(bottom, text='Result').pack(side=tk.TOP, anchor=tk.W)
        from tkinter import scrolledtext
        self.text = scrolledtext.ScrolledText(bottom, width=100, height=12,
                                              **getattr(style, 'theme_scrolledtext', {}))
        self.text.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

    # ---- layout helpers -------------------------------------------------

    def _var(self, key, kind='str', value=None):
        tk = self.tk
        var = tk.BooleanVar() if kind == 'bool' else tk.StringVar()
        if value is not None:
            var.set(value)
        self.fields[key] = var
        return var

    def _entry(self, frame, row, key, label, info=None, browse=None, width=40, save_ext=None):
        ttk, tk = self.ttk, self.tk
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky=tk.E, padx=2, pady=1)
        ttk.Entry(frame, textvariable=self._var(key), width=width).grid(
            row=row, column=1, sticky=tk.W, padx=2, pady=1)
        if browse:
            ttk.Button(frame, text='Browse...', command=lambda: self._browse(key, browse, save_ext)
                       ).grid(row=row, column=2, sticky=tk.W, padx=2)
        if info:
            ttk.Label(frame, text=info, style='Info.TLabel').grid(
                row=row, column=3, sticky=tk.W, padx=2)

    def _combo(self, frame, row, key, label, values, info=None):
        ttk, tk = self.ttk, self.tk
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky=tk.E, padx=2, pady=1)
        var = self._var(key, value=values[0])
        ttk.Combobox(frame, textvariable=var, values=values, state='readonly', width=16).grid(
            row=row, column=1, sticky=tk.W, padx=2, pady=1)
        if info:
            ttk.Label(frame, text=info, style='Info.TLabel').grid(
                row=row, column=3, sticky=tk.W, padx=2)

    def _browse(self, key, kind, save_ext):
        from tkinter import filedialog
        if kind == 'dir':
            path = filedialog.askdirectory(parent=self.win)
        elif kind == 'save':
            path = filedialog.asksaveasfilename(parent=self.win, defaultextension='.txtp',
                                                filetypes=(('TXTP', '*.txtp'),), confirmoverwrite=False)
        else:
            types = save_ext or (('All files', '*.*'),)
            path = filedialog.askopenfilename(parent=self.win, filetypes=types)
        if path:
            self.fields[key].set(path)
            if key == 'manifest':
                self._manifest_chosen(path)

    # ---- tabs -----------------------------------------------------------

    def _playlist_tab(self, book):
        ttk, tk = self.ttk, self.tk
        tab = ttk.Frame(book)
        book.add(tab, text='Playlist audition')
        self._entry(tab, 0, 'manifest', 'Manifest:', browse='open', width=60,
                    save_ext=(('Overlap manifest', '*.overlap.json'), ('All files', '*.*')))
        self.manifest_info = ttk.Label(tab, style='Info.TLabel', text=(
            'Pick a .txtp.overlap.json written beside a TXTP by automatic generation.'))
        self.manifest_info.grid(row=1, column=1, columnspan=3, sticky=tk.W, padx=2)
        self._entry(tab, 2, 'playlist', 'Playlist ID:', width=16,
                    info='Required with explicit segments; optional for a playlist body')

        mode = self._var('mode', value='segments')
        frame = ttk.Frame(tab)
        frame.grid(row=3, column=0, columnspan=4, sticky=tk.W, pady=2)
        ttk.Radiobutton(frame, text='Explicit segments', variable=mode, value='segments').pack(side=tk.LEFT)
        ttk.Radiobutton(frame, text='Whole playlist body', variable=mode, value='body').pack(side=tk.LEFT, padx=10)

        self._entry(tab, 4, 'segments', 'Segments:', width=60,
                    info='Segment IDs in play order (spaces or commas)')
        ttk.Checkbutton(tab, text='Loop the sequence', variable=self._var('loop', 'bool')).grid(
            row=5, column=1, sticky=tk.W, padx=2)
        self._entry(tab, 6, 'loop_from', 'Loop from:', width=8,
                    info='1-based first repeating segment (with Loop)')
        self._entry(tab, 7, 'body', 'Playlist body:', width=8,
                    info="'loop' keeps intro + repeating body; a number N plays N body cycles then the rest")
        self.fields['body'].set('loop')

        self._combo(tab, 8, 'fade_model', 'Fade offsets:', FADE_MODELS,
                    info='Empty: no fades. split: documented (fade-out ends at offset, fade-in starts at '
                         'offset). end/start: older hypotheses')
        self._combo(tab, 9, 'curve_model', 'Fade curves:', CURVE_MODELS,
                    info='interpolation: engine curves (as automatic mode). legacy: older approximations')
        self._entry(tab, 10, 'bridge_records', 'Bridge records:', browse='open', width=60,
                    save_ext=(('Bridge registry', '!music-overlap-bridges.json'), ('All files', '*.*')),
                    info='!music-overlap-bridges.json from automatic generation (bridges)')
        ttk.Checkbutton(tab, variable=self._var('bridge_order', 'bool'),
                        text='Zero-fade bridge using the last serialized matching rule (unverified hypothesis)'
                        ).grid(row=11, column=1, columnspan=3, sticky=tk.W, padx=2)
        self._entry(tab, 12, 'output', 'Output:', browse='save', width=60,
                    info='The required candidate suffix is added automatically')

        buttons = ttk.Frame(tab)
        buttons.grid(row=13, column=0, columnspan=4, sticky=tk.W, pady=6)
        ttk.Button(buttons, text='Create audition', style='Main.TButton',
                   command=lambda: self._start('overlap', self._overlap_values)).pack(side=tk.LEFT)
        ttk.Button(buttons, text='Show command',
                   command=lambda: self._show_command('overlap', self._overlap_values)).pack(side=tk.LEFT, padx=6)

    def _nextbeat_tab(self, book):
        ttk, tk = self.ttk, self.tk
        tab = ttk.Frame(book)
        book.add(tab, text='NextBeat switch audition')
        self._entry(tab, 0, 'bank', 'Bank:', browse='open', width=60,
                    save_ext=(('Wwise bank', '*.bnk'), ('All files', '*.*')))
        self._entry(tab, 1, 'switch', 'Switch container ID:', width=16)
        self._entry(tab, 2, 'rule_index', 'Switch rule index:', width=8,
                    info='Zero-based row of the switch transition list (the outro/destination rule)')
        self._entry(tab, 3, 'source_item', 'Source playlist item:', width=16,
                    info='First playable item ID of the source playlist')
        self._entry(tab, 4, 'request_frame', 'Request frame:', width=12,
                    info='Samples after the first source entry cue when the switch is requested')
        self._entry(tab, 5, 'ready_delay', 'Ready delay frames:', width=12,
                    info='Assumed extra preparation time (0 for none)')
        self.fields['ready_delay'].set('0')
        self._combo(tab, 6, 'clock', 'Beat clock:', CLOCKS,
                    info='entry-bpm: beats from the tempo; entry-quarter: quarter notes')
        self._combo(tab, 7, 'nb_fade_model', 'Switch fade offset:', NEXTBEAT_FADE_MODELS,
                    info='end: offset ends the fade-out; start: offset starts it')

        ttk.Label(tab, text='Repeating source (all four or none):').grid(
            row=9, column=0, columnspan=3, sticky=tk.W, padx=2, pady=(8, 1))
        self._entry(tab, 10, 'repeat_rule', 'Repeat rule index:', width=8,
                    info='Zero-based rule in the source playlist used for its repeat')
        self._combo(tab, 11, 'beat_phase', 'Beat phase:', BEAT_PHASES,
                    info='restart: beats restart each entry; continuous: keep the first entry clock')
        self._combo(tab, 12, 'repeat_fade_model', 'Repeat fade offset:', REPEAT_FADE_MODELS)
        self._combo(tab, 13, 'overlap_model', 'Source tails:', OVERLAP_MODELS,
                    info='tails: earlier tails finish; live: fade playing voices; running: keep repeating')
        self._entry(tab, 14, 'nb_output', 'Output:', browse='save', width=60,
                    info='Optional for Inspect; -nextbeat-candidate.txtp is added automatically')

        buttons = ttk.Frame(tab)
        buttons.grid(row=15, column=0, columnspan=4, sticky=tk.W, pady=6)
        ttk.Button(buttons, text='Inspect (no file)',
                   command=lambda: self._start('nextbeat', lambda: self._nextbeat_values(True))
                   ).pack(side=tk.LEFT)
        ttk.Button(buttons, text='Create audition', style='Main.TButton',
                   command=lambda: self._start('nextbeat', self._nextbeat_values)).pack(side=tk.LEFT, padx=6)
        ttk.Button(buttons, text='Show command',
                   command=lambda: self._show_command('nextbeat', self._nextbeat_values)).pack(side=tk.LEFT)

    # ---- values and running ---------------------------------------------

    def _get(self, key):
        return self.fields[key].get()

    def _common(self):
        return {k: self._get(k) for k in ('media_dir', 'cli', 'media_map')}

    def _overlap_values(self):
        keys = ('manifest', 'playlist', 'mode', 'segments', 'loop', 'loop_from', 'body',
                'fade_model', 'curve_model', 'bridge_records', 'bridge_order', 'output')
        values = dict(self._common(), **{k: self._get(k) for k in keys})
        if not values['output'] and values['manifest']:
            values['output'] = default_output(values['manifest'], overlap_suffix(values))
            self.fields['output'].set(values['output'])
        return overlap_args(values)

    def _nextbeat_values(self, inspect=False):
        keys = ('bank', 'switch', 'rule_index', 'source_item', 'request_frame', 'ready_delay',
                'clock', 'repeat_rule', 'beat_phase', 'repeat_fade_model', 'overlap_model')
        values = dict(self._common(), **{k: self._get(k) for k in keys})
        values['fade_model'] = self._get('nb_fade_model')
        values['output'] = self._get('nb_output')
        return nextbeat_args(values, inspect=inspect)

    def _manifest_chosen(self, path):
        try:
            playlists = describe_manifest(path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.manifest_info.configure(text='Cannot read manifest: %s' % exc)
            return
        if not playlists:
            self.manifest_info.configure(text='No playlist in this manifest.')
            return
        text = '; '.join('playlist %s: segments %s' % (pid, ' '.join(map(str, ids)))
                         for pid, ids in playlists[:4])
        self.manifest_info.configure(text=text[:200])
        if len(playlists) == 1:
            pid, ids = playlists[0]
            self.fields['playlist'].set(str(pid))
            if not self._get('segments'):
                self.fields['segments'].set(' '.join(map(str, ids)))

    def _write(self, text):
        self.text.delete('1.0', self.tk.END)
        self.text.insert(self.tk.END, text)

    def _show_command(self, kind, collect):
        try:
            self._write(command_line(TOOLS[kind], collect()) + '\n')
        except ValueError as exc:
            self._write('Check the form: %s\n' % exc)

    def _start(self, kind, collect):
        if self.worker and self.worker.is_alive():
            self._write('Still working, please wait.\n')
            return
        try:
            args = collect()
        except ValueError as exc:
            self._write('Check the form: %s\n' % exc)
            return
        self._write('Running...\n' + command_line(TOOLS[kind], args) + '\n')
        self.result = None

        def work():
            self.result = run_tool(_tool_main(kind), args)
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()
        self.win.after(200, self._poll)

    def _poll(self):
        if self.worker and self.worker.is_alive():
            self.win.after(200, self._poll)
            return
        code, text = self.result or (1, 'No result\n')
        status = 'Done.' if code == 0 else 'Not created (exit code %s).' % code
        self._write(status + '\n\n' + text)
        logging.info('music audition: %s', status)
