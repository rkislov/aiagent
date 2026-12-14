"""Preflight checks for install.sh. Always run from the project root."""
import json
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import build_opener, ProxyHandler, Request

from superagent.cli_admin import local_auth
from superagent.gateway.config import load_config
from superagent.gateway.models import Skill
from superagent.sandbox.executor import Executor
from superagent.sandbox.policy import SandboxError


def configure_host(root, domain):
    if domain and (
        len(domain) > 253 or "." not in domain
        or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                   for label in domain.split("."))
    ):
        raise SystemExit("Укажите домен строчными буквами без протокола, пути и порта.")
    path = root / "config.yaml"
    try:
        hosts = load_config(root).web_hosts
    except Exception:
        raise SystemExit("Проверьте формат config.yaml и права чтения.") from None
    if domain and domain not in hosts:
        if path.exists():
            raise SystemExit(f"Добавьте {domain} в web_hosts файла config.yaml. Файл сохранён без изменений.")
        hosts.append(domain)
        with path.open("x", encoding="utf-8") as file:
            file.write("web_hosts: " + json.dumps(hosts) + "\n")


def check_service(domain, port):
    opener = build_opener(ProxyHandler({}))
    request = Request(f"http://127.0.0.1:{port}/api/auth/state",
                      headers={"Host": domain or "127.0.0.1"})
    for _ in range(30):
        try:
            with opener.open(request, timeout=2) as response:
                state = json.load(response)
            if state.get("setup") is False and state.get("authenticated") is False:
                return
            raise SystemExit("Проверьте администратора и настройки входа.")
        except (OSError, ValueError):
            time.sleep(1)
    raise SystemExit("Служба не ответила на проверку входа.")


def main(mode, domain, port):
    if mode == "health":
        check_service(domain, port)
        return
    root = Path.cwd()
    if mode != "check":
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                raise SystemExit(f"Порт {port} занят или недоступен.") from None
    print("Проверяю изолированный запуск навыка без сети…", flush=True)
    skill = Skill(name="install_check", description="Проверка среды", outputs={"result": "str"})
    try:
        result = Executor(root, timeout=15).run(skill, {}, 'def run(input): return {"result": "ok"}')
    except (SandboxError, OSError, ValueError) as error:
        raise SystemExit(f"Песочница недоступна. {error} См. docs/installation.md.") from None
    if result != {"result": "ok"}:
        raise SystemExit("Проверка песочницы не прошла.")
    configure_host(root, domain)
    if mode == "server":
        auth = local_auth(root, initialize=True)
        with auth.connect() as db:
            if not db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                print("Создайте пароль первого администратора admin.", flush=True)
                if subprocess.call([sys.executable, "-m", "superagent", "auth", "init", "admin"]):
                    raise SystemExit("Администратор не создан. Повторите установку.")
            if not db.execute("SELECT 1 FROM users WHERE admin=1 AND disabled=0").fetchone():
                raise SystemExit("Нет активного администратора. Проверьте учётные записи.")
    for tool in ("pdfinfo", "pdftotext", "pdftoppm", "tesseract", "soffice"):
        location = shutil.which(tool)
        bundled = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
        if tool == "soffice" and not location and bundled.is_file():
            location = str(bundled)
        print(f"{tool} — {location or 'не найден, часть функций импорта недоступна'}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]))
