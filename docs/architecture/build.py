"""Build the offline architecture guide from the matching repository checkout."""
import ast
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from fastapi.routing import APIRoute
from markdown_it import MarkdownIt

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from superagent.web.app import create_app


def inventory():
    with tempfile.TemporaryDirectory() as root:
        for folder in ('skills', 'agents'):
            shutil.copytree(ROOT / folder, Path(root) / folder)
        app = create_app(root=Path(root), authentication=True)
        spec = app.openapi()
        routes = []
        for route in app.routes:
            if not isinstance(route, APIRoute):
                continue
            fn = inspect.unwrap(route.endpoint)
            src = Path(inspect.getsourcefile(fn)).resolve().relative_to(ROOT)
            for method in sorted(route.methods):
                item = spec['paths'][route.path][method.lower()]
                body = item.get('requestBody', {}).get('content', {}).get('application/json', {})
                routes.append(dict(
                    method=method, path=route.path, file=src.as_posix(),
                    line=inspect.getsourcelines(fn)[1], symbol=fn.__qualname__.replace('.<locals>.', '.'),
                    body=body.get('schema', {}).get('$ref', '').split('/')[-1],
                    params=[p['name'] for p in item.get('parameters', [])],
                    responses=list(item.get('responses', {})),
                ))
    return sorted(routes, key=lambda x: (x['path'], x['method'])), spec


def imports():
    names = {'.'.join(p.relative_to(ROOT).with_suffix('').parts): p.relative_to(ROOT).as_posix()
             for p in sorted((ROOT / 'superagent').rglob('*.py'))}
    modules = []
    for path in names.values():
        text = (ROOT / path).read_text()
        deps = set()
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.ImportFrom):
                parts = path[:-3].split('/')[:-node.level] if node.level else []
                base = parts + ([node.module] if node.module else [])
                for alias in node.names:
                    deps.add(names.get('.'.join(base + [alias.name])) or names.get('.'.join(base)))
            elif isinstance(node, ast.Import):
                deps.update(names.get(alias.name) for alias in node.names)
        modules.append(dict(path=path, lines=len(text.splitlines()), imports=sorted(deps - {None, path})))
    for module in modules:
        module['uses'] = sum(module['path'] in item['imports'] for item in modules)
    return modules


def guide():
    md = MarkdownIt('commonmark', {'html': False}).enable('table')
    pages = []
    for chapter in re.split(r'^## ', (HERE / 'README.md').read_text(), flags=re.M)[1:]:
        title, body = chapter.split('\n', 1)
        body = body.replace('(api.md)', '(#api)')
        body = re.sub(r'\[Открыть интерактивную схему\]\([^)]+\)', '', body)
        body = re.sub(r'\[([^\]]+)\]\(\.\./([^)]*)\)', r'\1 (`docs/\2`)', body)
        parts = re.split(r'!\[.*?\]\(diagrams/(\w+)\.svg\)', body)
        pages.append(dict(title=title, parts=[md.render(s) if i % 2 == 0 else s for i, s in enumerate(parts)]))
    return pages


def build(out):
    out.mkdir(parents=True, exist_ok=True)
    routes, spec = inventory()
    modules = imports()
    graphs = {p.stem: json.loads(p.read_text()) for p in sorted((HERE / 'diagrams').glob('*.json'))}
    for graph in graphs.values():
        for edge in graph['edges']:
            match = re.fullmatch(r'(.+):(\d+) · (.+)', edge['evidence'])
            if match:
                file, line, excerpt = match.groups()
                if excerpt not in (ROOT / file).read_text().splitlines()[int(line) - 1]:
                    raise ValueError(edge['evidence'])
    data = dict(routes=routes, openapi=spec, modules=modules, graphs=graphs, pages=guide())
    for name in ('routes', 'openapi', 'modules'):
        (out / (name + '.json')).write_text(json.dumps(data[name], ensure_ascii=False, indent=2))
    table = ['# HTTP API · aiagent', '', '[К документации](README.md)', '',
             'Срез `fa23159`. Коды в последнем столбце объявлены в OpenAPI. В ходе обработки возможны дополнительные ответы.',
             '', '| Метод | Путь | Обработчик | JSON | Параметры | Ответы |', '|---|---|---|---|---|---|']
    for r in routes:
        table.append('| {method} | `{path}` | [`{symbol}`](../../{file}#L{line}) | {body} | '.format(**r)
                     + ', '.join(r['params']) + ' | ' + ', '.join(r['responses']) + ' |')
    (HERE / 'api.md').write_text('\n'.join(table) + '\n')
    front = ROOT / 'frontend'
    node = front / 'node_modules'
    with tempfile.TemporaryDirectory() as work:
        renderer = Path(work) / 'render.cjs'
        subprocess.run(
            [node / '.bin/esbuild', HERE / 'render.jsx', '--bundle', '--platform=node',
             '--outfile=' + str(renderer)], check=True,
            env={**os.environ, 'NODE_PATH': str(node)}, cwd=front)
        subprocess.run(['node', renderer], cwd=HERE, check=True)
    js = subprocess.check_output(
        [node / '.bin/esbuild', HERE / 'viewer.jsx', '--bundle', '--minify',
         '--legal-comments=inline', '--define:process.env.NODE_ENV="production"'],
        env={**os.environ, 'NODE_PATH': str(node)}, cwd=front, text=True)
    css = (front / 'src/diagram.css').read_text() + '\n' + (HERE / 'viewer.css').read_text()
    raw = json.dumps(data, ensure_ascii=False).replace('<', r'\u003c')
    html = ('<!doctype html><html lang="ru"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>aiagent · Архитектура и API</title><style>' + css + '</style>'
            '<div id="root"></div><script type="application/json" id="data">' + raw + '</script>'
            '<script>' + js.replace('</script', r'<\/script') + '</script></html>')
    (out / 'aiagent-technical-fa23159.html').write_text(html)
    print(len(routes), len(modules), sum(len(m['imports']) for m in modules), len(graphs))


if __name__ == '__main__':
    build(Path(sys.argv[1]).resolve())
