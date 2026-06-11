import argparse
import ctypes
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import wave
from concurrent.futures import Future, ThreadPoolExecutor


from app_windows import run_corrections_gui, run_dashboard_gui, run_history_gui
from corrections_store import CorrectionStore
from history_store import HistoryStore
from native_hotkey import NativeCtrlWinHotkey
from status_overlay import StatusOverlay
from tray_helpers import resolve_icon_path, truncate_for_notification
from windows_helpers import install_whisper_ffmpeg_no_window_patch, popen_hidden, run_hidden, wait_for_process_exit


def default_app_dir() -> Path:
    override = os.environ.get("WISPR_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return (Path.home() / "wispr-ptbr").resolve()
    return Path(__file__).resolve().parent


APP_DIR = default_app_dir()
DEFAULT_CONFIG_PATH = APP_DIR / "config.json"
MUTEX_NAME = "Local\\WisprWhisperPTBR"
ERROR_ALREADY_EXISTS = 183


def load_config(path: Path) -> dict:
    defaults = {
        "model": "base",
        "backend": "faster-whisper",
        "compute_type": "int8",
        "cpu_threads": 8,
        "beam_size": 1,
        "language": "pt",
        "task": "transcribe",
        "initial_prompt": "Transcrição natural em português brasileiro. Use pontuação clara. Preserve termos técnicos, nomes de produtos, atalhos de teclado, comandos e expressões em inglês quando forem falados. Prefira grafias cadastradas no dicionário quando fizerem sentido.",
        "hotkeys": ["ctrl+windows"],
        "hotkey_mode": "native_hook",
        "suppress_hotkey": True,
        "log_hotkey_events": False,
        "preload_model": True,
        "compute_device": "auto",
        "min_record_seconds": 0.35,
        "max_record_seconds": 180,
        "beep": True,
        "paste": True,
        "paste_suffix": "",
        "preserve_clipboard": True,
        "clipboard_restore_delay_seconds": 0.8,
        "paste_delay_seconds": 0.06,
        "keep_recordings": False,
        "recordings_dir": str(APP_DIR / "recordings"),
        "log_file": str(APP_DIR / "logs" / "wispr.log"),
        "history_enabled": True,
        "history_db": str(APP_DIR / "history.sqlite3"),
        "tray_enabled": True,
        "tray_icon": str(APP_DIR / "app.ico"),
        "show_notifications": True,
        "overlay_enabled": True,
        "overlay_position": "bottom_center",
        "overlay_opacity": 0.88,
        "overlay_width": 96,
        "overlay_height": 32,
        "overlay_margin": 16,
        "corrections_file": str(APP_DIR / "corrections.json"),
        "extra_path": [],
        "input_device": None,
        "sample_rate": None,
        "channels": 1,
        "temperature": 0,
        "condition_on_previous_text": False,
        "vad_filter": True,
        "vad_parameters": {
            "threshold": 0.5,
            "min_silence_duration_ms": 700,
            "speech_pad_ms": 250,
        },
        "repetition_penalty": 1.12,
        "no_repeat_ngram_size": 3,
        "collapse_repeated_words": True,
        "repetition_collapse_min_run": 4,
        "repetition_collapse_keep": 1,
        "no_speech_threshold": 0.6,
        "logprob_threshold": -1.0,
        "compression_ratio_threshold": 2.4,
        "pause_chunking_enabled": True,
        "pause_chunk_silence_seconds": 1.0,
        "pause_chunk_silence_rms": 0.008,
        "pause_chunk_min_seconds": 3.0,
        "pause_chunk_max_seconds": 22.0,
        "pause_chunk_group_segments": 2,
        "pause_chunk_group_min_seconds": 4.5,
        "pause_chunk_context_words": 18,
    }
    if path.exists():
        with path.open("r", encoding="utf-8-sig") as f:
            user_cfg = json.load(f)
        defaults.update(user_cfg)
    return defaults


def setup_logging(config: dict, console: bool = False) -> logging.Logger:
    log_path = Path(config["log_file"])
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("wispr")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    file_handler = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(file_handler)
    if console:
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(stream_handler)
    return logger


def apply_extra_path(config: dict) -> None:
    parts = []
    for item in config.get("extra_path", []):
        if item and Path(item).exists():
            parts.append(str(Path(item)))
    if parts:
        os.environ["PATH"] = os.pathsep.join(parts + [os.environ.get("PATH", "")])


def acquire_single_instance(logger: logging.Logger):
    if os.name != "nt":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    last_error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if last_error == ERROR_ALREADY_EXISTS:
        logger.info("Outra instância já está rodando; encerrando esta.")
        return None
    return handle


def beep(config: dict, kind: str) -> None:
    if not config.get("beep", True) or os.name != "nt":
        return
    try:
        import winsound
        tones = {
            "ready": (1000, 90),
            "start": (740, 80),
            "stop": (920, 80),
            "done": (1180, 90),
            "cancel": (520, 70),
            "busy": (430, 80),
            "error": (260, 220),
        }
        freq, duration = tones.get(kind, tones["ready"])
        winsound.Beep(freq, duration)
    except Exception:
        pass


class AudioRecorder:
    def __init__(self, config: dict, logger: logging.Logger, level_callback=None, segment_callback=None):
        self.config = config
        self.logger = logger
        self.level_callback = level_callback
        self.segment_callback = segment_callback
        self.stream = None
        self.frames = []
        self.segment_frames = []
        self.sample_rate = None
        self.channels = None
        self.started_at = None
        self.lock = threading.Lock()
        self._last_level_at = 0.0
        self._segment_started_at = None
        self._last_voice_at = None
        self._segment_has_voice = False
        self._segment_index = 0
        self._segment_save_threads = []

    def _default_input_info(self):
        import sounddevice as sd
        device = self.config.get("input_device")
        if device is None:
            return sd.query_devices(kind="input")
        return sd.query_devices(device, kind="input")

    def _chunking_enabled(self) -> bool:
        return bool(self.config.get("pause_chunking_enabled", False)) and self.segment_callback is not None

    def _segment_duration(self, chunks: list) -> float:
        if not chunks:
            return 0.0
        total_samples = sum(int(getattr(chunk, "shape", [len(chunk)])[0]) for chunk in chunks)
        return total_samples / float(self.sample_rate or 48000)

    def _save_chunks_to_wav(self, chunks: list, *, prefix: str) -> tuple[Path | None, float]:
        import numpy as np
        if not chunks:
            return None, 0.0
        audio = np.concatenate(chunks).astype("float32", copy=False)
        if audio.size == 0:
            return None, 0.0
        duration = audio.shape[0] / float(self.sample_rate or 48000)
        recordings_dir = Path(self.config["recordings_dir"])
        recordings_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        wav_path = recordings_dir / f"{prefix}-{stamp}-{int(time.time() * 1000) % 100000:05d}.wav"
        audio = np.clip(audio, -1.0, 1.0)
        pcm = (audio * 32767.0).astype("<i2")
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(self.sample_rate or 48000))
            wf.writeframes(pcm.tobytes())
        return wav_path, duration

    def _reset_segment_locked(self, now: float) -> None:
        self.segment_frames = []
        self._segment_started_at = now
        self._last_voice_at = None
        self._segment_has_voice = False

    def _take_segment_locked(self, *, final: bool, reason: str, now: float) -> tuple[list, int, str] | None:
        if not self._chunking_enabled() or not self.segment_frames:
            return None
        chunks = list(self.segment_frames)
        duration = self._segment_duration(chunks)
        min_seconds = float(self.config.get("pause_chunk_min_seconds", 3.0) or 3.0)
        if not final and duration < min_seconds:
            return None
        if final and not self._segment_has_voice and duration < min_seconds:
            self._reset_segment_locked(now)
            return None
        self._segment_index += 1
        index = self._segment_index
        self._reset_segment_locked(now)
        return chunks, index, reason

    def _emit_segment(self, chunks: list, index: int, reason: str, *, final: bool, block: bool = False) -> None:
        def save_and_callback() -> None:
            try:
                audio_path, duration = self._save_chunks_to_wav(chunks, prefix=f"wispr-seg{index:03d}")
                if audio_path and duration > 0 and self.segment_callback:
                    self.logger.info(
                        "Segmento pronto para transcrição: index=%s duration=%.2fs reason=%s final=%s path=%s",
                        index,
                        duration,
                        reason,
                        final,
                        audio_path,
                    )
                    self.segment_callback(audio_path, duration, index, final, reason)
            except Exception as exc:
                self.logger.exception("Falha ao salvar segmento de áudio: %s", exc)

        if block:
            save_and_callback()
        else:
            thread = threading.Thread(target=save_and_callback, name=f"wispr-segment-save-{index}", daemon=True)
            with self.lock:
                self._segment_save_threads.append(thread)
            thread.start()

    def wait_for_segment_saves(self) -> None:
        with self.lock:
            threads = list(self._segment_save_threads)
            self._segment_save_threads = []
        for thread in threads:
            try:
                thread.join(timeout=5.0)
            except RuntimeError:
                pass

    def _callback(self, indata, frames, time_info, status):
        import numpy as np
        if status:
            self.logger.warning("Audio input status: %s", status)
        data = np.asarray(indata, dtype="float32")
        if data.ndim == 2:
            data = data.mean(axis=1)
        data_copy = data.copy()
        now = time.time()
        rms = float(np.sqrt(np.mean(np.square(data_copy)))) if data_copy.size else 0.0
        segment_to_emit = None
        with self.lock:
            self.frames.append(data_copy)
            if self._chunking_enabled():
                if self._segment_started_at is None:
                    self._reset_segment_locked(now)
                self.segment_frames.append(data_copy)
                silence_threshold = float(self.config.get("pause_chunk_silence_rms", 0.008) or 0.008)
                silence_seconds = float(self.config.get("pause_chunk_silence_seconds", 0.85) or 0.85)
                max_seconds = float(self.config.get("pause_chunk_max_seconds", 18.0) or 18.0)
                if rms >= silence_threshold:
                    self._last_voice_at = now
                    self._segment_has_voice = True
                elapsed = self._segment_duration(self.segment_frames)
                silence_elapsed = now - (self._last_voice_at or now)
                if self._segment_has_voice and elapsed >= max_seconds:
                    segment_to_emit = self._take_segment_locked(final=False, reason="max_chunk_seconds", now=now)
                elif self._segment_has_voice and silence_elapsed >= silence_seconds:
                    segment_to_emit = self._take_segment_locked(final=False, reason="pause_detected", now=now)
        if segment_to_emit:
            chunks, index, reason = segment_to_emit
            self._emit_segment(chunks, index, reason, final=False, block=False)
        if self.level_callback and now - self._last_level_at >= 0.05:
            self._last_level_at = now
            try:
                self.level_callback(min(1.0, max(0.0, rms * 18.0)))
            except Exception:
                pass

    def start(self) -> None:
        import sounddevice as sd
        device = self.config.get("input_device")
        info = self._default_input_info()
        max_channels = int(info.get("max_input_channels") or 1)
        requested_channels = int(self.config.get("channels") or 1)
        channels_to_try = []
        for ch in [requested_channels, 1, min(2, max_channels), max_channels]:
            if ch >= 1 and ch <= max_channels and ch not in channels_to_try:
                channels_to_try.append(ch)
        sample_rate = self.config.get("sample_rate")
        if sample_rate is None:
            sample_rate = int(float(info.get("default_samplerate") or 48000))
        else:
            sample_rate = int(sample_rate)
        last_error = None
        with self.lock:
            self.frames = []
            self._reset_segment_locked(time.time())
            self._segment_index = 0
        for channels in channels_to_try:
            try:
                self.stream = sd.InputStream(
                    samplerate=sample_rate,
                    device=device,
                    channels=channels,
                    dtype="float32",
                    callback=self._callback,
                    blocksize=0,
                    latency="low",
                )
                self.stream.start()
                self.sample_rate = sample_rate
                self.channels = channels
                self.started_at = time.time()
                with self.lock:
                    self._reset_segment_locked(self.started_at)
                self.logger.info("Gravação iniciada: sample_rate=%s channels=%s device=%s", sample_rate, channels, device)
                return
            except Exception as exc:
                last_error = exc
                self.logger.warning("Falha ao abrir microfone com %s canal(is): %s", channels, exc)
                try:
                    if self.stream:
                        self.stream.close()
                finally:
                    self.stream = None
        raise RuntimeError(f"Não consegui abrir o microfone: {last_error}")

    def stop_and_save(self) -> tuple[Path | None, float]:
        if not self.stream:
            return None, 0.0
        try:
            self.stream.stop()
            self.stream.close()
        finally:
            self.stream = None
        duration = time.time() - (self.started_at or time.time())
        final_segment = None
        with self.lock:
            chunks = list(self.frames)
            self.frames = []
            if self._chunking_enabled():
                final_segment = self._take_segment_locked(final=True, reason="hotkey_released", now=time.time())
        if final_segment:
            seg_chunks, index, reason = final_segment
            self._emit_segment(seg_chunks, index, reason, final=True, block=True)
            self.wait_for_segment_saves()
            self.logger.info("Gravação segmentada finalizada: %.2fs", duration)
            return None, duration
        if self._chunking_enabled():
            self.wait_for_segment_saves()
            self.logger.info("Gravação segmentada finalizada sem fala útil: %.2fs", duration)
            return None, duration
        audio_path, saved_duration = self._save_chunks_to_wav(chunks, prefix="wispr")
        if audio_path:
            self.logger.info("Gravação salva: %s (%.2fs)", audio_path, duration)
        return audio_path, duration or saved_duration


class WhisperEngine:
    def __init__(self, config: dict, logger: logging.Logger):
        self.config = config
        self.logger = logger
        self.model = None
        self.device = None
        self.backend = None
        self.lock = threading.Lock()

    def _pick_device(self) -> str:
        requested = str(self.config.get("compute_device") or "auto").lower()
        if requested != "auto":
            return requested
        try:
            import torch
            return "cuda" if torch.cuda.is_available() else "cpu"
        except Exception:
            return "cpu"

    def _prompt(self, context_text: str | None = None) -> tuple[CorrectionStore, str | None]:
        correction_store = get_correction_store(self.config)
        prompt_parts = [self.config.get("initial_prompt") or ""]
        prompt_addendum = correction_store.prompt_addendum()
        if prompt_addendum:
            prompt_parts.append(prompt_addendum)
        clean_context = " ".join(str(context_text or "").split())
        if clean_context:
            prompt_parts.append(
                "Contexto imediatamente anterior, apenas para manter concordância e sentido; não repita esse texto: "
                + clean_context
                + "."
            )
        prompt = " ".join(part for part in prompt_parts if part).strip() or None
        return correction_store, prompt

    def load(self):
        with self.lock:
            if self.model is not None:
                return self.model
            self.device = self._pick_device()
            self.backend = str(self.config.get("backend") or "openai-whisper").lower()
            model_name = self.config.get("model", "base")
            cpu_threads = int(self.config.get("cpu_threads") or 0)

            if self.backend in {"faster-whisper", "faster"}:
                try:
                    from faster_whisper import WhisperModel
                    compute_type = str(self.config.get("compute_type") or ("float16" if self.device == "cuda" else "int8"))
                    kwargs = {
                        "device": self.device,
                        "compute_type": compute_type,
                        "num_workers": int(self.config.get("num_workers") or 1),
                    }
                    if self.device == "cpu" and cpu_threads > 0:
                        kwargs["cpu_threads"] = cpu_threads
                    self.logger.info(
                        "Carregando faster-whisper model=%s device=%s compute_type=%s cpu_threads=%s",
                        model_name,
                        self.device,
                        compute_type,
                        kwargs.get("cpu_threads", "auto"),
                    )
                    self.model = WhisperModel(model_name, **kwargs)
                    self.logger.info("faster-whisper carregado.")
                    return self.model
                except Exception as exc:
                    self.logger.exception("Falha ao carregar faster-whisper; fallback para openai-whisper: %s", exc)
                    self.backend = "openai-whisper"

            import whisper
            install_whisper_ffmpeg_no_window_patch(self.logger)
            if self.device == "cpu" and cpu_threads > 0:
                try:
                    import torch
                    torch.set_num_threads(cpu_threads)
                except Exception:
                    pass
            self.logger.info("Carregando openai-whisper model=%s device=%s", model_name, self.device)
            self.model = whisper.load_model(model_name, device=self.device)
            self.logger.info("openai-whisper carregado.")
            return self.model

    def transcribe(self, audio_path: Path, context_text: str | None = None) -> str:
        model = self.load()
        correction_store, prompt = self._prompt(context_text=context_text)
        language = self.config.get("language") or None
        task = self.config.get("task") or "transcribe"
        temperature = self.config.get("temperature", 0)

        if self.backend in {"faster-whisper", "faster"}:
            vad_parameters = self.config.get("vad_parameters")
            if not isinstance(vad_parameters, dict):
                vad_parameters = None
            segments, _info = model.transcribe(
                str(audio_path),
                language=language,
                task=task,
                initial_prompt=prompt,
                temperature=temperature,
                condition_on_previous_text=bool(self.config.get("condition_on_previous_text", False)),
                beam_size=int(self.config.get("beam_size") or 1),
                repetition_penalty=float(self.config.get("repetition_penalty", 1.0)),
                no_repeat_ngram_size=int(self.config.get("no_repeat_ngram_size", 0) or 0),
                vad_filter=bool(self.config.get("vad_filter", False)),
                vad_parameters=vad_parameters,
                no_speech_threshold=float(self.config.get("no_speech_threshold", 0.6)),
                log_prob_threshold=float(self.config.get("logprob_threshold", -1.0)),
                compression_ratio_threshold=float(self.config.get("compression_ratio_threshold", 2.4)),
            )
            text = " ".join(segment.text.strip() for segment in segments).strip()
        else:
            fp16 = self.device == "cuda"
            options = {
                "language": language,
                "task": task,
                "initial_prompt": prompt,
                "temperature": temperature,
                "condition_on_previous_text": bool(self.config.get("condition_on_previous_text", False)),
                "no_speech_threshold": self.config.get("no_speech_threshold", 0.6),
                "logprob_threshold": self.config.get("logprob_threshold", -1.0),
                "compression_ratio_threshold": self.config.get("compression_ratio_threshold", 2.4),
                "fp16": fp16,
                "verbose": False,
            }
            result = model.transcribe(str(audio_path), **options)
            text = (result.get("text") or "").strip()

        text = normalize_text(text, self.config)
        return correction_store.apply(text)


def collapse_repeated_word_runs(text: str, *, min_run: int = 4, keep: int = 1) -> str:
    """Collapse Whisper hallucination loops like 'oi, oi, oi, oi'.

    min_run is the total repeated-word run length that triggers cleanup.
    keep controls how many occurrences remain when cleanup triggers.
    """
    clean = str(text or "")
    min_run = max(2, int(min_run or 4))
    keep = max(0, min(int(keep or 1), min_run))
    word = r"[0-9A-Za-zÀ-ÖØ-öø-ÿ_]+"
    pattern = re.compile(
        rf"(?<![0-9A-Za-zÀ-ÖØ-öø-ÿ_])(?P<word>{word})(?P<tail>(?:\s*[,;:.!?]*\s+(?P=word)(?![0-9A-Za-zÀ-ÖØ-öø-ÿ_])){{{min_run - 1},}})",
        re.IGNORECASE,
    )

    def replace(match: re.Match) -> str:
        repeated_word = match.group("word")
        if keep <= 0:
            return ""
        return ", ".join([repeated_word] * keep)

    previous = None
    while previous != clean:
        previous = clean
        clean = pattern.sub(replace, clean)
    clean = re.sub(r"\s+([,.;:!?])", r"\1", clean)
    clean = re.sub(r"([,.;:!?]){2,}", r"\1", clean)
    clean = re.sub(r"\s{2,}", " ", clean).strip()
    return clean


def normalize_text(text: str, config: dict) -> str:
    text = " ".join(str(text or "").split())
    if config.get("collapse_repeated_words", True):
        text = collapse_repeated_word_runs(
            text,
            min_run=int(config.get("repetition_collapse_min_run", 4) or 4),
            keep=int(config.get("repetition_collapse_keep", 1) or 1),
        )
    suffix = config.get("paste_suffix", "")
    if text and suffix:
        text += suffix
    return text


def get_history_store(config: dict) -> HistoryStore:
    return HistoryStore(Path(config.get("history_db") or (APP_DIR / "history.sqlite3")))


def get_correction_store(config: dict) -> CorrectionStore:
    return CorrectionStore(Path(config.get("corrections_file") or (APP_DIR / "corrections.json")))


def save_transcription_history(
    *,
    config: dict,
    logger: logging.Logger,
    text: str,
    duration: float,
    audio_path: Path | None,
    pasted: bool,
) -> None:
    if not config.get("history_enabled", True) or not text:
        return
    try:
        source_audio = str(audio_path) if audio_path and config.get("keep_recordings", False) else None
        row_id = get_history_store(config).add(
            text=text,
            duration_seconds=duration,
            model=str(config.get("model") or ""),
            language=str(config.get("language") or ""),
            source_audio=source_audio,
            pasted=pasted,
        )
        logger.info("Transcrição salva no histórico: id=%s", row_id)
    except Exception as exc:
        logger.exception("Não consegui salvar histórico de transcrição: %s", exc)


class ChunkedTranscriptionSession:
    """Serializa transcrição de segmentos enquanto a gravação continua.

    Pausas do microfone ainda viram cortes de áudio, mas os cortes curtos são
    agrupados antes de chamar o Whisper. Isso preserva mais contexto sem voltar
    para o modo lento de transcrever a fala inteira só no final.
    """

    def __init__(self, *, config: dict, logger: logging.Logger, engine: WhisperEngine):
        self.config = config
        self.logger = logger
        self.engine = engine
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wispr-chunk-transcribe")
        self.lock = threading.Lock()
        self.items: list[dict] = []
        self.pending_segments: list[dict] = []
        self.completed_parts: list[str] = []
        self.closed = False
        self._group_index = 0

    def _group_segments_target(self) -> int:
        return max(1, int(self.config.get("pause_chunk_group_segments") or 1))

    def _group_min_seconds(self) -> float:
        return max(0.0, float(self.config.get("pause_chunk_group_min_seconds") or 0.0))

    def _pending_duration_locked(self) -> float:
        return sum(float(item.get("duration") or 0.0) for item in self.pending_segments)

    def _should_flush_pending_locked(self, *, final: bool, reason: str) -> bool:
        if not self.pending_segments:
            return False
        if final or reason == "max_chunk_seconds":
            return True
        if len(self.pending_segments) >= self._group_segments_target():
            return True
        min_seconds = self._group_min_seconds()
        if min_seconds > 0 and self._pending_duration_locked() >= min_seconds:
            return True
        return self._group_segments_target() <= 1 and min_seconds <= 0

    def _flush_pending_locked(self, *, final: bool, reason: str) -> None:
        if not self.pending_segments:
            return
        segments = sorted(list(self.pending_segments), key=lambda item: item["index"])
        self.pending_segments = []
        self._group_index += 1
        group_index = self._group_index
        duration = sum(float(item.get("duration") or 0.0) for item in segments)
        start_index = segments[0]["index"]
        end_index = segments[-1]["index"]
        future = self.executor.submit(self._transcribe_group, segments, group_index, final, reason)
        self.items.append(
            {
                "index": start_index,
                "group_index": group_index,
                "duration": duration,
                "start_index": start_index,
                "end_index": end_index,
                "future": future,
            }
        )

    def enqueue(self, audio_path: Path, duration: float, index: int, final: bool, reason: str) -> None:
        with self.lock:
            if self.closed:
                try:
                    audio_path.unlink(missing_ok=True)
                except Exception:
                    pass
                return
            self.pending_segments.append(
                {"index": index, "duration": duration, "path": audio_path, "final": final, "reason": reason}
            )
            if self._should_flush_pending_locked(final=final, reason=reason):
                self._flush_pending_locked(final=final, reason=reason)

    def _context_text_locked(self) -> str | None:
        limit = int(self.config.get("pause_chunk_context_words") or 0)
        if limit <= 0 or not self.completed_parts:
            return None
        words = " ".join(part for part in self.completed_parts if part).split()
        if not words:
            return None
        return " ".join(words[-limit:])

    def _merge_group_audio(self, segments: list[dict], group_index: int) -> tuple[Path, bool]:
        if len(segments) == 1:
            return Path(segments[0]["path"]), False
        first_path = Path(segments[0]["path"])
        output_path = first_path.parent / f"wispr-group{group_index:03d}-{int(time.time() * 1000) % 100000:05d}.wav"
        with wave.open(str(first_path), "rb") as first_wav:
            params = first_wav.getparams()
        with wave.open(str(output_path), "wb") as out_wav:
            out_wav.setparams(params)
            for segment in segments:
                path = Path(segment["path"])
                with wave.open(str(path), "rb") as in_wav:
                    if in_wav.getparams()[:3] != params[:3]:
                        raise ValueError("Segmentos de áudio incompatíveis para agrupamento")
                    out_wav.writeframes(in_wav.readframes(in_wav.getnframes()))
        return output_path, True

    def _cleanup_group_audio(self, segments: list[dict], merged_path: Path, merged_created: bool) -> None:
        if self.config.get("keep_recordings", False):
            return
        paths = [Path(item["path"]) for item in segments]
        if merged_created:
            paths.append(merged_path)
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass

    def _transcribe_group(self, segments: list[dict], group_index: int, final: bool, reason: str) -> str:
        duration = sum(float(item.get("duration") or 0.0) for item in segments)
        started_at = time.perf_counter()
        merged_path: Path | None = None
        merged_created = False
        try:
            merged_path, merged_created = self._merge_group_audio(segments, group_index)
            with self.lock:
                context_text = self._context_text_locked()
            self.logger.info(
                "Transcrevendo grupo %s: segmentos=%s audio=%.2fs reason=%s final=%s context_words=%s path=%s",
                group_index,
                len(segments),
                duration,
                reason,
                final,
                len((context_text or "").split()),
                merged_path,
            )
            text = self.engine.transcribe(merged_path, context_text=context_text)
            text = text or ""
            with self.lock:
                if text:
                    self.completed_parts.append(text.strip())
            self.logger.info(
                "Grupo %s transcrito em %.2fs | chars=%s | audio=%.2fs",
                group_index,
                time.perf_counter() - started_at,
                len(text),
                duration,
            )
            return text
        finally:
            if merged_path is not None:
                self._cleanup_group_audio(segments, merged_path, merged_created)

    def has_segments(self) -> bool:
        with self.lock:
            return bool(self.items or self.pending_segments)

    def finish_text(self) -> str:
        with self.lock:
            self.closed = True
            if self.pending_segments:
                self._flush_pending_locked(final=True, reason="finish")
            items = sorted(list(self.items), key=lambda item: item["index"])
        parts = []
        for item in items:
            future: Future = item["future"]
            try:
                text = future.result()
            except Exception as exc:
                self.logger.exception("Falha ao transcrever grupo %s: %s", item.get("index"), exc)
                continue
            if text:
                parts.append(text.strip())
        self.executor.shutdown(wait=True, cancel_futures=False)
        text = " ".join(part for part in parts if part).strip()
        return normalize_text(text, {**self.config, "paste_suffix": ""})

    def shutdown(self) -> None:
        with self.lock:
            self.closed = True
            items = list(self.items)
            pending_segments = list(self.pending_segments)
            self.pending_segments = []
        for segment in pending_segments:
            try:
                Path(segment["path"]).unlink(missing_ok=True)
            except Exception:
                pass
        for item in items:
            future = item.get("future")
            if future and not future.done():
                future.cancel()
        self.executor.shutdown(wait=False, cancel_futures=True)


def paste_text(text: str, config: dict, logger: logging.Logger) -> None:
    if not text or not config.get("paste", True):
        return
    import keyboard
    import pyperclip
    previous = None
    preserve = bool(config.get("preserve_clipboard", True))
    if preserve:
        try:
            previous = pyperclip.paste()
        except Exception as exc:
            logger.warning("Não consegui ler clipboard anterior: %s", exc)
            preserve = False
    pyperclip.copy(text)
    time.sleep(float(config.get("paste_delay_seconds", 0.15)))
    keyboard.send("ctrl+v")
    logger.info("Texto colado (%s chars): %s", len(text), text[:200])
    if preserve:
        delay = float(config.get("clipboard_restore_delay_seconds", 0.8))
        def restore_clipboard():
            try:
                pyperclip.copy(previous or "")
            except Exception as exc:
                logger.warning("Não consegui restaurar clipboard: %s", exc)
        threading.Timer(delay, restore_clipboard).start()


def ffmpeg_ok() -> tuple[bool, str]:
    ffmpeg = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if not ffmpeg:
        return False, "ffmpeg não encontrado no PATH"
    try:
        proc = run_hidden([ffmpeg, "-version"], capture_output=True, text=True, timeout=10)
        first = (proc.stdout or proc.stderr).splitlines()[0] if (proc.stdout or proc.stderr) else ffmpeg
        return proc.returncode == 0, first
    except Exception as exc:
        return False, str(exc)


def backend_requires_ffmpeg(config: dict) -> bool:
    backend = str(config.get("backend") or "openai-whisper").lower()
    return backend not in {"faster-whisper", "faster"}


def get_running_wispr_processes() -> list[dict]:
    if os.name != "nt":
        return []
    script = f"""
$current = {os.getpid()}
Get-CimInstance Win32_Process | Where-Object {{
    $_.ProcessId -ne $current -and $_.CommandLine -and
    ($_.Name -in @('python.exe', 'pythonw.exe', 'WisprPTBR.exe', 'WisprPTBRConsole.exe')) -and (
        $_.CommandLine -like '*wispr_hotkey.py*' -or
        $_.Name -eq 'WisprPTBR.exe' -or
        $_.Name -eq 'WisprPTBRConsole.exe'
    ) -and -not ($_.CommandLine -match '--(history|history-gui|corrections-gui|app-gui|dashboard-gui|status|stop|self-test|list-devices|transcribe-file|restart-after-pid)')
}} | Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress
"""
    try:
        proc = run_hidden(["powershell.exe", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=15)
        raw = (proc.stdout or "").strip()
        if proc.returncode != 0 or not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, dict):
            return [data]
        return data if isinstance(data, list) else []
    except Exception:
        return []


def print_status() -> int:
    processes = get_running_wispr_processes()
    if not processes:
        print("Wispr PT-BR: parado")
        return 1
    print(f"Wispr PT-BR: rodando ({len(processes)} processo(s))")
    for proc in processes:
        print(f"- PID {proc.get('ProcessId')} | {proc.get('Name')} | {proc.get('CommandLine')}")
    return 0


def stop_running_wispr() -> int:
    processes = get_running_wispr_processes()
    if not processes:
        print("Nenhum processo Wispr PT-BR encontrado.")
        return 0
    ids = [str(proc.get("ProcessId")) for proc in processes if proc.get("ProcessId")]
    script = "$ids = @(" + ",".join(ids) + "); foreach ($id in $ids) { Stop-Process -Id $id -Force; Write-Host \"Wispr PT-BR parado. PID $id\" }"
    proc = run_hidden(["powershell.exe", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=20)
    print((proc.stdout or proc.stderr).strip())
    return proc.returncode


def print_history(config: dict, query: str | None = None, limit: int = 50) -> int:
    store = get_history_store(config)
    rows = store.search(query, limit=limit) if query else store.list(limit=limit)
    if not rows:
        print("Histórico vazio." if not query else f"Nenhuma transcrição encontrada para: {query}")
        return 0
    for row in rows:
        pasted = "colado" if row.get("pasted") else "não colado"
        duration = row.get("duration_seconds")
        duration_text = f"{duration:.1f}s" if isinstance(duration, (int, float)) else "?s"
        print(f"[{row['id']}] {row['created_at']} | {duration_text} | {pasted}")
        print(row["text"])
        print("")
    return 0


def add_quick_fix(config: dict, expression: str, *, update_latest_history: bool = False) -> int:
    correction_store = get_correction_store(config)
    try:
        source, target = correction_store.add_replacement_expression(expression)
    except ValueError as exc:
        print(f"Fix inválido: {exc}")
        return 2
    print(f"Fix salvo no dicionário: {source} -> {target}")
    if update_latest_history:
        history_store = get_history_store(config)
        rows = history_store.list(limit=1)
        if not rows:
            print("Histórico vazio; só salvei o fix no dicionário.")
            return 0
        row = rows[0]
        corrected_text = correction_store.apply(row.get("text") or "")
        if corrected_text and corrected_text != row.get("text"):
            history_store.update_text(int(row["id"]), corrected_text)
            print(f"Última transcrição atualizada: [{row['id']}] {corrected_text}")
        else:
            print("Última transcrição não mudou com esse fix.")
    return 0


def launch_self(args: list[str]) -> None:
    if getattr(sys, "frozen", False):
        cmd = [sys.executable] + args
    else:
        cmd = [sys.executable, str(Path(__file__).resolve())] + args
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    popen_hidden(cmd, cwd=str(APP_DIR), close_fds=True, creationflags=creationflags)


def run_restart_helper(parent_pid: int, logger: logging.Logger) -> int:
    logger.info("Restart helper aguardando PID %s encerrar.", parent_pid)
    wait_for_process_exit(parent_pid, timeout_seconds=12.0)
    time.sleep(0.35)
    launch_self([])
    logger.info("Restart helper relançou o Wispr PT-BR.")
    return 0


def open_path(path: str | Path, logger: logging.Logger) -> None:
    target = Path(path)
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception as exc:
        logger.exception("Não consegui abrir %s: %s", target, exc)
        show_message("Wispr PT-BR", f"Não consegui abrir:\n{target}\n\n{exc}")


def show_message(title: str, message: str) -> None:
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(None, str(message), str(title), 0x40)
            return
        except Exception:
            pass
    print(f"{title}: {message}")


def create_tray_image(config: dict):
    from PIL import Image, ImageDraw

    fallback_icon = APP_DIR / "app.ico"
    icon_path = resolve_icon_path(config, fallback_icon)
    if icon_path:
        try:
            image = Image.open(icon_path)
            image.load()
            return image.convert("RGBA").resize((64, 64))
        except Exception:
            pass

    image = Image.new("RGBA", (64, 64), (24, 24, 27, 255))
    draw = ImageDraw.Draw(image)
    draw.ellipse((8, 8, 56, 56), fill=(37, 99, 235, 255))
    draw.rectangle((28, 16, 36, 38), fill=(255, 255, 255, 255))
    draw.rounded_rectangle((22, 14, 42, 42), radius=8, outline=(255, 255, 255, 255), width=4)
    draw.line((32, 42, 32, 52), fill=(255, 255, 255, 255), width=4)
    draw.line((22, 52, 42, 52), fill=(255, 255, 255, 255), width=4)
    return image


def start_tray_icon(
    *,
    config: dict,
    logger: logging.Logger,
    status_provider,
    stop_callback,
    restart_callback,
    dashboard_callback,
    history_callback,
    corrections_callback,
):
    if not config.get("tray_enabled", True):
        return None
    try:
        import pystray
        from pystray import Menu, MenuItem
    except Exception as exc:
        logger.warning("Tray indisponível; continuando sem ícone de bandeja: %s", exc)
        return None

    def safe(action_name: str, fn):
        def wrapper(icon=None, item=None):
            try:
                fn(icon, item)
            except Exception as exc:
                logger.exception("Erro no menu tray %s: %s", action_name, exc)
                show_message("Wispr PT-BR", f"Erro em {action_name}:\n{exc}")
        return wrapper

    def show_status(icon=None, item=None):
        message = status_provider()
        try:
            if icon and config.get("show_notifications", True):
                icon.notify(message, "Wispr PT-BR")
        except Exception:
            pass
        threading.Thread(target=show_message, args=("Wispr PT-BR — Status", message), daemon=True).start()

    def open_dashboard(icon=None, item=None):
        dashboard_callback()

    def open_history(icon=None, item=None):
        history_callback()

    def open_corrections(icon=None, item=None):
        corrections_callback()

    def open_config(icon=None, item=None):
        open_path(config.get("_config_path") or DEFAULT_CONFIG_PATH, logger)

    def open_logs(icon=None, item=None):
        log_file = Path(config.get("log_file") or (APP_DIR / "logs" / "wispr.log"))
        open_path(log_file.parent, logger)

    def open_app_folder(icon=None, item=None):
        open_path(APP_DIR, logger)

    def stop_app(icon=None, item=None):
        stop_callback()

    def restart_app(icon=None, item=None):
        restart_callback()

    menu = Menu(
        MenuItem("Abrir painel", safe("painel", open_dashboard), default=True),
        MenuItem("Status", safe("status", show_status)),
        MenuItem("Histórico", safe("histórico", open_history)),
        MenuItem("Dicionário", safe("dicionário", open_corrections)),
        MenuItem("Config", safe("config", open_config)),
        MenuItem("Logs", safe("logs", open_logs)),
        MenuItem("Pasta do app", safe("pasta", open_app_folder)),
        Menu.SEPARATOR,
        MenuItem("Iniciar: já está rodando", None, enabled=False),
        MenuItem("Reiniciar Wispr", safe("reiniciar", restart_app)),
        MenuItem("Parar Wispr", safe("parar", stop_app)),
    )
    icon = pystray.Icon("Wispr PT-BR", create_tray_image(config), "Wispr PT-BR", menu)
    thread = threading.Thread(target=icon.run, name="wispr-tray", daemon=True)
    thread.start()
    logger.info("Tray icon iniciado.")
    return icon


def notify_tray(icon, title: str, message: str, config: dict, logger: logging.Logger) -> None:
    if not icon or not config.get("show_notifications", True):
        return
    try:
        icon.notify(truncate_for_notification(message), title)
    except Exception as exc:
        logger.debug("Falha ao exibir notificação tray: %s", exc)


def print_input_devices() -> None:
    import sounddevice as sd
    default_input = None
    try:
        default_input = sd.default.device[0]
    except Exception:
        pass
    print("Input devices:")
    for idx, dev in enumerate(sd.query_devices()):
        if int(dev.get("max_input_channels") or 0) > 0:
            marker = " *default" if idx == default_input else ""
            print(f"  {idx}: {dev['name']} | channels={dev['max_input_channels']} | default_sr={dev['default_samplerate']}{marker}")


def run_self_test(config: dict, logger: logging.Logger, load_model: bool = False, transcribe_file: str | None = None) -> int:
    print(f"App dir: {APP_DIR}")
    print(f"Python: {sys.executable}")
    print(f"Config: {DEFAULT_CONFIG_PATH}")
    ffmpeg_required = backend_requires_ffmpeg(config)
    ok, ffmpeg_msg = ffmpeg_ok()
    ffmpeg_status = "OK" if ok else ("FAIL" if ffmpeg_required else "WARN")
    print(f"ffmpeg: {ffmpeg_status} - {ffmpeg_msg}")
    if ffmpeg_required and not ok:
        return 2
    try:
        import keyboard  # noqa: F401
        import numpy  # noqa: F401
        import pyperclip  # noqa: F401
        import sounddevice  # noqa: F401
        import torch
        import whisper  # noqa: F401
        print(f"Imports: OK | torch={torch.__version__} | cuda_available={torch.cuda.is_available()}")
    except Exception as exc:
        print(f"Imports: FAIL - {exc}")
        return 3
    try:
        print_input_devices()
    except Exception as exc:
        print(f"Input devices: WARN - {exc}")
    engine = WhisperEngine(config, logger)
    if load_model or transcribe_file:
        try:
            engine.load()
            print(f"Whisper model load: OK | backend={engine.backend} | model={config.get('model')} | device={engine.device}")
        except Exception as exc:
            print(f"Whisper model load: FAIL - {exc}")
            return 4
    if transcribe_file:
        try:
            text = engine.transcribe(Path(transcribe_file))
            print(f"Transcription: {text}")
        except Exception as exc:
            print(f"Transcription: FAIL - {exc}")
            return 5
    print("Self-test: OK")
    return 0


CTRL_KEY_NAMES = {"ctrl", "left ctrl", "right ctrl", "control", "left control", "right control"}
WIN_KEY_NAMES = {
    "windows", "left windows", "right windows",
    "win", "left win", "right win",
    "cmd", "left cmd", "right cmd",
    "command", "left command", "right command",
    "super", "left super", "right super",
}
CTRL_SCAN_CODES = {29, 57629, 57373}
WIN_SCAN_CODES = {91, 92, 57435, 57436}


def event_name(event) -> str:
    return (getattr(event, "name", None) or "").lower()


def is_ctrl_event(event) -> bool:
    return event_name(event) in CTRL_KEY_NAMES or int(getattr(event, "scan_code", 0) or 0) in CTRL_SCAN_CODES


def is_win_event(event) -> bool:
    return event_name(event) in WIN_KEY_NAMES or int(getattr(event, "scan_code", 0) or 0) in WIN_SCAN_CODES


def run_hotkey_app(config: dict, logger: logging.Logger) -> int:
    mutex_handle = acquire_single_instance(logger)
    if mutex_handle is None:
        return 0

    ok, ffmpeg_msg = ffmpeg_ok()
    if backend_requires_ffmpeg(config) and not ok:
        logger.error(ffmpeg_msg)
        beep(config, "error")
        return 2
    if not ok:
        logger.info("ffmpeg não encontrado; ignorando porque backend=%s usa PyAV/CTranslate2.", config.get("backend"))

    overlay = StatusOverlay(config, logger)
    overlay.start()
    engine = WhisperEngine(config, logger)
    chunk_session: ChunkedTranscriptionSession | None = None

    def on_audio_segment(audio_path: Path, duration: float, index: int, final: bool, reason: str) -> None:
        nonlocal chunk_session
        session = chunk_session
        if not session:
            try:
                audio_path.unlink(missing_ok=True)
            except Exception:
                pass
            return
        session.enqueue(audio_path, duration, index, final, reason)

    recorder = AudioRecorder(config, logger, level_callback=overlay.set_level, segment_callback=on_audio_segment)
    state_lock = threading.Lock()
    state = {
        "recording": False,
        "transcribing": False,
        "stop_requested": False,
        "ctrl_down": False,
        "win_down": False,
        "combo_started": False,
        "start_in_progress": False,
    }
    stop_queue: queue.Queue[str] = queue.Queue()
    tray_icon = None
    hotkey_handle = None

    def set_state(**kwargs):
        with state_lock:
            state.update(kwargs)

    def get_state(name: str) -> bool:
        with state_lock:
            return bool(state.get(name))

    def transcribe_worker(audio_path: Path | None, duration: float):
        try:
            if not audio_path or duration < float(config.get("min_record_seconds", 0.35)):
                logger.info("Gravação ignorada: duração %.2fs", duration)
                overlay.show("cancel", auto_hide_seconds=1.2)
                beep(config, "cancel")
                return
            logger.info("Transcrevendo: %s", audio_path)
            overlay.show("transcribing", "Transcrevendo", "convertendo fala em texto")
            started_at = time.perf_counter()
            text = engine.transcribe(audio_path)
            logger.info(
                "Transcrição concluída em %.2fs | backend=%s model=%s audio=%.2fs",
                time.perf_counter() - started_at,
                engine.backend,
                config.get("model"),
                duration,
            )
            if text:
                pasted = False
                try:
                    paste_text(text, config, logger)
                    pasted = bool(config.get("paste", True))
                except Exception as exc:
                    logger.exception("Transcrição OK, mas falhou ao colar: %s", exc)
                    overlay.show("error", "Falhou ao colar", "texto salvo no histórico", auto_hide_seconds=2.0)
                    beep(config, "error")
                save_transcription_history(
                    config=config,
                    logger=logger,
                    text=text,
                    duration=duration,
                    audio_path=audio_path,
                    pasted=pasted,
                )
                notify_tray(tray_icon, "Transcrição concluída", text, config, logger)
                if pasted:
                    overlay.show("done", auto_hide_seconds=1.3)
                    beep(config, "done")
                else:
                    overlay.show("saved", auto_hide_seconds=1.8)
            else:
                logger.info("Whisper retornou texto vazio/no speech.")
                overlay.show("cancel", auto_hide_seconds=1.4)
                beep(config, "cancel")
        except Exception as exc:
            logger.exception("Erro ao transcrever/colar: %s", exc)
            overlay.show("error", auto_hide_seconds=2.2)
            beep(config, "error")
        finally:
            if audio_path and not config.get("keep_recordings", False):
                try:
                    audio_path.unlink(missing_ok=True)
                except Exception:
                    pass
            set_state(transcribing=False)

    def transcribe_chunked_worker(session: ChunkedTranscriptionSession, duration: float):
        try:
            if duration < float(config.get("min_record_seconds", 0.35)):
                logger.info("Gravação segmentada ignorada: duração %.2fs", duration)
                session.shutdown()
                overlay.show("cancel", auto_hide_seconds=1.2)
                beep(config, "cancel")
                return
            logger.info("Aguardando segmentos transcritos: total_audio=%.2fs", duration)
            overlay.show("transcribing", "Transcrevendo", "finalizando pedaços")
            started_at = time.perf_counter()
            text = session.finish_text()
            logger.info(
                "Transcrição segmentada concluída em %.2fs | backend=%s model=%s audio=%.2fs",
                time.perf_counter() - started_at,
                engine.backend,
                config.get("model"),
                duration,
            )
            if text:
                pasted = False
                try:
                    paste_text(text, config, logger)
                    pasted = bool(config.get("paste", True))
                except Exception as exc:
                    logger.exception("Transcrição segmentada OK, mas falhou ao colar: %s", exc)
                    overlay.show("error", "Falhou ao colar", "texto salvo no histórico", auto_hide_seconds=2.0)
                    beep(config, "error")
                save_transcription_history(
                    config=config,
                    logger=logger,
                    text=text,
                    duration=duration,
                    audio_path=None,
                    pasted=pasted,
                )
                notify_tray(tray_icon, "Transcrição concluída", text, config, logger)
                if pasted:
                    overlay.show("done", auto_hide_seconds=1.3)
                    beep(config, "done")
                else:
                    overlay.show("saved", auto_hide_seconds=1.8)
            else:
                logger.info("Segmentos retornaram texto vazio/no speech.")
                overlay.show("cancel", auto_hide_seconds=1.4)
                beep(config, "cancel")
        except Exception as exc:
            logger.exception("Erro na transcrição segmentada: %s", exc)
            overlay.show("error", auto_hide_seconds=2.2)
            beep(config, "error")
        finally:
            set_state(transcribing=False)

    def stop_recording(reason: str):
        nonlocal chunk_session
        with state_lock:
            if not state["recording"]:
                return
            state["recording"] = False
            state["transcribing"] = True
            state["combo_started"] = False
        logger.info("Parando gravação: %s", reason)
        overlay.show("transcribing", "Transcrevendo", "processando sua fala")
        beep(config, "stop")
        try:
            audio_path, duration = recorder.stop_and_save()
        except Exception as exc:
            logger.exception("Erro ao parar/salvar áudio: %s", exc)
            if chunk_session:
                chunk_session.shutdown()
                chunk_session = None
            set_state(transcribing=False)
            overlay.show("error", "Erro ao salvar áudio", "verifique os logs", auto_hide_seconds=2.0)
            beep(config, "error")
            return
        session = chunk_session
        chunk_session = None
        if session and session.has_segments():
            threading.Thread(target=transcribe_chunked_worker, args=(session, duration), daemon=True).start()
        else:
            if session:
                session.shutdown()
            threading.Thread(target=transcribe_worker, args=(audio_path, duration), daemon=True).start()

    def start_recording(reason: str):
        nonlocal chunk_session
        with state_lock:
            if state["recording"] or state["transcribing"] or state["start_in_progress"]:
                logger.info(
                    "Hotkey ignorada: recording=%s transcribing=%s start_in_progress=%s",
                    state["recording"], state["transcribing"], state["start_in_progress"],
                )
                overlay.show("busy", auto_hide_seconds=1.0)
                beep(config, "busy")
                return
            state["start_in_progress"] = True
        overlay.show("opening")
        try:
            if config.get("pause_chunking_enabled", True):
                chunk_session = ChunkedTranscriptionSession(config=config, logger=logger, engine=engine)
                logger.info(
                    "Transcrição por pausas ativada: silence=%.2fs rms=%.4f min=%.2fs max=%.2fs group_segments=%s group_min=%.2fs context_words=%s",
                    float(config.get("pause_chunk_silence_seconds", 1.0) or 1.0),
                    float(config.get("pause_chunk_silence_rms", 0.008) or 0.008),
                    float(config.get("pause_chunk_min_seconds", 3.0) or 3.0),
                    float(config.get("pause_chunk_max_seconds", 22.0) or 22.0),
                    int(config.get("pause_chunk_group_segments", 2) or 2),
                    float(config.get("pause_chunk_group_min_seconds", 4.5) or 4.5),
                    int(config.get("pause_chunk_context_words", 18) or 18),
                )
            else:
                chunk_session = None
            recorder.start()
            with state_lock:
                state["recording"] = True
                state["combo_started"] = True
                state["start_in_progress"] = False
                combo_still_down = state["ctrl_down"] and state["win_down"]
            logger.info("Gravação iniciada por hotkey: %s", reason)
            overlay.show("recording")
            beep(config, "start")
            if not combo_still_down:
                stop_queue.put("hotkey released during startup")
        except Exception as exc:
            logger.exception("Erro ao iniciar gravação: %s", exc)
            if chunk_session:
                chunk_session.shutdown()
                chunk_session = None
            set_state(recording=False, start_in_progress=False, combo_started=False)
            overlay.show("error", "Erro ao abrir microfone", "verifique os logs", auto_hide_seconds=2.2)
            beep(config, "error")

    def on_key_event(event):
        try:
            ctrl_event = is_ctrl_event(event)
            win_event = is_win_event(event)
            if not ctrl_event and not win_event:
                return True

            event_type = getattr(event, "event_type", "")
            key_is_down = event_type == "down"
            key_is_up = event_type == "up"

            should_start = False
            should_stop = False
            suppress_event = False
            with state_lock:
                if ctrl_event:
                    state["ctrl_down"] = key_is_down
                if win_event:
                    state["win_down"] = key_is_down

                combo_down = state["ctrl_down"] and state["win_down"]
                if combo_down and not state["recording"] and not state["transcribing"] and not state["start_in_progress"]:
                    state["combo_started"] = True
                    should_start = True

                if key_is_up and state["recording"] and not combo_down:
                    should_stop = True

                suppress_event = bool(config.get("suppress_hotkey", True)) and win_event and (
                    combo_down or state["combo_started"] or state["recording"]
                )

                recording = state["recording"]
                transcribing = state["transcribing"]
                ctrl_down = state["ctrl_down"]
                win_down = state["win_down"]

            if config.get("log_hotkey_events", False):
                logger.info(
                    "Hotkey event: name=%r scan=%s type=%s ctrl_down=%s win_down=%s recording=%s transcribing=%s suppress=%s",
                    event_name(event), getattr(event, "scan_code", None), event_type,
                    ctrl_down, win_down, recording, transcribing, suppress_event,
                )

            if should_start:
                threading.Thread(
                    target=start_recording,
                    args=(f"{event_name(event) or getattr(event, 'scan_code', '')} {event_type}",),
                    daemon=True,
                ).start()
            if should_stop:
                stop_queue.put("hotkey released")

            return not suppress_event
        except Exception as exc:
            logger.exception("Erro no hook de teclado: %s", exc)
            return True

    if config.get("preload_model", True):
        try:
            engine.load()
        except Exception as exc:
            logger.exception("Falha ao carregar Whisper: %s", exc)
            beep(config, "error")
            return 4

    def update_native_hotkey_state(ctrl_down: bool, win_down: bool, combo_started: bool) -> None:
        set_state(ctrl_down=ctrl_down, win_down=win_down, combo_started=combo_started)

    try:
        if os.name == "nt" and str(config.get("hotkey_mode") or "native_hook") == "native_hook":
            hotkey_handle = NativeCtrlWinHotkey(
                on_start=start_recording,
                on_stop=lambda reason: stop_queue.put(reason),
                on_state=update_native_hotkey_state,
                suppress=bool(config.get("suppress_hotkey", True)),
                logger=logger,
                log_events=bool(config.get("log_hotkey_events", False)),
            )
            hotkey_handle.start()
            logger.info("Hotkey native_hook registrada: Ctrl+Win hold-to-talk com bloqueio da tecla Windows")
        else:
            import keyboard
            keyboard.hook(on_key_event, suppress=True)
            logger.info("Hotkey direct_hook registrada: Ctrl+Win hold-to-talk")
    except Exception as exc:
        logger.exception("Não consegui registrar hook de teclado: %s", exc)
        beep(config, "error")
        return 6

    def status_message() -> str:
        with state_lock:
            if state["recording"]:
                current_state = "gravando"
            elif state["transcribing"]:
                current_state = "transcrevendo"
            elif state["start_in_progress"]:
                current_state = "abrindo microfone"
            else:
                current_state = "pronto"
        try:
            history_count = get_history_store(config).count()
        except Exception:
            history_count = -1
        history_text = str(history_count) if history_count >= 0 else "indisponível"
        return "\n".join([
            "Wispr PT-BR está rodando.",
            f"Estado: {current_state}",
            "Hotkey: Ctrl+Win segurado",
            f"Backend: {config.get('backend')}",
            f"Modelo: {config.get('model')}",
            f"Idioma: {config.get('language')}",
            f"Histórico: {history_text} transcrição(ões)",
            f"App: {APP_DIR}",
        ])

    def request_shutdown() -> None:
        logger.info("Shutdown solicitado pelo tray/menu.")
        set_state(stop_requested=True)
        stop_queue.put("shutdown")

    def schedule_restart() -> None:
        logger.info("Restart solicitado pelo tray/menu.")
        launch_self(["--restart-after-pid", str(os.getpid())])
        request_shutdown()

    tray_icon = start_tray_icon(
        config=config,
        logger=logger,
        status_provider=status_message,
        stop_callback=request_shutdown,
        restart_callback=schedule_restart,
        dashboard_callback=lambda: overlay.open_dashboard(config),
        history_callback=lambda: overlay.open_history(config),
        corrections_callback=lambda: overlay.open_corrections(config),
    )

    logger.info("Wispr Whisper PT-BR pronto. Segure Ctrl+Win para gravar; solte para transcrever e colar.")
    beep(config, "ready")

    def handle_signal(signum, frame):
        logger.info("Sinal recebido: %s", signum)
        set_state(stop_requested=True)
        stop_queue.put("shutdown")

    try:
        signal.signal(signal.SIGINT, handle_signal)
        signal.signal(signal.SIGTERM, handle_signal)
    except Exception:
        pass

    max_record = float(config.get("max_record_seconds", 180))
    while True:
        if get_state("stop_requested"):
            if get_state("recording"):
                stop_recording("shutdown")
            break
        if get_state("recording") and recorder.started_at and (time.time() - recorder.started_at) > max_record:
            stop_recording("max_record_seconds")
        try:
            reason = stop_queue.get(timeout=0.2)
            if reason == "shutdown":
                if get_state("recording"):
                    stop_recording(reason)
                break
            stop_recording(reason)
        except queue.Empty:
            pass
    if tray_icon:
        try:
            tray_icon.stop()
        except Exception:
            pass
    if hotkey_handle:
        try:
            hotkey_handle.stop()
        except Exception:
            pass
    overlay.shutdown()
    logger.info("Wispr encerrado.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Whisper hold-to-talk PT-BR hotkey for Windows")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to config.json")
    parser.add_argument("--console", action="store_true", help="Also log to console")
    parser.add_argument("--self-test", action="store_true", help="Verify dependencies/devices")
    parser.add_argument("--load-model", action="store_true", help="With --self-test, download/load the configured Whisper model")
    parser.add_argument("--list-devices", action="store_true", help="List audio input devices and exit")
    parser.add_argument("--transcribe-file", help="Transcribe an audio file and exit")
    parser.add_argument("--history", action="store_true", help="Print transcription history and exit")
    parser.add_argument("--history-search", help="Search transcription history text")
    parser.add_argument("--history-limit", type=int, default=50, help="Max history rows to print")
    parser.add_argument("--history-export", help="Export history to CSV path")
    parser.add_argument("--history-gui", action="store_true", help="Open GUI history viewer")
    parser.add_argument("--corrections-gui", action="store_true", help="Open dictionary/corrections manager")
    parser.add_argument("--add-fix", help='Add dictionary correction, e.g. "errado > certo"')
    parser.add_argument("--fix-last", help='Add correction and apply it to the latest history row, e.g. "errado > certo"')
    parser.add_argument("--app-gui", "--dashboard-gui", action="store_true", help="Open the main Wispr PT-BR dashboard")
    parser.add_argument("--status", action="store_true", help="Show background Wispr status")
    parser.add_argument("--stop", action="store_true", help="Stop background Wispr processes")
    parser.add_argument("--restart-after-pid", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()

    config_path = Path(args.config)
    config = load_config(config_path)
    config["_config_path"] = str(config_path)
    apply_extra_path(config)
    logger = setup_logging(config, console=args.console or args.self_test or args.list_devices or bool(args.transcribe_file))
    logger.info("Inicializando Wispr Whisper PT-BR | python=%s | app_dir=%s", sys.executable, APP_DIR)

    if args.restart_after_pid:
        return run_restart_helper(args.restart_after_pid, logger)
    if args.status:
        return print_status()
    if args.stop:
        return stop_running_wispr()
    if args.history_export:
        out_path = get_history_store(config).export_csv(args.history_export, query=args.history_search)
        print(f"Histórico exportado para: {out_path}")
        return 0
    if args.add_fix:
        return add_quick_fix(config, args.add_fix, update_latest_history=False)
    if args.fix_last:
        return add_quick_fix(config, args.fix_last, update_latest_history=True)
    if args.history_gui:
        return run_history_gui(config)
    if args.corrections_gui:
        return run_corrections_gui(config)
    if args.app_gui:
        return run_dashboard_gui(config)
    if args.history or args.history_search:
        return print_history(config, query=args.history_search, limit=args.history_limit)
    if args.list_devices:
        print_input_devices()
        return 0
    if args.self_test:
        return run_self_test(config, logger, load_model=args.load_model, transcribe_file=args.transcribe_file)
    if args.transcribe_file:
        return run_self_test(config, logger, load_model=True, transcribe_file=args.transcribe_file)
    return run_hotkey_app(config, logger)


if __name__ == "__main__":
    raise SystemExit(main())
