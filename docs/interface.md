# Interface

The main area has one view per kind of element: Slides, Source, Facts, Assets, Scripts and Recipes. The side panel has the Notes, AI Chat and Changes tabs. All edits go into the working state, which Undo and Redo traverse and **Save** writes to the workspace. The Save indicator also reports whether the application server is reachable; it does not measure internet connectivity.

## Top bar

The right side of the top bar holds the theme switch, Undo and Redo, the Save indicator, the gear button and Save. Without server mode, the gear button opens the OpenRouter API key settings. In server mode, a visitor sees the interface without a workspace, with "Signed out" in the indicator, and the gear button signs in; a signed-in user's gear button shows the user name and opens a menu with the OpenRouter API key settings, the Server panel for administrators, and Sign out.

The indicator shows when another person has saved since the user's last save. Saving then opens a dialog that overwrites the saved workspace, discards the user's own changes, or cancels. When the server restarts, the indicator asks for a reload.

## Slides

The preview renders the selected presentation, variant and language, with Reveal.js's navigation arrows whatever the presentation's `controls` setting. The button beside its top-right corner hides or shows the current slide in the variant. The toolbar:

- opens Slide settings, which edits the slide description and lists the facts and assets the slide references in either language;
- shows the slide's position, with a switch that includes the variant's hidden slides in navigation or skips them, without changing their visibility;
- opens the preview in a new tab and exports a PDF.

The button beside the variant selector manages the presentation's variants: their names, descriptions, canvas sizes, slide numbers and visible slides.

Right-clicking an image in the preview opens a menu for each image under the pointer, including images covered by other elements. An image can be replaced with an existing asset, chosen in a picker that opens in the current asset's folder, or with a newly uploaded image, which becomes an asset in the same folder; either way only the clicked reference changes. The menu can also update the asset's file, after a confirmation listing every place where the asset is used when it appears more than once. An image inside a language group belongs to one language and is replaced in the source instead.

Presentation Settings edits the name and description and duplicates or deletes the presentation.

## Source

The source editor compares the text with the saved version: inserted lines have green backgrounds, deleted lines appear in red without being editable, and replaced lines show both versions. Ctrl+Z and Ctrl+Shift+Z undo and redo edits to the draft; Apply puts the draft into the working state.

## Facts and Assets

Facts are edited in tables. Facts can be moved between tables and merged. Assets are browsed by folder; they can be duplicated, moved, merged and dragged onto another folder or a breadcrumb, and the explorer scrolls when dragging near its edges. Images can be enlarged and inspected with zoom and pan; raster dimensions are in pixels, and SVG `viewBox` dimensions are shown when explicit pixel dimensions are unavailable. In both views, references can be copied and their usage listed by presentation, language and slide.

## Scripts and Recipes

Scripts and recipes have editors with Apply and Revert. Recipes run in AI Chat; the Run button of scripts is disabled until scripts run in a sandbox.

## Notes

The Notes tab shows the note of the element selected in the current view: the slide in Slides and Source, the open fact table, the open asset folder, the selected script or the selected recipe. Notes are plain text, wrapped to the panel's width. Apply puts a note into the working state; unapplied notes are kept per element while navigating, and Save applies them first.

## AI Chat and Changes

AI Chat is described in the [AI interaction model](ai.md). Changes lists the files that differ from the saved workspace and shows their diffs.

The interface supports light and dark mode, with the palette in `static/theme.css` and branding overrides from `branding.toml`.
