// The server owns the per-model capabilities. A fixed level narrows routing
// to compatible candidates, while auto leaves all eligible models available.
const levels = ['auto', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];
const binary = ['none', 'medium'];

export const effortLabels = {
  unavailable: ['Уровень не настраивается', '—'],
  default: ['По умолчанию', 'Станд.'],
  auto: ['Авто', 'Авто'],
  none: ['Выключено', 'Выкл'],
  enabled: ['Включено', 'Вкл'],
  minimal: ['Минимальный', 'Мин.'],
  low: ['Низкий', 'Низк.'],
  medium: ['Средний', 'Сред.'],
  high: ['Высокий', 'Выс.'],
  xhigh: ['Очень высокий', 'Оч. выс.'],
  max: ['Максимальный', 'Макс.'],
};

export function supportsRouteEffort(row, choice) {
  if (choice == null || choice === 'auto') return true;
  return typeof choice === 'boolean' ? !!row.reasoning : !!row.reasoning_options?.includes(choice);
}

export function reasoningControl({workspace, model, routing, candidates, selection}) {
  const legacy = !workspace.reasoning_options;
  const supported = routing
    ? candidates.filter(row => !row.paused && (!routing.trusted_only || row.trusted))
      .flatMap(row => legacy ? (row.reasoning ? binary : []) : row.reasoning_options || [])
    : legacy ? (workspace.reasoning_models?.includes(model) ? binary : [])
      : workspace.reasoning_options[model] || [];
  const options = levels.filter(level => supported.includes(level));
  if (!options.length) return null;
  // Ollama and compatible endpoints with a boolean switch can also use
  // their own default, distinct from automatic task-based selection.
  if (!options.includes('auto')) options.unshift('default');
  const key = routing ? 'auto' : model;
  const value = selection?.model === key && options.includes(selection.value) ? selection.value : options[0];
  const request = value === 'default' ? null : legacy ? value === 'medium' : value;
  return {key, options, value, request};
}

// Keep the control visible when a connection only supports its own default.
// Suggestions never change provider or bypass the caller's filtered model list.
export function reasoningMenu({workspace, model, routing, candidates, selection, models=[], changeModel, pinned=false}) {
  const control = reasoningControl({workspace, model, routing, candidates, selection});
  if (control || !model || !workspace.reasoning_options) return control;
  const fixed = !routing && workspace.reasoning_fixed?.[model];
  const alternatives = [];
  if (!routing && !pinned && changeModel) {
    const provider = model.split(':')[0];
    const eligible = models.filter(ref => ref.split(':')[0]===provider && ref!==model
      && workspace.reasoning_options[ref]?.includes('auto')
      && !candidates?.some(row=>row.model===ref && row.paused));
    // Prefer a small model and one with the full range of levels.
    for (const ref of [provider+':gpt-5.4-mini',provider+':gpt-5.6-sol',...eligible]) {
      if (eligible.includes(ref) && !alternatives.includes(ref)) alternatives.push(ref);
      if (alternatives.length===2) break;
    }
  }
  return {key:routing?'auto':model, options:[], value:fixed || 'unavailable', request:null,
    pinned, alternatives, changeModel};
}
