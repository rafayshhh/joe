"""Phase 7 tests: read-only digital forensics, PE analysis, sweeps, reports, and VT hash-only lookup."""

from __future__ import annotations

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from joe.actions.base import ActionContext
from joe.actions.forensics import (
    HashLookupPlan,
    analyze_pe,
    browser_forensics,
    execute_hash_lookup,
    execution_artifacts,
    extract_iocs,
    folder_sweep,
    recent_shortcuts,
    run,
    save_forensic_report,
)
from joe.core.config import Config
from joe.core.parser import parse


class Phase7ForensicsTests(unittest.TestCase):
    def test_forensic_parser_routes_new_subcommands(self) -> None:
        for phrase in (
            "persistence check",
            "process audit",
            "forensic timeline",
            "event log summary",
            "folder sweep",
            "browser forensics",
            "execution artifacts",
            "extract iocs sample.txt",
            "recent shortcuts",
        ):
            cmd = parse(phrase)
            self.assertIsNotNone(cmd, phrase)
            self.assertEqual(cmd.action, "forensic_inspect")

    def test_ioc_extractor_browser_execution_and_shortcuts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = root / "payload.txt"
            sample.write_text(
                "Call https://evil.example.org/c2 at 185.199.108.153 "
                "mailto:actor@example.org HKCU\\Software\\TestRun "
                "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==",
                encoding="utf-8",
            )
            iocs = extract_iocs(sample)
            self.assertIn("https://evil.example.org/c2", iocs["urls"])
            self.assertIn("185.199.108.153", iocs["ipv4"])
            self.assertIn("actor@example.org", iocs["emails"])
            self.assertTrue(iocs["registry_paths"])
            self.assertTrue(iocs["base64_candidates"])

            with mock.patch("joe.actions.forensics._run_ps", return_value=""):
                bf = browser_forensics(root)
                ea = execution_artifacts()
                rs = recent_shortcuts()
            self.assertIn("recent_urls", bf)
            self.assertIn("prefetch", ea)
            self.assertIn("recent_shortcuts", rs)

    def test_pe_analysis_and_report_integrity_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pe_path = root / "sample.exe"
            # Minimal valid MZ + PE\0\0 header + 1 section ".text"
            buf = bytearray(512)
            buf[0:2] = b"MZ"
            struct.pack_into("<I", buf, 0x3C, 0x80)
            buf[0x80:0x84] = b"PE\x00\x00"
            struct.pack_into("<HHIIIHH", buf, 0x84, 0x8664, 1, 1700000000, 0, 0, 0, 0)
            sec_off = 0x84 + 20
            buf[sec_off : sec_off + 5] = b".text"
            struct.pack_into("<II", buf, sec_off + 16, 32, 0x100)
            buf[0x100:0x120] = b"VirtualAllocEx kernel32.dll\x00\x00\x00\x00\x00"
            pe_path.write_bytes(bytes(buf))

            with mock.patch("joe.actions.forensics._run_ps", return_value="NotSigned"):
                pe_info = analyze_pe(pe_path)
            self.assertEqual(pe_info["signature_status"], "NotSigned")
            self.assertIn("VirtualAllocEx", pe_info["suspicious_api_hints"])
            self.assertIn("kernel32.dll", pe_info["imported_dll_hints"])

            j_path, h_path, digest = save_forensic_report(pe_info, "pe_test", root)
            self.assertTrue(j_path.is_file())
            self.assertTrue(h_path.is_file())
            saved = json.loads(j_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["mode"], "READ-ONLY")
            self.assertEqual(saved["integrity_sha256"], digest)
            self.assertIn("READ-ONLY", h_path.read_text(encoding="utf-8"))

    def test_folder_sweep_detects_duplicates_hidden_and_extension_spoofing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Downloads"
            folder.mkdir()
            (folder / ".hidden_note").write_text("secret", encoding="utf-8")
            (folder / "a.txt").write_bytes(b"identical-content-123")
            (folder / "b.txt").write_bytes(b"identical-content-123")
            # PNG magic bytes disguised as .txt
            (folder / "fake.txt").write_bytes(b"\x89PNG\r\n\x1a\nfakepngdata")

            with mock.patch("joe.actions.forensics._run_ps", return_value=""):
                sweep = folder_sweep(folder)
            self.assertIn(".hidden_note", sweep["hidden_files"])
            self.assertEqual(len(sweep["duplicates"]), 1)
            self.assertEqual(len(sweep["extension_spoofing"]), 1)
            self.assertEqual(sweep["extension_spoofing"][0]["file"], "fake.txt")

    def test_file_and_lookup_hashes_include_tail_after_16_mib(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = root / "large.bin"
            sample.write_bytes(bytes(16 * 1024 * 1024) + b"unique tail")
            ctx = ActionContext(Config(root=root, search_dirs=(str(root),)))
            with sample.open("rb") as stream:
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
            with sample.open("rb") as stream:
                md5 = hashlib.file_digest(stream, "md5").hexdigest()
            with mock.patch("joe.actions.forensics._run_ps", return_value=""):
                result = run(str(sample), ctx)
                self.assertTrue(result.ok, result.message)
                self.assertIn(sha, result.message)
                self.assertIn(md5, result.message)
                plan = run("virustotal large.bin", ctx).plan
                self.assertEqual(plan.sha256, sha)

    def test_virustotal_hash_lookup_asks_confirmation_and_sends_only_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dl = root / "Downloads"
            dl.mkdir()
            sample = dl / "test.bin"
            sample.write_bytes(b"hello-vt")
            expected_sha = hashlib.sha256(b"hello-vt").hexdigest()

            ctx = ActionContext(Config(root=root, search_dirs=(str(dl),)))
            res = run("virustotal test.bin", ctx)
            self.assertTrue(res.ok)
            self.assertIsInstance(res.plan, HashLookupPlan)
            self.assertEqual(res.plan.sha256, expected_sha)

            fake_http = SimpleNamespace(
                status_code=200,
                json=lambda: {"data": {"attributes": {"last_analysis_stats": {"malicious": 0, "suspicious": 0, "harmless": 60}}}},
            )
            with (
                mock.patch.dict("os.environ", {"VIRUSTOTAL_API_KEY": "vt_test_key"}),
                mock.patch("joe.actions.forensics.requests.get", return_value=fake_http) as get_mock,
            ):
                vt_res = execute_hash_lookup(res.plan)
            self.assertTrue(vt_res.ok)
            self.assertIn("harmless=60", vt_res.message)
            self.assertIn(expected_sha, get_mock.call_args.args[0])

    def test_ten_new_forensic_audits_and_parser_routing(self) -> None:
        from joe.actions.forensics import run as run_forensics
        from joe.core.parser import parse

        commands = (
            "defender audit",
            "services audit",
            "browser extensions",
            "powershell history",
            "hosts check",
            "ports firewall",
            "accounts audit",
            "usb history",
            "wmi persistence",
            "temp triage",
        )
        for cmd in commands:
            parsed = parse(cmd)
            self.assertIsNotNone(parsed, f"Failed to parse: {cmd}")
            assert parsed is not None
            self.assertEqual(parsed.action, "forensic_inspect")

        with tempfile.TemporaryDirectory() as tmp:
            ctx = ActionContext(config=Config(root=Path(tmp)))
            with (
                mock.patch("joe.actions.forensics._run_ps", return_value=""),
                mock.patch("joe.actions.forensics.resolve_target_file") as resolve,
            ):
                for cmd in commands:
                    res = run_forensics(cmd, ctx)
                    resolve.assert_not_called()
                    self.assertTrue(res.ok, f"{cmd} failed: {res.message}")
                    self.assertIn("READ-ONLY", res.message)
                    self.assertEqual(len(res.files), 2)

    def test_nvidia_free_models_rotation_and_primary_provider(self) -> None:
        import os

        from joe.core.brain import JoeBrain
        from joe.core.config import LlmSettings
        from joe.core.providers import NVIDIA_FREE_MODELS, call_provider

        self.assertGreaterEqual(len(NVIDIA_FREE_MODELS), 5)
        calls: list[str] = []

        def fake_post(url, headers=None, json=None, timeout=None):
            calls.append(json["model"])
            if len(calls) == 1:
                return SimpleNamespace(status_code=429, json=lambda: {})
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "choices": [
                        {
                            "message": {
                                "content": '{"action":"chat","target":"","reply":"Systems green.","emotion":"warm","keep_listening":true}'
                            }
                        }
                    ]
                },
            )

        with (
            mock.patch.dict(os.environ, {"NVIDIA_API_KEY": "nvapi-test"}, clear=True),
            mock.patch("joe.core.providers.requests.post", side_effect=fake_post),
        ):
            out = call_provider("nvidia", NVIDIA_FREE_MODELS[0], "sys", "hi")
            self.assertIn("Systems green", out)
            self.assertEqual(calls, [NVIDIA_FREE_MODELS[0], NVIDIA_FREE_MODELS[1]])

            with tempfile.TemporaryDirectory() as tmp:
                cfg = Config(
                    root=Path(tmp),
                    llm=LlmSettings(enabled=True, provider="nvidia", model=NVIDIA_FREE_MODELS[0]),
                )
                brain = JoeBrain(cfg)
                calls.clear()
                resp = brain.respond("how are things looking")
                self.assertEqual(resp.source, "nvidia")
                self.assertEqual(resp.reply, "Systems green.")


if __name__ == "__main__":
    unittest.main()
