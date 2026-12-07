# AI tools

Generated from `studio/ai/tools/` by `python3 -m studio.ai.tools`.

## `list_all_facts`

List all fact tables and fact identifiers, without values or metadata.

## `list_all_assets`

List all asset aliases by folder, without metadata or images.

## `read_slide_source`

Read the shared source of one slide, with its language groups, and its description.

Parameters: `presentation`, `slide`.

## `read_presentation_source`

Read the shared source of a whole presentation, with its language groups. It may be large; prefer single slides when they are enough.

Parameters: `presentation`.

## `read_facts_metadata`

Read facts with their shared or per-language values, permanent flags, descriptions and last-verified dates. Give a table name, or table.key for one fact.

Parameters: `prefix` (optional).

## `read_assets_metadata`

Read asset aliases with descriptions, dates, file sizes and dimensions. Give a folder path for its descendants, or an alias for one asset.

Parameters: `prefix` (optional).

## `read_script`

Read the source and metadata of a script.

Parameters: `id`.

## `read_recipe`

Read the instructions and metadata of a recipe.

Parameters: `id`.

## `read_variants`

Read the variant configuration of a presentation.

Parameters: `presentation`.

## `read_stylesheet`

Read the stylesheet named in the presentation source header.

Parameters: `presentation`.

## `read_note`

Read the user's note on a slide, fact table, asset folder, script or recipe. Notes are written by the user and cannot be edited through tools.

Parameters: `element`, `id`, `presentation` (optional).

## `read_workspace_diff`

List changed workspace files, or read unified diffs for one file or folder. Compares the working state with the last Save, or with the previous undo/redo state. Omit path to list the changed files first.

Parameters: `against` (optional), `path` (optional).

## `read_slide_images`

Render one slide, including hidden slides, in both languages and receive the images in the next message. Needs a model that accepts images.

Parameters: `presentation`, `slide`, `variant` (optional).

## `read_presentation_images`

Render every slide, including hidden slides, in both languages and receive the images in the next message. Potentially large and costly.

Parameters: `presentation`, `variant` (optional).

## `apply_edits`

Apply edit operations to the working state, in order and as one transaction: if one operation fails, none is applied and the error is returned. Later reads, including rendered slides, see the result. Every presentation operation names its presentation. Operations:

Available only when the message allows editing.

Parameters: `edits`.

# Edit operations

Each operation passed to `apply_edits` is an object with an `op` field and the fields listed here.

| Operation | Fields | Effect |
| --- | --- | --- |
| `replace_text` | `presentation, target:slide\|document\|preamble\|css, find, replace, slide_ids (slide target only), all?` | Replace exact text in the listed slides, the whole shared source, its YAML preamble, or the presentation stylesheet. The text must match exactly; use all=true for several occurrences. |
| `replace_slide` | `presentation, slide_id, source` | Replace a complete slide, including its language groups, keeping its identifier. |
| `insert_slide` | `presentation, slide_id, anchor?, position:before\|after\|end, source` | Insert a new slide whose source covers both languages. |
| `delete_slide` | `presentation, slide_id` | Delete a slide. |
| `set_presentation_name` | `presentation, name` | Change the presentation name. |
| `set_presentation_description` | `presentation, description` | Change the presentation description. |
| `set_slide_description` | `presentation, slide_id, description` | Set the slide description, shared by both languages. |
| `set_variant` | `presentation, id, value:{name,description,width,height,slide_numbers,hidden_slides}` | Replace an existing variant. |
| `set_variants` | `presentation, value:{default,variants}` | Replace the whole variant configuration. |
| `replace_stylesheet` | `presentation, source` | Replace the presentation stylesheet named in the source header, or create theme.css when the header names none. |
| `create_table` | `table` | Create a fact table. |
| `delete_table` | `table` | Delete a fact table; references to its facts remain unresolved. |
| `rename_table` | `table, new_table` | Rename a fact table and update all references. |
| `set_fact` | `table, key, value \| values:{pt-BR,en}, permanent?, updated?, description?` | Create or replace a fact. Give value when both languages use the same text, or values with one text per language. Set permanent to true for data not expected to change, such as founding years. |
| `rename_fact` | `table, key, new_key` | Rename a fact and update all references. |
| `delete_fact` | `table, key` | Delete a fact; its references remain unresolved. |
| `merge_facts` | `entries:[{category,key},...], survivor:{category,key}` | Keep the survivor's value and metadata, delete the other facts and point their references to the survivor. |
| `create_folder` | `folder` | Create an asset folder. |
| `delete_folder` | `folder` | Delete an asset folder and everything in it; references to its assets remain unresolved. |
| `copy_asset` | `alias, from_alias, description?` | Register a new asset that uses an existing asset's image. |
| `set_asset_metadata` | `alias, description?, updated?` | Change the description or the date an asset was last updated. |
| `move_asset` | `alias, destination` | Rename or move an asset and update all references. |
| `delete_asset` | `alias` | Delete an asset; its references remain unresolved. |
| `use_asset_image` | `alias, from_alias` | Make an asset use another asset's image. |
| `merge_assets` | `aliases:[...], survivor` | Keep the survivor's image and metadata, delete the other assets and point their references to the survivor. |
| `create_script` | `id, source, metadata:{name,description,parameters}` | Create a Python script. |
| `replace_script_text` | `id, find, replace, all?` | Replace exact text in a script. |
| `replace_script_source` | `id, source` | Replace the complete source of a script. |
| `set_script_metadata` | `id, metadata:{name,description,parameters}` | Replace the metadata of a script. |
| `delete_script` | `id` | Delete a script. |
| `create_recipe` | `id, instructions, metadata:{name,description}` | Create a recipe. |
| `replace_recipe_text` | `id, find, replace, all?` | Replace exact text in recipe instructions. |
| `replace_recipe_instructions` | `id, instructions` | Replace the complete instructions of a recipe. |
| `set_recipe_metadata` | `id, metadata:{name,description}` | Replace the metadata of a recipe. |
| `delete_recipe` | `id` | Delete a recipe. |
