"""Zero-dependency unit tests for skills/antorbit/scripts/antorbit.py."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

CLI_PATH = Path(__file__).resolve().parent.parent / "skills" / "antorbit" / "scripts" / "antorbit.py"
SPEC = importlib.util.spec_from_file_location("antorbit_cli", CLI_PATH)
assert SPEC is not None and SPEC.loader is not None
antorbit = importlib.util.module_from_spec(SPEC)
sys.modules["antorbit_cli"] = antorbit
SPEC.loader.exec_module(antorbit)


class _MockServerState:
    def __init__(self) -> None:
        self.requests: list[dict[str, object]] = []
        self.next_status = 200
        self.next_body: dict[str, object] = {"ok": True}


def _start_mock_server(state: _MockServerState) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length else b""
            state.requests.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": raw_body,
                }
            )
            payload = json.dumps(state.next_body).encode("utf-8")
            self.send_response(state.next_status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = _handle
        do_POST = _handle
        do_PATCH = _handle
        do_PUT = _handle
        do_DELETE = _handle

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


class TestSkillCLI(unittest.TestCase):
    def test_pack_directory_skips_ignored_and_sensitive_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "index.html").write_text("<h1>Hello</h1>", encoding="utf-8")
            (root / "assets").mkdir()
            (root / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
            (root / ".git").mkdir()
            (root / ".git" / "config").write_text("secret", encoding="utf-8")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "pkg.js").write_text("big", encoding="utf-8")
            (root / ".vscode").mkdir()
            (root / ".vscode" / "settings.json").write_text("{}", encoding="utf-8")
            (root / ".env").write_text("SECRET=1", encoding="utf-8")
            (root / ".env.production").write_text("SECRET=2", encoding="utf-8")
            (root / "server.key").write_text("PRIVATE KEY", encoding="utf-8")
            (root / "cert.pem").write_text("CERT", encoding="utf-8")
            (root / "link.txt").symlink_to(root / "index.html")

            raw, count = antorbit.pack_directory_to_zip(root)
            self.assertEqual(count, 2)
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                self.assertEqual(sorted(zf.namelist()), ["assets/app.js", "index.html"])

    def test_pack_directory_rejects_empty_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(antorbit.AntOrbitError):
                antorbit.pack_directory_to_zip(tmp)

    def test_credentials_priority_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(
                json.dumps({"ANTORBIT_URL": "https://cfg.example.com/", "ANTORBIT_API_KEY": "ao_cfg"}),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                url, key = antorbit.resolve_credentials(config_path=str(cfg))
                self.assertEqual((url, key), ("https://cfg.example.com", "ao_cfg"))

            with mock.patch.dict(
                os.environ,
                {"ANTORBIT_URL": "https://env.example.com", "ANTORBIT_API_KEY": "ao_env"},
                clear=True,
            ):
                url, key = antorbit.resolve_credentials(config_path=str(cfg))
                self.assertEqual((url, key), ("https://env.example.com", "ao_env"))

                url, key = antorbit.resolve_credentials(
                    cli_url="https://cli.example.com/",
                    cli_api_key="ao_cli",
                    config_path=str(cfg),
                )
                self.assertEqual((url, key), ("https://cli.example.com", "ao_cli"))

            stderr = io.StringIO()
            with mock.patch.dict(os.environ, {}, clear=True), redirect_stderr(stderr):
                code = antorbit.main(["--config", str(Path(tmp) / "missing.json"), "list-sites"])
            self.assertEqual(code, 2)
            self.assertIn("Config file not found", stderr.getvalue())

            stderr = io.StringIO()
            with mock.patch.dict(os.environ, {"ANTORBIT_CONFIG": str(Path(tmp) / "missing.json")}, clear=True), redirect_stderr(stderr):
                code = antorbit.main(["list-sites"])
            self.assertEqual(code, 2)
            self.assertIn("ANTORBIT_URL", stderr.getvalue())
            self.assertIn("ANTORBIT_API_KEY", stderr.getvalue())

    def test_publish_directory_and_notify(self) -> None:
        state = _MockServerState()
        server, base_url = _start_mock_server(state)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "index.html").write_text("<h1>Hi</h1>", encoding="utf-8")
                state.next_status = 201
                state.next_body = {
                    "site": {"slug": "demo", "url": f"{base_url}/s/demo/"},
                    "updated": False,
                    "warnings": [],
                }
                stdout = io.StringIO()
                with mock.patch.dict(
                    os.environ,
                    {"ANTORBIT_URL": base_url, "ANTORBIT_API_KEY": "ao_test"},
                    clear=True,
                ), redirect_stdout(stdout):
                    code = antorbit.main(
                        [
                            "publish",
                            "--dir",
                            tmp,
                            "--slug",
                            "demo",
                            "--allow-submit",
                            "--no-rewrite-paths",
                        ]
                    )
                self.assertEqual(code, 0)
                parsed = json.loads(stdout.getvalue())
                self.assertEqual(parsed["site"]["slug"], "demo")

                req = state.requests[-1]
                self.assertEqual(req["method"], "POST")
                self.assertEqual(req["path"], "/api/v1/sites")
                headers = req["headers"]
                assert isinstance(headers, dict)
                self.assertEqual(headers["authorization"], "Bearer ao_test")
                self.assertTrue(headers["content-type"].startswith("multipart/form-data; boundary="))
                self.assertIn(antorbit.USER_AGENT, headers["user-agent"])
                raw_body = req["body"]
                assert isinstance(raw_body, bytes)
                self.assertIn(b'name="rewrite_paths"\r\n\r\nfalse', raw_body)
                self.assertIn(b'name="allow_submit"\r\n\r\ntrue', raw_body)
                self.assertIn(b'filename="site.zip"', raw_body)

                state.next_status = 200
                state.next_body = {"ok": True, "log": {"id": 1}}
                stdout = io.StringIO()
                with mock.patch.dict(
                    os.environ,
                    {"ANTORBIT_URL": base_url, "ANTORBIT_API_KEY": "ao_test"},
                    clear=True,
                ), redirect_stdout(stdout):
                    code = antorbit.main(
                        ["notify", "--title", "Done", "--body", "Ready", "--url", f"{base_url}/s/demo/"]
                    )
                self.assertEqual(code, 0)
                nreq = state.requests[-1]
                self.assertEqual(nreq["path"], "/api/v1/notify")
                nbody = json.loads(nreq["body"].decode("utf-8"))  # type: ignore[union-attr]
                self.assertEqual(nbody["title"], "Done")
                self.assertEqual(nbody["url"], f"{base_url}/s/demo/")
        finally:
            server.shutdown()
            server.server_close()

    def test_publish_html_file_update_submissions_kv_and_error(self) -> None:
        state = _MockServerState()
        server, base_url = _start_mock_server(state)
        env = {"ANTORBIT_URL": base_url, "ANTORBIT_API_KEY": "ao_secret"}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                html_file = Path(tmp) / "page.html"
                html_file.write_text("<!doctype html><title>T</title>", encoding="utf-8")
                with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(io.StringIO()):
                    self.assertEqual(
                        antorbit.main(["publish", "--html-file", str(html_file), "--slug", "p1"]), 0
                    )
                body = json.loads(state.requests[-1]["body"].decode("utf-8"))  # type: ignore[union-attr]
                self.assertEqual(body["slug"], "p1")
                self.assertIn("<title>T</title>", body["html"])

                with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(io.StringIO()):
                    self.assertEqual(
                        antorbit.main(
                            [
                                "update-site",
                                "p1",
                                "--title",
                                "New",
                                "--allow-submit",
                                "true",
                                "--kv-mode",
                                "readwrite",
                            ]
                        ),
                        0,
                    )
                self.assertEqual(state.requests[-1]["method"], "PATCH")
                ubody = json.loads(state.requests[-1]["body"].decode("utf-8"))  # type: ignore[union-attr]
                self.assertEqual(ubody["title"], "New")
                self.assertIs(ubody["allow_submit"], True)
                self.assertEqual(ubody["kv_mode"], "readwrite")

                with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(io.StringIO()):
                    self.assertEqual(
                        antorbit.main(["submissions", "p1", "--limit", "10", "--since-id", "5"]), 0
                    )
                self.assertEqual(state.requests[-1]["path"], "/api/v1/sites/p1/submissions?limit=10&since_id=5")

                with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(io.StringIO()):
                    self.assertEqual(
                        antorbit.main(["kv-set", "p1", "my/key", "--value", '{"n": 42}']), 0
                    )
                self.assertEqual(state.requests[-1]["method"], "PUT")
                self.assertEqual(state.requests[-1]["path"], "/api/v1/sites/p1/kv/my%2Fkey")
                kv_body = json.loads(state.requests[-1]["body"].decode("utf-8"))  # type: ignore[union-attr]
                self.assertEqual(kv_body, {"value": {"n": 42}})

                with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(io.StringIO()):
                    self.assertEqual(antorbit.main(["kv-set", "p1", "note", "--raw", "hello"]), 0)
                kv_raw = json.loads(state.requests[-1]["body"].decode("utf-8"))  # type: ignore[union-attr]
                self.assertEqual(kv_raw, {"value": "hello"})

                for cmd in (
                    ["get-site", "p1"],
                    ["delete-site", "p1"],
                    ["kv-list", "p1"],
                    ["kv-get", "p1", "note"],
                    ["kv-delete", "p1", "note"],
                    ["channels"],
                ):
                    with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(io.StringIO()):
                        self.assertEqual(antorbit.main(cmd), 0)

                state.next_status = 401
                state.next_body = {"detail": "Invalid API key"}
                stderr = io.StringIO()
                with mock.patch.dict(os.environ, env, clear=True), redirect_stderr(stderr):
                    code = antorbit.main(["list-sites"])
                self.assertEqual(code, 1)
                err = json.loads(stderr.getvalue())
                self.assertEqual(err["status"], 401)
                self.assertNotIn("ao_secret", stderr.getvalue())
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
