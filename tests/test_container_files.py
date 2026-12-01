"""The container files (task 3.12), checked as text: nothing personal, nothing exposed.

Building and running the image is done by hand (it needs Docker); these keep the rules that a
review would check from drifting.
"""

import re
import stat
from pathlib import Path

ROOT = Path(__file__).parent.parent
DOCKERFILE = (ROOT / "Dockerfile").read_text()
COMPOSE = (ROOT / "compose.yaml").read_text()
IGNORE = (ROOT / ".dockerignore").read_text().splitlines()


def test_the_image_runs_as_a_non_root_user():
    users = re.findall(r"^USER\s+(\S+)", DOCKERFILE, re.M)
    assert users and users[-1] not in ("root", "0")
    assert "10001" in DOCKERFILE


def test_the_image_holds_no_secret_and_takes_no_secret_argument():
    for banned in ("SEC_USER_AGENT", "OPENFIGI_API_KEY", "ARG ", "@"):
        assert banned not in DOCKERFILE, banned
    assert not re.search(r"ENV[^\n]*(KEY|TOKEN|PASSWORD)=", DOCKERFILE)


def test_the_build_context_leaves_out_data_tests_docs_and_every_database():
    for must in ("data/", ".git/", "tests/", "docs/", "*.db", ".env*"):
        assert must in IGNORE, must
    assert "!src/portfolio_xray/bundled/*.db.gz" in IGNORE  # the one database file that ships


def test_the_port_is_published_on_this_machine_only():
    ports = re.findall(r'^\s+- "([^"]*:\d+)"', COMPOSE, re.M)
    mapped = [p for p in ports if p.endswith(":8501")]
    assert mapped and all(p.startswith("127.0.0.1:") for p in mapped), mapped


def test_the_app_runs_as_the_starting_user_with_a_locked_down_container():
    assert 'user: "${PORTFOLIO_UID:-1000}:${PORTFOLIO_GID:-1000}"' in COMPOSE
    assert "read_only: true" in COMPOSE and "cap_drop: [ALL]" in COMPOSE
    assert "no-new-privileges:true" in COMPOSE


def test_two_folders_are_mounted_and_the_inbox_is_the_statements_folder():
    assert "portfolio-data:/data" in COMPOSE and ":/statements" in COMPOSE
    assert "PORTFOLIO_INBOX_DIR=/statements/inbox" in DOCKERFILE
    assert "PORTFOLIO_DATA_DIR=/data" in DOCKERFILE


def test_the_start_script_is_executable_and_binds_nothing_to_all_interfaces():
    s = ROOT / "start.sh"
    assert stat.S_IMODE(s.stat().st_mode) & 0o100
    assert "0.0.0.0" not in s.read_text() and "0.0.0.0" not in COMPOSE
    assert "id -u" in s.read_text()  # files written belong to the user who started it


def test_the_bundle_ships_in_the_package_and_is_not_git_ignored():
    gi = (ROOT / ".gitignore").read_text().splitlines()
    assert "data/" in gi
    assert (ROOT / "src/portfolio_xray/bundled/lookups-v1.db.gz").exists()
