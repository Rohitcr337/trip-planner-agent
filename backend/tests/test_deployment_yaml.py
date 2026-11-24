from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]


def test_compose_yaml_defines_the_demo_app_and_persistent_volumes():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    app = compose["services"]["app"]
    assert app["ports"] == ["8000:8000"]
    assert app["environment"]["DEMO_MODE"] == "${DEMO_MODE:-1}"
    assert app["env_file"] == [{"path": ".env", "required": False}]
    assert app["volumes"] == ["app_var:/app/var", "app_cache:/app/cache"]
    assert set(compose["volumes"]) == {"app_var", "app_cache"}
