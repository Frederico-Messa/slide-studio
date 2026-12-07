'use strict';

const recipeState = {id: '', recipe: null, draft: false, job: ''};

function confirmDiscardRecipe() {
  if (!recipeState.draft) return true;
  if (!confirm('Discard unapplied recipe changes?')) return false;
  recipeState.draft = false;
  $('recipe-editor').value = recipeState.recipe?.instructions || '';
  updateRecipeActions();
  updateSaveIndicator();
  return true;
}

function updateRecipeActions() {
  const selected = Boolean(recipeState.recipe);
  const active = ui.busy || Boolean(recipeState.job);
  $('recipe-editor').disabled = !selected || active;
  $('recipe-metadata').disabled = !selected || active;
  $('recipe-remove').disabled = !selected || active;
  $('recipe-new').disabled = active;
  $('recipe-select').disabled = active;
  $('recipe-apply').disabled = !recipeState.draft || active;
  $('recipe-revert').disabled = !recipeState.draft || active;
  $('recipe-run').disabled = !selected || recipeState.draft || active || !ui.settings?.hasKey;
  $('recipe-stop').hidden = !recipeState.job;
}

async function selectRecipe(id, force = false) {
  if (!force && !confirmDiscardRecipe()) { $('recipe-select').value = recipeState.id; return; }
  recipeState.id = id;
  recipeState.recipe = id ? await api(`/api/recipe?id=${encodeURIComponent(id)}`) : null;
  $('recipe-select').value = id;
  $('recipe-editor').value = recipeState.recipe?.instructions || '';
  $('recipe-description').textContent = recipeState.recipe?.description || '';
  recipeState.draft = false;
  updateRecipeActions();
  updateSaveIndicator();
  updateNotes();
}

async function renderRecipes() {
  const recipes = ui.state?.recipes || [];
  const select = $('recipe-select');
  select.replaceChildren(new Option(recipes.length ? 'Select recipe…' : 'No recipes', ''));
  for (const recipe of recipes) select.add(new Option(recipe.name, recipe.id));
  if (!recipes.some((recipe) => recipe.id === recipeState.id)) recipeState.id = recipes[0]?.id || '';
  await selectRecipe(recipeState.id, true);
}

function openRecipeMetadata(recipe = null) {
  const prior = recipe?.id || null;
  const metadata = recipe || {id:'', name:'', description:''};
  const markup = field('Identifier', 'id', metadata.id, 'text', 'required pattern="[a-z][a-z0-9_-]*" maxlength="64"') +
    field('Name', 'name', metadata.name, 'text', 'required maxlength="100"') +
    '<div><label for="recipe-description-input">Description</label><textarea id="recipe-description-input" name="description" maxlength="2000"></textarea></div>';
  openModal(prior ? 'Recipe settings' : 'New recipe', markup, prior ? 'Apply' : 'Create', async (form) => {
    const id = String(form.get('id')).trim();
    const instructions = prior ? $('recipe-editor').value : 'Describe what the AI should do when this recipe is run.';
    await api('/api/recipes', 'POST', {id, previous:prior, metadata:{name:String(form.get('name')), description:String(form.get('description'))}, instructions});
    recipeState.id = id;
    recipeState.draft = false;
    await loadState(false);
    await renderRecipes();
  });
  $('recipe-description-input').value = metadata.description;
}

async function applyRecipeInstructions() {
  if (!recipeState.recipe || !recipeState.draft) return;
  try {
    const {id, instructions:unused, ...metadata} = recipeState.recipe;
    await api('/api/recipes', 'POST', {id, previous:id, instructions:$('recipe-editor').value, metadata});
    recipeState.draft = false;
    await loadState(false);
    await renderRecipes();
    toast('Recipe instructions applied');
  } catch (error) { toast(error.message); }
}

async function removeCurrentRecipe() {
  if (!recipeState.recipe || !confirm(`Delete recipe "${recipeState.recipe.name}"?`)) return;
  try {
    await api('/api/recipes', 'DELETE', {id:recipeState.id});
    recipeState.id = '';
    recipeState.draft = false;
    await loadState(false);
    await renderRecipes();
  } catch (error) { toast(error.message); }
}

function openRunRecipe() {
  if (!recipeState.recipe || recipeState.draft || ui.busy || chatState.active) return;
  const recipe = recipeState.recipe;
  if (!ui.settings?.hasKey) { toast('Configure an OpenRouter API key'); return; }
  const model = selectedModel('chat');
  if (!model) { toast('Choose a model in AI Chat first'); return; }
  const markup = `<p class="modal-caption">The recipe runs as a new AI Chat conversation with editing allowed. It can change any presentation and its slides, as well as all facts, assets, scripts and recipes. The changes form one step that Undo reverts, and nothing is written to the workspace until Save.</p>` +
    `<p class="modal-caption">Model: <strong>${escapeHTML(modelState.catalog.find((entry) => entry.id === model)?.name || model)}</strong> · Reasoning effort: <strong>${escapeHTML(selectedEffort('chat'))}</strong></p>`;
  openModal(`Run recipe: ${recipe.name}`, markup, 'Run', async () => {
    if (!confirmDiscardSource() || !confirmDiscardFactDraft() || !confirmDiscardScript()) return false;
    runRecipe(recipe);
  });
}

async function runRecipe(recipe) {
  recipeState.job = 'running';
  $('recipe-status').textContent = 'Running in AI Chat…';
  updateRecipeActions();
  selectTab('chat');
  const job = await runChatJob(() => api('/api/recipes/run', 'POST', {id:recipe.id, model:selectedModel('chat'), effort:selectedEffort('chat'), selection:chatSelection()}), true);
  recipeState.job = '';
  $('recipe-status').textContent = job.status === 'complete' ? (job.result?.changes?.length ? 'Completed · Changes applied to the working state' : 'Completed · No changes') : job.status === 'cancelled' ? 'Cancelled · No changes applied' : `Failed: ${job.error || 'Unknown error'}`;
  updateRecipeActions();
}

function initRecipes() {
  $('recipe-select').onchange = (event) => selectRecipe(event.target.value);
  $('recipe-new').onclick = () => openRecipeMetadata();
  $('recipe-metadata').onclick = () => { if (recipeState.recipe) openRecipeMetadata(recipeState.recipe); };
  $('recipe-remove').onclick = removeCurrentRecipe;
  $('recipe-editor').oninput = () => {
    recipeState.draft = Boolean(recipeState.recipe && $('recipe-editor').value !== recipeState.recipe.instructions);
    updateRecipeActions();
    updateSaveIndicator();
  };
  $('recipe-apply').onclick = applyRecipeInstructions;
  $('recipe-revert').onclick = () => { $('recipe-editor').value = recipeState.recipe?.instructions || ''; $('recipe-editor').dispatchEvent(new Event('input')); };
  $('recipe-run').onclick = openRunRecipe;
  $('recipe-stop').onclick = async () => {
    if (chatState.job) {
      try { await api('/api/ai/cancel', 'POST', {job:chatState.job}); }
      catch (error) { toast(error.message); }
    }
  };
}
