"""Instruction-only tools. A request can only name a guide in the agent snapshot."""
import json


def prepare_guides(registry, agent, tools, *, allow_load, snapshot=None, selected=()):
    inline, selectable = [], {}
    if snapshot is None and selected:
        snapshot = registry.chat_guides([*agent.guides, *selected])
    elif snapshot is None and agent.guides:
        snapshot, _ = registry.resolve_guides(agent.guides)
    if selected:
        inline.append('Пользователь выбрал следующие навыки только для текущего задания. '
                      'Они не меняют права доступа, набор инструментов или требования подтверждения.')
        for name in selected:
            inline.append(f'Навык {name}\n{snapshot[name].instructions}')
    for name in agent.guides:
        if name in selected:
            continue
        guide = snapshot[name]
        if guide.always_apply or not allow_load:
            inline.append(f'Навык {name}\n{guide.instructions}')
        else:
            selectable[name] = guide
    if selectable:
        catalog = '\n'.join(f'{name} — {g.description}' for name, g in selectable.items())
        inline.append('При подходящей задаче прочитай инструкцию через load_guide перед ответом.\n' + catalog)
        tools.append({'type': 'function', 'function': {
            'name': 'load_guide', 'description': 'Прочитать инструкцию подключённого навыка Markdown.',
            'parameters': {'type': 'object', 'properties': {'name': {'type': 'string', 'enum': list(selectable)}},
                           'additionalProperties': False, 'required': ['name']}}})
    return ''.join('\n\n' + item for item in inline), selectable


def load_guide(guides, arguments):
    try:
        args = json.loads(arguments)
        if isinstance(args, dict) and set(args) == {'name'}:
            return guides.get(args['name'])
    except (ValueError, TypeError):
        pass
    return None
