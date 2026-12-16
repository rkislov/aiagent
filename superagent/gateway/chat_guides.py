"""Instruction-only examples for a single web chat turn."""
from dataclasses import dataclass
from hashlib import sha256


@dataclass(frozen=True)
class Starter:
    title: str
    description: str
    instructions: str
    version: int = 1


# The colon is not valid in a personal name or a published guide ID.
# Increment the version when changing an instruction.
STARTERS = {
    'starter:summary': Starter(
        'Краткая сводка',
        'Выделить главную мысль, важные факты и следующие шаги.',
        'Начни с главного вывода в одном предложении. Затем перечисли до пяти ключевых фактов. '
        'Сохрани точные даты, числа и единицы измерения. Отдели факты от предположений. '
        'В конце укажи следующий шаг и вопросы, на которые в материалах нет ответа.',
    ),
    'starter:risks': Starter(
        'Проверка рисков',
        'Найти риски, оценить последствия и предложить способы проверки.',
        'Расположи риски по важности. Для каждого укажи основание в материалах, возможное последствие '
        'и конкретный способ проверки или снижения риска. Приводи номер пункта или короткую точную цитату, '
        'только если источник доступен. Недостающие сведения вынеси в отдельный список вопросов.',
    ),
    'starter:minutes': Starter(
        'Протокол встречи',
        'Собрать решения, поручения, ответственных и сроки по записи встречи.',
        'Сгруппируй обсуждение по темам и перечисли принятые решения отдельно от предложений. '
        'Оформи поручения таблицей с колонками «Задача», «Ответственный», «Срок». '
        'Если исполнитель или срок не указан, поставь прочерк. В конце собери открытые вопросы. '
        'Не выдумывай участников или договорённости.',
    ),
}


def instruction_info(instructions):
    data = instructions.encode()
    return {'instruction_bytes': len(data), 'instruction_hash': sha256(data).hexdigest()}


def starter_catalog():
    return [dict(name=name, title=guide.title, description=guide.description, builtin=True,
                 **instruction_info(guide.instructions))
            for name, guide in STARTERS.items()]
