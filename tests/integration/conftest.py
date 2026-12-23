import stat
import sys
from pathlib import Path

import pytest

from devicefarm.hostfs import IS_WINDOWS


@pytest.fixture
def fake_docker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    source = Path(__file__).with_name("fake_docker.py").read_text()
    if IS_WINDOWS:
        # Windows ignores shebangs, so a batch file launches the Python source.
        program = tmp_path / "bin" / "fake_docker.py"
        program.parent.mkdir()
        program.write_text(source)
        script = tmp_path / "bin" / "docker.cmd"
        script.write_text(f'@"{sys.executable}" "{program}" %*\n')
    else:
        script = tmp_path / "bin" / "docker"
        script.parent.mkdir()
        script.write_text(f"#!{sys.executable}\n{source}")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("FAKE_DOCKER_LOG", str(tmp_path / "docker.log"))
    monkeypatch.setenv("FAKE_DOCKER_MODE", "ok")
    return script


from tests.integration.api_farm import build_provider, farm  # noqa: E402, F401  # fixtures
from tests.integration.mcp_farm import farm_root, mcp_farm  # noqa: E402, F401  # fixtures
