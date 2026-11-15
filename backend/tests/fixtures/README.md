# Test Audio Fixtures Documentation

This directory contains test audio fixtures used strictly for automated reliability and security testing (validating audio decoding libraries, magic bytes, container verification, and header tampering).

None of these fixtures represent actual LUGIA recordings, transcripts, or conversational voice recordings.

## Fixture Provenance:

1. `valid_sample.wav`:
   - Provenance: Synthetically generated pure 440Hz sine wave tone.
   - Format: RIFF standard WAV PCM 16-bit mono @ 16,000 Hz, 1.0 second duration.
   - Generator: Python built-in standard library `wave` and `math` modules.
   - Purpose: Validating audio container integrity, decodability, samplerate detection, and end-to-end upload flow.
