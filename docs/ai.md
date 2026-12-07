# AI interaction model

## AI Chat

AI Chat holds conversations with an OpenRouter model. Each message sends the model a workspace index, the conversation so far and the current interface selection: presentation, variant, language and slide. The index lists presentations with their variants and slides (titles in both languages and descriptions), scripts and recipes. Everything else, including facts, assets, sources and rendered slides, is read through tools when the model needs it.

The **Allow Edit** toggle beside Send decides whether a message may change the workspace. It is off when the application starts and keeps its state between messages. Without it, the model has only reading tools. With it, the model also has `apply_edits`:

- Each call applies its operations to a temporary copy of the working state, in order and as one transaction. A failing operation leaves the copy unchanged and returns its error, so the model can correct the request.
- Later reads, including rendered slides, see the copy, so the model can check its changes before answering.
- When the answer is complete, all changes of the message become one Undo/Redo step in the working state, and the message records which files changed. Save is still required to write them to the workspace.
- Stopping the request, a failure, or a change to the working state while the message is running discards the copy.

The model and reasoning effort are chosen per conversation. The token indicator shows the usage reported by the provider for the last request. Conversations can be named, branched and restored to an earlier message, and are stored per user in `user-data/<user>/chats.json`.

## Recipes

Running a recipe starts a new conversation named after it, with editing allowed, whose first message carries the recipe's current instructions. It uses the model and reasoning effort selected in AI Chat. A recipe can therefore change any presentation, fact, asset, script or recipe, as one Undo/Redo step.

## Tools

Tools are defined in `studio/ai/tools/` and listed, with every edit operation, in [AI tools](ai-tools.md). Reading tools take registered identifiers, except `read_workspace_diff`, which takes workspace-relative paths; none gives access to other files. `read_workspace_diff` compares the working state with the last Save or with the previous Undo/Redo state; during an editing message it includes the message's changes. Notes can be read but not changed.

Slide-image tools render a slide or presentation in both languages, including hidden slides, convert the pages to JPEG images and send them in the next message. They require a model that accepts images, Chromium or Chrome, and `pdftoppm`.

A message allows up to 48 rounds of tool calls and 160 calls in total; a read repeated more than three times with the same arguments is refused. Tool errors are returned to the model as results.

## Harness

The text the model receives lives in `studio/ai/prompts/`:

- `system/` holds the parts of the system prompt: `application.md` and `conversation.md`, followed by `editing.md` or `reading.md` depending on Allow Edit.
- `messages/` holds the templates that frame messages, such as the workspace index, the interface selection and the first message of a recipe run.

Placeholders of the form `${name}` are filled by `studio/ai/harness.py` with values the code defines, such as the application name, the languages and the tool limits. Tool and operation descriptions are written next to their definitions.

## Privacy

Workspace content is sent only when the user sends a message or runs a recipe. OpenRouter and the model provider receive the workspace index, the conversation, the content the model reads and any rendered slides it requests. The terminal may display model-provided reasoning.
