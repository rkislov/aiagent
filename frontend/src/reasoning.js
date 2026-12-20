// The server owns the per-model capabilities. A fixed level narrows routing
// to compatible candidates, while auto leaves all eligible models available.
const levels = ['auto', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];
const binary = ['none', 'medium'];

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
