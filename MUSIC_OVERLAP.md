# Experimental music overlap auditions

This branch does not replace normal TXTP generation. Run wwiser with
`-g --music-overlap` to export authored playlist tree metadata next to
generated TXTPs. Use `-gd` if duplicate elimination hides a desired variant.

From the source checkout, run:

    python -m unittest discover -s tests -v
    python -m wwiser.generator.txtp.wmusic_overlap --help

To create a separate recipe from one of the exported manifests:

    python -m wwiser.generator.txtp.wmusic_overlap INPUT.txtp.overlap.json --playlist PLAYLIST_ID --segments SOURCE_SEGMENT_ID DEST_SEGMENT_ID --media-dir LOCAL_MEDIA_DIRECTORY --cli VGMSTREAM_CLI --output audition.txtp

Use a single segment ID and add `--loop` for a repeating audition.
IDs refer to HIRC segments rather than WEM IDs. An optional local
`--media-map` JSON object maps numerical media IDs to filenames relative
to the media directory. Put output and media on the same drive.

The scheduler supports explicitly chosen finite sequences and single-segment
loops, a unique direct playlist rule, exit-to-entry sync, zero transition fades,
stereo sources of equal decoded sample rate, and one non-automated clip spanning
each segment with no source repetition. It does not reproduce random choices or
infer cross-playlist/switch transitions, ancestor-rule precedence, start/stop
behavior, bridges, marker filters, jump targets, or inherited state behavior.
Ambiguous rules and unsupported cases are rejected. The original TXTP is retained.

The opt-in metadata export and CLI need end-to-end testing on a complete checkout.
Do not mistake unit tests or generated sample coordinates for a new PCM comparison.

Use local media only. Never commit banks, WEMs, PCCs, extracted audio, generated
manifests or game-specific regression data.
