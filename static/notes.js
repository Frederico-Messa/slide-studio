'use strict';

const noteState = {key: '', element: null, saved: '', drafts: new Map(), request: 0};

function noteElement() {
  if ((ui.mainMode === 'slides' || ui.mainMode === 'source') && hasPresentation() && ui.slide) return {element: 'slide', id: ui.slide, presentation: ui.presentation, label: `Slide #${ui.slide}`};
  if (ui.mainMode === 'facts' && ui.factCategory) return {element: 'fact_table', id: ui.factCategory, presentation: '', label: `Fact table ${ui.factCategory}`};
  if (ui.mainMode === 'assets' && ui.assetFolder) return {element: 'asset_folder', id: ui.assetFolder, presentation: '', label: `Asset folder ${ui.assetFolder}`};
  if (ui.mainMode === 'scripts' && scriptState.id) return {element: 'script', id: scriptState.id, presentation: '', label: `Script ${scriptState.script?.name || scriptState.id}`};
  if (ui.mainMode === 'recipes' && recipeState.id) return {element: 'recipe', id: recipeState.id, presentation: '', label: `Recipe ${recipeState.recipe?.name || recipeState.id}`};
  return null;
}

function noteKey(element) {
  return element ? `${element.element}\u0000${element.presentation}\u0000${element.id}` : '';
}

function hasNoteDrafts() {
  return noteState.drafts.size > 0;
}

function emptyNoteMessage() {
  return {slides: 'Select a slide', source: 'Select a slide', facts: 'Open a fact table', assets: 'Open an asset folder', scripts: 'Select a script', recipes: 'Select a recipe'}[ui.mainMode] || '—';
}

function paintNote() {
  const editor = $('note-editor');
  const element = noteState.element;
  const draft = noteState.drafts.has(noteState.key);
  const draftText = noteState.drafts.get(noteState.key)?.text;
  $('note-element').textContent = element ? element.label : emptyNoteMessage();
  editor.disabled = !element || ui.busy;
  if (document.activeElement !== editor || !element) editor.value = element ? (draft ? draftText : noteState.saved) : '';
  $('note-apply').disabled = !draft || ui.busy;
  $('note-revert').disabled = !draft || ui.busy;
  $('note-status').textContent = draft ? 'Not applied' : '';
}

async function refreshNote(force = false) {
  const element = noteElement();
  const key = noteKey(element);
  if (!force && key === noteState.key) { paintNote(); return; }
  noteState.key = key;
  noteState.element = element;
  noteState.saved = '';
  $('note-editor').value = noteState.drafts.get(key)?.text ?? '';
  paintNote();
  if (!element) return;
  const request = ++noteState.request;
  try {
    const query = `element=${encodeURIComponent(element.element)}&id=${encodeURIComponent(element.id)}&presentation=${encodeURIComponent(element.presentation)}`;
    const result = await api(`/api/note?${query}`);
    if (request !== noteState.request) return;
    noteState.saved = result.text;
    if (noteState.drafts.get(key)?.text === result.text) noteState.drafts.delete(key);
    $('note-editor').value = noteState.drafts.get(key)?.text ?? result.text;
    paintNote();
  } catch (error) { if (request === noteState.request) $('note-status').textContent = error.message; }
}

function updateNotes() {
  refreshNote().catch((error) => toast(error.message));
}

async function applyNoteDrafts(keys) {
  for (const key of keys) {
    const draft = noteState.drafts.get(key);
    if (!draft) continue;
    try { await api('/api/note', 'POST', {element: draft.element.element, id: draft.element.id, presentation: draft.element.presentation, text: draft.text}); }
    catch (error) {
      if (error.status !== 404) throw error;
      toast(`${draft.element.label} no longer exists; its unapplied note was discarded`);
    }
    noteState.drafts.delete(key);
  }
  await loadState(false);
  await refreshNote(true);
}

async function applyNote() {
  await applyNoteDrafts([noteState.key]).catch((error) => toast(error.message));
}

async function applyAllNotes() {
  await applyNoteDrafts([...noteState.drafts.keys()]);
}

function initNotes() {
  $('note-editor').oninput = () => {
    const text = $('note-editor').value;
    if (text === noteState.saved) noteState.drafts.delete(noteState.key);
    else noteState.drafts.set(noteState.key, {element: noteState.element, text});
    paintNote();
    updateSaveIndicator();
  };
  $('note-apply').onclick = applyNote;
  $('note-revert').onclick = () => {
    noteState.drafts.delete(noteState.key);
    $('note-editor').value = noteState.saved;
    paintNote();
    updateSaveIndicator();
  };
}
