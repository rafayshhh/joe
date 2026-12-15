import ctypes
import unittest
from unittest.mock import patch

from joe.voice.dictation import DictationController
from joe.voice.text_input import Input, enter


class TextTests(unittest.TestCase):
    def test_unicode_batch_and_focus_change(self):
        self.assertEqual(ctypes.sizeof(Input), 40 if ctypes.sizeof(ctypes.c_void_p)==8 else 28)
        target = (1,2,3)
        with (patch("joe.voice.text_input.foreground",return_value=target),
              patch("joe.voice.text_input.ctypes.windll") as dll):
            send = dll.user32.SendInput
            send.return_value = 6
            self.assertTrue(enter("آ🙂", target))
            self.assertEqual(send.call_args.args[0], 6)
            self.assertFalse(enter("private", (4,5,6)))
            send.assert_called_once()
            dll.user32.OpenClipboard.assert_not_called()

    def test_stop_does_not_type(self):
        controller = DictationController()
        with (patch("joe.voice.dictation.foreground",return_value=(1,2,3)),
              patch("joe.voice.dictation.enter") as write):
            controller.start()
            self.assertFalse(controller.handle_transcript("Joe stop writing.",None))
            self.assertFalse(controller.active)
            write.assert_not_called()
            controller.start()
            write.return_value = False
            self.assertTrue(controller.handle_transcript("sample",None))
            self.assertFalse(controller.active)
