"""The container files (task 3.22), checked as text: nothing personal, nothing exposed, no
volume, no lock test. Building and running the image is done by hand (it needs Docker); these
keep the rules that a review would check from drifting."""

import re
import stat
from pathlib import Path

ROOT = Path(__file__).parent.parent
DOCKERFILE = (ROOT / "Dockerfile").read_text()
COMPOSE = (ROOT / "compose.yaml").read_text()
START = (ROOT / "start.sh").read_text()
IGNORE = (ROOT / ".dockerignore").read_text().splitlines()


def test_the_image_runs_as_a_non_root_user_and_one_command_starts_both_processes():
    users = re.findall(r"^USER\s+(\S+)", DOCKERFILE, re.M)
    assert users and users[-1] not in ("root", "0") and "10001" in DOCKERFILE
    cmd = re.search(r"^CMD (\[.*\])", DOCKERFILE, re.M).group(1)
    assert '"portfolio", "start"' in cmd and '"--address", "0.0.0.0"' in cmd


def test_the_image_holds_no_secret_and_takes_no_secret_argument():
    for banned in ("SEC_USER_AGENT", "OPENFIGI_API_KEY", "ARG ", "@"):
        assert banned not in DOCKERFILE, banned
    assert not re.search(r"ENV[^\n]*(KEY|TOKEN|PASSWORD)=", DOCKERFILE)


def test_the_build_context_leaves_out_data_tests_docs_and_every_database():
    for must in ("data/", ".git/", "tests/", "docs/", "*.db", ".env*"):
        assert must in IGNORE, must
    assert "!src/portfolio_xray/bundled/*.db.gz" in IGNORE


def test_only_the_web_apps_port_is_published_and_only_on_this_machine():
    ports = re.findall(r'^\s+- "([^"]*:\d+)"', COMPOSE, re.M)
    assert len(ports) == 1 and ports[0].startswith("127.0.0.1:") and ports[0].endswith(":8501")
    assert "8502" not in COMPOSE and "EXPOSE 8502" not in DOCKERFILE  # the engine's port


def test_the_data_is_a_host_folder_and_nothing_names_a_volume():
    assert '"${PORTFOLIO_DATA:-./data}:/data"' in COMPOSE
    for text in (COMPOSE, START, DOCKERFILE):
        assert "volumes:\n  portfolio-data" not in text and "init-data" not in text
    assert not (ROOT / "compose.bind-data.yaml").exists()
    assert "locks_enforced" not in "".join(p.read_text() for p in (ROOT / "src").rglob("*.py"))
    assert not (ROOT / "src/portfolio_xray/synclock.py").exists()


def test_the_container_runs_as_the_starting_user_read_only_with_no_capabilities():
    assert 'user: "${PORTFOLIO_UID:-1000}:${PORTFOLIO_GID:-1000}"' in COMPOSE
    assert "read_only: true" in COMPOSE and "cap_drop: [ALL]" in COMPOSE
    assert "cap_add" not in COMPOSE and "no-new-privileges:true" in COMPOSE
    assert "restart: unless-stopped" in COMPOSE and "stop_grace_period: 30s" in COMPOSE


def test_the_page_is_told_the_hosts_folder_not_the_containers():
    assert "PORTFOLIO_INBOX_LABEL" in COMPOSE and "PORTFOLIO_STATEMENTS_LABEL" in START
    assert "PORTFOLIO_INBOX_DIR=/statements/inbox" in DOCKERFILE


def test_the_start_script_is_executable_and_binds_nothing_to_all_interfaces():
    s = ROOT / "start.sh"
    assert stat.S_IMODE(s.stat().st_mode) & 0o100
    assert "0.0.0.0" not in START and "0.0.0.0" not in COMPOSE
    assert "id -u" in START and "chmod 700" in START


def test_the_bundle_ships_in_the_package_and_is_not_git_ignored():
    assert "data/" in (ROOT / ".gitignore").read_text().splitlines()
    assert (ROOT / "src/portfolio_xray/bundled/lookups-v1.db.gz").exists()
