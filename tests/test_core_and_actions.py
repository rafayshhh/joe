"""Offline regression tests for Joe core, brain, memory, actions, and organize_files."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from joe.actions import (
    browser_open,
    delete_file,
    find_files,
    open_app,
    organize_files,
    read_file,
    rename_file,
)
from joe.actions.base import ActionContext
from joe.audio.voice_out import VoiceResponder, clean_for_speech
from joe.core.brain import SYSTEM_INSTRUCTION, JoeBrain
from joe.core.config import (
    AudioSettings,
    Config,
    ConversationSettings,
    LlmSettings,
    OrganizeSettings,
    SearchSettings,
    VoiceSettings,
    load_config,
)
from joe.core.eq import SocialSignalAnalyzer
from joe.core.keys import GeminiKeyPool, mask_key
from joe.core.memory import MemoryStore
from joe.core.parser import UNKNOWN
from joe.core.parser import parse as keyword_parse
from joe.voice.cloud_stt import GroqTranscriber
from joe.voice.speech import (
    Decision,
    Recorder,
    VadSegmenter,
    open_rate_for_device,
    resample_int16,
)


class ConfigTests(unittest.TestCase):
    def test_malformed_root_and_types_fall_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text('["not", "a", "dict"]', encoding="utf-8")
            cfg = load_config(root)
            self.assertEqual(cfg.assistant_name, "Joe")
            self.assertEqual(cfg.timeouts.waking_ms, 1400)
            self.assertEqual(cfg.log_file, "logs/joe.log")

            (root / "config.json").write_text(
                '{"timeouts": "bad", "ui": {"bubble_ms": "nope"}, "start_position": ["x", 1], "app_paths": "bad"}',
                encoding="utf-8",
            )
            cfg2 = load_config(root)
            self.assertEqual(cfg2.timeouts.listening_ms, 10000)
            self.assertEqual(cfg2.timeouts.chat_listening_ms, 25000)
            self.assertEqual(cfg2.ui.bubble_ms, 6500)
            self.assertIsNone(cfg2.start_position)
            self.assertEqual(cfg2.app_paths, {})


class BrainAndMemoryTests(unittest.TestCase):
    def test_memory_persists_turns_facts_and_clears(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem_path = Path(tmp) / "joe_memory.json"
            mem = MemoryStore(mem_path, max_turns=5)
            mem.add_turn("user", "I feel lonely tonight")
            mem.add_turn("joe", "You look lonely... stay with me for a minute.")
            mem.remember("works late nights", "lonely_fix")

            reloaded = MemoryStore(mem_path, max_turns=5)
            self.assertEqual(reloaded.facts(), ["works late nights"])
            ctx = mem.format_context()
            self.assertIn("works late nights", ctx)
            self.assertIn("I feel lonely tonight", ctx)

            reloaded.clear()
            self.assertEqual(reloaded.facts(), [])
            self.assertFalse(mem_path.exists())

    def test_brain_offline_emotional_chat_and_transient_error_not_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(
                root=Path(tmp),
                llm=LlmSettings(enabled=True, timeout_s=1.0, cache_size=16),
                conversation=ConversationSettings(enabled=True, memory_file="mem.json"),
            )
            brain = JoeBrain(cfg)

            with (
                mock.patch.object(brain, "_ensure_client", return_value=object()),
                mock.patch.object(
                    brain,
                    "_request",
                    side_effect=[
                        TimeoutError("timeout"),
                        '{"action":"chat","target":"","reply":"You look lonely. I can fix that.","emotion":"lonely_fix","keep_listening":true,"memory_note":"feeling lonely"}',
                    ],
                ),
            ):
                first = brain.respond("I feel really lonely tonight")
                self.assertEqual(first.action, "chat")
                self.assertIn(first.emotion, {"warm", "quiet_comfort", "empathetic"})
                self.assertNotIn("you look lonely", first.reply.lower())
                self.assertTrue(first.keep_listening)
                self.assertEqual(first.source, "offline-chat")

                second = brain.respond("I feel really lonely tonight")
                self.assertEqual(second.action, "chat")
                self.assertEqual(second.emotion, "lonely_fix")
                self.assertEqual(second.source, "gemini")
                self.assertIn("feeling lonely", brain.memory.facts())

    def test_concurrent_offline_commands_are_thread_safe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp), llm=LlmSettings(enabled=False, cache_size=8))
            brain = JoeBrain(cfg)
            errors: list[Exception] = []

            def worker(_idx: int) -> None:
                try:
                    for j in range(25):
                        resp = brain.respond(f"open app{j % 12}")
                        if resp.action != "open_app":
                            raise AssertionError(f"unexpected {resp}")
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])

    def test_brain_rejects_bad_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp))
            brain = JoeBrain(cfg)
            resp = brain._to_response('{"action":"delete_all","target":"*"}', "delete everything")
            self.assertEqual(resp.action, UNKNOWN)

    def test_social_analyzer_and_structured_memory(self) -> None:
        analyzer = SocialSignalAnalyzer()
        late = datetime(2026, 11, 30, 1, 30)
        read = analyzer.analyze("I'm fine", recent_word_counts=[14, 18, 12], now=late)
        self.assertTrue(read.deflection)
        self.assertTrue(read.energy_drop)
        self.assertEqual(read.time_context, "late_night")
        self.assertEqual(read.subtext_cue, "guarded")

        with tempfile.TemporaryDirectory() as tmp:
            mem_path = Path(tmp) / "joe_memory.json"
            mem = MemoryStore(mem_path, max_turns=6)
            mem.remember(
                "builds desktop apps",
                "guarded_deflection",
                user_name="Sam",
                person_note="Ali: close friend",
                pattern_note="says I'm fine when stressed",
                open_loop="Friday presentation",
                bump_rapport=True,
            )
            reloaded = MemoryStore(mem_path, max_turns=6)
            self.assertEqual(reloaded.user_name(), "Sam")
            self.assertEqual(reloaded.people(), {"Ali": "close friend"})
            self.assertEqual(reloaded.patterns(), ["says I'm fine when stressed"])
            self.assertEqual(reloaded.open_loops(), ["Friday presentation"])
            self.assertEqual(reloaded.rapport_level(), 1)

            reloaded.remember(resolved_loop="Friday presentation")
            self.assertEqual(reloaded.open_loops(), [])

    def test_offline_deflection_and_clean_for_speech(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp), llm=LlmSettings(enabled=False))
            brain = JoeBrain(cfg)
            resp = brain.respond("nothing much, I'm fine")
            self.assertEqual(resp.action, "chat")
            self.assertEqual(resp.emotion, "guarded_deflection")
            self.assertTrue(resp.keep_listening)
            self.assertEqual(clean_for_speech("Hey *you*... stay **here**."), "Hey you... stay here.")

    def test_offline_word_boundary_and_cleanup_permission_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp), llm=LlmSettings(enabled=False))
            brain = JoeBrain(cfg)
            resp = brain.respond("I was thinking about work")
            self.assertNotEqual(resp.emotion, "warm_greeting")

            locked = Path(tmp) / "locked.mp3"
            locked.write_bytes(b"mp3")
            fake_responder = mock.Mock(_current_file=locked, _player=mock.Mock())
            with mock.patch.object(Path, "unlink", side_effect=PermissionError("in use")):
                VoiceResponder._cleanup_file(fake_responder)
            self.assertIsNone(fake_responder._current_file)
            fake_responder._player.setSource.assert_called_once()

    def test_three_gemini_key_failover_and_model_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "GEMINI_API_KEY": "key-one-1111",
                "GEMINI_API_KEY_2": "key-two-2222",
                "GEMINI_API_KEY_3": "key-three-3333",
            }
            with mock.patch.dict(os.environ, env, clear=True):
                pool = GeminiKeyPool(Path(tmp))
                self.assertEqual(pool.count, 3)
                self.assertEqual(mask_key("key-one-1111"), "...1111")

                cfg = Config(
                    root=Path(tmp),
                    llm=LlmSettings(
                        enabled=True,
                        model="gemini-2.5-flash",
                        fallback_models=("gemini-2.5-pro",),
                    ),
                )
                brain = JoeBrain(cfg)
                seen: list[tuple[str, str]] = []

                def fake_client(api_key: str):
                    return api_key

                def fake_request(client, text: str, social, model: str | None = None) -> str:
                    seen.append((client, model or cfg.llm.model))
                    if client == "key-one-1111":
                        raise RuntimeError("429 RESOURCE_EXHAUSTED")
                    if client == "key-two-2222":
                        raise RuntimeError("401 API_KEY_INVALID")
                    return '{"action":"chat","target":"","reply":"I am right here with you.","emotion":"warm","keep_listening":true}'

                with (
                    mock.patch.object(brain, "_client_for_key", side_effect=fake_client),
                    mock.patch.object(brain, "_request", side_effect=fake_request),
                ):
                    resp = brain.respond("hey joe")

                self.assertEqual(resp.source, "gemini")
                self.assertEqual(resp.reply, "I am right here with you.")
                self.assertEqual(
                    seen,
                    [
                        ("key-one-1111", "gemini-2.5-flash"),
                        ("key-two-2222", "gemini-2.5-flash"),
                        ("key-three-3333", "gemini-2.5-flash"),
                    ],
                )

                # Now simulate all 3 keys hitting 429 on primary model -> shifts to fallback_models
                seen_models: list[tuple[str, str]] = []

                def fake_model_fallback(client, text: str, social, model: str | None = None) -> str:
                    active = model or cfg.llm.model
                    seen_models.append((client, active))
                    if active == "gemini-2.5-flash":
                        raise RuntimeError("429 RESOURCE_EXHAUSTED")
                    return '{"action":"chat","target":"","reply":"Switched to Pro cleanly.","emotion":"attentive","keep_listening":true}'

                brain2 = JoeBrain(cfg)
                with (
                    mock.patch.object(brain2, "_client_for_key", side_effect=fake_client),
                    mock.patch.object(brain2, "_request", side_effect=fake_model_fallback),
                ):
                    resp2 = brain2.respond("still there?")

                self.assertEqual(resp2.source, "gemini")
                self.assertEqual(resp2.reply, "Switched to Pro cleanly.")
                self.assertIn(("key-one-1111", "gemini-2.5-pro"), seen_models)

    def test_open_dashboard_fast_path_history_db_and_self_training(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp), llm=LlmSettings(enabled=True))
            brain = JoeBrain(cfg)
            resp = brain.respond("open dashboard joe")
            self.assertEqual(resp.action, "open_dashboard")
            self.assertEqual(resp.reply, "What are you looking for")
            self.assertTrue(resp.keep_listening)
            self.assertEqual(resp.source, "fast-path")

            # HistoryDB records conversations and tasks and supports search
            brain.history_db.log_task("open_app", "Spotify", ok=True, summary="Opened Spotify", duration_ms=42)
            convs = brain.history_db.search_conversations("dashboard")
            tasks = brain.history_db.search_tasks("Spotify")
            self.assertEqual(len(convs), 1)
            self.assertEqual(len(tasks), 1)
            self.assertTrue(tasks[0].ok)
            self.assertNotIn("you look lonely. i can fix that", SYSTEM_INSTRUCTION.lower())

    def test_profile_onboarding_and_low_tone_gain(self) -> None:
        import numpy as np

        from joe.core.config import AudioSettings
        from joe.voice.gain import StreamingGain

        # Low-tone voice (rms ~ 0.0008 over noise ~ 0.0002) should be amplified above threshold
        sg = StreamingGain(AudioSettings(max_gain=25.0, target_peak=0.42, gate_ratio=1.5))
        noise = (np.ones(512, dtype=np.int16) * 6)  # ~0.00018
        sg.apply(noise)
        low_voice = (np.sin(np.linspace(0, 20, 512)) * 35).astype(np.int16)  # ~0.00075 rms
        _boosted, stats = sg.apply(low_voice)
        self.assertGreater(stats.gain, 10.0)
        self.assertGreater(stats.rms_after, 0.005)

        with tempfile.TemporaryDirectory() as tmp:
            mem = MemoryStore(Path(tmp) / "mem.json")
            self.assertFalse(mem.is_onboarded())
            mem.set_profile(name="Sam", age="22", country="Pakistan", parents="Alex & Morgan", onboarded=True)
            reloaded = MemoryStore(Path(tmp) / "mem.json")
            self.assertTrue(reloaded.is_onboarded())
            ctx = reloaded.format_context()
            self.assertIn("Sam", ctx)
            self.assertIn("Pakistan", ctx)

    def test_joe_persona_and_persistent_history_micro_details(self) -> None:
        self.assertIn("digital forensics", SYSTEM_INSTRUCTION.lower())
        self.assertIn("ai desktop companion", SYSTEM_INSTRUCTION.lower())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem_path = root / "logs" / "joe_memory.json"
            mem = MemoryStore(mem_path, max_turns=10)
            mem.add_turn("user", "I always skip breakfast when stressed")
            mem.remember(micro_detail="Skips breakfast when stressed")

            reloaded = MemoryStore(mem_path, max_turns=10)
            self.assertEqual(len(reloaded.recent_turns()), 1)
            self.assertIn("Skips breakfast when stressed", reloaded.micro_details())

    def test_pc_access_read_rename_delete_plan_and_browser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "Documents"
            docs.mkdir()
            note = docs / "draft.txt"
            note.write_text("hello joe", encoding="utf-8")

            ctx = ActionContext(Config(root=root, search_dirs=(str(docs),)))

            read_res = read_file.run("draft.txt", ctx)
            self.assertTrue(read_res.ok)
            self.assertIn("hello joe", read_res.message)

            rename_res = rename_file.run("draft.txt to final.txt", ctx)
            self.assertTrue(rename_res.ok)
            renamed = docs / "final.txt"
            self.assertTrue(renamed.is_file())
            self.assertFalse(note.exists())

            del_res = delete_file.run("final.txt", ctx)
            self.assertTrue(del_res.ok)
            self.assertIsInstance(del_res.plan, delete_file.DeletePlan)
            # delete_file.run must NEVER delete without UI confirmation
            self.assertTrue(renamed.is_file())

            with mock.patch("joe.actions.browser_open.webbrowser.open") as wb_open:
                web_res = browser_open.run("github.com", ctx)
            self.assertTrue(web_res.ok)
            wb_open.assert_called_once_with("https://github.com")


class OrganizeAndActionTests(unittest.TestCase):
    def test_organize_files_preview_apply_collision_and_undo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target_dir = root / "Downloads"
            target_dir.mkdir()
            (target_dir / "photo.png").write_text("img", encoding="utf-8")
            (target_dir / "report.pdf").write_text("pdf1", encoding="utf-8")
            (target_dir / "shortcut.lnk").write_text("lnk", encoding="utf-8")
            (target_dir / "Documents").mkdir()
            (target_dir / "Documents" / "report.pdf").write_text("existing", encoding="utf-8")

            history = root / "logs" / "organize_history.json"
            cfg = Config(
                root=root,
                organize=OrganizeSettings(
                    require_confirmation=True,
                    skip_shortcuts=True,
                    history_file=str(history),
                ),
            )
            ctx = ActionContext(config=cfg)

            preview = organize_files.run(str(target_dir), ctx)
            self.assertTrue(preview.ok)
            self.assertIsNotNone(preview.plan)
            # Shortcut skipped; only photo.png and report.pdf planned
            self.assertEqual(len(preview.plan.moves), 2)
            self.assertTrue((target_dir / "shortcut.lnk").exists())

            applied = organize_files.apply_plan(preview.plan, history)
            self.assertTrue(applied.ok)
            self.assertTrue((target_dir / "Images" / "photo.png").is_file())
            self.assertTrue((target_dir / "Documents" / "report (1).pdf").is_file())
            self.assertTrue((target_dir / "Documents" / "report.pdf").is_file())

            undone = organize_files.undo_last(history)
            self.assertTrue(undone.ok)
            self.assertTrue((target_dir / "photo.png").is_file())
            self.assertTrue((target_dir / "report.pdf").is_file())
            self.assertFalse((target_dir / "Images").exists())

    def test_open_app_case_insensitive_and_rejects_short_fuzzy(self) -> None:
        cfg = Config(app_paths={"Chrome": "notepad.exe", "Steam": "notepad.exe"})
        ctx = ActionContext(config=cfg)
        self.assertEqual(open_app._resolve_name("chrome", ctx), "Chrome")
        self.assertIsNone(open_app._resolve_name("a", ctx))
        self.assertEqual(open_app._resolve_name("stea", ctx), "Steam")

    def test_find_files_fair_budget_dedup_and_separator_matching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dir_a = root / "Docs"
            dir_b = root / "Downloads"
            dir_a.mkdir()
            dir_b.mkdir()
            for i in range(40):
                (dir_a / f"noise_{i}.txt").write_text("x", encoding="utf-8")
            target = dir_b / "tax_return_2025.pdf"
            target.write_text("pdf", encoding="utf-8")

            cfg = Config(
                search=SearchSettings(max_results=8, fuzzy_threshold=70, max_depth=3),
                search_dirs=(str(dir_a), str(dir_b), str(dir_b)),
            )
            ctx = ActionContext(config=cfg)
            with mock.patch.object(find_files, "MAX_CANDIDATES", 10):
                matches = find_files.search("tax return", ctx)
            self.assertEqual(matches, [target])


class VoiceAndAudioTests(unittest.TestCase):
    def test_recorder_logs_audio_vad_threshold(self) -> None:
        rec = Recorder(
            VoiceSettings(vad_threshold=0.02),
            AudioSettings(vad_floor=0.004, vad_aggressiveness=1),
        )
        with self.assertLogs("joe.voice.speech", level="INFO") as captured:
            rec._log_level([0.012], "Mic", None, 16000)
        joined = "\n".join(captured.output)
        self.assertIn("threshold=0.0040", joined)
        self.assertNotIn("never reached", joined)

        seg = VadSegmenter(VoiceSettings(vad_threshold=0.02), threshold=0.004, silence_ms=64)
        self.assertEqual(seg.feed(np.full(512, 300, dtype=np.int16)), Decision.SPEAKING)

    def test_groq_respects_llm_disabled_for_romanize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp), llm=LlmSettings(enabled=False))
            groq = GroqTranscriber(cfg)
            audio = np.full(1600, 5000, dtype=np.int16)
            with (
                mock.patch.dict(os.environ, {"GROQ_API_KEY": "dummy"}),
                mock.patch.object(groq, "_post", return_value=(200, "کروم کھولو")),
                mock.patch("joe.voice.cloud_stt._romanize") as romanize_mock,
            ):
                res = groq.transcribe(audio, 16000)
            romanize_mock.assert_not_called()
            self.assertEqual(res.text, "کروم کھولو")

    def test_bluetooth_tws_rate_fallback_and_resample(self) -> None:
        fake_sd = mock.Mock()
        fake_sd.query_devices.return_value = {"default_samplerate": 8000}

        def check_settings(*, device=None, samplerate=None, channels=1, dtype="int16"):
            if samplerate != 48000:
                raise RuntimeError("Sample format not supported")

        fake_sd.check_input_settings.side_effect = check_settings
        self.assertEqual(open_rate_for_device(fake_sd, 16, 16000), 48000)

        frame_48k = np.full(960, 1000, dtype=np.int16)
        frame_16k = resample_int16(frame_48k, 48000, 16000)
        self.assertEqual(frame_16k.shape[0], 320)
        self.assertEqual(frame_16k.dtype, np.int16)

    def test_bare_parser_prefixes_and_open_app_website_delegation(self) -> None:
        self.assertIsNone(keyword_parse("open"))
        self.assertIsNone(keyword_parse("read"))
        self.assertIsNone(keyword_parse("delete"))
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ActionContext(Config(root=Path(tmp)))
            with mock.patch("joe.actions.browser_open.webbrowser.open") as wb_open:
                res = open_app.run("youtube", ctx)
            self.assertTrue(res.ok)
            wb_open.assert_called_once_with("https://www.youtube.com")

    def test_polite_spotify_command_and_non_repetitive_offline_chat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config(
                root=root,
                llm=LlmSettings(enabled=False),
                conversation=ConversationSettings(enabled=True, memory_file=str(root / "mem.json")),
            )
            brain = JoeBrain(cfg)

            r1 = brain.respond("Can you open Spotify for me?")
            self.assertEqual(r1.action, "open_app")
            self.assertEqual(r1.argument, "spotify")

            r2 = brain.respond("Can you just open Spotify for me?")
            self.assertEqual(r2.action, "open_app")
            self.assertEqual(r2.argument, "spotify")

            c1 = brain.respond("How can you hear me?")
            c2 = brain.respond("Why did you say that?")
            c3 = brain.respond("I had a really long day today")
            c4 = brain.respond("I don't know what to do anymore")
            self.assertEqual(c1.action, "chat")
            self.assertNotEqual(c1.reply, c2.reply)
            self.assertNotEqual(c3.reply, c4.reply)

            brain.memory.mark_interrupted()
            self.assertIn("interrupted you mid-sentence", brain.memory.format_context())
            self.assertTrue(brain.memory.consume_interrupted())
            self.assertFalse(brain.memory.consume_interrupted())

    def test_tts_cleaning_prosody_hallucination_and_gain_recovery(self) -> None:
        import numpy as np

        from joe.audio.voice_out import EDGE_PROSODY, EMOTION_CUES, clean_for_speech
        from joe.core.config import AudioSettings
        from joe.voice.cloud_stt import is_whisper_hallucination
        from joe.voice.gain import StreamingGain

        # All emotion cues have Edge prosody mappings
        for emotion in EMOTION_CUES:
            self.assertIn(emotion, EDGE_PROSODY)

        # Markdown links, URLs, and headings are stripped for speech
        self.assertEqual(
            clean_for_speech("### Hey! Check [this link](https://example.com) and https://foo.bar/baz *now*"),
            "Hey! Check this link and now",
        )

        # Whisper silence hallucinations are rejected while real commands pass
        self.assertTrue(is_whisper_hallucination("Thank you for watching!"))
        self.assertTrue(is_whisper_hallucination("  thanks for watching  "))
        self.assertFalse(is_whisper_hallucination("open chrome"))
        self.assertFalse(is_whisper_hallucination("thank you for helping me"))

        # StreamingGain recovers downward after a loud initial frame
        sg = StreamingGain(AudioSettings(max_gain=25.0, target_peak=0.42, gate_ratio=1.5))
        loud_click = (np.ones(512, dtype=np.int16) * 2000)
        sg.apply(loud_click)
        quiet_noise = (np.ones(512, dtype=np.int16) * 6)
        for _ in range(12):
            sg.apply(quiet_noise)
        self.assertLess(sg.noise_floor or 1.0, 0.002)

    def test_multi_phrase_hint_echo_and_hotkey_stop_duplicate_handles(self) -> None:
        from joe.core.config import DEFAULT_STT_PHRASES, Config
        from joe.voice.cloud_stt import is_hint_echo
        from joe.voice.hotkey import HotkeyListener

        # Multi-phrase prompt echo hallucination is rejected, while real command passes
        echo = "Joe, Organize my Downloads, Valorant kholo, Spotify chalao, Crabi, Spotify chalao, Crabi,"
        self.assertTrue(is_hint_echo(echo, DEFAULT_STT_PHRASES))
        self.assertFalse(is_hint_echo("Valorant kholo", DEFAULT_STT_PHRASES))

        # HotkeyListener.stop() tolerates duplicate callback KeyError from keyboard.remove_hotkey
        listener = HotkeyListener(Config())
        listener._handles = ["h1", "h2"]
        calls: list[str] = []

        class _FakeKeyboard:
            def remove_hotkey(self, handle: str) -> None:
                calls.append(handle)
                if handle == "h2":
                    raise KeyError(handle)

            def unhook_all(self) -> None:
                calls.append("unhook_all")

        with unittest.mock.patch.dict(sys.modules, {"keyboard": _FakeKeyboard()}):
            listener.stop()
        self.assertEqual(listener._handles, [])
        self.assertEqual(calls, ["h1", "h2", "unhook_all"])

    def test_ensure_client_does_not_deadlock_and_nvidia_fallback(self) -> None:
        from joe.core.brain import JoeBrain
        from joe.core.config import Config, LlmSettings

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp), llm=LlmSettings(enabled=True, fallback_providers=("nvidia",)))
            brain = JoeBrain(cfg)
            fake_client = mock.Mock()
            with (
                mock.patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key-1234", "NVIDIA_API_KEY": "nv-fake"}, clear=False),
                mock.patch("google.genai.Client", return_value=fake_client),
            ):
                # _ensure_client() acquires self._lock and calls _client_for_key() — must not deadlock
                client = brain._ensure_client()
                self.assertIs(client, fake_client)

                # If Gemini fails and NVIDIA_API_KEY is set, NVIDIA fallback handles it
                fake_nv_resp = mock.Mock(status_code=200)
                fake_nv_resp.json.return_value = {
                    "choices": [
                        {
                            "message": {
                                "content": '{"action": "chat", "target": "", "reply": "I hear you.", "emotion": "warm"}'
                            }
                        }
                    ]
                }
                with (
                    mock.patch.object(brain, "_request", side_effect=RuntimeError("429")),
                    mock.patch("requests.post", return_value=fake_nv_resp),
                ):
                    resp = brain.respond("hello joe")
                self.assertEqual(resp.source, "nvidia")
                self.assertEqual(resp.reply, "I hear you.")

    def test_open_folder_screenshot_vscode_terminal_and_system_status(self) -> None:
        from joe.actions import ActionContext, run_action
        from joe.actions.take_screenshot import ScreenshotPlan
        from joe.core.config import Config

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "MyProj"
            proj.mkdir()
            cfg = Config(root=root, search_dirs=(str(root),))
            ctx = ActionContext(config=cfg)

            with mock.patch("os.startfile", create=True) as startfile_mock:
                res = run_action("open_folder", "MyProj", ctx)
            self.assertTrue(res.ok)
            startfile_mock.assert_called_once_with(str(proj))

            shot = run_action("take_screenshot", "bug_1", ctx)
            self.assertTrue(shot.ok)
            self.assertIsInstance(shot.plan, ScreenshotPlan)
            self.assertEqual(shot.plan.destination.name, "bug_1.png")

            with (
                mock.patch("joe.actions.dev_tools._find_vscode_executable", return_value="code.cmd"),
                mock.patch("joe.actions.dev_tools.subprocess.Popen") as popen_mock,
            ):
                vs = run_action("open_vscode", "MyProj", ctx)
            self.assertTrue(vs.ok)
            popen_mock.assert_called_once_with(["code.cmd", str(proj)])

            with (
                mock.patch("joe.actions.dev_tools.shutil.which", return_value="wt.exe"),
                mock.patch("joe.actions.dev_tools.subprocess.Popen") as term_mock,
            ):
                term = run_action("open_terminal", "MyProj", ctx)
            self.assertTrue(term.ok)
            term_mock.assert_called_once_with(["wt.exe", "-d", str(proj)], cwd=str(proj))

            status = run_action("system_status", "", ctx)
            self.assertTrue(status.ok)
            self.assertIn("Disk", status.message)
            self.assertIn("IP", status.message)

    def test_fts5_timeline_undo_think_and_skip_memory(self) -> None:
        from joe.actions import ActionContext, run_action
        from joe.core.brain import JoeBrain, extract_think
        from joe.core.config import Config, LlmSettings
        from joe.core.history_db import HistoryDB, humanize_ago
        from joe.core.timeline import ActionTimeline

        cleaned, thought = extract_think("<think>checking mood</think>Hey, I'm right here.")
        self.assertEqual(cleaned, "Hey, I'm right here.")
        self.assertEqual(thought, "checking mood")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = HistoryDB(root / "logs" / "ana_history.db")
            db.log_turn("user", "We talked about Blade Runner 2049", emotion="warm")
            db.save_summary("Discussed Joe and rooftop rain scene.", turn_count=4)
            hits = db.fts_search("Blade Runner")
            self.assertEqual(len(hits), 1)
            self.assertEqual(len(db.recent_summaries()), 1)
            self.assertEqual(humanize_ago(datetime.now().strftime("%Y-%m-%d %H:%M:%S")), "just now")

            # ActionTimeline undo for rename_file
            src = root / "a.txt"
            src.write_text("hi", encoding="utf-8")
            ctx = ActionContext(Config(root=root, search_dirs=(str(root),)))
            ren = run_action("rename_file", "a.txt to b.txt", ctx)
            self.assertTrue(ren.ok)
            tl = ActionTimeline(root / "logs" / "timeline.json")
            tl.record("rename_file", "a.txt to b.txt", undo_kind="rename_file", undo_data=ren.plan)
            undone = tl.undo_last()
            self.assertTrue(undone.ok)
            self.assertTrue(src.is_file())

            # skip_memory prevents polluting MemoryStore
            brain = JoeBrain(Config(root=root, llm=LlmSettings(enabled=False)))
            brain.respond("I feel lonely tonight", skip_memory=True)
            self.assertEqual(brain.memory.recent_turns(), [])

    def test_lookout_focus_guard_smart_turn_mcp_and_media(self) -> None:
        from joe.actions import ActionContext, run_action
        from joe.actions.draw_screen import DrawPlan
        from joe.actions.media_control import normalize_media_command
        from joe.core.config import Config
        from joe.core.lookout import LookoutWatcher, frame_diff_ratio
        from joe.core.mcp_client import McpManager, TaintGuard
        from joe.core.proactive import FocusGuard
        from joe.voice.smart_turn import SentenceSegmenter, SmartTurnDetector

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = ActionContext(Config(root=root))
            draw_res = run_action("draw_screen", "circle", ctx)
            self.assertTrue(draw_res.ok)
            self.assertIsInstance(draw_res.plan, DrawPlan)
            self.assertEqual(draw_res.plan.shapes[0]["type"], "circle")

            # MCP config + TaintGuard
            cfg_path = root / "mcp_servers.json"
            cfg_path.write_text('{"mcpServers":{"demo":{"command":"python","args":["-V"]}}}', encoding="utf-8")
            mgr = McpManager(cfg_path)
            self.assertIn("demo", mgr.specs)
            tg = TaintGuard()
            self.assertFalse(tg.requires_confirmation("delete_file"))
            tg.mark_tainted()
            self.assertTrue(tg.requires_confirmation("delete_file"))
            self.assertFalse(tg.requires_confirmation("find_files"))

        # LookoutWatcher pixel diff
        watcher = LookoutWatcher(change_threshold=0.05)
        watcher.start("download finished")
        f1 = np.zeros((64, 64), dtype=np.uint8)
        f2 = np.zeros((64, 64), dtype=np.uint8)
        f3 = np.full((64, 64), 200, dtype=np.uint8)
        self.assertTrue(watcher.should_inspect(f1))
        self.assertFalse(watcher.should_inspect(f2))
        self.assertGreater(frame_diff_ratio(f1, f3), 0.5)
        self.assertTrue(watcher.should_inspect(f3))

        # FocusGuard
        fg = FocusGuard(trigger_seconds=30.0, snooze_seconds=60.0, max_snoozes=1)
        self.assertIsNone(fg.poll("YouTube Shorts - Chrome", now=0.0))
        nudge = fg.poll("YouTube Shorts - Chrome", now=35.0)
        self.assertIsNotNone(nudge)
        self.assertTrue(fg.snooze(now=36.0))
        self.assertIsNone(fg.poll("YouTube Shorts - Chrome", now=60.0))

        # SmartTurn + SentenceSegmenter + Media
        st = SmartTurnDetector()
        self.assertEqual(st.policy.commit_delay_ms(0.2, "wait what?"), 250)
        self.assertEqual(st.policy.commit_delay_ms(0.2, "well uh"), 900)
        seg = SentenceSegmenter(faster_first_response=True)
        out = seg.feed("Hey there, I am right here with you. How are you?")
        out.extend(seg.flush())
        self.assertGreaterEqual(len(out), 2)
        self.assertEqual(normalize_media_command("skip song"), "next")
        self.assertEqual(normalize_media_command("whats playing"), "status")

    def test_specs_metadata_forensics_file_ops_dictation_and_providers(self) -> None:
        from PIL import Image

        from joe.actions import ActionContext, run_action
        from joe.actions.file_ops import CopyPlan, PastePlan
        from joe.core.config import Config
        from joe.core.providers import call_provider
        from joe.voice.dictation import DictationController

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = ActionContext(Config(root=root, search_dirs=(str(root),)))

            # System specs
            specs = run_action("system_specs", "", ctx)
            self.assertTrue(specs.ok)
            self.assertIn("CPU:", specs.message)

            # Create folder
            mk = run_action("create_folder", str(root / "forensics_case"), ctx)
            self.assertTrue(mk.ok)
            self.assertTrue((root / "forensics_case").is_dir())

            # Image metadata read + strip + convert
            img_path = root / "sample.png"
            Image.new("RGB", (32, 32), color=(10, 200, 255)).save(img_path, "PNG")
            meta = run_action("read_metadata", str(img_path), ctx)
            self.assertTrue(meta.ok)
            self.assertIn("PNG", meta.message)

            stripped = run_action("delete_metadata", str(img_path), ctx)
            self.assertTrue(stripped.ok)
            self.assertTrue((root / "sample_clean.png").is_file())

            conv = run_action("convert_file", f"{img_path} to jpg", ctx)
            self.assertTrue(conv.ok)
            self.assertTrue((root / "sample.jpg").is_file())

            # Forensics hash + magic signature
            forensic = run_action("forensic_inspect", str(img_path), ctx)
            self.assertTrue(forensic.ok)
            self.assertIn("SHA256:", forensic.message)
            self.assertIn("PNG image", forensic.message)

            # Copy / Paste plans
            cp = run_action("copy_text", "hello joe", ctx)
            self.assertTrue(cp.ok)
            self.assertIsInstance(cp.plan, CopyPlan)
            ps = run_action("paste_text", "", ctx)
            self.assertTrue(ps.ok)
            self.assertIsInstance(ps.plan, PastePlan)

            # Multi-provider fallback returns empty cleanly when unconfigured
            self.assertEqual(call_provider("openai", "gpt-4o-mini", "sys", "hi"), "")

            # Dictation controller
            dc = DictationController()
            dc.start()
            self.assertTrue(dc.active)
            self.assertFalse(dc.handle_transcript("stop writing", None))
            self.assertFalse(dc.active)

    def test_bugfix_regressions_parser_folder_terminal_and_brain(self) -> None:
        from joe.actions import ActionContext, dev_tools, file_ops
        from joe.core.config import Config
        from joe.core.memory import MemoryStore

        for phrase in ("open dashboard", "dashboard", "show dashboard"):
            parsed = keyword_parse(phrase)
            self.assertIsNotNone(parsed, msg=phrase)
            self.assertEqual(parsed.action, "open_dashboard")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = ActionContext(Config(root=root, search_dirs=(str(root),)))

            res = file_ops.run_create_folder(f"CaseNotes In {root}", ctx)
            self.assertTrue(res.ok, res.message)
            self.assertTrue((root / "CaseNotes").is_dir())

            quote_dir = root / "O'Connor"
            quote_dir.mkdir()
            with (
                mock.patch("joe.actions.dev_tools.shutil.which", side_effect=lambda name: None if "wt" in name else "powershell.exe"),
                mock.patch("joe.actions.dev_tools.subprocess.Popen") as popen_mock,
            ):
                term_res = dev_tools.run_terminal(str(quote_dir), ctx)
                self.assertTrue(term_res.ok)
                cmd = popen_mock.call_args.args[0]
                self.assertIn("O''Connor", cmd[-1])

            cfg = Config(
                root=root,
                llm=LlmSettings(enabled=True, fallback_providers=("openai",), fallback_models=()),
            )
            mem = MemoryStore(root / "mem.json")
            mem.add_fact("User loves Blade Runner 2049")
            brain = JoeBrain(cfg, memory=mem)
            with (
                mock.patch.object(brain, "_ensure_client", return_value=object()),
                mock.patch.object(brain, "_request", return_value='{"action": "chat", "target": "", "reply": ""}'),
            ):
                empty_resp = brain.respond("lookout check", skip_memory=True, allow_empty_reply=True)
                self.assertEqual(empty_resp.reply, "")

            brain._key_pool._keys = ["k1"]
            with (
                mock.patch.object(brain._key_pool, "refresh", return_value=["k1"]),
                mock.patch.object(brain._key_pool, "candidates", return_value=[]),
                mock.patch("joe.core.brain.call_provider", return_value='{"action":"chat","target":"","reply":"hi"}') as cp_mock,
            ):
                fb_resp = brain.respond("hey joe")
                self.assertEqual(fb_resp.source, "openai")
                prompt_sent = cp_mock.call_args.args[3]
                self.assertIn("User loves Blade Runner 2049", prompt_sent)


if __name__ == "__main__":
    unittest.main()
