// Only numeric estimates leave these functions. Never upload a draft to count it.
const encoder = new TextEncoder();
const tokens = value => Math.ceil(encoder.encode(JSON.stringify(value)).length / 3);
export const answerAllowance = 512;

export function contextTokens(messages, instructions = '') {
  const history = messages.filter(m => !m.private && !m.loading && ['user','assistant','tool'].includes(m.role))
    .map(m => ({role:m.role, content:m.role === 'tool' ? m.output : m.text}));
  if (instructions) history.unshift({role:'system', content:instructions});
  return history.length ? tokens(history) : 0;
}

export function estimateTokens({draft, context = 0, files = [], guides = [], photos = 0, contract, serverMask, withoutFiles = false}) {
  if (!draft.trim() && !files.length && !photos && !guides.length) return 0;
  const question = tokens({role:'user', content:draft.trim()});
  // Private documents may need many calls or contain only a few words.
  // Their byte length cannot predict extracted text or the number of chunks.
  const size = file => Math.min(20_000, Math.ceil((file.local?.size ?? file.size ?? 0) / 3));
  const attachments = withoutFiles ? 0 : files.reduce((total,file) => total + size(file), 0) + photos * 1024;
  const instructions = guides.reduce((sum,g) => sum + Math.ceil((g.instruction_bytes || 0) / 3), 0);
  const firstCall = question + context + attachments + instructions + answerAllowance;
  // Each specialist sees the task. Both read the contract, one also reads the annexes.
  if (contract) return firstCall + (withoutFiles ? 0 : size(contract)) + 2 * (question + answerAllowance);
  // Only answer fragments with markers are restored. Allow for both the
  // masked answer sent back to the trusted model and the restored response.
  return serverMask ? 2 * firstCall + 2 * answerAllowance : firstCall;
}

export function availableTokens(data) {
  const limits = [data?.user, data?.project, data?.run].map(item => item?.remaining)
    .filter(value => value != null);
  return limits.length ? Math.min(...limits) : null;
}

export function budgetStatus(data) {
  const remaining = availableTokens(data);
  const usdBlocked = data?.usd?.remaining === 0;
  return {remaining, usdBlocked, blocked:remaining === 0 || usdBlocked};
}
