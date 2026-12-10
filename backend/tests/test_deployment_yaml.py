from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]


def test_compose_yaml_defines_the_demo_app_and_persistent_volumes():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    app = compose["services"]["app"]
    assert app["ports"] == ["${PORT:-8000}:${PORT:-8000}"]
    assert app["environment"] == {
        "DEMO_MODE": "${DEMO_MODE:-1}",
        "PORT": "${PORT:-8000}",
    }
    assert app["env_file"] == [{"path": ".env", "required": False}]
    assert app["volumes"] == ["app_var:/app/var", "app_cache:/app/cache"]
    assert set(compose["volumes"]) == {"app_var", "app_cache"}


def test_dockerfile_honours_port_for_start_and_healthcheck():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "os.environ.get('PORT', '8000')" in dockerfile
    assert "--host 0.0.0.0" in dockerfile
    assert "${PORT:-8000}" in dockerfile


def test_render_blueprint_is_a_free_demo_web_service_without_secret_values():
    blueprint = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    assert len(blueprint["services"]) == 1
    service = blueprint["services"][0]
    assert service["type"] == "web"
    assert service["runtime"] == "docker"
    assert service["plan"] == "free"
    assert service["healthCheckPath"] == "/health"

    env_vars = service["envVars"]
    demo_entries = [entry for entry in env_vars if entry["key"] == "DEMO_MODE"]
    assert demo_entries == [{"key": "DEMO_MODE", "value": "1"}]
    placeholders = [entry for entry in env_vars if entry["key"] != "DEMO_MODE"]
    assert placeholders
    for entry in placeholders:
        assert entry.get("sync") is False
        assert "value" not in entry
        assert "generateValue" not in entry


def test_ci_workflow_yaml_defines_read_only_cached_jobs_and_major_actions():
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )
    events = workflow.get("on", workflow.get(True))
    assert set(events) == {"push", "pull_request"}
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"]["cancel-in-progress"] is True
    assert set(workflow["jobs"]) == {"backend", "frontend", "docker"}
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            if "uses" in step:
                owner_repo, version = step["uses"].split("@", 1)
                assert owner_repo.count("/") == 1
                assert version.startswith("v") and version[1:].isdigit()
