// Detect the link locally. Enabling web access is a separate user action.
const repositoryLink = /(?:^|[\s([<"'`«])https:\/\/(?:github|gitlab)\.com\/[\w-][\w.-]*\/[\w.-]+/i;

export function offerGitWeb({input, selectedGuides, web, privateMode, temporary, busy}) {
  if (web || privateMode || temporary || busy) return false;
  return selectedGuides.some(guide => guide.name === 'starter:git-repository') || repositoryLink.test(input);
}

export const gitActions = {
  overview: {title:'Обзор репозитория', activity:'Изучаю Git-репозиторий'},
  tree: {title:'Структура проекта', activity:'Смотрю структуру проекта'},
  file: {title:'Чтение файла', activity:'Читаю файл из репозитория'},
  commits: {title:'История коммитов', activity:'Изучаю историю коммитов'},
  diff: {title:'Изменения в коммите', activity:'Проверяю изменения в коммите'},
};
