"""Presentation briefs shared by the chat, guide catalogue and private exporter."""
import json
from pathlib import Path
import re

_PATH = Path(__file__).resolve().parents[1] / 'web' / 'static' / 'presentation-profiles.json'
PROFILES = tuple(json.loads(_PATH.read_text(encoding='utf-8')))


def profile_for(task: str) -> dict[str, str]:
    text = task.strip().split('\n\nПрикреплённые файлы', 1)[0]
    for profile in PROFILES:
        if text.startswith(f"Сценарий презентации — {profile['label']}."):
            return profile.copy()
    text = text.lower().replace('ё', 'е')
    return next((p for p in PROFILES if re.search(p['pattern'], text)), PROFILES[0]).copy()
