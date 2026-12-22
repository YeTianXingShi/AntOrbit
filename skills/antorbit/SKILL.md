---
name: antorbit
description: Publish static or interactive websites (reports, dashboards, prototypes, approval/feedback forms) to a self-hosted AntOrbit server for remote access under /s/<slug>/, inspect submissions or KV state, and push mobile notifications via Bark or ntfy. Use whenever the user asks to put a generated webpage online, share a remote link, collect web form feedback/approvals, or push notifications to their phone/channels.
---

# AntOrbit — Online Site Publishing & Push Notifications

Use the bundled zero-dependency Python 3 CLI script [antorbit.py](./scripts/antorbit.py) to deploy websites to the user's self-hosted AntOrbit server, inspect form submissions / KV state, and send push notifications via configured Bark or ntfy channels. No MCP server, `uvx`, or third-party Python packages are required.

Let `CLI` denote the absolute path to `scripts/antorbit.py` relative to this skill directory (e.g. `python3 <skill_dir>/scripts/antorbit.py`).

## Credentials & Configuration (Cloud & Local)

The CLI resolves `ANTORBIT_URL` and `ANTORBIT_API_KEY` in this order:
1. CLI flags `--server-url` / `--api-key` (before the subcommand)
2. Environment variables `ANTORBIT_URL` and `ANTORBIT_API_KEY`
3. JSON config file via `--config`, `ANTORBIT_CONFIG`, or `~/.config/antorbit/config.json`:
   ```json
   {
     "ANTORBIT_URL": "https://your-antorbit-host.example.com",
     "ANTORBIT_API_KEY": "ao_your_api_key_here"
   }
   ```

**If credentials are missing (exit code `2`)**:
- **Never** ask the user to paste `ANTORBIT_API_KEY` as plaintext in chat.
- In Antigravity Cloud, emit a credential card so the secret is stored securely:
  - For `ANTORBIT_API_KEY`:
    ```xml
    <credential-card kind="raw_secret" label="AntOrbit API Key" env-var="ANTORBIT_API_KEY" reason="Authenticate requests to your self-hosted AntOrbit server API"></credential-card>
    ```
  - If `ANTORBIT_URL` is not set yet, ask the user for their AntOrbit server base URL (e.g. `https://your-antorbit-host.example.com`, non-secret) and pass it via `--server-url` or save it in `~/.config/antorbit/config.json`.
  - If the user has already configured a host-scoped HTTP secret (`http_secret`) for their AntOrbit domain, the CLI works seamlessly with proxy-injected `Authorization: Bearer ...` headers as well.
- Never print, echo, or commit `ANTORBIT_API_KEY`.

## Core Rules for Generated Websites (CRITICAL)

Whenever generating or editing any webpage (single-file HTML, multi-file static site, or Vite/Vue/React/Tailwind app) for AntOrbit, **also read and follow the sibling `antorbit-web-spec` skill** (`../antorbit-web-spec/SKILL.md`) to enforce the unified AntOrbit Slate + Sky Design System, mobile/CJK typography, modern native HTML/CSS, and SDK UX patterns.

Because AntOrbit serves every site under a path prefix (`/s/<slug>/`):

1. **Always use relative paths for site assets and links**:
   - Use `./app.js`, `./styles.css`, `assets/logo.png`, or inline CSS/JS.
   - **Never** use root-absolute paths like `/assets/app.js` or `/style.css` — they will 404 under `/s/<slug>/`.
   - If building with Vite/React/Vue, set `base: './'` and use **hash routing** (`createWebHashHistory` / `HashRouter`) before running `npm run build`.
2. **The only allowed root-absolute built-in assets are AntOrbit's server-hosted assets**:
   ```html
   <link rel="stylesheet" href="/_antorbit/ui.css">
   <script src="/_antorbit/sdk.js"></script>
   ```
   - Include `/_antorbit/ui.css` on hosted pages for instant unified Slate + Sky styling (inline CSS instead only when the user specifically wants a standalone offline-openable HTML file).
   - Include `/_antorbit/sdk.js` whenever the page needs form submission or KV state persistence.
3. **Server compatibility & publish `warnings`**:
   - By default, `publish` enables root-path rewriting (pass `--no-rewrite-paths` to disable) and returns a `warnings` list (e.g., unbuilt Vite source dir, JS root-absolute paths, missing SDK). Always inspect `warnings` and fix any real issue before sharing the link.
4. **Mobile-friendly by default**: Users frequently open published pages directly from Bark/ntfy mobile notifications. Always include `<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">` and responsive CSS.

## Built-in Interactive SDK (`/_antorbit/sdk.js`)

When a site is published with `--allow-submit` and/or `--kv-mode read|readwrite`, `window.AntOrbit` is ready with zero configuration:

### 1. Submitting Forms / Approvals (`--allow-submit`)

```html
<script src="/_antorbit/sdk.js"></script>
<script>
  async function handleApprove(decision, note, statusEl) {
    const res = await window.AntOrbit.submit({
      decision,
      note,
      submittedAt: new Date().toISOString()
    });
    statusEl.textContent = '已提交，回执编号 #' + res.id;
  }
</script>
```

- Pass `--notify-on-submit` (and optionally `--notify-channel <name>`) when publishing if the user should get a push alert whenever a submission arrives.
- Retrieve submissions later via `submissions <slug>`.

### 2. Lightweight JSON KV Store (`--kv-mode read` or `readwrite`)

```html
<script src="/_antorbit/sdk.js"></script>
<script>
  const checklist = (await window.AntOrbit.kv.get('checklist')) || [];
  await window.AntOrbit.kv.set('checklist', [...checklist, { text: 'Done', ok: true }]);
  const allItems = await window.AntOrbit.kv.list();
</script>
```

- Keep `--kv-mode off` (default) for plain read-only pages. Only enable `readwrite` when visitors need to save state directly from the browser.

## CLI Command Reference

### Publish a Single-File HTML Page
Prefer `--html-file` or `--stdin` to avoid shell-escaping limits:
```bash
python3 <skill_dir>/scripts/antorbit.py publish \
  --html-file ./report.html \
  --title "发布审批单" \
  --slug release-v1 \
  --allow-submit \
  --notify-on-submit \
  --notify-on-publish \
  --notify-level timeSensitive
```

### Publish a Multi-File or Built SPA Directory
The CLI automatically packs the directory into a ZIP archive, skipping `.git`, `node_modules`, `__pycache__`, `.venv`, `.env*`, and private keys:
```bash
python3 <skill_dir>/scripts/antorbit.py publish \
  --dir ./dist \
  --title "运营看板" \
  --slug ops-dashboard
```
Re-publishing with the same `--slug` updates static files in place while **preserving** existing form submissions and KV data.

Useful optional flags on `publish`:
- `--slug <slug>`: omit to auto-generate an unguessable random slug
- `--description <text>`: summary shown in Admin UI and default push body
- `--password <pw>` / `--clear-password`: enable or remove password protection
- `--ttl-hours <hours>`: auto-expire after N hours (`0` or omit for permanent)
- `--kv-mode off|read|readwrite`
- `--notify-title <t>` / `--notify-body <b>` / `--notify-channel <name>` / `--notify-group <g>`
- `--no-rewrite-paths`: disable automatic HTML/CSS root-path rewriting

### Manage Sites
```bash
python3 <skill_dir>/scripts/antorbit.py list-sites
python3 <skill_dir>/scripts/antorbit.py get-site <slug>
python3 <skill_dir>/scripts/antorbit.py update-site <slug> --title "新标题" --ttl-hours 48 --allow-submit true
python3 <skill_dir>/scripts/antorbit.py delete-site <slug>
```

### Read Submissions & Manage KV State
```bash
python3 <skill_dir>/scripts/antorbit.py submissions <slug> --limit 50 --since-id 0
python3 <skill_dir>/scripts/antorbit.py kv-list <slug>
python3 <skill_dir>/scripts/antorbit.py kv-get <slug> <key>
python3 <skill_dir>/scripts/antorbit.py kv-set <slug> <key> --value '{"count": 1}'
python3 <skill_dir>/scripts/antorbit.py kv-set <slug> <key> --raw "plain text"
python3 <skill_dir>/scripts/antorbit.py kv-set <slug> <key> --value-file ./data.json
python3 <skill_dir>/scripts/antorbit.py kv-delete <slug> <key>
```

### Discover Channels & Send Notifications
```bash
python3 <skill_dir>/scripts/antorbit.py channels
python3 <skill_dir>/scripts/antorbit.py notify \
  --title "任务已完成" \
  --body "构建与测试已全部通过" \
  --url "https://your-antorbit-host.example.com/s/release-v1/" \
  --level active \
  --channel bark-iphone \
  --group AntOrbit
```

Priority levels (`--level` / `--notify-level`):
- `passive`: low-priority / silent info
- `active`: standard notification (default)
- `timeSensitive`: important / needs prompt attention
- `critical`: urgent alert

## Verification & Error Handling
- Run `python3 <skill_dir>/scripts/antorbit.py list-sites` to verify connectivity and credentials.
- Exit code `0`: success (JSON printed to stdout).
- Exit code `1`: API or network error (JSON `{"error": "...", "status": ...}` on stderr).
- Exit code `2`: missing/invalid config or CLI arguments (JSON error on stderr).
- Always inspect `warnings` in `publish` responses and clearly return the clickable `site.url` to the user.
