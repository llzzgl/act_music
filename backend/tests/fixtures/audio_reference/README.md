# Audio reference fixtures

The automated checks in `backend/evaluation/audio_validator.py` need real WAV
files, but committed audio would duplicate the rendered artifacts and bloat the
repository. The reference files are therefore generated into `storage/audio/`
and referenced from `docs/listening-checklist.md`:

| File | Pattern |
| --- | --- |
| `storage/audio/poc-block-C-80bpm.wav` | block chords |
| `storage/audio/poc-arpeggio-C-80bpm.wav` | arpeggio |
| `storage/audio/poc-bass_chord-C-80bpm.wav` | bass + chord |

Regenerate them with:

```powershell
python -m backend.cli.main --pattern all
```

Synthetic WAV files for unit tests (clean tone, clipped, silent, short) are
written into a temporary directory by `backend/tests/test_evaluation.py`; they
are not fixtures and are not committed.
