#!/usr/bin/env python3
"""Zero-dependency CLI client for AntOrbit Skill (Python 3.11+ stdlib only)."""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Any

USER_AGENT = "AntOrbit-Skill-CLI/0.2"
DEFAULT_CONFIG_PATH = Path.home() / ".config" / "antorbit" / "config.json"

SKIP_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    ".idea",
    ".vscode",
}
SKIP_FILES = {".DS_Store", "Thumbs.db", ".npmrc", ".pypirc", "id_rsa", "id_ed25519"}
SKIP_EXTENSIONS = {".pem", ".key", ".p12", ".pfx"}


class AntOrbitError(RuntimeError):
    """Raised when an API call or input validation fails."""

    def __init__(self, message: str, *, status: int | None = None, exit_code: int = 1) -> None:
        super().__init__(message)
        self.status = status
        self.exit_code = exit_code


def _should_skip_file(filename: str) -> bool:
    lower = filename.lower()
    if filename in SKIP_FILES or lower == ".env" or lower.startswith(".env."):
        return True
    return Path(lower).suffix in SKIP_EXTENSIONS


def pack_directory_to_zip(directory: str | Path) -> tuple[bytes, int]:
    """Pack a local directory into an in-memory ZIP archive. Returns (zip_bytes, file_count)."""
    root = Path(directory).expanduser().resolve()
    if not root.exists():
        raise AntOrbitError(f"Directory does not exist: {root}")
    if not root.is_dir():
        raise AntOrbitError(f"Path is not a directory: {root}")

    buf = io.BytesIO()
    file_count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for filename in sorted(filenames):
                if _should_skip_file(filename):
                    continue
                full_path = Path(dirpath) / filename
                if full_path.is_symlink():
                    continue
                arcname = full_path.relative_to(root).as_posix()
                zf.write(full_path, arcname)
                file_count += 1

    if file_count == 0:
        raise AntOrbitError(f"Directory contains no uploadable files: {root}")
    return buf.getvalue(), file_count


def _encode_multipart(
    fields: dict[str, str],
    files: dict[str, tuple[str, bytes, str]],
) -> tuple[bytes, str]:
    boundary = f"----AntOrbitBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(f"{value}\r\n".encode("utf-8"))

    for field_name, (filename, content, content_type) in files.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            (
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(content)
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _load_config_file(config_path: Path | None) -> dict[str, Any]:
    path = config_path
    if path is None:
        env_path = os.environ.get("ANTORBIT_CONFIG", "").strip()
        path = Path(env_path).expanduser() if env_path else DEFAULT_CONFIG_PATH
    if not path.is_file():
        if config_path is not None:
            raise AntOrbitError(f"Config file not found: {path}", exit_code=2)
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AntOrbitError(f"Failed to read config file {path}: {exc}", exit_code=2) from exc
    if not isinstance(data, dict):
        raise AntOrbitError(f"Config file must contain a JSON object: {path}", exit_code=2)
    return data


def resolve_credentials(
    *,
    cli_url: str | None = None,
    cli_api_key: str | None = None,
    config_path: str | None = None,
) -> tuple[str, str]:
    """Resolve (base_url, api_key) with priority: CLI flags > env vars > config file."""
    cfg_path = Path(config_path).expanduser() if config_path else None
    cfg = _load_config_file(cfg_path)

    raw_url = (
        cli_url
        if cli_url is not None
        else (
            os.environ.get("ANTORBIT_URL")
            or cfg.get("ANTORBIT_URL")
            or cfg.get("url")
            or ""
        )
    )
    raw_key = (
        cli_api_key
        if cli_api_key is not None
        else (
            os.environ.get("ANTORBIT_API_KEY")
            or cfg.get("ANTORBIT_API_KEY")
            or cfg.get("api_key")
            or ""
        )
    )

    url = str(raw_url).strip().rstrip("/")
    api_key = str(raw_key).strip()

    missing: list[str] = []
    if not url:
        missing.append("ANTORBIT_URL")
    if not api_key:
        missing.append("ANTORBIT_API_KEY")
    if missing:
        raise AntOrbitError(
            f"Missing required configuration: {', '.join(missing)}. "
            "Set environment variables or create ~/.config/antorbit/config.json.",
            exit_code=2,
        )

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise AntOrbitError(
            f"Invalid ANTORBIT_URL '{url}': expected http(s)://host[:port].",
            exit_code=2,
        )
    return url, api_key


class AntOrbitClient:
    def __init__(self, base_url: str, api_key: str, timeout: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
    ) -> Any:
        url = f"{self.base_url}/api/v1{path}"
        if params:
            filtered = {k: v for k, v in params.items() if v is not None}
            if filtered:
                url = f"{url}?{urllib.parse.urlencode(filtered)}"

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif raw_body is not None:
            data = raw_body
            if content_type:
                headers["Content-Type"] = content_type

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw_resp = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            err_text = exc.read().decode("utf-8", errors="replace")
            try:
                err_data = json.loads(err_text)
                detail = err_data.get("detail", err_text) if isinstance(err_data, dict) else err_text
            except ValueError:
                detail = err_text or exc.reason
            raise AntOrbitError(
                f"AntOrbit API error ({exc.code}): {detail}",
                status=exc.code,
            ) from exc
        except urllib.error.URLError as exc:
            raise AntOrbitError(f"Failed to reach AntOrbit server ({url}): {exc.reason}") from exc
        except TimeoutError as exc:
            raise AntOrbitError(f"Request to AntOrbit server timed out ({url})") from exc

        if not raw_resp.strip():
            return {}
        try:
            return json.loads(raw_resp)
        except ValueError:
            return {"raw": raw_resp}

    def publish_site(
        self,
        *,
        directory: str | None = None,
        html: str | None = None,
        slug: str | None = None,
        title: str | None = None,
        description: str = "",
        password: str | None = None,
        clear_password: bool = False,
        ttl_hours: float | None = None,
        allow_submit: bool = False,
        kv_mode: str = "off",
        notify_on_submit: bool = False,
        notify_channel: str = "",
        notify_on_publish: bool = False,
        notify_title: str | None = None,
        notify_body: str | None = None,
        notify_level: str = "active",
        notify_group: str | None = None,
        rewrite_paths: bool = True,
    ) -> dict[str, Any]:
        if bool(directory) == (html is not None):
            raise AntOrbitError(
                "Provide exactly one input source: --dir, --html-file, --html, or --stdin.",
                exit_code=2,
            )

        if html is not None:
            if not html.strip():
                raise AntOrbitError("HTML content cannot be empty.", exit_code=2)
            payload: dict[str, Any] = {
                "html": html,
                "slug": slug,
                "title": title,
                "description": description,
                "password": password,
                "clear_password": clear_password,
                "ttl_hours": ttl_hours,
                "allow_submit": allow_submit,
                "kv_mode": kv_mode,
                "notify_on_submit": notify_on_submit,
                "notify_channel": notify_channel,
                "notify_on_publish": notify_on_publish,
                "notify_title": notify_title,
                "notify_body": notify_body,
                "notify_level": notify_level,
                "notify_group": notify_group,
                "rewrite_paths": rewrite_paths,
            }
            return self._request("POST", "/sites", json_body=payload)

        assert directory is not None
        zip_bytes, _ = pack_directory_to_zip(directory)
        form_data: dict[str, str] = {
            "description": description,
            "clear_password": str(clear_password).lower(),
            "allow_submit": str(allow_submit).lower(),
            "kv_mode": kv_mode,
            "notify_on_submit": str(notify_on_submit).lower(),
            "notify_channel": notify_channel,
            "notify_on_publish": str(notify_on_publish).lower(),
            "notify_level": notify_level,
            "rewrite_paths": str(rewrite_paths).lower(),
        }
        if slug:
            form_data["slug"] = slug
        if title:
            form_data["title"] = title
        if password:
            form_data["password"] = password
        if ttl_hours is not None:
            form_data["ttl_hours"] = str(ttl_hours)
        if notify_title:
            form_data["notify_title"] = notify_title
        if notify_body:
            form_data["notify_body"] = notify_body
        if notify_group:
            form_data["notify_group"] = notify_group

        body, content_type = _encode_multipart(
            form_data,
            {"file": ("site.zip", zip_bytes, "application/zip")},
        )
        return self._request("POST", "/sites", raw_body=body, content_type=content_type)

    def list_sites(self) -> dict[str, Any]:
        return self._request("GET", "/sites")

    def get_site(self, slug: str) -> dict[str, Any]:
        return self._request("GET", f"/sites/{urllib.parse.quote(slug, safe='')}")

    def update_site(self, slug: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("PATCH", f"/sites/{urllib.parse.quote(slug, safe='')}", json_body=payload)

    def delete_site(self, slug: str) -> dict[str, Any]:
        return self._request("DELETE", f"/sites/{urllib.parse.quote(slug, safe='')}")

    def get_submissions(
        self, slug: str, *, limit: int = 50, since_id: int | None = None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if since_id is not None:
            params["since_id"] = since_id
        return self._request(
            "GET",
            f"/sites/{urllib.parse.quote(slug, safe='')}/submissions",
            params=params,
        )

    def kv_list(self, slug: str) -> dict[str, Any]:
        return self._request("GET", f"/sites/{urllib.parse.quote(slug, safe='')}/kv")

    def kv_get(self, slug: str, key: str) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/sites/{urllib.parse.quote(slug, safe='')}/kv/{urllib.parse.quote(key, safe='')}",
        )

    def kv_set(self, slug: str, key: str, value: Any) -> dict[str, Any]:
        return self._request(
            "PUT",
            f"/sites/{urllib.parse.quote(slug, safe='')}/kv/{urllib.parse.quote(key, safe='')}",
            json_body={"value": value},
        )

    def kv_delete(self, slug: str, key: str) -> dict[str, Any]:
        return self._request(
            "DELETE",
            f"/sites/{urllib.parse.quote(slug, safe='')}/kv/{urllib.parse.quote(key, safe='')}",
        )

    def list_channels(self) -> dict[str, Any]:
        return self._request("GET", "/channels")

    def send_notification(
        self,
        *,
        title: str,
        body: str,
        channel: str | None = None,
        url: str | None = None,
        level: str = "active",
        group: str | None = None,
        sound: str | None = None,
        icon: str | None = None,
        site_slug: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "title": title,
            "body": body,
            "channel": channel,
            "url": url,
            "level": level,
            "group": group,
            "sound": sound,
            "icon": icon,
            "site_slug": site_slug,
        }
        return self._request("POST", "/notify", json_body=payload)


def _parse_bool_flag(value: str) -> bool:
    norm = value.strip().lower()
    if norm in ("true", "1", "yes", "on"):
        return True
    if norm in ("false", "0", "no", "off"):
        return False
    raise argparse.ArgumentTypeError(f"Expected true or false, got '{value}'")


def _parse_json_value(raw: str, source: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AntOrbitError(f"Invalid JSON in {source}: {exc}", exit_code=2) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="antorbit.py",
        description="Zero-dependency CLI for publishing websites and sending notifications via AntOrbit.",
    )
    parser.add_argument(
        "--server-url",
        dest="server_url",
        help="AntOrbit server base URL (overrides ANTORBIT_URL)",
    )
    parser.add_argument("--api-key", help="AntOrbit API key (overrides ANTORBIT_API_KEY)")
    parser.add_argument(
        "--config",
        help="Path to JSON config file (default: ~/.config/antorbit/config.json)",
    )
    parser.add_argument("--timeout", type=float, default=60.0, help="HTTP timeout in seconds")

    sub = parser.add_subparsers(dest="command", required=True)

    # publish
    p_pub = sub.add_parser("publish", help="Publish or update a website from a directory or HTML.")
    src = p_pub.add_mutually_exclusive_group(required=True)
    src.add_argument("--dir", dest="directory", help="Local directory containing index.html and assets")
    src.add_argument("--html-file", help="Path to a single HTML file to upload")
    src.add_argument("--html", help="Inline HTML string (prefer --html-file or --stdin for large pages)")
    src.add_argument("--stdin", action="store_true", help="Read HTML content from stdin")
    p_pub.add_argument("--slug", help="Custom lowercase slug (omit to auto-generate)")
    p_pub.add_argument("--title", help="Site title")
    p_pub.add_argument("--description", default="", help="Site description")
    p_pub.add_argument("--password", help="Set access password")
    p_pub.add_argument("--clear-password", action="store_true", help="Remove existing password")
    p_pub.add_argument("--ttl-hours", type=float, help="Auto-expire after N hours (0 for permanent)")
    p_pub.add_argument("--allow-submit", action="store_true", help="Enable AntOrbit.submit()")
    p_pub.add_argument(
        "--kv-mode",
        choices=("off", "read", "readwrite"),
        default="off",
        help="Browser SDK KV access mode",
    )
    p_pub.add_argument("--notify-on-submit", action="store_true", help="Notify when a form is submitted")
    p_pub.add_argument("--notify-channel", default="", help="Named channel for notifications")
    p_pub.add_argument("--notify-on-publish", action="store_true", help="Push notification after publish")
    p_pub.add_argument("--notify-title", help="Notification title for publish push")
    p_pub.add_argument("--notify-body", help="Notification body for publish push")
    p_pub.add_argument(
        "--notify-level",
        choices=("passive", "active", "timeSensitive", "critical"),
        default="active",
        help="Priority level for publish push",
    )
    p_pub.add_argument("--notify-group", help="Notification group")
    p_pub.add_argument(
        "--no-rewrite-paths",
        action="store_true",
        help="Disable automatic root-absolute HTML/CSS path rewriting",
    )

    # list-sites
    sub.add_parser("list-sites", help="List all hosted websites and stats.")

    # get-site
    p_get = sub.add_parser("get-site", help="Get details for a hosted site.")
    p_get.add_argument("slug", help="Site slug")

    # update-site
    p_upd = sub.add_parser("update-site", help="Update site metadata/settings without re-uploading files.")
    p_upd.add_argument("slug", help="Site slug")
    p_upd.add_argument("--title", help="New title")
    p_upd.add_argument("--description", help="New description")
    p_upd.add_argument("--password", help="New access password")
    p_upd.add_argument("--clear-password", action="store_true", help="Remove existing password")
    p_upd.add_argument("--ttl-hours", type=float, help="New TTL in hours (0 for permanent)")
    p_upd.add_argument("--allow-submit", type=_parse_bool_flag, help="Enable/disable form submission (true|false)")
    p_upd.add_argument("--kv-mode", choices=("off", "read", "readwrite"), help="New KV access mode")
    p_upd.add_argument("--notify-on-submit", type=_parse_bool_flag, help="Notify on submit (true|false)")
    p_upd.add_argument("--notify-channel", help="Notification channel name")

    # delete-site
    p_del = sub.add_parser("delete-site", help="Permanently delete a hosted site and all its data.")
    p_del.add_argument("slug", help="Site slug")

    # submissions
    p_sub = sub.add_parser("submissions", help="Fetch form/approval submissions for a site.")
    p_sub.add_argument("slug", help="Site slug")
    p_sub.add_argument("--limit", type=int, default=50, help="Max records to return (1-500)")
    p_sub.add_argument("--since-id", type=int, help="Only return submissions with id > since_id")

    # kv-list
    p_kvl = sub.add_parser("kv-list", help="List all KV entries for a site.")
    p_kvl.add_argument("slug", help="Site slug")

    # kv-get
    p_kvg = sub.add_parser("kv-get", help="Read a single KV entry.")
    p_kvg.add_argument("slug", help="Site slug")
    p_kvg.add_argument("key", help="KV key")

    # kv-set
    p_kvs = sub.add_parser("kv-set", help="Write or update a KV entry.")
    p_kvs.add_argument("slug", help="Site slug")
    p_kvs.add_argument("key", help="KV key")
    val_grp = p_kvs.add_mutually_exclusive_group(required=True)
    val_grp.add_argument("--value", help="JSON-encoded value")
    val_grp.add_argument("--raw", help="Store raw string value without JSON parsing")
    val_grp.add_argument("--value-file", help="Path to a JSON file containing the value")
    val_grp.add_argument("--stdin", action="store_true", help="Read JSON value from stdin")

    # kv-delete
    p_kvd = sub.add_parser("kv-delete", help="Delete a KV entry.")
    p_kvd.add_argument("slug", help="Site slug")
    p_kvd.add_argument("key", help="KV key")

    # channels
    sub.add_parser("channels", help="List configured notification channels (Bark / ntfy).")

    # notify
    p_not = sub.add_parser("notify", help="Send a push notification via Bark or ntfy.")
    p_not.add_argument("--title", required=True, help="Notification title")
    p_not.add_argument("--body", required=True, help="Notification body")
    p_not.add_argument("--channel", help="Target channel name (omit for default)")
    p_not.add_argument("--url", help="Optional clickable URL")
    p_not.add_argument(
        "--level",
        choices=("passive", "active", "timeSensitive", "critical"),
        default="active",
        help="Notification priority level",
    )
    p_not.add_argument("--group", help="Notification group")
    p_not.add_argument("--sound", help="Notification sound")
    p_not.add_argument("--icon", help="Notification icon URL")
    p_not.add_argument("--site-slug", help="Associated site slug")

    return parser


def run_cli(argv: list[str] | None = None) -> dict[str, Any]:
    parser = build_parser()
    args = parser.parse_args(argv)

    base_url, api_key = resolve_credentials(
        cli_url=args.server_url,
        cli_api_key=args.api_key,
        config_path=args.config,
    )
    client = AntOrbitClient(base_url, api_key, timeout=args.timeout)

    cmd = args.command
    if cmd == "publish":
        html: str | None = None
        if args.html_file:
            html_path = Path(args.html_file).expanduser()
            try:
                html = html_path.read_text(encoding="utf-8")
            except OSError as exc:
                raise AntOrbitError(f"Failed to read HTML file {html_path}: {exc}", exit_code=2) from exc
        elif args.html is not None:
            html = args.html
        elif args.stdin:
            html = sys.stdin.read()

        return client.publish_site(
            directory=args.directory,
            html=html,
            slug=args.slug,
            title=args.title,
            description=args.description,
            password=args.password,
            clear_password=args.clear_password,
            ttl_hours=args.ttl_hours,
            allow_submit=args.allow_submit,
            kv_mode=args.kv_mode,
            notify_on_submit=args.notify_on_submit,
            notify_channel=args.notify_channel,
            notify_on_publish=args.notify_on_publish,
            notify_title=args.notify_title,
            notify_body=args.notify_body,
            notify_level=args.notify_level,
            notify_group=args.notify_group,
            rewrite_paths=not args.no_rewrite_paths,
        )

    if cmd == "list-sites":
        return client.list_sites()
    if cmd == "get-site":
        return client.get_site(args.slug)
    if cmd == "update-site":
        payload: dict[str, Any] = {"clear_password": args.clear_password}
        if args.title is not None:
            payload["title"] = args.title
        if args.description is not None:
            payload["description"] = args.description
        if args.password is not None:
            payload["password"] = args.password
        if args.ttl_hours is not None:
            payload["ttl_hours"] = args.ttl_hours
        if args.allow_submit is not None:
            payload["allow_submit"] = args.allow_submit
        if args.kv_mode is not None:
            payload["kv_mode"] = args.kv_mode
        if args.notify_on_submit is not None:
            payload["notify_on_submit"] = args.notify_on_submit
        if args.notify_channel is not None:
            payload["notify_channel"] = args.notify_channel
        return client.update_site(args.slug, payload)
    if cmd == "delete-site":
        return client.delete_site(args.slug)
    if cmd == "submissions":
        return client.get_submissions(args.slug, limit=args.limit, since_id=args.since_id)
    if cmd == "kv-list":
        return client.kv_list(args.slug)
    if cmd == "kv-get":
        return client.kv_get(args.slug, args.key)
    if cmd == "kv-set":
        if args.raw is not None:
            value: Any = args.raw
        elif args.value is not None:
            value = _parse_json_value(args.value, "--value")
        elif args.value_file:
            vpath = Path(args.value_file).expanduser()
            try:
                raw_text = vpath.read_text(encoding="utf-8")
            except OSError as exc:
                raise AntOrbitError(f"Failed to read value file {vpath}: {exc}", exit_code=2) from exc
            value = _parse_json_value(raw_text, str(vpath))
        else:
            value = _parse_json_value(sys.stdin.read(), "stdin")
        return client.kv_set(args.slug, args.key, value)
    if cmd == "kv-delete":
        return client.kv_delete(args.slug, args.key)
    if cmd == "channels":
        return client.list_channels()
    if cmd == "notify":
        return client.send_notification(
            title=args.title,
            body=args.body,
            channel=args.channel,
            url=args.url,
            level=args.level,
            group=args.group,
            sound=args.sound,
            icon=args.icon,
            site_slug=args.site_slug,
        )
    raise AntOrbitError(f"Unknown command: {cmd}", exit_code=2)


def main(argv: list[str] | None = None) -> int:
    try:
        result = run_cli(argv)
    except AntOrbitError as exc:
        err: dict[str, Any] = {"error": str(exc)}
        if exc.status is not None:
            err["status"] = exc.status
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return exc.exit_code
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
