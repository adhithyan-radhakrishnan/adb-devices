import pytest

from devicefarm import farm
from devicefarm.contracts.errors import ConfigInvalid

pytestmark = pytest.mark.unit

WINDOWS_ENVIRONMENT = {
    "PATH": r"C:\platform-tools",
    "SYSTEMROOT": r"C:\Windows",
    "USERPROFILE": r"C:\Users\farm",
    "TEMP": r"C:\Users\farm\AppData\Local\Temp",
    "ANDROID_SERIAL": "SYNTH",
    "DF_TOKEN": "synthetic-secret",
}


def test_windows_passes_the_profile_system_root_and_temp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(farm, "IS_WINDOWS", True)
    assert farm.adb_environment(WINDOWS_ENVIRONMENT) == {
        "PATH": r"C:\platform-tools",
        "SYSTEMROOT": r"C:\Windows",
        "USERPROFILE": r"C:\Users\farm",
        "TEMP": r"C:\Users\farm\AppData\Local\Temp",
    }


def test_posix_passes_path_and_home_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(farm, "IS_WINDOWS", False)
    environment = {"PATH": "/usr/bin", "HOME": "/home/farm", "USERPROFILE": "ignored"}
    assert farm.adb_environment(environment) == {"PATH": "/usr/bin", "HOME": "/home/farm"}


def test_windows_without_system_root_is_a_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(farm, "IS_WINDOWS", True)
    environment = {key: value for key, value in WINDOWS_ENVIRONMENT.items() if key != "SYSTEMROOT"}
    with pytest.raises(ConfigInvalid, match="SYSTEMROOT") as raised:
        farm.adb_environment(environment)
    assert raised.value.details == {"variables": "SYSTEMROOT"}


def test_posix_without_home_is_a_config_error_not_a_key_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(farm, "IS_WINDOWS", False)
    with pytest.raises(ConfigInvalid, match="HOME"):
        farm.adb_environment({"PATH": "/usr/bin"})
