export function fitPromptHeight(field) {
  if (!field.clientWidth) return;
  const scrollTop = field.scrollTop;
  field.style.height = 'auto';
  field.style.overflowY = 'hidden';
  const borders = field.offsetHeight - field.clientHeight;
  field.style.height = `${field.scrollHeight + borders}px`;
  field.style.overflowY = '';
  field.scrollTop = scrollTop;
}

export function watchPromptWidth(field) {
  const fit = () => fitPromptHeight(field);
  if (typeof ResizeObserver === 'undefined') {
    window.addEventListener('resize', fit);
    fit();
    return () => window.removeEventListener('resize', fit);
  }

  let width;
  const observer = new ResizeObserver(([entry]) => {
    if (entry.contentRect.width === width) return;
    width = entry.contentRect.width;
    fit();
  });
  observer.observe(field.parentElement);
  return () => observer.disconnect();
}
