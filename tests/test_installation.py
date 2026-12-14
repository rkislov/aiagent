import socket
import subprocess
from pathlib import Path

import pytest

from deploy import prepare
from superagent.gateway.config import load_config


@pytest.mark.parametrize("value", ["https://ai.example.org", "host:80", "*", "x.\ny", "x..org", "-a.org"])
def test_install_rejects_bad_domain(tmp_path, value):
    with pytest.raises(SystemExit):
        prepare.configure_host(tmp_path, value)
    assert not (tmp_path / "config.yaml").exists()


def test_server_config_only_created_once(tmp_path):
    prepare.configure_host(tmp_path, "")
    path = tmp_path / "config.yaml"
    assert not path.exists()
    prepare.configure_host(tmp_path, "ai.example.org")
    assert {"localhost", "127.0.0.1", "ai.example.org"} <= set(load_config(tmp_path).web_hosts)
    with path.open("a") as file:
        file.write("model_timeout: 77\n# custom\n")
    before = path.read_bytes()
    prepare.configure_host(tmp_path, "ai.example.org")
    with pytest.raises(SystemExit, match="web_hosts"):
        prepare.configure_host(tmp_path, "new.example.org")
    assert path.read_bytes() == before


def test_server_existing_admin_survives_reinstall(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tmp_path.chmod(0o700)
    auth = prepare.local_auth(tmp_path, initialize=True)
    auth.create("existing", "only-for-local-testing", bootstrap=True)
    monkeypatch.setattr(prepare.Executor, "run", lambda *args: {"result": "ok"})
    monkeypatch.setattr(subprocess, "call", lambda *args: pytest.fail("unexpected password reset"))
    prepare.main("server", "ai.example.org", 0)
    with auth.connect() as db:
        assert db.execute("SELECT username,admin FROM users").fetchall() == [("existing", 1)]


def test_busy_port_does_not_create_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        with pytest.raises(SystemExit, match="Порт"):
            prepare.main("server", "ai.example.org", sock.getsockname()[1])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("args", [["--domain", "x.org"], ["--port", "8080x"], ["--server", "--port", "90"], ["--port", "65536"], ["--bad"]])
def test_bad_flags(args):
    script = Path(__file__).resolve().parents[1] / "install.sh"
    result = subprocess.run(["bash", str(script), *args], capture_output=True, text=True)
    assert result.returncode == 1 and "Ошибка" in result.stderr
