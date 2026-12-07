import unittest
from unittest.mock import patch

from room_context_bridge.vision_key_dialog import confirm_saved_key_use, prompt_session_key


class VisionKeyDialogTests(unittest.TestCase):
    def test_remote_http_requires_confirmation_and_masks_input(self):
        with patch("tkinter.Tk") as root, patch("tkinter.messagebox.askyesno", return_value=False), \
             patch("tkinter.simpledialog.askstring") as ask:
            self.assertIsNone(prompt_session_key("http://192.168.0.2:1234/v1", "synthetic-model"))
            ask.assert_not_called()
            root.return_value.destroy.assert_called_once()
        with patch("tkinter.Tk"), patch("tkinter.messagebox.askyesno", return_value=True), \
             patch("tkinter.simpledialog.askstring", return_value="dummy-secret") as ask:
            self.assertEqual(prompt_session_key("http://192.168.0.2:1234/v1", "synthetic-model"), "dummy-secret")
            self.assertEqual(ask.call_args.kwargs["show"], "*")

    def test_invalid_key_or_target_is_rejected(self):
        with patch("tkinter.Tk"), patch("tkinter.simpledialog.askstring", return_value="bad\nkey"):
            with self.assertRaisesRegex(ValueError, "local_vision_key_invalid"):
                prompt_session_key("http://127.0.0.1:1234/v1", "synthetic-model")
        with patch("tkinter.Tk") as root:
            with self.assertRaises(ValueError):
                prompt_session_key("http://8.8.8.8/v1", "synthetic-model")
            root.assert_not_called()

    def test_saved_key_use_confirms_non_loopback_http(self):
        with patch("tkinter.Tk"), patch("tkinter.messagebox.askyesno", return_value=False) as confirm:
            self.assertFalse(confirm_saved_key_use("http://192.168.0.2:1234/v1", "synthetic-model"))
            confirm.assert_called_once()
        with patch("tkinter.Tk") as root:
            self.assertTrue(confirm_saved_key_use("http://127.0.0.1:1234/v1", "synthetic-model"))
            root.assert_not_called()
