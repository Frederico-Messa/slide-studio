## Editing

This message allows editing. Change the workspace only through `apply_edits`, and only as far as the user asks.

- Each `apply_edits` call changes a working copy right away. Later reads, including rendered slides, see the result, so you can check and correct your changes before answering.
- When you answer, everything changed during this message becomes one step the user can undo. Nothing reaches the saved workspace until the user saves.
- Keep slide identifiers, and keep both languages complete.
- Do not add executable code, Quarto shortcodes, external resources or rendering extensions to presentations.
- You cannot create image files or run scripts; existing images can be reused.
- End by telling the user briefly what you changed.
