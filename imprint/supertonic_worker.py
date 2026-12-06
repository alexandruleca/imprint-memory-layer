"""Private subprocess entry point for Echo's optional Supertonic environment."""
import json
import struct
import sys
from importlib.metadata import version

SDK_VERSION = "1.3.1"
INPUT_RATE = 44100
MAX_SAMPLES = 60 * INPUT_RATE
STYLES = {"echo": "M1", "iris": "F1", "kai": "M2"}
LANGUAGES = {"auto": "na", "en": "en", "ro": "ro"}


def main() -> None:
    if version("supertonic") != SDK_VERSION:
        raise ValueError(f"Supertonic {SDK_VERSION} is required")
    import numpy as np
    from supertonic import TTS

    output = sys.stdout.buffer
    tts = TTS(model_dir=sys.argv[1], auto_download=False,
              intra_op_num_threads=int(sys.argv[2]), inter_op_num_threads=1)
    if tts.sample_rate != INPUT_RATE:
        raise ValueError("Unexpected Supertonic audio rate")
    styles = {look: tts.get_voice_style(style) for look, style in STYLES.items()}
    output.write(b"ready\n")
    output.flush()
    for line in sys.stdin.buffer:
        phrase, look, language = json.loads(line)
        if not isinstance(phrase, str) or not 1 <= len(phrase) <= 240:
            raise ValueError("Invalid Supertonic phrase")
        waveform, duration = tts.synthesize(phrase, styles[look], lang=LANGUAGES[language])
        count = round(float(duration[0]) * INPUT_RATE)
        samples = np.asarray(waveform, dtype="<f4").ravel()[:count]
        if not 0 < samples.size <= MAX_SAMPLES or not np.isfinite(samples).all():
            raise ValueError("Invalid Supertonic audio")
        output.write(struct.pack("<I", samples.size))
        output.write(samples.tobytes())
        output.flush()


if __name__ == "__main__":
    main()
