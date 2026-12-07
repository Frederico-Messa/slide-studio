# Workspace data model

The workspace holds presentations and the resources they share. The application edits a temporary working copy of every file except the asset images, which stay in the asset store; Save writes the working copy into `workspace/`. Undo and Redo act on the working copy, not on Git.

Each JSON file holds only the fields listed below. A file with an unknown field, a missing required field or a value of the wrong type is rejected, naming the file and the field, when the workspace is loaded and after every change. The field tables are generated from `studio/schema.py` by `python3 -m studio.schema`.

Dates are a year (`2026`), a semester (`2026/1`), a month (`2026-03`) or a day (`2026-03-15`). Semesters sort as starting in January and July.

## Presentations

Each presentation is a folder `presentations/<id>/`; the folder name is its identifier. Duplicating a presentation creates a new folder with a new identifier and copies its files and slide notes; facts and assets remain shared.

### presentation.json

<!-- fields: Presentation -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `name` | string | yes | Presentation name, 1–100 characters. |
| `description` | string | no | Description, up to 2,000 characters. |
<!-- /fields -->

### source.qmd

The source is a Quarto YAML header followed by slides whose headings have the form `## Title {#slide-id}`. Heading order is slide order. The same source serves both languages, `pt-BR` and `en`, through language groups. Sources use Reveal.js with `execute: enabled: false`; scripts and executable Quarto code are not part of presentations.

Stylesheets and other files used by the source belong in the presentation's folder and are referred to by paths relative to it. Rendering sees only the presentation's folder and the font library, and the rendered page can load only the asset files its source references; paths to any other file do not resolve.

### Language groups

Text outside language groups appears in both languages. A group such as `{{pt-BR}}Texto em português{{en}}English text{{/}}` keeps only the matching part when each language is rendered. A group:

- contains `{{pt-BR}}` and `{{en}}` once each, in either order, and ends with `{{/}}`;
- cannot contain another group;
- stays within one slide or within the YAML preamble, and cannot add, remove or change slide headings;
- may span several lines and may appear in Markdown, HTML attributes and YAML values.

A part may be empty, so content can exist in one language only. Fact and asset references inside a group apply to the language that keeps them. A source or edit with an invalid group is rejected with the slide and line number.

### slides.json

<!-- fields: Slides -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `descriptions` | object of: string | yes | Slide descriptions by slide identifier, up to 2,000 characters each, shared by both languages. |
<!-- /fields -->

Descriptions are independent of slide headings and contents. A slide's description is removed with the slide.

### variants.json

<!-- fields: Variants -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `default` | string | yes | Identifier of the default variant. |
| `variants` | object of: variant | yes | Variants by identifier, a lowercase identifier. At least one. |
<!-- /fields -->

Each variant:

<!-- fields: Variant -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `name` | string | yes | Variant name, 1–80 characters. |
| `description` | string | yes | Description, up to 2,000 characters. |
| `width` | integer | yes | Slide width in pixels, 320–8192. |
| `height` | integer | yes | Slide height in pixels, 320–8192. |
| `slide_numbers` | boolean | no | Whether slides show their number, counting only the visible slides; false when absent. |
| `hidden_slides` | list of: string | no | Identifiers of the slides this variant hides. At least one slide stays visible. |
<!-- /fields -->

Slide visibility is the same in both languages.

## Facts

`facts.json`:

<!-- fields: Facts -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `categories` | object of: object of: fact | yes | Fact tables by name, each mapping fact keys (lowercase identifiers) to facts. Table names have 1–60 characters, without `.`, `{`, `}`, `/` or `\`. |
<!-- /fields -->

Each fact:

<!-- fields: Fact -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `value` | string | no | Text used by both languages. A fact has either value or values. |
| `values` | fact values | no | Text for each language: `pt-BR`, `en`. |
| `permanent` | boolean | no | Marks data not expected to change, such as a founding year; false when absent. |
| `description` | string | no | What the fact holds. |
| `updated` | date or null | no | Date the value was last verified, or null. |
<!-- /fields -->

`{{fact:Table.key}}` in a source is replaced when rendering with the shared value or with the value of the language being rendered. `{{fact:Table.key:date}}` is replaced with the fact's `updated` date, written for that language: `2026`, `2026/1`, `março de 2026` or `March 2026`, `15 de março de 2026` or `March 15, 2026`. Renaming, merging or moving facts between tables updates the references in every presentation. Deleting a referenced fact leaves an unresolved placeholder on its slides.

## Assets

`assets.json`:

<!-- fields: Assets -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `assets` | object of: asset | yes | Assets by alias, such as `Folder/subfolder/name`; the last component is a lowercase identifier. |
| `folders` | list of: string | yes | Folder paths, including empty folders. |
<!-- /fields -->

Each asset:

<!-- fields: Asset -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `file` | string | yes | Image file in the asset store: `assets/` followed by a file name of letters, digits, `.`, `_` and `-`. |
| `description` | string | yes | What the image shows. |
| `category` | string | yes | Folder of the asset; the alias without its last component. |
| `updated` | date or null | yes | Date the asset was last updated, or null. |
<!-- /fields -->

Image files are stored under `assets/`, the asset store, and never change: uploading or replacing an image adds a new file, and several assets may share one file. Images added since the last Save wait in a temporary folder, and an image is looked up in `assets/` first, then there. The working copy, Undo/Redo and scripts refer to these files without copying them. Save moves the images the saved `assets.json` uses into `assets/`, keeps elsewhere those that Undo can still restore, and deletes the rest. Uploading or replacing an image sets `updated` to the current day unless another date is given. Folders are virtual and need no physical directories. `{{asset:Folder/subfolder/name}}` and `{{asset:name}}` reference assets in sources. Moving, renaming and merging assets, and moving folders, update the references in every presentation. Duplicating an asset creates a new alias for the same image file. File size and dimensions are read from the image files, not stored.

## Fonts

`fonts/` holds font files and `fonts/fonts.css`, which declares them with `@font-face` rules. The application adds `fonts/fonts.css` to every rendered presentation, so sources and stylesheets refer to these fonts by family name.

## Notes

Notes are plain text files under `notes/`, one per element:

| Element | File |
| --- | --- |
| Slide | `notes/presentations/<presentation>/<slide>.txt` |
| Fact table | `notes/facts/<table>.txt` |
| Asset folder | `notes/assets/<folder path>.txt` |
| Script | `notes/scripts/<id>.txt` |
| Recipe | `notes/recipes/<id>.txt` |

An empty note has no file. Renaming a fact table, moving an asset folder and renaming a script or recipe move its note; removing an element removes its note. The AI can read notes but has no tool to change them.

## Scripts

`scripts/<id>/main.py` is the Python source and `scripts/<id>/script.json` its metadata:

<!-- fields: Script -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `name` | string | yes | Script name, 1–100 characters. |
| `description` | string | no | Description, up to 2,000 characters. |
| `parameters` | list of: script parameter | no | Up to 30 parameters. |
<!-- /fields -->

Each parameter:

<!-- fields: Script parameter -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `name` | string | yes | Parameter identifier, a lowercase identifier. |
| `label` | string | no | Label shown in the run dialog, up to 100 characters; the name when absent. |
| `type` | string | no | `text`, `number` or `boolean`; text when absent. |
| `default` | string, number, boolean or null | no | Default value, or null. |
| `required` | boolean | no | Whether a value must be given; false when absent. |
<!-- /fields -->

Scripts run manually as subprocesses against a temporary copy of the workspace. `SLIDE_STUDIO_WORKSPACE` gives the copy's directory and `SLIDE_STUDIO_PARAMETERS` holds a JSON object. In the copy, `assets/` holds links to the stored image files: a script that changes an image writes a new file under a new name and points the asset's `file` to it, and new files that `assets.json` references are imported into the asset store. Scripts are not sandboxed and have the user's filesystem and network permissions. The application imports successful changes as one undoable operation. Running scripts is disabled until scripts run in a sandbox.

## Recipes

`recipes/<id>/instructions.md` holds the instructions for the AI, up to 2,000,000 characters, and `recipes/<id>/recipe.json` its metadata:

<!-- fields: Recipe -->
| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `name` | string | yes | Recipe name, 1–100 characters. |
| `description` | string | no | Description, up to 2,000 characters. |
<!-- /fields -->

Each folder name is a stable lowercase identifier. Running a recipe starts an AI Chat conversation with editing allowed; see the [AI interaction model](ai.md).

## Application configuration

Application-level branding is configured by optional root-level `branding.toml`, independently of workspace content and user settings. New presentations receive the configured default slide accent. Existing presentation stylesheets retain their original colors.

User preferences, OpenRouter API keys and saved chats reside in `user-data/`, outside the presentation workspace. They are not included in workspace Save or Undo/Redo. Chat messages are stored in `user-data/chats.json`; the API key in `user-data/settings.json` is written with restrictive permissions.
