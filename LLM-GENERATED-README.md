# Slide Studio

Application for creating and editing bilingual Quarto/Reveal.js presentations, managing reusable facts and images, keeping Python maintenance scripts, running AI recipes, and using an optional OpenRouter AI Chat that can edit the workspace. It runs on one person's computer or as a server whose users sign in and share one workspace.

The backend uses Python's standard library, listening on `127.0.0.1`. The frontend uses HTML, CSS and JavaScript, without a frontend build step.

## Requirements

- Python 3.11+ and a modern browser.
- Quarto CLI for rendering presentations to HTML.
- Bubblewrap (`bwrap`), which isolates Quarto while rendering. Bubblewrap is available on Linux only.
- Chromium or Chrome for automated PDF output and slide-image context, when available. The browser's print interface is an alternative for PDF export.
- Poppler (`pdftoppm`) for converting rendered slides into images for AI requests.
- ImageMagick (`magick` or `convert`) and Chromium or Chrome for scaling down large images in previews and PDFs, when available.
- OpenRouter API key for AI features.

There are no third-party Python packages or additional frontend runtime packages.

Run:

```bash
python app.py
```

Specify another workspace with `python app.py --workspace /path/to/workspace`.

Without `--server`, the application has one user, `local`, who does not sign in.

## Server mode

`python app.py --server` serves the users listed in `user-data/users.json`. Each entry has a plain-text password and an optional administrator flag; user names are lowercase letters, digits, `-` and `_`. The file is read again when it changes, so accounts can be added, changed or removed without a restart. The application refuses to start in server mode without a valid file.

```json
{"users": {"alice": {"password": "a long password", "admin": true}, "bob": {"password": "another password"}}}
```

Visitors see the interface without a workspace and sign in from the gear button. A sign-in lasts 90 days and is renewed on each visit; `user-data/sessions.json` keeps only hashes of the session tokens, so restarts do not sign anyone out. The browser stores nothing but the session cookie.

All users share the workspace. Each user has a separate working state with its own Undo/Redo history, and separate AI Chat conversations, interface preferences and OpenRouter API key in `user-data/<user>/`; without a key, AI Chat and recipes are unavailable to that user. A user without unsaved changes follows the workspace as others save it. Saving after another person has saved asks whether to overwrite the saved workspace with one's own state, to discard one's own changes, or to cancel; the Changes tab shows what overwriting would change.

The server listens on `127.0.0.1` and is meant to be reached through a reverse proxy that provides HTTPS and forwards the `Host` header and `X-Forwarded-Proto`. The session cookie is marked `Secure` when the proxy reports HTTPS.

Administrators have a Server panel, under the gear button, listing the users with their connection and unsaved changes; CPU, memory, swap and disk use; the memory of the application's processes; and the end of the log. It downloads the workspace, `user-data/` or `logs/` as a .zip, and updates the application from an uploaded .zip of its files, such as one made with `git archive -o update.zip HEAD -- . ':!workspace'`. The update runs the new version's tests and, once confirmed, replaces the application files, keeping `workspace/`, `user-data/`, `logs/` and `.cache/` and moving the replaced files to `previous-version/`. The application then exits with status 75 for a service manager to start the new version, for example a systemd service with `Restart=always`. Restarting discards the unsaved working states of all users. Moving the contents of `previous-version/` back, with the application stopped, restores the previous version.

## Logs

`logs/studio.log` records starts and stops, sign-ins, saves, renders, AI requests, changes made through the interface, processes ended by a signal and unexpected errors. It is rotated at 5 MB, keeping four older files. A start after a run that did not stop cleanly is recorded, and `logs/faults.log` receives the Python traceback of a fatal error.

## Application branding

Without branding configuration, the application has no header mark or favicon. A root-level `branding.toml` overrides the application name, short header mark, light and dark accent colors, default new-presentation accent, and an optional logo. The logo path, when specified, must reference a PNG, WebP, or SVG file inside `branding/`. When a logo or mark is provided, it also determines the browser favicon. Branding is an optional application-level configuration, separate from the workspace and user settings. Keeping an existing `branding.toml` preserves the configured appearance; removing it uses the stock appearance.

For example:

```toml
name = "Slide Studio"
mark = "ST."
logo = ""
accent_light = "#346b99"
accent_dark = "#317cae"
slide_accent = "#346b99"
```

Branding is loaded at application startup. The `slide_accent` value is used in the stylesheet of each new presentation; existing presentations retain their own stylesheets.

## Workspace

Each presentation has one Quarto source shared by both languages, in which `{{pt-BR}}…{{en}}…{{/}}` groups hold language-specific text. Variants control canvas size, hidden slides and slide numbers. Facts use named tables with a value shared by both languages or a separate value per language, a description, a last-verified date, and a permanent flag for data not expected to change. Assets use virtual paths and contain descriptions and update dates. Presentations, variants and slides also have descriptions. Slides, fact tables, asset folders, scripts and recipes can have plain-text notes, stored under `workspace/notes/`. Scripts are stored under `workspace/scripts/` with Python source, metadata and parameters. Recipes are stored under `workspace/recipes/` with instructions and metadata.

The application provides presentation previews, a Quarto source editor, fact tables, an asset explorer, editors for scripts and recipes, notes on slides, fact tables, asset folders, scripts and recipes, and AI Chat; the [interface](docs/interface.md) describes each view.

Language groups, `{{fact:Table.key}}`, `{{fact:Table.key:date}}` (the date a fact was last updated) and `{{asset:Folder/name}}` are resolved when rendering each language; the underlying source retains them. Renaming or merging a fact or asset rewrites references across presentations. Missing references render placeholders. Fonts in the workspace font library can be used by family name in every presentation.

Quarto renders each presentation inside Bubblewrap, without network access. It can read only the presentation's folder, the font library, the system folders and the Quarto installation; other workspace files and the rest of the computer are not visible to it. The rendered page can load only the asset files the source references. After rendering, a headless browser lays out every slide with placeholders of the images' sizes and measures the largest area each JPEG or PNG file covers; copies scaled to show that area at 4K (3840×2160 for a 16:9 canvas), with JPEG quality 85, are then made in the background and used by the preview, PDF export and slide images. Images already near that size, and other formats, are served unchanged. The copies are kept in `.cache/images/`, listed in its `index.json`; copies unused for 30 days or whose original has left the workspace are deleted at startup. The workspace keeps the originals.

AI Chat answers questions about the workspace and, when a message allows editing, changes it through structured edit operations. The model receives an index of presentations, slides, variants, scripts and recipes with the current interface selection, and reads facts, assets, sources, notes, diffs and rendered slides through tools. The changes of a message form one Undo/Redo step.

All edits use an undoable working state. **Save** persists that state into `workspace/`. The Save indicator also monitors connectivity with the application server; it does not measure internet connectivity. Git commits are not managed by the application. Saved chats, interface preferences and API settings are kept per user in `user-data/`, separately from workspace edits.

See [workspace data model](docs/workspace.md), [interface](docs/interface.md), [AI interaction model](docs/ai.md) and [AI tools](docs/ai-tools.md).

## Scripts

Running scripts is disabled until scripts run in a sandbox: the Run button stays disabled and the server refuses to run them. Scripts can still be edited. When enabled, scripts run only when manually started. They execute in a separate process with `SLIDE_STUDIO_WORKSPACE` pointing at a temporary workspace copy and `SLIDE_STUDIO_PARAMETERS` containing JSON parameter values. Successful changes are imported as one undoable operation. A failure or cancellation does not commit changes to the working state.

Scripts are **not sandboxed** and may access the user's files or network. Review scripts before running them. The application does not install script dependencies.

## Recipes

Recipes are named, reusable instructions stored in `workspace/recipes/<id>/instructions.md`, with their name and description in `recipe.json`. They are editable in the Recipes tab and through AI Chat, using the same Apply, Undo/Redo and Save workflow as other resources. A recipe is not a Python script.

Running a recipe opens a confirmation dialog explaining that the AI can edit **all presentations and slides, facts, assets, scripts and recipes**, regardless of the currently selected view. The run is a new AI Chat conversation with editing allowed, using the model and reasoning effort selected in AI Chat. Instructions are read when the recipe runs. A successful run contributes one undoable change to the working session; Save is still required to persist it. An unsuccessful or cancelled run does not commit changes.

Recipe AI can modify existing resources using the structured editing operations. It cannot execute scripts, create image pixels, or autonomously retrieve information from the internet. A recipe may ask the model to use existing workspace facts or images, but external facts and photographs must be supplied through available resources.

## Privacy and output

Source compilation is local, although Quarto documents can explicitly reference online content. OpenRouter requests transmit the workspace index, retrieved textual context, and any rendered slide images requested by the model to the external service and model provider. The terminal can display model-provided reasoning and operational diagnostics, potentially including workspace content. The application does not send model requests until the user initiates an AI interaction.

The application may create its own persistent data under `workspace/`, `user-data/`, `logs/` and `.cache/`, and an update moves the replaced application files to `previous-version/`. Compilation, PDF intermediates, edit-session history, images not yet saved and uploaded updates are kept in temporary directories. No application-created persistent files are written elsewhere by default.

## Tests and implementation

Run the Python test suite from the application directory:

```bash
python -m unittest discover -s tests
```

JavaScript navigation and source-diff behavior are tested with Node.js using its built-in test runner:

```bash
node --test tests/navigation.test.js tests/source_diff.test.js
```

Node.js is required only for the JavaScript tests; it is not used by the running application. The Python suite skips the Node-based test if Node.js is unavailable.

`tests/support.py` provides temporary workspaces, temporary user data and a local test server, so tests do not use the application's own `user-data/`.

The Python backend separates workspace persistence and history (`studio/project.py`), the users' working states and saving (`studio/contexts.py`), accounts and sessions (`studio/accounts.py`), application updates (`studio/update.py`), logging (`studio/logs.py`), machine statistics (`studio/machine.py`), the asset store (`studio/store.py`), shared validation and serialization (`studio/project_shared.py`), and fact/asset management (`studio/project_resources.py`). The AI client, conversation loop, harness text and tools reside under `studio/ai/`, and `studio/schema.py` declares the fields of the workspace's JSON files. The browser uses `static/navigation.js` for slide navigation and Reveal.js preview events, and `static/source-diff.js` for source comparison and editable-line rendering; the remaining interface scripts implement resource editors and controls.

## License

The application source is licensed under the GNU Affero General Public License, version 3 or later (AGPL-3.0-or-later). The license text is available at https://www.gnu.org/licenses/agpl-3.0.txt. Presentation materials, institutional branding, and user-supplied assets are separate from the application source.
