"""Configuration loading for Joe.

Reads config.json from the project root and falls back to defaults for
anything missing or malformed, so a bad config never stops Joe from starting.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)


def _project_root() -> Path:
    """Folder that holds main.py, or the exe when Joe is packaged."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


PROJECT_ROOT = _project_root()

CONFIG_FILENAME = "config.json"

DEFAULT_STT_PHRASES = (
    "Joe",
    "Joe stop",
    "Open dashboard Joe",
    "Organize my Downloads",
    "Open Side Projects on Desktop",
    "Valorant kholo",
    "Spotify chalao",
    "Chrome open karo",
    "Open VS Code",
    "Open Cursor",
    "Open Discord",
    "Open CurseForge",
    "Storage health",
    "System specs",
    "Check temperatures",
    "Volume up",
    "Volume down",
    "Take a screenshot",
    "Lock screen",
    "Kya haal hai",
    "Theek hai",
)

DEFAULT_WAKE_VARIANTS = (
    "joe",
    "hey joe",
    "yo joe",
    "ok joe",
    "okay joe",
    "joe please",
)

DEFAULT_SEARCH_DIRS = [
    "%USERPROFILE%\\Desktop",
    "%USERPROFILE%\\Documents",
    "%USERPROFILE%\\Downloads",
    "%USERPROFILE%\\Pictures",
    "%USERPROFILE%\\Videos",
]

DEFAULTS: dict = {
    "assistant_name": "Joe",
    "autostart_delay_seconds": 10,
    "sprite_size": 240,
    "always_on_top": True,
    "start_position": None,
    "timeouts": {
        "waking_ms": 1400,
        "listening_ms": 10000,
        "chat_listening_ms": 25000,
        "done_ms": 1800,
        "work_ms": 600,
    },
    "ui": {
        "bubble_ms": 6500,
        "reduced_motion": False,
        "input_width": 320,
        "dialogue_width": 340,
        "dialogue_max_height": 260,
    },
    "hologram": {
        "fps": 45,
        "scanlines": False,
        "glitch_effects": True,
        "glitch_intensity": 0.55,
        "flicker_amount": 0.05,
        "cursor_tracking": True,
        "lip_sync": True,
        "particles": True,
        "materialize_ms": 550,
        "quality": "auto",
        "idle_opacity": 0.62,
        "active_opacity": 0.96,
        "ambient_joi": False,
        "ambient_min_s": 45,
        "ambient_max_s": 110,
        "click_through": False,
        "exclude_from_capture": False,
        "compact_mode": False,
        "perch_enabled": False,
    },
    "audio": {
        "input_device": None,
        "max_gain": 30,
        "target_peak": 0.48,
        "vad_aggressiveness": 1,
        "vad_floor": 0.0018,
        "silence_end_seconds": 1.6,
        "pre_roll_seconds": 0.6,
        "gate_ratio": 1.5,
        "noise_reduction": True,
    },
    "voice": {
        "enabled": True,
        "model": "vosk-model-small-en-us-0.15",
        "language": "en-us",
        "sample_rate": 16000,
        "input_device": None,
        "silence_ms": 1600,
        "max_record_s": 25,
        "speech_start_timeout_s": 8,
        "vad_threshold": 0.0018,
        "hotkey": "f9",
        "barge_in_enabled": True,
    },
    "wake_word": {
        "enabled": True,
        "engine": "vosk",
        "model": "",
        "variants": list(DEFAULT_WAKE_VARIANTS),
        "sensitivity": 0.45,
        "cooldown_s": 2.5,
    },
    "stt": {
        "provider": "groq",
        "model": "whisper-large-v3-turbo",
        "language_hint": "en",
        "temperature": 0,
        "silence_peak": 0.003,
        "daily_warn_at": 1800,
        "log_transcripts": False,
        "prompt_phrases": list(DEFAULT_STT_PHRASES),
    },
    "tts": {
        "enabled": True,
        "provider": "edge",
        "model": "gemini-2.5-flash-preview-tts",
        "voice_name": "Charon",
        "edge_voice": "en-GB-RyanNeural",
        "speed": 1.15,
        "timeout_s": 10.0,
    },
    "sounds": {
        "enabled": True,
        "volume": 0.75,
        "wake_file": "assets/sounds/holo_chime.wav",
        "lonely_file": "assets/sounds/lonely_cue.wav",
        "task_file": "assets/sounds/holo_chime.wav",
    },
    "llm": {
        "enabled": True,
        "provider": "gemini",
        "model": "gemini-flash-lite-latest",
        "base_url": "",
        "fallback_models": [
            "gemini-3-flash-preview",
            "gemini-3.1-flash-lite-preview",
        ],
        "fallback_providers": [],
        "timeout_s": 12,
        "cache_size": 128,
    },
    "conversation": {
        "enabled": True,
        "history_turns": 20,
        "memory_file": "logs/joe_memory.json",
        "temperature": 0.65,
        "stay_listening_after_chat": True,
    },
    "organize": {
        "require_confirmation": True,
        "skip_shortcuts": True,
        "history_file": "logs/organize_history.json",
    },
    "search": {
        "engine_url": "https://www.google.com/search?q={query}",
        "max_results": 8,
        "fuzzy_threshold": 70,
        "max_depth": 4,
    },
    "search_dirs": DEFAULT_SEARCH_DIRS,
    "app_paths": {},
    "log_file": "logs/joe.log",
}


def expand(value: str) -> str:
    """Expand %VARS% and ~ in a configured path."""
    return os.path.expanduser(os.path.expandvars(value))


@dataclass(frozen=True)
class Timeouts:
    waking_ms: int = 1400
    listening_ms: int = 10000
    chat_listening_ms: int = 25000
    done_ms: int = 1800
    work_ms: int = 600


@dataclass(frozen=True)
class UiSettings:
    bubble_ms: int = 6500
    reduced_motion: bool = False
    input_width: int = 320
    dialogue_width: int = 340
    dialogue_max_height: int = 260


@dataclass(frozen=True)
class HologramSettings:
    avatar: str = "pixel"
    gestures: float = 1.0
    breathing: float = 1.0
    fps: int = 45
    scanlines: bool = False
    glitch_effects: bool = True
    glitch_intensity: float = 0.55
    flicker_amount: float = 0.05
    cursor_tracking: bool = True
    lip_sync: bool = True
    particles: bool = True
    materialize_ms: int = 550
    quality: str = "auto"
    idle_opacity: float = 0.62
    active_opacity: float = 0.96
    ambient_joi: bool = False
    ambient_min_s: int = 45
    ambient_max_s: int = 110
    click_through: bool = False
    exclude_from_capture: bool = False
    compact_mode: bool = False
    perch_enabled: bool = False


@dataclass(frozen=True)
class AudioSettings:
    input_device: int | str | None = None
    max_gain: float = 30.0
    target_peak: float = 0.48
    vad_aggressiveness: int = 1
    vad_floor: float = 0.0018
    silence_end_seconds: float = 1.6
    pre_roll_seconds: float = 0.6
    gate_ratio: float = 1.5
    noise_reduction: bool = True

    def vad_threshold(self) -> float:
        """1 is the most sensitive. Higher numbers demand a louder voice."""
        return self.vad_floor * max(1, self.vad_aggressiveness)


@dataclass(frozen=True)
class VoiceSettings:
    enabled: bool = True
    model: str = "vosk-model-small-en-us-0.15"
    language: str = "en-us"
    sample_rate: int = 16000
    input_device: int | str | None = None
    silence_ms: int = 1600
    max_record_s: float = 25.0
    speech_start_timeout_s: float = 8.0
    vad_threshold: float = 0.0018
    hotkey: str = "f9"
    barge_in_enabled: bool = True


@dataclass(frozen=True)
class WakeWordSettings:
    enabled: bool = True
    engine: str = "vosk"
    model: str = ""
    variants: tuple[str, ...] = DEFAULT_WAKE_VARIANTS
    sensitivity: float = 0.45
    cooldown_s: float = 2.5


@dataclass(frozen=True)
class SttSettings:
    provider: str = "groq"
    model: str = "whisper-large-v3-turbo"
    language_hint: str = "en"
    temperature: float = 0.0
    silence_peak: float = 0.003
    daily_warn_at: int = 1800
    log_transcripts: bool = False
    prompt_phrases: tuple[str, ...] = DEFAULT_STT_PHRASES
    romanize_with_gemini: bool = False

    @property
    def prompt(self) -> str:
        return ", ".join(self.prompt_phrases)


@dataclass(frozen=True)
class TtsSettings:
    enabled: bool = True
    provider: str = "edge"
    model: str = "gemini-2.5-flash-preview-tts"
    voice_name: str = "Charon"
    edge_voice: str = "en-GB-RyanNeural"
    speed: float = 1.15
    timeout_s: float = 10.0


@dataclass(frozen=True)
class SoundSettings:
    enabled: bool = True
    volume: float = 0.75
    wake_file: str = "assets/sounds/holo_chime.wav"
    lonely_file: str = "assets/sounds/lonely_cue.wav"
    task_file: str = "assets/sounds/holo_chime.wav"


@dataclass(frozen=True)
class LlmSettings:
    enabled: bool = True
    provider: str = "gemini"
    model: str = "gemini-flash-lite-latest"
    base_url: str = ""
    fallback_models: tuple[str, ...] = (
        "gemini-3-flash-preview",
        "gemini-3.1-flash-lite-preview",
    )
    fallback_providers: tuple[str, ...] = ()
    timeout_s: float = 12.0
    cache_size: int = 128

    @property
    def timeout_ms(self) -> int:
        return int(self.timeout_s * 1000)


@dataclass(frozen=True)
class ConversationSettings:
    enabled: bool = True
    history_turns: int = 20
    memory_file: str = "logs/joe_memory.json"
    temperature: float = 0.65
    stay_listening_after_chat: bool = True


@dataclass(frozen=True)
class OrganizeSettings:
    require_confirmation: bool = True
    skip_shortcuts: bool = True
    history_file: str = "logs/organize_history.json"


@dataclass(frozen=True)
class SearchSettings:
    engine_url: str = "https://www.google.com/search?q={query}"
    max_results: int = 8
    fuzzy_threshold: int = 70
    max_depth: int = 4


@dataclass(frozen=True)
class Config:
    root: Path = PROJECT_ROOT
    assistant_name: str = "Joe"
    autostart_delay_seconds: int = 10
    sprite_size: int = 240
    always_on_top: bool = True
    start_position: tuple[int, int] | None = None
    timeouts: Timeouts = field(default_factory=Timeouts)
    ui: UiSettings = field(default_factory=UiSettings)
    hologram: HologramSettings = field(default_factory=HologramSettings)
    audio: AudioSettings = field(default_factory=AudioSettings)
    voice: VoiceSettings = field(default_factory=VoiceSettings)
    wake_word: WakeWordSettings = field(default_factory=WakeWordSettings)
    sounds: SoundSettings = field(default_factory=SoundSettings)
    stt: SttSettings = field(default_factory=SttSettings)
    tts: TtsSettings = field(default_factory=TtsSettings)
    llm: LlmSettings = field(default_factory=LlmSettings)
    conversation: ConversationSettings = field(default_factory=ConversationSettings)
    organize: OrganizeSettings = field(default_factory=OrganizeSettings)
    search: SearchSettings = field(default_factory=SearchSettings)
    search_dirs: tuple[str, ...] = tuple(DEFAULT_SEARCH_DIRS)
    app_paths: dict[str, str | list[str]] = field(default_factory=dict)
    log_file: str = "logs/joe.log"

    @property
    def hologram_dir(self) -> Path:
        return self.root / "assets" / "hologram"

    def hologram_path(self, name: str) -> Path:
        return self.hologram_dir / f"{name}.png"

    @property
    def sprite_dir(self) -> Path:
        return self.hologram_dir

    def sprite_path(self, name: str) -> Path:
        return self.hologram_path(name)

    @property
    def log_path(self) -> Path:
        return self.root / self.log_file

    @property
    def memory_path(self) -> Path:
        path = Path(self.conversation.memory_file)
        return path if path.is_absolute() else self.root / path

    @property
    def organize_history_path(self) -> Path:
        path = Path(self.organize.history_file)
        return path if path.is_absolute() else self.root / path

    @property
    def config_path(self) -> Path:
        return self.root / CONFIG_FILENAME

    def resolved_search_dirs(self) -> list[Path]:
        """Configured search roots that actually exist on this machine."""
        found = []
        for entry in self.search_dirs:
            path = Path(expand(entry))
            if path.is_dir():
                found.append(path)
            else:
                log.debug("Skipping missing search dir %s", path)
        return found


def _merge(defaults: dict, loaded: dict) -> dict:
    merged = dict(defaults)
    for key, value in loaded.items():
        if isinstance(merged.get(key), dict):
            if isinstance(value, dict):
                merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _int(data: dict, key: str, default: int) -> int:
    value = data.get(key, default)
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(data: dict, key: str, default: float) -> float:
    value = data.get(key, default)
    if isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _bool(mapping: dict, key: str, default: bool) -> bool:
    val = mapping.get(key, default)
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in {"true", "1", "yes", "on"}:
            return True
        if low in {"false", "0", "no", "off", ""}:
            return False
    return bool(val)


def _str(mapping: dict, key: str, default: str) -> str:
    val = mapping.get(key)
    if val is None:
        return default
    return str(val)


def _str_sequence(value: object, fallback: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    if isinstance(value, (list, tuple)):
        items = tuple(str(entry) for entry in value if str(entry).strip())
        if items:
            return items
    return tuple(str(entry) for entry in fallback)


def load_config(root: Path = PROJECT_ROOT) -> Config:
    """Load config.json, falling back to defaults on any problem."""
    path = root / CONFIG_FILENAME
    data = DEFAULTS
    try:
        with path.open(encoding="utf-8") as handle:
            loaded = json.load(handle)
            if isinstance(loaded, dict):
                data = _merge(DEFAULTS, loaded)
            else:
                log.warning("Invalid %s root type %s, using defaults", CONFIG_FILENAME, type(loaded).__name__)
    except FileNotFoundError:
        log.warning("No %s at %s, using defaults", CONFIG_FILENAME, path)
    except (json.JSONDecodeError, OSError):
        log.exception("Could not read %s, using defaults", path)

    position = data.get("start_position")
    start_position: tuple[int, int] | None = None
    if isinstance(position, (list, tuple)) and len(position) == 2:
        try:
            start_position = (int(position[0]), int(position[1]))
        except (TypeError, ValueError):
            start_position = None

    timeout_data = _as_dict(data.get("timeouts"))
    timeouts = Timeouts(
        waking_ms=_int(timeout_data, "waking_ms", 1400),
        listening_ms=_int(timeout_data, "listening_ms", 10000),
        chat_listening_ms=_int(timeout_data, "chat_listening_ms", 25000),
        done_ms=_int(timeout_data, "done_ms", 1800),
        work_ms=_int(timeout_data, "work_ms", 600),
    )

    ui_data = _as_dict(data.get("ui"))
    ui = UiSettings(
        bubble_ms=_int(ui_data, "bubble_ms", 6500),
        reduced_motion=_bool(ui_data, "reduced_motion", False),
        input_width=_int(ui_data, "input_width", 320),
        dialogue_width=_int(ui_data, "dialogue_width", 340),
        dialogue_max_height=_int(ui_data, "dialogue_max_height", 260),
    )

    holo_data = _as_dict(data.get("hologram"))
    ambient_min = max(15, _int(holo_data, "ambient_min_s", 45))
    ambient_max = max(ambient_min, _int(holo_data, "ambient_max_s", 110))
    raw_quality = str(holo_data.get("quality", "auto")).strip().lower()
    quality = raw_quality if raw_quality in {"auto", "high", "low"} else "auto"
    hologram = HologramSettings(
        avatar="portrait" if holo_data.get("avatar") == "portrait" else "pixel",
        gestures=max(0., min(1.5, _float(holo_data, "gestures", 1.))),
        breathing=max(0., min(1.5, _float(holo_data, "breathing", 1.))),
        fps=max(15, min(60, _int(holo_data, "fps", 45))),
        scanlines=bool(holo_data.get("scanlines", False)),
        glitch_effects=bool(holo_data.get("glitch_effects", True)),
        glitch_intensity=max(0.0, min(1.0, _float(holo_data, "glitch_intensity", 0.55))),
        flicker_amount=max(0.0, min(0.25, _float(holo_data, "flicker_amount", 0.05))),
        cursor_tracking=bool(holo_data.get("cursor_tracking", True)),
        lip_sync=bool(holo_data.get("lip_sync", True)),
        particles=bool(holo_data.get("particles", True)),
        materialize_ms=max(200, min(1500, _int(holo_data, "materialize_ms", 550))),
        quality=quality,
        idle_opacity=_float(holo_data, "idle_opacity", 0.62),
        active_opacity=_float(holo_data, "active_opacity", 0.96),
        ambient_joi=_bool(holo_data, "ambient_joi", HologramSettings.ambient_joi),
        ambient_min_s=ambient_min,
        ambient_max_s=ambient_max,
        click_through=_bool(holo_data, "click_through", HologramSettings.click_through),
        exclude_from_capture=_bool(holo_data, "exclude_from_capture", HologramSettings.exclude_from_capture),
        compact_mode=_bool(holo_data, "compact_mode", HologramSettings.compact_mode),
        perch_enabled=_bool(holo_data, "perch_enabled", HologramSettings.perch_enabled),
    )

    audio_data = _as_dict(data.get("audio"))
    audio_device = audio_data.get("input_device")
    audio = AudioSettings(
        input_device=audio_device if isinstance(audio_device, (int, str)) and not isinstance(audio_device, bool) else None,
        max_gain=_float(audio_data, "max_gain", AudioSettings.max_gain),
        target_peak=_float(audio_data, "target_peak", AudioSettings.target_peak),
        vad_aggressiveness=_int(audio_data, "vad_aggressiveness", AudioSettings.vad_aggressiveness),
        vad_floor=_float(audio_data, "vad_floor", AudioSettings.vad_floor),
        silence_end_seconds=_float(audio_data, "silence_end_seconds", AudioSettings.silence_end_seconds),
        pre_roll_seconds=_float(audio_data, "pre_roll_seconds", AudioSettings.pre_roll_seconds),
        gate_ratio=_float(audio_data, "gate_ratio", AudioSettings.gate_ratio),
        noise_reduction=_bool(audio_data, "noise_reduction", AudioSettings.noise_reduction),
    )

    voice_data = _as_dict(data.get("voice"))
    device = voice_data.get("input_device")
    voice = VoiceSettings(
        enabled=_bool(voice_data, "enabled", VoiceSettings.enabled),
        model=_str(voice_data, "model", VoiceSettings.model),
        language=_str(voice_data, "language", VoiceSettings.language),
        sample_rate=_int(voice_data, "sample_rate", VoiceSettings.sample_rate),
        input_device=device if isinstance(device, (int, str)) and not isinstance(device, bool) else None,
        silence_ms=_int(voice_data, "silence_ms", VoiceSettings.silence_ms),
        max_record_s=_float(voice_data, "max_record_s", VoiceSettings.max_record_s),
        speech_start_timeout_s=_float(voice_data, "speech_start_timeout_s", VoiceSettings.speech_start_timeout_s),
        vad_threshold=_float(voice_data, "vad_threshold", VoiceSettings.vad_threshold),
        hotkey=_str(voice_data, "hotkey", VoiceSettings.hotkey),
        barge_in_enabled=_bool(voice_data, "barge_in_enabled", VoiceSettings.barge_in_enabled),
    )

    wake_data = _as_dict(data.get("wake_word"))
    wake_word = WakeWordSettings(
        enabled=_bool(wake_data, "enabled", WakeWordSettings.enabled),
        engine=_str(wake_data, "engine", WakeWordSettings.engine),
        model=_str(wake_data, "model", WakeWordSettings.model),
        variants=_str_sequence(wake_data.get("variants"), DEFAULT_WAKE_VARIANTS),
        sensitivity=_float(wake_data, "sensitivity", WakeWordSettings.sensitivity),
        cooldown_s=_float(wake_data, "cooldown_s", WakeWordSettings.cooldown_s),
    )

    stt_data = _as_dict(data.get("stt"))
    stt = SttSettings(
        provider=_str(stt_data, "provider", SttSettings.provider).strip().lower() or SttSettings.provider,
        model=_str(stt_data, "model", SttSettings.model),
        language_hint=_str(stt_data, "language_hint", SttSettings.language_hint).strip(),
        temperature=_float(stt_data, "temperature", SttSettings.temperature),
        silence_peak=_float(stt_data, "silence_peak", SttSettings.silence_peak),
        daily_warn_at=_int(stt_data, "daily_warn_at", SttSettings.daily_warn_at),
        log_transcripts=_bool(stt_data, "log_transcripts", SttSettings.log_transcripts),
        prompt_phrases=_str_sequence(stt_data.get("prompt_phrases"), DEFAULT_STT_PHRASES),
        romanize_with_gemini=stt_data.get("romanize_with_gemini") is True,
    )

    tts_data = _as_dict(data.get("tts"))
    tts = TtsSettings(
        enabled=_bool(tts_data, "enabled", TtsSettings.enabled),
        provider=_str(tts_data, "provider", TtsSettings.provider).strip().lower() or TtsSettings.provider,
        model=_str(tts_data, "model", TtsSettings.model),
        voice_name=_str(tts_data, "voice_name", TtsSettings.voice_name),
        edge_voice=_str(tts_data, "edge_voice", TtsSettings.edge_voice),
        speed=max(0.75, min(1.75, _float(tts_data, "speed", TtsSettings.speed))),
        timeout_s=_float(tts_data, "timeout_s", TtsSettings.timeout_s),
    )

    sound_data = _as_dict(data.get("sounds"))
    sounds = SoundSettings(
        enabled=bool(sound_data.get("enabled", True)),
        volume=_float(sound_data, "volume", 0.75),
        wake_file=str(sound_data.get("wake_file", SoundSettings.wake_file)),
        lonely_file=str(sound_data.get("lonely_file", SoundSettings.lonely_file)),
        task_file=str(sound_data.get("task_file", SoundSettings.task_file)),
    )

    llm_data = _as_dict(data.get("llm"))
    llm = LlmSettings(
        enabled=bool(llm_data.get("enabled", True)),
        provider=str(llm_data.get("provider", "gemini")).strip().lower() or "gemini",
        model=str(llm_data.get("model", LlmSettings.model)),
        base_url=str(llm_data.get("base_url", "")).strip(),
        fallback_models=_str_sequence(
            llm_data.get("fallback_models"),
            LlmSettings.fallback_models,
        ),
        fallback_providers=_str_sequence(
            llm_data.get("fallback_providers"),
            LlmSettings.fallback_providers,
        ),
        timeout_s=_float(llm_data, "timeout_s", 12.0),
        cache_size=_int(llm_data, "cache_size", 128),
    )

    conv_data = _as_dict(data.get("conversation"))
    conversation = ConversationSettings(
        enabled=bool(conv_data.get("enabled", True)),
        history_turns=max(1, _int(conv_data, "history_turns", 20)),
        memory_file=str(conv_data.get("memory_file", ConversationSettings.memory_file)),
        temperature=_float(conv_data, "temperature", 0.65),
        stay_listening_after_chat=bool(conv_data.get("stay_listening_after_chat", True)),
    )

    org_data = _as_dict(data.get("organize"))
    organize = OrganizeSettings(
        require_confirmation=bool(org_data.get("require_confirmation", True)),
        skip_shortcuts=bool(org_data.get("skip_shortcuts", True)),
        history_file=str(org_data.get("history_file", OrganizeSettings.history_file)),
    )

    search_data = _as_dict(data.get("search"))
    search = SearchSettings(
        engine_url=str(search_data.get("engine_url", SearchSettings.engine_url)),
        max_results=_int(search_data, "max_results", 8),
        fuzzy_threshold=_int(search_data, "fuzzy_threshold", 70),
        max_depth=_int(search_data, "max_depth", 4),
    )

    search_dirs = _str_sequence(data.get("search_dirs"), DEFAULT_SEARCH_DIRS)
    raw_apps = _as_dict(data.get("app_paths"))
    app_paths = {
        str(k): v for k, v in raw_apps.items() if isinstance(v, (str, list, tuple))
    }

    return Config(
        root=root,
        assistant_name=str(data.get("assistant_name", "Joe")),
        autostart_delay_seconds=_int(data, "autostart_delay_seconds", 10),
        sprite_size=_int(data, "sprite_size", 240),
        always_on_top=bool(data.get("always_on_top", True)),
        start_position=start_position,
        timeouts=timeouts,
        ui=ui,
        hologram=hologram,
        audio=audio,
        voice=voice,
        wake_word=wake_word,
        sounds=sounds,
        stt=stt,
        tts=tts,
        llm=llm,
        conversation=conversation,
        organize=organize,
        search=search,
        search_dirs=search_dirs,
        app_paths=app_paths,
        log_file=str(data.get("log_file", "logs/joe.log")),
    )
