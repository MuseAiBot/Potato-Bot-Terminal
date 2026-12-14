#!/usr/bin/env python3
"""Tests for Potato Bot Terminal. Mock transport only, no network."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import potato

FAKE = "123456:FAKE-TOKEN-DO-NOT-LEAK-xyz"


class MockTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, body, headers, timeout):
        self.calls.append({
            "method": method, "url": url, "body": body, "headers": headers,
        })
        if self.responses:
            status, payload = self.responses.pop(0)
        else:
            status, payload = 200, {"ok": True, "result": {}}
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload).encode()
        elif isinstance(payload, str):
            payload = payload.encode()
        return status, payload


def client(responses, **kw):
    transport = MockTransport(responses)
    kw.setdefault("pace_seconds", 0)
    return potato.Client(token=FAKE, transport=transport, **kw), transport


class UrlAndRedaction(unittest.TestCase):
    def test_url_shape(self):
        c, t = client([(200, {"ok": True, "result": {"id": 1}})])
        c.call("getMe", http_method="GET")
        self.assertEqual(
            t.calls[0]["url"],
            "https://api.rct2008.com:8443/%s/getMe" % FAKE,
        )

    def test_method_case_kept(self):
        c, t = client([(200, {"ok": True, "result": {"message_id": 1}})])
        c.call("sendTextMessage", {"chat_type": 1, "chat_id": 2, "text": "hi"})
        self.assertTrue(t.calls[0]["url"].endswith("/sendTextMessage"))

    def test_sydney_host(self):
        c, t = client([(200, {"ok": True, "result": {}})], host="sydney")
        c.call("getMe", http_method="GET")
        self.assertTrue(t.calls[0]["url"].startswith("https://api.sydney.im:8443/"))

    def test_sydney_methods_route(self):
        c, t = client([(200, {"ok": True, "result": []})])
        c.call("getGroupBlackList", {"chat_id": 1, "offset": 0, "limit": 10})
        self.assertTrue(t.calls[0]["url"].startswith("https://api.sydney.im:8443/"))

    def test_repr_has_no_token(self):
        c, _ = client([])
        self.assertNotIn(FAKE, repr(c))
        self.assertNotIn("FAKE-TOKEN", repr(c))

    def test_redact(self):
        out = potato.redact("url /%s/getMe failed" % FAKE, FAKE)
        self.assertNotIn(FAKE, out)
        self.assertNotIn("FAKE-TOKEN", out)


class AddressParsing(unittest.TestCase):
    def test_words(self):
        self.assertEqual(potato.parse_address("user:5"), (1, 5))
        self.assertEqual(potato.parse_address("group:5"), (2, 5))
        self.assertEqual(potato.parse_address("channel:5"), (3, 5))
        self.assertEqual(potato.parse_address("super:5"), (3, 5))
        self.assertEqual(potato.parse_address("2:5"), (2, 5))

    def test_alias(self):
        self.assertEqual(
            potato.parse_address("main", {"main": "channel:9"}), (3, 9))

    def test_bad(self):
        for bad in ("group", "group:abc", "room:5", "9:5"):
            with self.assertRaises(potato.PotatoError):
                potato.parse_address(bad)


class SendText(unittest.TestCase):
    def test_payload(self):
        c, t = client([(200, {"ok": True, "result": {"message_id": 27315}})])
        result = c.call("sendTextMessage",
                        {"chat_type": 1, "chat_id": 20216742, "text": "hello"})
        self.assertEqual(result["message_id"], 27315)
        body = json.loads(t.calls[0]["body"])
        self.assertEqual(body, {"chat_type": 1, "chat_id": 20216742, "text": "hello"})
        self.assertEqual(t.calls[0]["headers"]["Content-Type"], "application/json")

    def test_unicode_round_trip(self):
        text = "héllo 🥔 \"quotes\" \\ newline\n土豆"
        c, t = client([(200, {"ok": True, "result": {"message_id": 1}})])
        c.call("sendTextMessage", {"chat_type": 2, "chat_id": 3, "text": text})
        self.assertEqual(json.loads(t.calls[0]["body"])["text"], text)


class Errors(unittest.TestCase):
    def test_ok_false(self):
        c, _ = client([(200, {"ok": False, "description": "chat not found",
                               "error_code": 400})])
        with self.assertRaises(potato.PotatoError) as ctx:
            c.call("sendTextMessage", {"chat_type": 1, "chat_id": 2, "text": "x"})
        self.assertIn("chat not found", str(ctx.exception))
        self.assertNotIn(FAKE, str(ctx.exception))

    def test_http_error_html(self):
        c, _ = client([(500, "<html>boom</html>")])
        with self.assertRaises(potato.PotatoError):
            c.call("getMe", http_method="GET")

    def test_missing_ok(self):
        c, _ = client([(200, {"result": {}})])
        with self.assertRaises(potato.PotatoError):
            c.call("getMe", http_method="GET")

    def test_ok_no_result(self):
        c, _ = client([(200, {"ok": True})])
        self.assertIsNone(c.call("editMessageText",
                                 {"chat_type": 1, "chat_id": 2,
                                  "message_id": 3, "text": "x"}))

    def test_server_echoes_token_redacted(self):
        c, _ = client([(200, {"ok": False, "description": "bad token " + FAKE,
                               "error_code": 1002})])
        with self.assertRaises(potato.PotatoError) as ctx:
            c.call("getMe", http_method="GET")
        self.assertNotIn(FAKE, str(ctx.exception))
        self.assertNotIn("FAKE-TOKEN", str(ctx.exception))

    def test_transport_error_no_token(self):
        def boom(*a):
            raise OSError("connect failed for /%s/getMe" % FAKE)
        c = potato.Client(token=FAKE, transport=boom, pace_seconds=0)
        with self.assertRaises(potato.PotatoError) as ctx:
            c.call("getMe", http_method="GET")
        self.assertNotIn(FAKE, str(ctx.exception))


class DryRunAndDemo(unittest.TestCase):
    def test_dry_run_no_network(self):
        c, t = client([], dry_run=True)
        result = c.call("sendTextMessage",
                        {"chat_type": 3, "chat_id": 9, "text": "test"})
        self.assertTrue(result["dry_run"])
        self.assertEqual(len(t.calls), 0)
        self.assertNotIn(FAKE, json.dumps(result))

    def test_dry_run_no_token_needed(self):
        transport = MockTransport([])
        c = potato.Client(token="", transport=transport, dry_run=True,
                          pace_seconds=0)
        result = c.call("sendTextMessage",
                        {"chat_type": 3, "chat_id": 9, "text": "test"})
        self.assertTrue(result["dry_run"])
        self.assertEqual(len(transport.calls), 0)

    def test_live_no_token_errors_before_network(self):
        transport = MockTransport([])
        c = potato.Client(token="", transport=transport, pace_seconds=0)
        with self.assertRaises(potato.PotatoError):
            c.call("getMe", http_method="GET")
        self.assertEqual(len(transport.calls), 0)

    def test_demo(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = potato.run_demo()
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("DEMO MODE", out)
        self.assertIn("group:11370003", out)
        self.assertIn("channel:12345673", out)
        self.assertNotIn(FAKE, out)


class PollDedupe(unittest.TestCase):
    def update(self, uid, text="hi"):
        return {"update_id": uid, "message": {
            "message_id": uid, "chat": {"id": 5, "type": 2, "title": "g"},
            "from": {"id": 6, "first_name": "A", "last_name": "", "username": ""},
            "text": text, "date": 1765700000,
        }}

    def test_dedupe_and_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            state = potato.load_state(state_path)
            c, _ = client([
                (200, {"ok": True, "result": [self.update(1), self.update(2)]}),
                (200, {"ok": True, "result": [self.update(2), self.update(3)]}),
                (200, {"ok": True, "result": []}),
            ])
            lines = []
            n1 = potato.poll_once(c, state, state_path, out=lines.append)
            n2 = potato.poll_once(c, state, state_path, out=lines.append)
            n3 = potato.poll_once(c, state, state_path, out=lines.append)
            self.assertEqual((n1, n2, n3), (2, 1, 0))
            saved = potato.load_state(state_path)
            self.assertEqual(saved["last_update_id"], 3)
            self.assertEqual(sorted(saved["seen"]), [1, 2, 3])

    def test_non_message_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            state = potato.load_state(state_path)
            c, _ = client([(200, {"ok": True, "result": [
                {"update_id": 10, "inline_query": {"query": "cats"}},
                {"update_id": 11, "callback_query": {"data": "yes"}},
                {"message": {"text": "no id"}},
            ]})])
            lines = []
            n = potato.poll_once(c, state, state_path, out=lines.append)
            self.assertEqual(n, 2)
            self.assertTrue(any("inline query" in line for line in lines))


class Media(unittest.TestCase):
    def test_multipart_photo(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "pic.jpg"
            img.write_bytes(b"\xff\xd8\xff\x00binary\r\nbytes")
            c, t = client([(200, {"ok": True, "result":
                                   {"message_id": 7, "file_id": "abc"}})])
            result = c.call("sendPhoto",
                            {"chat_type": 3, "chat_id": 9, "caption": "look"},
                            files={"photo": str(img)})
            self.assertEqual(result["file_id"], "abc")
            call = t.calls[0]
            self.assertTrue(call["headers"]["Content-Type"].startswith(
                "multipart/form-data; boundary="))
            self.assertIn(b'name="photo"; filename="pic.jpg"', call["body"])
            self.assertIn(b"\xff\xd8\xff\x00binary\r\nbytes", call["body"])
            self.assertNotIn(tmp.encode(), call["body"])

    def test_photo_by_file_id_is_json(self):
        c, t = client([(200, {"ok": True, "result": {"message_id": 7}})])
        c.call("sendPhoto", {"chat_type": 3, "chat_id": 9, "photo": "file123"})
        self.assertEqual(t.calls[0]["headers"]["Content-Type"], "application/json")

    def test_validate_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "big.jpg"
            big.write_bytes(b"x" * (2 * 1024 * 1024 + 1))
            with self.assertRaises(potato.PotatoError):
                potato.validate_media("photo", str(big), None)
            gif = Path(tmp) / "anim.gif"
            gif.write_bytes(b"GIF89a")
            with self.assertRaises(potato.PotatoError):
                potato.validate_media("photo", str(gif), None)
            with self.assertRaises(potato.PotatoError):
                potato.validate_media("photo", None, "x" * 201)
            with self.assertRaises(potato.PotatoError):
                potato.validate_media("document", str(Path(tmp) / "nope.pdf"), None)


class GroupsRendering(unittest.TestCase):
    def test_object_shape(self):
        lines = potato.render_groups(potato.DEMO_GROUPS)
        text = "\n".join(lines)
        self.assertIn("group:11370003", text)
        self.assertIn("channel:12345673", text)
        self.assertIn("main channel", text)

    def test_string_shape_tolerated(self):
        lines = potato.render_groups({"Groups": ["111"], "Channels": []})
        self.assertIn("group:111", lines[0])


class ConfigSafety(unittest.TestCase):
    def test_config_round_trip_mode_600(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            potato.save_config({"token": FAKE, "aliases": {}}, path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            data = potato.load_config(path)
            self.assertEqual(data["token"], FAKE)

    def test_config_refuses_loose_perms(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"token": FAKE}))
            path.chmod(0o644)
            with self.assertRaises(potato.PotatoError):
                potato.load_config(path)


class CliDryRun(unittest.TestCase):
    def test_send_dry_run_via_cli(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = potato.main(["send", "--to", "channel:12345673", "hello"])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("DRY RUN", out)
        self.assertNotIn(FAKE, out)

    def test_demo_via_cli(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = potato.main(["demo"])
        self.assertEqual(code, 0)
        self.assertIn("DEMO MODE", buf.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
