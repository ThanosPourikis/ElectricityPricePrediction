"""The Compose file of Coolify (DEC-054) stays in step with the one that `make up` uses."""

import re

from helpers import REPO_ROOT

DEPLOY = REPO_ROOT / "deploy"
COOLIFY = "coolify/docker-compose.yaml"

# What must be equal in the services of both files.
SHARED = (
    "init",
    "environment",
    "read_only",
    "tmpfs",
    "cap_drop",
    "security_opt",
    "cpus",
    "cpu_shares",
    "mem_limit",
    "pids_limit",
    "healthcheck",
    "logging",
    "networks",
    "restart",
)


def _services(name: str) -> dict[str, dict[str, str]]:
    """Return the text of each key of each service, without comments."""
    lines = (DEPLOY / name).read_text().splitlines()
    code = "\n".join(line for line in lines if line.strip() and not line.lstrip().startswith("#"))
    # Only where a required variable comes from differs.
    code = re.sub(r":\?[^}]*\}", "}", code)
    block = re.split(r"^(?=\S)", code.split("services:\n", 1)[1], flags=re.MULTILINE)[0]
    services: dict[str, dict[str, str]] = {}
    for service in re.split(r"^(?=  \S)", block, flags=re.MULTILINE)[1:]:
        keys = re.split(r"^(?=    [^ -])", service, flags=re.MULTILINE)
        services[keys[0].strip(" :\n")] = {
            key.split(":", 1)[0].strip(): key.split(":", 1)[1].strip() for key in keys[1:]
        }
    return services


def _images(path: str) -> set[str]:
    return set(re.findall(r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}", (DEPLOY / path).read_text()))


def test_the_shared_services_have_the_same_settings() -> None:
    dev = _services("docker-compose.yml")
    coolify = _services(COOLIFY)

    assert set(coolify) == {*dev, "role"}
    for name, service in dev.items():
        for key in SHARED:
            # The dev file leaves db and migrate without a restart policy, which Coolify needs.
            if key == "restart" and key not in service:
                continue
            assert coolify[name].get(key) == service.get(key), f"{name}: {key}"


def test_the_images_are_the_same() -> None:
    # db in the Compose file, the one-shots in their Dockerfile.
    dev = _images("docker-compose.yml")

    assert len(dev) == 2
    assert _images("coolify/Dockerfile") == dev
    assert _images(COOLIFY) <= dev


def test_what_the_dev_file_mounts_is_on_a_volume() -> None:
    dev = _services("docker-compose.yml")["jobs"]
    coolify = _services(COOLIFY)["jobs"]
    targets = re.compile(r":(/[\w/.-]+?)(?::ro)?$", flags=re.MULTILINE)

    assert set(targets.findall(dev["volumes"])) <= set(targets.findall(coolify["volumes"]))
    # Coolify has no Compose secrets: one volume is mounted where they would be, and the README
    # says how the files that the role step does not write get onto it.
    assert "secrets" not in coolify
    assert "jobs-secret:/run/secrets:ro" in coolify["volumes"]
    ssh = (DEPLOY / "ssh.conf").read_text()
    readme = (DEPLOY / "coolify" / "README.md").read_text()
    for name in ("desktop_ssh_key", "desktop_known_hosts"):
        assert name in dev["secrets"]
        assert f"/run/secrets/{name}" in ssh
        assert f"/secret/{name}" in readme
    assert "/secret/jobs_db_password" in (DEPLOY / "coolify" / "role.sh").read_text()
