# Experimental music overlap auditions

This branch does not replace normal TXTP generation. Run wwiser with
`-g --music-overlap` to export authored playlist tree metadata next to
generated TXTPs. Use `-gd` if duplicate elimination hides a desired variant.

From the source checkout, run:

    python -m unittest discover -s tests -v
    python -m wwiser.generator.txtp.wmusic_overlap --help

To create a separate recipe from one of the exported manifests:

    python -m wwiser.generator.txtp.wmusic_overlap INPUT.txtp.overlap.json --playlist PLAYLIST_ID --segments SOURCE_SEGMENT_ID DEST_SEGMENT_ID --media-dir LOCAL_MEDIA_DIRECTORY --cli VGMSTREAM_CLI --output audition.txtp

Use `--loop` to repeat the entire selected sequence. Add `--loop-from N`
(1-based position in `--segments`) to play the preceding entries once.
For example, `--segments 11 22 33 --loop --loop-from 2` plays 11 once,
then repeats 22, 33. A warm-up window retains the appropriate predecessor
and all surviving tails before the steady-state loop begins.

The loop starts at the earliest sample from which the output repeats exactly:
once the one-shot entries and their tails have ended, a previous pass's tail
would no longer sound, and the first repeat's fade-in (if it differs from
later ones) has finished. The first pass is therefore usually part of the
loop, not an extra pass before it: in a playlist of A once, then B, B, C
forever with post-exit tails, the startup is A plus the first seconds of B
while A's tail rings, and the loop is one full B, B, C cycle. A loop cut falls
inside pieces, which are split there (the split pieces keep their source and
fade clocks). When the output repeats from its first sample there is no
startup segment and the single loop segment is written with a full loop
(`group = -S1 #e`), as vgmstream ignores segment loop points with one
segment. An initial Play delay needs a startup segment, so it keeps the
previous cut: a startup up to a later repeat of the first repeated segment.
That cut is also used if the earliest one cannot be written. Checked against
the previous cut on the ME2, ME3 and Cyberpunk 2077 music (1664 looping and 2
finite changed recipes, all decoded): every loop's two passes are identical,
every loop starts earlier (median about a minute), and the audio is the same
as before apart from four recipes with transition fades, where short bursts
(at most 118 samples) differ because of the `#i` fade stage below. In the one
finite case checked against its pieces rendered separately, the new recipe
matches (within 1) and the old one rendered the end of the fade wrongly.
IDs refer to HIRC segments rather than WEM IDs. An optional local
`--media-map` JSON object maps numerical media IDs to filenames relative
to the media directory. Put output and media on the same drive.

The scheduler supports explicitly chosen finite sequences and single-segment
loops and repeating multi-segment sequences with optional one-shot prefix,
a unique direct playlist rule, exit-to-entry sync, zero transition fades
(automatic mode also renders documented transition fades, see below),
sources of equal decoded sample rate and channel count (mono or more), and one or more supported parallel clips per segment. Finite source wrapping is available as a separately labelled candidate. Supported volume/fade automation uses
existing wwiser envelope conversion, with window trims at group level. It
requires newly exported manifests containing the envelopes. As in legacy
TXTP, the curve is measured from the clip's first played sample: a positive
source begin trim is applied at file level so the curve's clock starts there. Low/high-pass filter automation is ignored as legacy TXTP
ignores it (`hnode_envelope` ignorable types); such recipes are labelled
`-filter-candidate`. Other non-volume automation remains unsupported. Timeline budgets are
256 scheduled instances and 32 simultaneous layers; oversized windows are partitioned when safe.
No new PCM decoder validation is implied for these extensions. It does not reproduce random choices or
infer cross-playlist/switch transitions, ancestor-rule precedence, start/stop
behavior, bridges, marker filters, jump targets, or inherited state behavior.
Ambiguous rules and unsupported cases are rejected. The original TXTP is retained.

The opt-in metadata export and CLI need end-to-end testing on a complete checkout.
Do not mistake unit tests or generated sample coordinates for a new PCM comparison.

Use local media only. Never commit banks, WEMs, PCCs, extracted audio, generated
manifests or game-specific regression data.


## Automatic generation (experimental)

In the GUI, load banks as usual, scroll to **Music overlap (experimental)**,
enable **Automatic overlap listening arrangements**, browse for your local
extracted media folder and vgmstream CLI, and click **Generate TXTP**.
Use the optional media-ID map for descriptive filenames.

Or use the CLI:

    python wwiser.py "Game/Banks/*.bnk" -g -gd --music-overlap-auto --overlap-media-dir "Game/WEM" --overlap-decoder "path/to/vgmstream-cli.exe"

An optional `--overlap-media-map` takes a local JSON object mapping IDs to
relative media filenames. Duplicate numeric files are rejected unless mapped.
An explicit `--overlap-ordered-random` (also available in the GUI) permits
fixed-order continuous-random and step-random auditions, not authentic
shuffle simulation.

Step groups play one child each time the group plays, and every loop of the
group is a play. A sequence-step group therefore walks its children in
authored order (looping forever it cycles through all of them), and keeps its
position when a parent plays it again; an infinite parent loop repeats once
every step position is back where it started. A random-step group is
auditioned the same way only with `--overlap-ordered-random`. Legacy TXTP
always plays a step group's first child (`>1`), or plays all children in
order when the group loops forever, so recipes where a step group chose
among several children are labelled `-step-candidate`. A playlist item
without a segment (ID 0) plays nothing.

vgmstream does not resample: an entry of another sample rate is joined or
layered sample for sample at the output rate (faster and higher). A clip
silenced in the default game state only contributes timing, so when its
media has another rate or channel count it is scheduled on the audible
clips' clock and written as silence, never decoded; the recipe is labelled
`-rate-candidate` and lists those clips in a leading comment. An entirely
silenced arrangement uses the first clip's format as the clock. Audible
clips of different formats are refused ("mixed sample rates or channel
counts") unless resampling is requested.

Opt-in resampling: `--overlap-resampler path/to/ffmpeg` (GUI: "ffmpeg
(optional, resample)") lets automatic mode write local resampled copies of
audible media whose rate differs from the highest audible rate in the
arrangement (channel layouts must still match). Each source is decoded with
the selected vgmstream CLI and resampled by ffmpeg (`aresample`, which keeps
the timeline and length) into `overlap-resampled/<media>.<rate>.wav` beside
the recipes, with a `.json` record of the source size, time and settings.
Copies are reused while that record matches, rewritten when the source
changes, and a file there that wwiser did not record is never replaced.
Recipes using copies are labelled `-resampled-candidate` and list them in a
leading comment. Without the option nothing is written and the playlist is
skipped as before. With the option, any regular TXTP written in the same run
that mixes sample rates (playlists, transition segments) is also pointed at
the same copies for its
other-rate media lines (highest rate wins) and gets a trailing
`# - resampled to ... Hz` comment, so it plays at the right speed too.
Nothing else in it changes: the regular writer gives times in seconds,
which the copies keep. A regular TXTP is left as written when its media is
not found from its folder, a time is given in samples, channel counts
differ, or the other-rate part is media inside a bank (`#s` subsong); bank
media is probed by its subsong. Without the option regular TXTPs are unchanged and still play the
other-rate media sample for sample at the output rate.

Transition fades: when a selected edge has an authored source fade-out or
destination fade-in, automatic mode renders it with the offsets as the
Wwise Help documents them ("Setting source and destination properties"):
the fade-out offset is the time between the exit cue and the end of the
fade-out, the fade-in offset the time between the entry cue and the
beginning of the fade-in (the `split` model below). Rule resolution is the
usual unique match, not the manual last-match hypothesis. A fade-in that
would begin before the destination's first audible sample resumes at the
level the authored curve reaches there, and one that ends before any audio
is dropped. A linear one is written as a shorter ramp from that level. Any
other curve keeps its authored start: the piece is padded with silence
ahead of the fade stage, the whole curve runs from its start, and the
padding is trimmed after it, so the audio enters at the exact point along
the curve (checked against independent curve functions for every curve,
including on every pass of a loop, and against a Rogue Trader file
rebuilt by hand from the bank timings).
An initial Play-action delay only moves the whole arrangement, so it is
accepted with fades. Fade curves use the `interpolation` model below: the
sound engine's curve function (`AkInterpolation::InterpolateNoCheck`, as
ported in wwiser's RTPC code) evaluates a fade-out with the same curve from
1 to 0, so a Sine fade-in and a SineRecip fade-out are sin and cos of the
same phase, a constant-power pair. The SDK requires curves 0 to 8 to mirror
each other around linear (AkEnums.h, `AkCurveInterpolation`). The `legacy`
letters remain for manual auditions. Transition segments (bridges) with
their own fades, or with fades on the edges around them, are planned the
same way (offsets, curves, unique rules); bridges without fades keep the
zero-fade plan. Such recipes are labelled `-fade-candidate`; arrangements
whose played edges have no fades are unchanged.

Jump selectors: "Jump to" (`eJumpToType`, `uJumpToID`) applies only when a
transition's destination is a Music Playlist Container (Wwise Help,
"Transitions tab and Transition category"). A playlist's own rules connect
its segments, so these fields cannot select anything there and are ignored.
Cue filters and source cue name matching are still rejected.

Switch music tracks follow the TXTP's game-sync path like switch containers;
a track whose game sync is unset or unknown in that path is skipped
("unresolved switch music track"). Random and sequence-step music tracks
are still skipped.

Generated siblings are `.overlap.txtp` or
`.overlap-ordered-audition.txtp`. Each attempted playlist gets a
`.txtp.overlap-result.json` describing success or fallback. Existing
overlap recipes are never overwritten. Standard TXTP and metadata are retained.
Single finite segments without transitions, gain/delay/state, ambiguous or
parallel playlists, unresolved switch ancestry, random selection without
`--overlap-ordered-random`, variable
loop counts, entries after an infinite loop, and unsupported rule/media types
are skipped. Select a playlist directly when the event tree contains multiple
branches. A best-match switch above the playlist is accepted when the TXTP
renders exactly one branch from the switch's own bank, that branch is the
recorded switch target, the recorded game-sync path (each argument group in
order, one exact key per level) leads to that leaf in the decision tree, and
the leaf has 100% probability: the branch cannot change while the
arrangement plays, so the switch's own transition rules never apply. Weighted
or random switches, switches with properties and switches inside the
playlist are still rejected.
A clip whose authored source length differs from the decoded media by up to
10 ms (and at most 0.1% of the media) is accepted. Such differences can
follow resampling and codec block alignment. Extra decoded samples past the
clip end are never played; when the media ends first, the clip plays it to
its end and the rest of the clip region is silent, as when the game's voice
runs out of data. A repeating clip seeks on the authored clock (a negative
begin trim counts back from the authored length, as the regular TXTP does)
and wraps where the decoded data ends; its volume automation keeps the clip
clock. Larger mismatches are still rejected.
The GUI and bank-to-audio integration still require local validation.


## Multi-clip candidates

The same automatic GUI option can now schedule parallel clips with independent
source trims and staggered positions, including multiple active clips across
loop seams. Segment-local coordinates are converted to media-local coordinates
before padding/mixing. Trailing silence and silent windows in nonempty recipes
are preserved. Random/sequence-step track selection, unsupported automation,
incompatible rates/channels, and automation on repeated pieces that also
need a positive begin trim remain unsupported. See finite source-wrap candidates below for repeat restrictions.
The expanded layer budget is 32 simultaneously active layers.

Automatic multi-clip recipes are explicitly named
`.overlap-multiclip-candidate.txtp` (or
`.overlap-ordered-audition-multiclip-candidate.txtp`). New TXTP groupings need
actual decoder PCM comparison; use the legacy TXTP when unsupported.
Normal single-source regression commands remain unchanged.


## Optional full PCM regression

Set the environment variable `VGMSTREAM_CLI` to the local decoder executable
and run `python -m unittest discover -s tests -v`. Two tests generate temporary
synthetic stereo WAV files, build finite and looping multi-clip TXTPs, decode
them with the configured executable, then compare every sample against an
independently constructed timeline. They require exact sample count and at
most one PCM16 quantisation unit difference. No game files are needed.
Without the variable, the decoder tests are explicitly skipped.


## Context hardening

Regenerate overlap metadata with the current version (schema 2); older
manifests lack renderer completeness checks. Missing or filtered HIRC
references, non-normal music track selection, empty rendered children, nested
segment/playlist scopes and explicit matching start/stop rules are rejected
rather than silently interpreted. A stop rule does not affect a repeating
audition that never requests a stop. Nonzero explicit listening master gain,
silence and no-loop overrides are refused. Automatically generated files use
the master volume of their regular TXTP (`-gv`, by default auto, shown as
`master volume` in its header), added to each media line, so both play at
the same level; it is recorded as `master_gain_db` in the manifest and
excluded from duplicate-name digests. Layered transitions can then reach
full scale where the regular TXTP, which never layers, does not. Decoder probes time
out after 60 seconds. A skipped result lists existing overlap recipes that
may now be stale, without deleting or overwriting them.


## Finite source-wrap and split-timeline candidates

Positive end extensions and negative beginning trims can now be represented
as explicit raw-media sample windows, provided the bank's declared source
duration exactly matches the decoded sample count, the clip begins at a
nonnegative segment position, and there is no automation over the repetition.
This is a full-file wrap candidate, not proof of Wwise runtime semantics.
Previously supported non-repeating clips retain their existing commands.
A window exceeding the 32-layer budget is partitioned at clip boundaries;
the limit applies to simultaneously active clips, not all sequential clips.
Loop indices are adjusted to the compiled output. Silent windows in a
nonempty recipe use TXTP silence with the format of a real entry. Entirely
silent recipes are still rejected. Limits: 512 clip pieces per window,
512 output groups, 1024 expanded entries and 256 scheduled instances.
The automatic filenames label repeat, automation and split-timeline
candidates separately. All new groupings and wrap semantics need decoder
and runtime validation; no new PCM results are implied.


## Branches that play nothing and other scope cases

* A switch music track plays nothing when the TXTP's switch value has no
  associated subtrack (an unset value still leaves the layer undecided).
* A music switch branch whose target is neither one of the container's
  children nor any object in the bank plays nothing.
* A delay on a Play Event action postpones the whole nested event and is
  treated like a Play action delay.
* A segment whose volume follows a state or RTPC, without its own gain, plays
  at its default volume like a dynamic track (`-state-candidate`).
* A transition rule naming a segment child of the playlist that no item plays
  can never fire in the arrangement.
* Media on another drive than the output folder is written with an absolute
  path (no relative path exists between drives).
* A music track with no clips and no sources is silent. A track that has
  sources but no clips stays undecided.
* A random or sequence-step music track with a single subtrack plays it on
  every step, with its volume, like a normal track.
* A segment without tracks, or with only silent ones, is silence that takes
  its time (the regular TXTP leaves it out). It is timed on the format of the
  arrangement's other media. A track whose switch value selects a subtrack
  without clips is silent too.
* A best-match switch whose recorded target is itself a music switch is
  resolved when that inner switch is resolved too.
* An infinite loop inside a repeated group never returns, so the group's
  later plays are unreachable, as are entries after an infinite loop.

Two equally specific rules with different effects give a
`-rule-order-candidate`: the authoring tool searches the transition list
bottom-to-top, so the last serialized matching rule is used, assuming
serialized order is the list order (not proven). A pre-entry that would start
before the playlist itself is still skipped: whether the game delays the
playlist or cuts the pre-entry short is unknown.

## Manual auditions in the GUI

**Manual auditions (advanced)...**, under the experimental GUI options, opens
a window for the manual tools described below. The extracted music folder,
vgmstream CLI and media-ID map are copied from the main window and can be
changed there. The window builds the same argument list as the command line,
runs the same code and shows its report. **Show command** prints the
equivalent command for scripting. Each run writes a new candidate; an
existing file is never replaced, so pick a new output name to retry.

* **Playlist audition** takes a `.txtp.overlap.json` manifest written by
  automatic generation. Choosing one fills in its playlist and segment IDs.
  Use either explicit segments (with optional loop and loop-from) or the
  whole playlist body (`loop`, or a number of body cycles followed by the
  rest of the playlist). Fade offsets (`split`, `end`, `start`), fade curves,
  a bridge registry and the zero-fade last-serialized bridge order are
  optional. Fades and the bridge order cannot be combined. The required
  `-fade-candidate` or `-bridge-candidate` suffix is added to the output name.
  An empty output name means a file beside the manifest.
* **NextBeat switch audition** takes the bank, switch container, the
  zero-based switch rule (the destination or outro row), the source playlist
  item, the request frame, ready delay, beat clock and switch fade offset. The
  optional repeating-source group sets the playlist repeat rule, beat phase,
  repeat fade offset and source-tail model (`tails`, `live`, `running`)
  together. **Inspect** reports the timing without writing a file.

These are explicit listening hypotheses. The window does not infer which rule
the game uses.

## Wrapped bank preparation

For a bank with an outer container header (rather than BKHD at byte zero),
use **Prepare wrapped bank copy...** under the experimental GUI options,
choose a source and a new output name, then load the new bank normally.
The helper accepts only a unique complete supported modern Wwise chunk chain
within the first 4096 bytes and ending at EOF. It is deliberately not a
general container extractor, does not interpret arbitrary wrapper fields,
and never rewrites or overwrites a bank. The default parser is unchanged.

CLI alternative from the source checkout:

    python -m wwiser.tools.wbank_unwrap INPUT.bnk OUTPUT.unwrapped.bnk


## Output hardening and batch reporting

Automatic overlap generation now evaluates legacy-suppressed duplicate
variants independently, naming them with a stable authored-manifest digest.
It does not alter the legacy duplicate counters, tags or normal TXTP output.
Explicit rename exclusions still apply. Long experimental filenames are
shortened with a stable digest and retain their candidate suffix; paths
that cannot fit are reported as unsupported. Existing listening recipes
remain protected. The output directory contains `!music-overlap-summary.json`
with generated, unchanged and skipped attempts and reasons. Selectable and
external variants are recorded as skipped. Duplicate-only result records may
name a logical base without a corresponding legacy file.

With shorter names (`-te`, "Use shorter .txtp names and put full names in
!tags.m3u"), every generated overlap file is listed in `!tags.m3u` too,
titled with its event's full name and ` [overlap]`. A duplicate variant is
then named `BANK-dupeNNNN~DIGEST`, numbered apart from the regular TXTPs.

A media map can now use `"BANK_ID:MEDIA_ID": "relative/path.wem"` in addition
to simple numeric keys. If a selected arrangement reuses a media ID across
different banks, every occurrence requires an explicit qualified mapping;
a bare numeric filename cannot establish the intended identity. The manual
scheduler uses the same resolver. Bank qualification derives from the
rendered source bank, not a guessed filename. Regenerate the manifest to
include it. This does not resolve ambiguous duplicate banks of the same ID.


## Full checkout validation

The branch-only validation workflow runs the unit tests, a synthetic bank
parser and actual render-tree/printer smoke test, a comparison against the
original master baseline, and the pyz build and CLI help smoke test on
Windows and Linux. It does not publish releases or access original game
assets. The synthetic fixture is not a full original music bank and does
not establish Wwise runtime or actual PCM equivalence. Local decoder tests
remain optional.


## Static track gain and initial Play-action delay candidates

Regenerate metadata to capture the authored node roles. A normal music track's
already inherited static attenuation (strictly above -96 dB and at most 0 dB)
is applied once to each of its clips using existing TXTP volume commands.
Like legacy TXTP, a boost is kept, and a state/RTPC-controlled music track
uses its default-state volume: at or below -96 dB it is silent, written as a
`?` line with the same timing and a `##silenced` note (remove the `?` to hear
the layer), otherwise its volume is applied. As in legacy
`TxtpPrinter.ignore_silenced`, when the legacy TXTP has a single sound after
simplification (recorded in the manifest as `legacy_single_sound`, which is
excluded from duplicate-name digests) and that sound is silent by default,
it is played without its volume. Such recipes are labelled
`-state-candidate`; the game changes these volumes at runtime. Other gain
scopes and ambiguous stacked track gains are rejected. This is a candidate: applying gain before clip mixing can
differ in rounding from applying it after mixing.

A nonnegative delay on an isolated, non-repeating Play action before a playlist
is added only to the startup window; repeating music does not repeat the delay.
Other delay scopes are rejected. Automatic output is labelled gain/delay
candidate as applicable. No new PCM validation is implied.

The Windows media-path test compares resolved paths so short DOS-style and
long directory names referring to the same file do not cause a false failure.


## Manual source-fade candidates

The manual scheduler accepts `--fade-offset-model end` or
`--fade-offset-model start` for a finite pair or single-segment self-loop.
The output filename must end in `-fade-candidate.txtp`. These are explicit
alternative hypotheses, not confirmed Wwise runtime behavior. The
authoring UI searches transition rules bottom-to-top (Audiokinetic,
Wwise Project Adventure, "Defining Interactive Music Transitions",
https://www.audiokinetic.com/download/documents/WwiseProjectAdventure_en.pdf).
The candidate assumes that serialized rule order corresponds to the UI order.
The normal resolver still rejects ambiguous matches.

The source fade starts at exit plus offset, minus duration for the end
hypothesis, or at exit plus offset for the start hypothesis. Fade curves
reuse the existing wwiser approximations. The source ends no later than
the fade end or authored segment end. Apply the fade on the raw-media
clock before group trimming, so a sliced tail retains its original clock.
Only simple unity-gain unautomated clips, exit/entry sync, post-exit enabled,
and fade windows starting at or after entry and ending at or after exit are
supported. Destination fades, bridges and complex sequences remain rejected.
Automatic generation uses only the documented split model and the
interpolation curves (see "Automatic generation").


## Real decoder CI

A separate Linux validation job builds the pinned, unmodified vgmstream
baseline (optional codecs disabled; PCM and TXTP are sufficient), and
runs the decoder tests with VGMSTREAM_CLI set. The independent synthetic
references cover finite and repeating multitrack mixing, source wrapping,
trailing silence, static attenuation, initial delay, seeking and reset.
No game audio or bank is uploaded. Results establish decoder behavior,
not equivalence to the Wwise runtime. The job is required to report actual
test results rather than silently skip the decoder suite.


## Zero-fade bridge candidates

The experimental automatic generator defers playlists referencing transition
segments until the normal renderer has visited its registered transition
objects. It snapshots those objects before simplification, without modifying
legacy generation. A bridge must resolve to one eligible bank-qualified
segment; missing, unsafe or ambiguous bridge variants are rejected.
Each selected edge inserts a separate bridge instance with independent
pre-entry and post-exit flags. Coincident bridge entry and exit markers are
supported: the bridge can add overlapping audio without lengthening the
musical period. Its entry-to-exit core contributes to the period otherwise.
Only zero transition fades, exit/entry synchronization and unique rule
matches are supported. Source and destination flags are preserved separately
from bridge flags. Ordinary no-bridge recipes are unchanged.
Automatic recipes are labelled `-bridge-candidate`. This does not enable
the unverified last-serialized-rule hypothesis. If a specific bridge rule
and the Any -> Any default row both match, the default yields (see below).
The decoder suite contains a synthetic zero-core bridge PCM oracle.


## Equivalent matching rules and destination fades

Automatic resolution may accept multiple matching rules only when their
complete playback payloads (all fields except source/destination ID lists)
are identical and the selector checks pass. One more case is resolved: Wwise
pins the Any -> Any default as the first, immovable row of the transition
list, so when it is serialized first and other rows also match, the more
specific rows override it (they must then agree with each other). This holds
under either reading of serialized order; it does not establish general
serialized precedence, and every other conflict is still rejected.

Other automatic rules: sibling branches that contain no playlist, segment or
clip (for example an action with no target) are ignored when finding the
isolated playlist path. Playlist entries after an infinitely looping entry are
unreachable (a playlist never leaves an infinite loop) and are dropped. A
segment may have coincident entry and exit cues (an empty body); the next
entry aligns there, and a repeating region still needs a positive period.

Finite-pair manual fade candidates now allow source fade-out and/or
destination fade-in, including simple clips with static attenuation or
supported clip envelopes. The destination anchor is its entry cue plus the
authored offset, using the same explicit start/end hypothesis as the source.
Only fades wholly within the destination's enabled playback range are
accepted. Separate mixer stages keep transition gain independent of clip
envelopes and gain. The source-only self-loop behaviour is preserved;
destination fades on repeating instances require a separate startup model
and are still rejected. These hypotheses are not automatically selected.
The decoder suite compares a linear dual-fade candidate with a gain stage
against an independent synthetic PCM reference.


## Instance-specific manual fade candidates

The explicit fade-offset candidate now compiles each occurrence separately,
including a finite sequence, a repeating sequence and an optional one-shot
prefix (--loop-from). The initial occurrence has no incoming edge; the
finite terminal occurrence has no outgoing edge. Later repetitions use the
actual wrap rule. A changed incoming envelope extends startup warmup when
necessary; the musical period remains the sum of entry-to-exit intervals.
A segment may have both transition fades. Clip automation and gain and each
transition envelope are rendered in separate nested mixer stages before
the final window trim. Each transition-fade stage is written with `#i`:
without it the decoder shifts a group fade when the piece sits in a longer
layer, which a loop cut inside pieces can produce. Staggered clips are placed on the segment clock
before transition envelopes. Source repetition combined with transition
fades, bridges with fades, explicit start/stop rules and action delay in a
fade candidate remain unsupported. Both offset models and last serialized
match remain explicit manual hypotheses; automatic generation is unchanged.
The new tests use independent linear PCM products and seek/reset checks.
No original-game runtime equivalence is claimed.

A separate PCM oracle covers a one-shot prefix followed by two repeating
segments, including an inbound fade extending across the first nominal
loop boundary, distinct wrap offsets, overlapping outgoing fades and long
tails. It checks exact frame counts, samplewise products, seeking and reset.


## Manual bridge fade candidates

The explicit fade model can now expand bank-qualified transition objects
into a source-to-bridge and bridge-to-destination edge, preserving all four
authored fade fields and the four independent pre/post flags. Bridge fade-in
is anchored to its entry cue and fade-out to its exit cue under the chosen
start/end hypothesis. These are candidate semantics, not verified Wwise
runtime semantics. A zero-core bridge does not advance the musical clock;
a positive core contributes its entry-to-exit length. A pre-only zero-core
bridge may fade within its enabled pre-entry range; a fade cannot enable
a disabled post-exit region. Unsupported windows are rejected.

Automatic generation renders transition fades, including a bridge's own
fades (split model, interpolation curves). When automatic overlap
generation captures transition objects, it writes a local
`!music-overlap-bridges.json` operational registry (including ambiguous
or unsafe variants) beside the existing summary. Regenerate it from the
same banks and render session as the playlist manifest. Do not mix stale
registries from other banks or sessions. To audition a bridge fade use the
manual scheduler's existing `--fade-offset-model start|end` option plus
`--bridge-records path/to/!music-overlap-bridges.json`, and an output
ending `-fade-candidate.txtp`. Last serialized rule precedence remains an
explicit hypothesis, not an automatic default. The registry contains
metadata only, no audio; keep it local. Existing listening recipes are
exclusive-created and never overwritten. No decoder modification needed
for the tested linear candidates.

The registry stores deterministic fingerprints of its deferred playlist
manifests. The manual CLI rejects a registry not associated with the
selected manifest; a subsequent completed run with no captured bridges
clears the tool-owned registry if present. Fingerprints do not prove that
original bank or media bytes are unchanged; regenerate after changing them.


For a zero-fade bridge blocked solely by conflicting direct rules, the
manual scheduler also accepts `--bridge-rule-order last-serialized` plus
the matching `--bridge-records` registry and an output ending
`-bridge-candidate.txtp`. This separately labelled hypothesis does not
invent fade commands, and refuses any selected authored fade rather than
dropping it. It is mutually exclusive with the fade-offset model. The
ordinary automatic resolver continues to refuse conflicting payloads.


## Continuous transition fades across finite source wraps

Manual transition-fade candidates now combine with the existing finite raw
source repetition model. Every flattened source piece keeps two independent
integer-sample anchors: its raw-media start and its position in the segment.
Trim the raw prefix, pad to the segment clock, apply independent incoming
and outgoing envelopes, then slice the resulting piece into the output
window. Partitioning preserves both anchors. Raw wraps cannot restart a
transition envelope or change the entry-to-exit period. Static clip gain
and automation on other non-repeating stems remain independent. No change
to ordinary repeat-only recipes, automatic rule resolution, or the
explicit fade-offset hypothesis. Automation on the repeated clip itself
remains rejected: its authored repeat/automation semantics are not yet
verified. Piece and simultaneous-layer budgets still apply. Independent
PCM oracles cover signed begin offsets, positive extension, dual fades,
seams, seek/reset and more than 32 pieces.

## Optional transition interpolation and split offsets

The manual scheduler accepts two independent choices. Existing commands keep
the same output. To audition the new curve model, add
`--fade-curve-model interpolation` to a manual `--fade-offset-model`
command. For example, with a schema-2 manifest and two selected segments,

    python -m wwiser.generator.txtp.wmusic_overlap INPUT.txtp.overlap.json --playlist PLAYLIST_ID --segments SOURCE_ID DEST_ID --media-dir MEDIA_DIRECTORY --cli VGMSTREAM_CLI --fade-offset-model split --fade-curve-model interpolation --output audition-fade-candidate.txtp

The curve option alone cannot enable fades. Output is exclusive-create.
Replace the example IDs with a direct exit-to-entry edge. Existing bridge
registry and loop options still apply. Clip automation and the original
manual curve model (`legacy`) retain their mappings; automatic transition
fades use this interpolation model.

The documented pair (`split` with `interpolation`) also accepts what
automatic mode accepts: an initial Play-action delay, which shifts the whole
arrangement, and a fade-in clipped where it would start before the
first sample, for any curve. Other offset or curve hypotheses still refuse
both.

### Decoder audit

Let t be elapsed samples divided by the full fade duration. At sample zero
the fade holds its initial gain. At duration it holds its final gain if
audio is still present. Truncating a tail leaves the slope unchanged.
The [pinned mixer](https://github.com/Xehanort88/vgmstream/blob/cd98dc3337de202a7bf641a3e6e718546f1ecb99/src/base/mixer_ops_fade.c)
uses x = t for increasing ramps and x = 1 − t for decreasing ramps.
For x ≤ 0.0001 or x ≥ 0.9999 it returns x directly, including on nonlinear
ramps. Elsewhere the normalized decoder gains are

| Letter | Gain at x |
| --- | --- |
| T | x |
| Q | sin(πx/2) |
| H | (1 − cos(πx))/2 |
| P | 1 − (1 − x)² |
| p | 1 − √(1 − x) |
| E | 10^(−2.5(1 − x)) |
| L | 1 − 10^(−2.5x) |

For curve 7 the historical outgoing P gives 0.75 at midpoint. A falling
Q gives cos(πt/2), about 0.707107 there. The distinction follows from the
decoder's reversal of x. Uppercase P and lowercase p are distinct functions.

### Interpolation hypothesis

The [SDK enum](https://github.com/etodd/lasercrabs/blob/master/external/wwise/AK/SoundEngine/Common/AkTypes.h)
identifies curves 0–8 as fade types. Constant (9) and unknown types are
rejected on active fades. The following idealized progress functions follow
the interpolation equations and trigonometric approximations in
[wwiser's RTPC implementation](wwiser/generator/render/bnode_rtpc.py).
The hypothesis applies F(t) to an incoming fade and 1 − F(t) to an outgoing
fade. Music transitions may use different evaluation, scaling or timing in
the sound engine. These functions provide a reproducible comparison.

| ID | Name | Legacy in / out | Interpolation F(t) |
| --- | --- | --- | --- |
| 0 | Log3 | L / E | 1 − (1 − t)³ |
| 1 | Sine | P / p | sin(πt/2) |
| 2 | Log1 | P / p | t(3 − t)/2 |
| 3 | InvSCurve | H / Q | sin(πt)/2 before halfway, 1 − sin(πt)/2 afterwards |
| 4 | Linear | T / T | t |
| 5 | SCurve | Q / H | (1 − cos(πt))/2 |
| 6 | Exp1 | p / P | t(1 + t)/2 |
| 7 | SineRecip | p / P | 1 − cos(πt/2) |
| 8 | Exp3 | E / L | t³ |

The compiler uses Q, H and products of simultaneous ramps. For complements
and the inverse S it copies the two channels inside one floating-point mixer
stage, combines them and restores stereo. The inverse S uses the product
sin(πt/2) cos(πt/2) and switches branches at the first sample at or after
halfway. No auxiliary media, new decoder or extra audio layers are needed.
The endpoint shortcut above applies to each primitive. PCM16 groups can
truncate intermediate samples. The [decoder tests](tests/test_music_decoder_curves.py)
check both channels against independent functions, including the shortcut
on a one-second ramp, shortened tails, signed offsets, raw wraps, seek,
reset and overlapping bridge, gain and automation stages.

### Rule order and fade placement

For duration D and signed offset O, the following table gives the **start**
of each envelope on its own segment clock. X is exit and E is entry.

| Manual model | Outgoing | Incoming |
| --- | --- | --- |
| `start` | X + O | E + O |
| `end` | X + O − D | E + O − D |
| `split` | X + O − D | E + O |

Split also applies to a bridge's own entry and exit. Equal lengths D with
offsets +D/2 and −D/2 then coincide around sync. This explains one possible
authoring pattern. Signed offsets and rule indices alone cannot establish
the runtime anchors. All three modes retain the pre/post and sync guards.

[Audiokinetic's authoring guide](https://www.audiokinetic.com/download/documents/WwiseProjectAdventure_en.pdf#page=168)
describes priority in the displayed transition matrix and the Music Fade
Editor (printed pages 159 and 162). UI order alone cannot establish which
serialized rule wins. The manual modes use the last matching serialized rule.
Automatic resolution still requires a unique match or equal complete effects.
Synthetic version 134 and 135 rule bytes exercise signed fields and both
row orders in [the parser tests](tests/test_music_curves.py). A controlled
authoring project, its corresponding bank and measured runtime transition
would distinguish these hypotheses.

## Automation on a repeating source clip

This section updates the earlier restriction on clip automation across raw
wraps. Regenerate the overlap metadata with the current build. The usual
automatic overlap option can now produce a separate recipe containing
`-repeat-candidate-automation-candidate` for eligible clips. Manual playlists
and bridge candidates use the same implementation. Existing recipes,
including user edits, remain protected.

[The Music Segment Editor](https://www.audiokinetic.com/download/documents/WwiseProjectAdventure_en.pdf#page=155)
shows repetitions inside one extended clip. The bank attaches a graph to a
clip index. Observed fade-outs on repeated sources end at the length of
the extended clip. Fade-ins can start at time zero on clips with nonzero
source trim or delayed placement. These observations support the clip-relative
clock used by [the original simplifier](wwiser/generator/txtp/wtxtp_simplifier.py).
Exact runtime interpolation and the handling of unobserved graph types
remain unverified.

Three coordinates matter for a sample at segment time S. For clip start A
(play position plus begin trim), signed source trim B and media length N,

- Clip automation uses elapsed time S − A. A new clip occurrence starts
  the graph again.
- Raw audio reads (B + S − A) modulo N. A raw wrap leaves the graph running.
- Transition fades stay on the segment clock S, even on a staggered stem
  or when a bridge's pre-entry region is disabled.

Each piece retains its original raw position and elapsed clip time across
window cuts. The compiler removes the raw prefix, pads to clip time, applies
each graph in its own mixer group, then adds any segment offset needed for
transition fades. The final trim selects the audible slice. The explicit
`#i` on the new mixer groups selects the configured playback position in
[the pinned decoder](https://github.com/Xehanort88/vgmstream/blob/cd98dc3337de202a7bf641a3e6e718546f1ecb99/src/base/mixing.c).
This avoids a short child holding its initial gain in a longer layer.
Envelope boundaries are converted from absolute times to integer samples
before calculating durations. Existing clip shape mappings stay in use.

Fresh schema-2 captures add `repeat_tracks` to supported repeated clips.
These records retain the graph type, original time bounds and number of
active envelope intervals after unity holds are omitted. The new path
requires the modern automation types (bank version 112 or later), exact
raw duration and at most one graph each for volume, fade-in and fade-out.
Graphs start at clip zero. Volume and fade-out must reach the full trimmed
clip length within one frame of rounding. Fade-in can finish earlier.
Missing boundaries, ambiguous graphs, unsupported filters, invalid times,
unresolved runtime rules and unverified source lengths still cause a skip.
Regenerate any bridge registry together with its playlist manifests.

[PCM regressions](tests/test_music_decoder_repeat_automation.py) compare
both stereo channels, sample counts, reset, seeks and three additional
decoder buffer sizes. Cases cover signed trims, a volume vertex between
wraps, nested automation and transitions, a partitioned forty-piece
clip with a staggered stem and a zero-core bridge.

## Listening with an intro and a repeating body

For ordinary automatic generation, open a generated `.overlap*.txtp` in
foobar2000 with the [vgmstream component](https://www.foobar2000.org/components/view/foo_input_vgmstream).
Keep the referenced audio and the recipe in their relative locations.
Under Preferences → Playback → Decoding → vgmstream, select **Loop forever**
to keep repeating the internal loop. Player-level repeat can replay the intro.
Use the decoder's **Loop normally** setting for a finite loop count.

An isolated deterministic playlist with one infinite region and subsequent
entries needs an explicit listening decision. Automatic discovery still
skips this case. From the source checkout, run one of these alternatives
with a fresh schema-2 playlist manifest and unused output paths.

    python -m wwiser.generator.txtp.wmusic_overlap PLAYLIST.txtp.overlap.json --playlist-body loop --media-dir MEDIA_DIRECTORY --cli VGMSTREAM_CLI --output listening.txtp
    python -m wwiser.generator.txtp.wmusic_overlap PLAYLIST.txtp.overlap.json --playlist-body 2 --media-dir MEDIA_DIRECTORY --cli VGMSTREAM_CLI --output finite.txtp

The first keeps the intro and loops the body. The second plays the intro,
two complete cycles and the remaining entries once. The suffix must be in
the same playlist. Neither choice infers an external stop or a switch to
another playlist. Nested infinite regions, ambiguous automatic rules and
explicit start or stop actions remain guarded. The manual fade options and
their required output suffix still apply. Existing explicit segment lists
use the original `--playlist` and `--segments` options.

For a portable listening copy, the external decoder can store the intro
and one steady loop in a RIFF WAVE with a sampler loop. Check that the
input has loop start and end values first. Pick a new output filename.

    vgmstream-cli -m listening.txtp
    vgmstream-cli -L -o listening.lwav listening.txtp
    vgmstream-cli -m listening.lwav

Compare both reported loop positions. The RIFF smpl chunk stores an
inclusive final sample, while the decoder reports the exclusive end.
The .lwav extension lets vgmstream handle the file. Ordinary WAV players
may ignore the loop. The finite arrangement has no loop points.

## Inspecting authored switch and playlist scope

Regenerate with `--music-overlap` or `--music-overlap-auto`. New schema 2
playlist manifests include an optional `music_scope` section (version 1).
Older manifests remain usable for their existing auditions. Regenerate any
bridge registry in the same session as the manifests it identifies.

The playback `tree` still describes the rendered branch. Switch nodes record
their bank, `switch_id`, `switch_target` and the matched `switch_path` as
ordered group type, group ID and authored key triples. A zero key can be a
wildcard. Playlist wrappers record `playlist_item` separately from segment
and media IDs. Only a resolved best-match branch (see Automatic generation)
passes the switch guard.

Look up `music_scope.objects` by **both** `bank` and `id`. It includes the
rendered music objects and authored ancestors, even for isolated playlist
captures. A direct named SpecificItem jump from a rendered playlist also
includes its destination playlist and any single leaf for inspection.
This expansion stops after one hop and never inserts audio into the tree.

* `DirectParentID` and ordered `children` describe containment. Child links
  need a unique same-bank audio object of the right kind with a matching
  parent. Missing links, duplicates and cycles have explicit status values.
* `switch` retains the authored decision tree and arguments or legacy
  associations. `pRules` retains serialized order, selector arrays, signed
  offsets, raw flags and transition objects. The parser represents the
  unsigned all-ones ID as -1. Zero remains distinct.
* `playlist.pPlayList` retains the ordered item hierarchy, including grouping,
  loop bounds, weights, shuffle and avoid-repeat fields. Check `item_status`.
  A zero SegmentID on an empty group cannot identify a playable child.
* `jumps[i]` describes only the destination item lookup for switch row
  `pRules[i]`. A successful lookup gives a zero-based path through successive
  pPlayList arrays, starting at the root. The item ID must be unique in that
  playlist. `single_leaf` is populated only for a single fixed occurrence,
  optionally inside single-child continuous sequences. It says nothing about
  which rule fires, when it fires or what plays after that item.
* `AkMeterInfo` and `bMeterInfoFlag` preserve local values. `effective_meter`
  identifies the nearest valid override in a verified chain. Zero inherits.
  Flags 1 and 255 override. Unsupported flags, missing overrides, invalid
  meter values and incomplete ancestry leave the clock unresolved. MIDI
  flags are independent. Grid period and offset are in milliseconds.

[Audiokinetic's project guide](https://www.audiokinetic.com/download/documents/WwiseProjectAdventure_en.pdf#page=156)
describes time-setting inheritance. The captured fields alone do not
establish the beat origin, request look-ahead, serialized rule priority
or fade alignment. Automatic playback never uses the scope to schedule
NextBeat or append an external ending.

## Manual NextBeat switch experiment

Use this separate command from a checkout to investigate one explicitly
selected switch row. It reads an unwrapped version 134 or 135 bank once
and captures both isolated playlists in a temporary directory. Existing
manifests, listening recipes and automatic generation stay untouched.
With no `--output`, it prints a timing report only.

For example, with synthetic IDs and a 48 kHz source, this requests a switch
19,000 frames after the source entry and assumes 200 more frames of
preparation. Replace the IDs, filenames, timing and paths for your bank.

    python -m wwiser.generator.txtp.wmusic_nextbeat music.bnk --switch 100 --rule-index 1 --source-item 602 --request-frame 19000 --ready-delay-frames 200 --clock entry-bpm --fade-offset-model end --media-dir WEM --cli /path/to/vgmstream-cli

To audition, append `--output test-nextbeat-candidate.txtp`. Each run needs
a new filename with that suffix. Open the resulting finite TXTP with
vgmstream. The existing optional `--media-map` also works here.

### Identifying a candidate

Use the `music_scope.objects` section of a fresh playlist manifest.

1. Identify the enclosing switch by bank and ID. Pick a zero-based
   `pRules` index with one named source playlist and one different named
   destination playlist. The `matching_rules` report lists other matching
   rows too. Choosing a row explicitly makes no claim about priority.
2. Check the destination jump at the same index. Only a SpecificItem
   targeting the root with a single fixed leaf is supported.
3. Under the source playlist's `playlist.pPlayList`, follow the first child
   to its playable leaf. Supply its **playlistItemID** as `--source-item`.
   Without the repeat options below, only the first occurrence is
   supported. The original guard rejects a switch once the next pre-entry
   may have started.

Supported paths use one top-level best-match switch argument, unambiguous
keys and two simple stereo clips at the same rate. The source uses NextBeat
and a single complete outgoing fade. The ending starts at its entry at
frame zero and plays through its exit. Unsupported cases include bridges,
action delays, conditional layers, varying loops, cue filters, explicit
playlist boundaries, non-neutral switch starts, matching switch stops,
track automation, RTPCs, state groups, stingers and effects. The result
uses the isolated clips' gains. Event logic and the game bus mix are
outside this experiment.

### Clocks and evidence

[Audiokinetic's SDK callback definitions](https://github.com/audiokinetic/WwiseIncludes/blob/be96b3af20bf27647f458bac10d973a63cd75e02/SDK/include/AK/SoundEngine/Common/AkCallback.h#L193-L210)
measure segment position relative to the entry cue, distinguish remaining
look-ahead and give the relation between tempo and beat duration.
[The authoring example](https://www.audiokinetic.com/download/documents/WwiseProjectAdventure_en.pdf#page=170)
distinguishes beat, bar and grid sync. These references motivate a
testable entry-relative model. They cannot establish a particular game's
sample rounding, timing of switch requests or choice between bank rows.

* Both clocks use the source segment's inherited meter. `entry-bpm` takes
  60 / tempo seconds per beat. `entry-quarter` tests the alternative that
  tempo counts quarters and the denominator defines the beat unit, scaling
  the period by 4 / denominator. The two models coincide in 4/4. Neither
  uses the grid offset or period as the beat clock.
* `request_frame`, `ready_frame` and `beat_frame` count samples from entry.
  The readiness delay is an explicit assumption. The track look-ahead is
  informational and is never added a second time. The experiment chooses
  the first beat strictly after readiness, rounding each rational beat
  position once to the nearest frame (ties to even).
* `entry_frame`, `sync_frame`, `fade_start` and exclusive `fade_end` count
  from the start of the recipe, including the source pre-entry.
  `end` places the fade end at sync plus the signed offset. `start` places
  the beginning there. The fade must fit in the source and start at or
  after sync. The curve uses the experimental interpolation model.
* Compare requests on either side of a beat boundary. To distinguish
  models in a controlled playback trace, record the requested row's
  source and destination keys, segment position at request, remaining
  look-ahead, beat callbacks and the destination entry. PCM tests verify
  rendering against the chosen schedule, independently of runtime timing.

### Manual requests during repeated playback

An infinite first leaf can now play a finite number of times before an
explicit switch. Keep the original command and add **all four** repeat
options. The switch and playlist rows are separate zero-based indices.
Inspect the source playlist's own `pRules` to choose its internal repeat.
The following example uses a synthetic bank with 14,400 frames per repeat
and 7,200 frames of pre-entry at 48 kHz.

    python -m wwiser.generator.txtp.wmusic_nextbeat music.bnk --switch 100 --rule-index 1 --source-item 602 --request-frame 14200 --ready-delay-frames 200 --clock entry-bpm --fade-offset-model end --repeat-rule-index 1 --beat-phase restart --repeat-fade-offset-model end --overlap-model live --media-dir WEM --cli /path/to/vgmstream-cli

Here the request precedes the second entry by 200 frames. Preparation
ends exactly on that entry. The strict next beat at 300 BPM is 9,600
frames later, at output frame 31,200. The previous copy is fading out,
the second is active and the third has begun its pre-entry. The ending
starts once at 31,200. The output is finite and has no loop tags.

* `--repeat-rule-index` must match the selected segment back to itself.
  An explicitly chosen wildcard is allowed. The report lists all matching
  repeat rows separately from the matching switch rows. Only direct
  exit-to-entry repeats with both pre-entry and post-exit enabled are
  supported. The first leaf must have a fixed infinite count. Later
  siblings are never selected. All single-bank switch restrictions above
  still apply.
* `--beat-phase restart` resets the beat clock at each entry. Each entry
  is eligible as local beat zero, including when the loop contains a
  fractional number of beats. `continuous` counts rational beat positions
  from the first entry. Both use the chosen `--clock` and select the first
  rounded beat strictly after request plus delay. The delay is applied once
  even if readiness crosses several iterations. Neither track's reported
  look-ahead is added automatically.
* `--repeat-fade-offset-model end|start` places repeat envelopes independently
  of the switch's `--fade-offset-model`. The first copy has no inbound fade.
  A repeat fade-out beginning before exit is rejected because cancelling
  an already running fade would need another hypothesis. Natural source
  ends can truncate individual envelopes without compressing their slopes.
  At least one switched voice must reach the switch fade end.
* `--overlap-model` selects how the switch affects the source voices.
  All three models retain pre-entry audio that began before sync, including
  its own inbound fade. The destination never receives the source fade.

| Model | Schedule new starts and internal exits strictly before | Previous post-exit tails |
| --- | --- | --- |
| `tails` | Switch sync | Finish independently, even past the ending |
| `live` | Switch sync | Multiply the switch fade by the existing gain |
| `running` | Switch fade end | Multiply both fades and continue scheduling repeats |

For `tails` and `live`, a switch exactly at exit supersedes the repeat
fade-out at that exit. No voice starts on the cutoff frame. For `running`,
a voice starting during the switch fade joins at its elapsed gain. These
are explicit scheduling hypotheses. The finite arrangement is bounded by
the existing instance, layer and compiled timeline limits.

`request_frame`, `ready_frame` and `beat_frame` remain relative to the
first entry. Zero-based iterations use the integer period X − E.
`beat_number` is local for `restart` and global for `continuous`.
`active_before_sync` describes the preceding sample, so it can differ
from `beat_iteration` at an exact boundary. Each `source_instances` row
gives absolute output coordinates, its role immediately before sync,
its nominal cues, its exclusive scheduled end and applied envelopes.

[Audiokinetic's active segment query](https://github.com/audiokinetic/WwiseIncludes/blob/be96b3af20bf27647f458bac10d973a63cd75e02/SDK/include/AK/MusicEngine/Common/AkMusicEngine.h#L86-L103)
distinguishes a single active segment from overlapping pre-entry audio.
[The authoring guide](https://www.audiokinetic.com/download/documents/WwiseProjectAdventure_en.pdf#page=170)
describes when the source can reach its post-exit. Neither establishes
how a particular engine build handles already scheduled repeats at switch
time. To distinguish the models, compare requests bracketing entry, one
during a previous tail, and one whose fade crosses the next pre-entry.
Use beat and entry callbacks plus an audio-frame clock and distinguishable
voice signals. Millisecond position queries alone cannot resolve one-frame
differences. The [synthetic PCM checks](tests/test_music_decoder_nextbeat_repeat.py)
cover seek, reset and partition cuts. These results convey no automatic
eligibility or proof of game runtime equivalence.
