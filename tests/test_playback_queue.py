"""Exercise UI-thread queue ordering without opening audio devices."""

import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from joe.audio.voice_out import VoiceResponder


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.voice = v = Mock(
            _speech_generation=4,
            _current_file=None,
            _muted=False,
            _shutting_down=False,
            _prefetch_in_flight=False,
            _stream_open=False,
            _prefetched_queue=[],
            _sentence_queue=[],
            _chunk_queue=[],
        )
        v._cancel_lock = threading.Lock()
        v._advance_or_finish.side_effect = lambda: VoiceResponder._advance_or_finish(v)

    def test_late_sentence(self):
        v = self.voice
        v._prefetch_in_flight = True
        v._advance_or_finish()
        v.finished.emit.assert_not_called()
        VoiceResponder._on_prefetch_ready(
            v, "next.wav", [], threading.Event(), 4, "Next"
        )
        v._player.play.assert_called_once()
        self.assertEqual(v._current_text, "Next")

    def test_stream_gap(self):
        v = self.voice
        v._stream_open = True
        v._advance_or_finish()
        v.finished.emit.assert_not_called()
        VoiceResponder._on_worker_chunk_ready(v, "chunk.wav", [], threading.Event(), 4)
        v._player.play.assert_called_once()
        VoiceResponder._on_stream_done(v, 3)
        self.assertTrue(v._stream_open)
        VoiceResponder._on_stream_done(v, 4)
        self.assertFalse(v._stream_open)
        v.finished.emit.assert_not_called()
        v._current_file = None
        v._advance_or_finish()
        v.finished.emit.assert_called_once()

    def test_tail_after_interruption(self):
        from unittest.mock import patch

        with patch("joe.audio.voice_out.QTimer") as timer:
            callback = Mock()
            VoiceResponder.after_tail(self.voice, 120, callback)
            self.voice._speech_generation += 1
            timer.singleShot.call_args.args[1]()
            callback.assert_not_called()

    def test_defer_source_switch_until_end_callback_returns(self):
        from PyQt6.QtMultimedia import QMediaPlayer

        v = self.voice
        v._current_file = Path("first.wav")
        VoiceResponder._on_media_status(v, QMediaPlayer.MediaStatus.EndOfMedia)
        v._cleanup_file.assert_not_called()
        v._complete_source.side_effect = lambda path: VoiceResponder._complete_source(
            v, path
        )
        callback = v.after_tail.call_args.args[1]
        callback()
        v._cleanup_file.assert_called_once()
        v._current_file = Path("new.wav")
        callback()
        v._cleanup_file.assert_called_once()

    def test_stalled_clock(self):
        from PyQt6.QtMultimedia import QMediaPlayer

        v = self.voice
        v._clock_changed = -50
        v._clock_position = v._player.position.return_value = 200
        v._player.playbackState.return_value = QMediaPlayer.PlaybackState.PlayingState
        VoiceResponder._emit_speech_level(v)
        v.stop.assert_called_once()
        v.failed.emit.assert_called_once()
        v.finished.emit.assert_called_once()

    def test_replay_gets_independent_estimated_clock(self):
        from joe.avatar.words import word_samples

        v = self.voice
        v._envelope = word_samples([(0, 0.25, "blue")], 75)
        VoiceResponder._load_source(v, Path("one.mp3"))
        v.timeline.cancel()
        v._speech_generation += 1
        VoiceResponder._load_source(v, Path("two.mp3"))
        self.assertEqual(v.timeline.generation, 5)
        self.assertFalse(v.timeline.cancelled)
        self.assertGreater(v.timeline.at(190)[1], 0)

    def test_stop_during_buffering(self):
        v = self.voice
        v._current_text = "Please stop the timer."
        v.timeline = None
        self.assertFalse(VoiceResponder.may_echo_stop(v))
        v.timeline = Mock(position=300)
        self.assertTrue(VoiceResponder.may_echo_stop(v))

    def test_cancelled_files(self):
        v = self.voice
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "stale.wav"
            path.touch()
            VoiceResponder._on_worker_chunk_ready(
                v, str(path), [], threading.Event(), 3
            )
            self.assertFalse(path.exists())
            token = threading.Event()
            token.set()
            path.touch()
            VoiceResponder._on_prefetch_ready(v, str(path), [], token, 4, "Old")
            self.assertFalse(path.exists())
        v._player.play.assert_not_called()
