import importlib.util
from datetime import date
from pathlib import Path

spec = importlib.util.spec_from_file_location("audit", Path(__file__).resolve().parent.parent / "scripts/audit.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

PYPROJECT = """
[[tool.agentflow.audit-ignore]]
id = "PYSEC-1"
package = "pkg"
until = "2027-01-12"
reason = "r"
issue = "https://example.invalid/1"
"""


def test_ignores_expire(tmp_path):
    p = tmp_path / "pyproject.toml"
    p.write_text(PYPROJECT)
    ignores = audit.load_ignores(p)
    assert audit.split(ignores, date(2027, 1, 12)) == (ignores, [])
    assert audit.split(ignores, date(2027, 1, 13)) == ([], ignores)
    (tmp_path / "empty.toml").write_text("[tool.other]\n")
    assert audit.load_ignores(tmp_path / "empty.toml") == []


def test_command_and_exit_code(tmp_path, monkeypatch, capsys):
    p = tmp_path / "pyproject.toml"
    p.write_text(PYPROJECT)
    ran = {}

    class Done:
        returncode = 1

    def fake_run(cmd, check):
        ran["cmd"] = cmd
        return Done()

    monkeypatch.setattr(audit.subprocess, "run", fake_run)
    assert audit.main([], today=date(2027, 1, 13), pyproject=p) == 1  # the entry expired: nothing ignored
    assert "--ignore-vuln" not in ran["cmd"] and "--strict" in ran["cmd"]
    assert "expired on 2027-01-12" in capsys.readouterr().err
    audit.main([], today=date(2027, 1, 12), pyproject=p)
    assert ran["cmd"].count("--ignore-vuln") == 1
    assert "ignoring PYSEC-1 (pkg)" in capsys.readouterr().err
    p.write_text("[tool.other]\n")
    audit.main([], today=date(2027, 1, 12), pyproject=p)
    assert "--ignore-vuln" not in ran["cmd"]
    assert capsys.readouterr().err == ""
