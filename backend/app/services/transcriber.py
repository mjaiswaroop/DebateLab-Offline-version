"""Local Speech-to-Text transcriber using faster-whisper.

Runs 100% on-device (CPU/GPU) with zero internet access once the model weights are loaded.
"""

import io
import os
import logging
from typing import Tuple, List
import tempfile

logger = logging.getLogger(__name__)

# Global lazy-loaded Whisper model instance
_whisper_model = None


def get_whisper_model(model_size: str = "base"):
    """Lazy loads the faster-whisper model on CPU."""
    global _whisper_model
    if _whisper_model is None:
        try:
            import av
            from faster_whisper import WhisperModel

            # PyAV >= 19 removed the `metadata_errors` kwarg that faster-whisper 1.2.1 passes
            if not getattr(av.open, "_crossex_patched", False):
                _orig_av_open = av.open

                def _patched_av_open(*args, **kwargs):
                    kwargs.pop("metadata_errors", None)
                    return _orig_av_open(*args, **kwargs)

                _patched_av_open._crossex_patched = True  # type: ignore[attr-defined]
                av.open = _patched_av_open

            logger.info("Initializing faster-whisper model: %s (device=cpu, compute_type=int8)", model_size)
            # Use int8 quantization for minimal RAM (< 300MB) and fast CPU execution
            _whisper_model = WhisperModel(model_size, device="cpu", compute_type="int8")
        except Exception as e:
            logger.error("Failed to load faster-whisper: %s", e)
            _whisper_model = None
    return _whisper_model


def transcribe_audio_bytes(audio_bytes: bytes, suffix: str = ".webm") -> Tuple[str, List[dict]]:
    """Transcribes in-memory audio bytes to text and word-level segment metadata."""
    model = get_whisper_model("base")
    if model is None:
        logger.warning("faster-whisper not available; falling back to empty transcript")
        return "", []

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(audio_bytes)
        tmp_path = tmp.name

    try:
        segments, info = model.transcribe(tmp_path, beam_size=5, vad_filter=True, word_timestamps=True)
        text_segments = []
        pauses_detected: List[dict] = []
        prev_end: float | None = None

        for segment in segments:
            text_segments.append(segment.text.strip())
            words = getattr(segment, "words", None) or []
            if words:
                for w in words:
                    if prev_end is not None and (w.start - prev_end) >= 0.6:
                        pauses_detected.append({
                            "start_ms": int(prev_end * 1000),
                            "duration_ms": int((w.start - prev_end) * 1000),
                        })
                    prev_end = w.end
            else:
                if prev_end is not None and (segment.start - prev_end) >= 0.6:
                    pauses_detected.append({
                        "start_ms": int(prev_end * 1000),
                        "duration_ms": int((segment.start - prev_end) * 1000),
                    })
                prev_end = segment.end

        full_text = " ".join(text_segments).strip()
        logger.info("Local transcription complete: detected language=%s, duration=%.2fs, text_len=%d, pauses=%d",
                    info.language, info.duration, len(full_text), len(pauses_detected))
        return full_text, pauses_detected
    except Exception as e:
        logger.error("Error during local transcription: %s", e)
        return "", []
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

