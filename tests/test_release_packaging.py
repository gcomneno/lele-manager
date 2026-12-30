import json
import re
import runpy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml


try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10; supplied by the dev extra.
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]
BUILD_COMMAND = "./scripts/build-release-artifacts.sh"


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def native_build_script() -> dict[str, Any]:
    return runpy.run_path(
        str(ROOT / "scripts" / "build-native-app.py")
    )


def test_ci_and_release_share_artifact_build_entrypoint() -> None:
    ci = read(".github/workflows/ci.yml")
    release = read(".github/workflows/release.yml")

    assert BUILD_COMMAND in ci
    assert BUILD_COMMAND in release


def test_release_workflow_prepares_node_before_build() -> None:
    release = read(".github/workflows/release.yml")

    node_setup = re.search(
        r"^[ \t]*uses: actions/setup-node@[0-9a-f]{40} # v6[ \t]*$", release, re.M
    )
    assert node_setup is not None
    build_position = release.index(BUILD_COMMAND)

    assert node_setup.start() < build_position
    assert 'node-version: "22"' in release


def test_artifact_script_builds_gui_before_python_distributions() -> None:
    script = read("scripts/build-release-artifacts.sh")

    gui_position = script.index("scripts/build-gui.sh")
    package_position = script.index("python -m build")

    assert gui_position < package_position
    assert "python -m twine check" in script


def test_packaging_smoke_rebuilds_wheel_from_sdist() -> None:
    ci = read(".github/workflows/ci.yml")

    assert "python -m pip wheel" in ci
    assert "dist/*.tar.gz" in ci
    assert "/tmp/sdist-venv" in ci
    assert "scripts/smoke-installed-package.py" in ci


def test_ci_separates_core_and_optional_ai_python_contracts() -> None:
    jobs = yaml.safe_load(read(".github/workflows/ci.yml"))["jobs"]
    assert jobs["test"]["strategy"]["matrix"]["python-version"] == ["3.10", "3.12"]
    assert jobs["optional-ai"]["strategy"]["matrix"]["python-version"] == [
        "3.11", "3.12"
    ]
    core_commands = [step.get("run", "") for step in jobs["test"]["steps"]]
    assert "python -m pytest -q" in core_commands
    assert any("find_spec('giadaware_ai') is None" in run for run in core_commands)
    negative = next(run for run in core_commands if '"--collect-only"' in run)
    assert (
        '[sys.executable, "-m", "pytest", "--collect-only", "-q", '
        '"--optional-ai", "tests/optional_ai"]'
    ) in negative
    assert "assert result.returncode == 2" in negative
    assert 'assert "ERROR collecting" in output' in negative
    assert "No module named 'giadaware_ai'" in negative
    assert core_commands.index(negative) < core_commands.index("python -m pytest -q")
    assert not any("continue-on-error" in step for step in jobs["test"]["steps"])
    commands = [step.get("run", "") for step in jobs["optional-ai"]["steps"]]
    acquire = next(i for i, run in enumerate(commands) if " download " in run)
    install = next(i for i, run in enumerate(commands) if "--no-index --no-deps" in run)
    contracts = commands.index("python -m pytest -q --optional-ai tests/optional_ai")
    assert acquire < install < contracts
    assert "giadaware_ai-0.0.2-py3-none-any.whl" in commands[install]
    assert "verify-installed" in commands[install]
    assert not any("continue-on-error" in step for step in jobs["optional-ai"]["steps"])


def test_packaging_metadata_uses_current_spdx_license() -> None:
    data = tomllib.loads(read("pyproject.toml"))

    assert data["build-system"]["requires"] == ["setuptools>=77.0.0"]
    assert data["project"]["license"] == "MIT"
    assert data["project"]["license-files"] == ["LICENSE"]


def test_brand_design_docs_are_declared_in_sdist_manifest() -> None:
    manifest = Path("MANIFEST.in").read_text(encoding="utf-8")

    for documentation_path in (
        "docs/brand-design-system.md",
        "docs/it/brand-design-system.md",
    ):
        assert f"include {documentation_path}" in manifest

def test_gui_build_packages_authoritative_license() -> None:
    script = read("scripts/build-gui.py")

    assert 'ROOT / "LICENSE"' in script
    assert 'FRONTEND_DIST / "LICENSE"' in script
    assert "shutil.copy2(license_source, license_target)" in script


def test_tag_release_publishes_exact_native_version_assets() -> None:
    release = read(".github/workflows/release.yml")

    assert "github-release:" in release
    assert re.search(
        r"^[ \t]*uses: actions/download-artifact@[0-9a-f]{40} # v7[ \t]*$",
        release,
        re.M,
    )
    assert "pattern: lele-manager-*" in release
    assert "merge-multiple: true" in release
    assert "scripts/release-platforms.py plan" in release
    assert "scripts/release-platforms.py verify --directory release-assets" in release
    assert "release-assets/*" in release
    workflow = yaml.safe_load(release)["jobs"]
    assert workflow["native-packages"]["needs"] == "release-plan"
    assert workflow["native-packages"]["strategy"]["matrix"] == (
        "${{ fromJSON(needs.release-plan.outputs.matrix) }}"
    )
    assert set(workflow["github-release"]["needs"]) == {
        "release-plan", "build", "native-packages"
    }
    assert "macOS is not distributed in v1.14.0" in release
    assert 'gh release create "${GITHUB_REF_NAME}"' in release
    assert "--verify-tag" in release

def release_platforms_script() -> dict[str, Any]:
    return runpy.run_path(str(ROOT / "scripts" / "release-platforms.py"))


def test_release_platform_scope_is_version_specific() -> None:
    plan = release_platforms_script()["release_plan"]
    matrix, assets = plan("1.14.0")
    assert matrix == [
        {"os": "ubuntu-latest", "platform": "Linux"},
        {"os": "windows-latest", "platform": "Windows"},
    ]
    assert assets == [
        "LeLe-Manager-v1.14.0-Linux-x86_64.tar.gz",
        "LeLe-Manager-v1.14.0-Windows-x86_64.zip",
    ]
    for version in ("1.13.0", "1.14.1", "1.15.0"):
        matrix, assets = plan(version)
        assert [x["platform"] for x in matrix] == ["Linux", "macOS", "Windows"]
        assert f"LeLe-Manager-v{version}-macOS-arm64.zip" in assets


def test_release_plan_cli_and_tag_guard(monkeypatch, tmp_path: Path) -> None:
    script = release_platforms_script()
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_REF_TYPE", "branch")
    monkeypatch.setenv("GITHUB_REF_NAME", "release/v1.14.0-qualification")
    monkeypatch.setattr("sys.argv", ["release-platforms.py", "plan"])
    script["main"]()
    result = json.loads(output.read_text().split("=", 1)[1])
    version = tomllib.loads(read("pyproject.toml"))["project"]["version"]
    matrix, _ = script["release_plan"](version)
    assert result == {"include": matrix}
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    monkeypatch.setenv("GITHUB_REF_NAME", "v0.0.0")
    with pytest.raises(SystemExit, match="Tag/package version mismatch"):
        script["main"]()


def test_native_asset_set_rejects_missing_extra_and_empty(tmp_path: Path) -> None:
    script = release_platforms_script()
    _, assets = script["release_plan"]("1.14.0")
    verify = script["verify_assets"]
    (tmp_path / assets[0]).write_bytes(b"first")
    with pytest.raises(ValueError, match="asset set mismatch"):
        verify(tmp_path, assets)
    (tmp_path / assets[1]).write_bytes(b"second")
    verify(tmp_path, assets)
    extra = tmp_path / "LeLe-Manager-v1.14.0-macOS-arm64.zip"
    extra.write_bytes(b"extra")
    with pytest.raises(ValueError, match="asset set mismatch"):
        verify(tmp_path, assets)
    extra.unlink()
    (tmp_path / assets[1]).write_bytes(b"")
    with pytest.raises(ValueError, match="Invalid native asset"):
        verify(tmp_path, assets)


def test_native_release_is_smoked_before_upload() -> None:
    release = Path(".github/workflows/release.yml").read_text(encoding="utf-8")

    package = release.index("Package native release")
    smoke = release.index("Smoke published-style native release")
    upload = release.index("Upload native package")

    assert package < smoke < upload
    assert "python scripts/smoke-native-release.py" in release

def test_native_build_rejects_stale_installed_version() -> None:
    script = Path("scripts/build-native-app.py").read_text(encoding="utf-8")

    assert "verify_installed_version()" in script
    assert 'version("lele-manager")' in script
    assert '"project"]["version"]' in script
    assert "metadata lele-manager non allineata" in script



def test_native_build_prefers_supplied_source_date_epoch(
    monkeypatch,
) -> None:
    script = native_build_script()

    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1700000000")
    monkeypatch.setenv("PYTHONHASHSEED", "random")

    environment = script["pyinstaller_environment"]()

    assert environment["SOURCE_DATE_EPOCH"] == "1700000000"
    assert environment["PYTHONHASHSEED"] == "0"


def test_native_build_derives_source_date_epoch_from_git(
    monkeypatch,
) -> None:
    script = native_build_script()
    captured: dict[str, Any] = {}

    monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)

    def fake_run(
        command: tuple[str, ...],
        **kwargs: Any,
    ) -> SimpleNamespace:
        captured["command"] = command
        captured["kwargs"] = kwargs
        return SimpleNamespace(stdout="1700000001\n")

    monkeypatch.setattr(
        script["subprocess"],
        "run",
        fake_run,
    )

    environment = script["pyinstaller_environment"]()

    assert captured["command"] == (
        "git",
        "log",
        "-1",
        "--format=%ct",
        "HEAD",
    )
    assert captured["kwargs"]["cwd"] == ROOT
    assert captured["kwargs"]["check"] is True
    assert captured["kwargs"]["text"] is True
    assert environment["SOURCE_DATE_EPOCH"] == "1700000001"
    assert environment["PYTHONHASHSEED"] == "0"


def test_native_build_rejects_invalid_source_date_epoch(
    monkeypatch,
) -> None:
    script = native_build_script()

    monkeypatch.setenv(
        "SOURCE_DATE_EPOCH",
        "not-an-epoch",
    )

    try:
        script["pyinstaller_environment"]()
    except SystemExit as exc:
        assert "SOURCE_DATE_EPOCH non valido" in str(exc)
    else:
        raise AssertionError(
            "invalid SOURCE_DATE_EPOCH accepted"
        )


def test_native_build_invokes_pyinstaller_with_deterministic_environment(
    monkeypatch,
) -> None:
    script = native_build_script()

    native_environment = {
        "SOURCE_DATE_EPOCH": "1700000002",
        "PYTHONHASHSEED": "0",
    }
    captured: dict[str, Any] = {}

    def fake_run(
        *args: str,
        env: dict[str, str] | None = None,
    ) -> None:
        captured["args"] = args
        captured["env"] = env

    build_native_bundle = script["build_native_bundle"]
    namespace = build_native_bundle.__globals__

    monkeypatch.setitem(
        namespace,
        "pyinstaller_environment",
        lambda: native_environment,
    )
    monkeypatch.setitem(
        namespace,
        "run",
        fake_run,
    )

    build_native_bundle()

    assert captured["env"] == native_environment
    assert "PyInstaller" in captured["args"]


def test_linux_native_release_ships_the_user_local_installer() -> None:
    script = read("scripts/package-native-release.py")
    installer = ROOT / "packaging/linux/install.sh"

    assert installer.is_file()
    assert installer.stat().st_mode & 0o111
    assert 'LINUX_INSTALLER = ROOT / "packaging" / "linux" / "install.sh"' in script
    assert 'shutil.copy2(LINUX_INSTALLER, staging / "install.sh")' in script
    assert 'LINUX_ICON = ROOT / "frontend" / "public" / "favicon.svg"' in script
    assert 'shutil.copy2(LINUX_ICON, staging / "lele-manager.svg")' in script

def test_pypi_environment_policy_is_documented() -> None:
    policy = read("docs/pypi-environment-policy.md")

    assert "Only a workflow run whose GitHub execution ref" in policy
    assert "branch `main`" in policy
    assert "Administrator bypass is disabled" in policy
    assert "Required reviewers are intentionally not configured" in policy
    assert "`contents: read`" in policy
    assert "`id-token: write`" in policy
    assert "OIDC trusted publishing" in policy


def test_pypi_publication_uses_dedicated_manual_trusted_workflow() -> None:
    release = read(".github/workflows/release.yml")
    pypi = read(".github/workflows/publish-pypi.yml")

    assert "Publish to PyPI" not in release
    assert "publish_pypi:" not in release

    assert "workflow_dispatch:" in pypi
    assert "version_tag:" in pypi
    assert "push:" not in pypi

    assert BUILD_COMMAND in pypi
    assert "environment: pypi" in pypi
    assert "id-token: write" in pypi
    assert (
        "pypa/gh-action-pypi-publish@"
        "dc37677b2e1c63e2034f94d8a5b11f265b73ba33 # release/v1"
        in pypi
    )


def test_native_release_uses_frozen_toolchain() -> None:
    release = read(".github/workflows/release.yml")
    lock = read("requirements/native-release.txt")

    assert "requirements/native-release.txt" in release
    assert 'pip==26.2.1' in release
    assert "--no-build-isolation --no-deps -e ." in release
    assert 'pip install -e ".[dev]"' not in release

    assert "pyinstaller==6.22.2" in lock
    assert "pyinstaller-hooks-contrib==2026.7" in lock
    assert "setuptools==84.1.0" in lock
    assert 'macholib==1.16.4; sys_platform == "darwin"' in lock
    assert 'pefile==2024.8.26; sys_platform == "win32"' in lock
    assert 'pywin32-ctypes==0.2.3; sys_platform == "win32"' in lock


def test_native_release_reproducibility_contract_is_documented() -> None:
    contract = read("docs/native-release-reproducibility.md")

    assert "81 installed package entries" in contract
    assert "33 entries" in contract
    assert "all 155 files" in contract
    assert "did not produce byte-identical outer archives" in contract
    assert "normalized-content comparison" in contract
    assert "frontend/package-lock.json" in contract
    assert "npm ci" in contract


def test_native_release_verifies_normalized_reproducibility() -> None:
    release = read(".github/workflows/release.yml")
    verifier = read("scripts/verify-native-reproducibility.py")

    assert "scripts/verify-native-reproducibility.py" in release
    assert "normalized_bundle_manifest" in verifier
    assert 'Path("_internal") / "base_library.zip"' in verifier
    assert "sorted(archive.namelist())" in verifier
    assert "content differs:" in verifier


def test_native_release_attests_exact_downloadable_artifacts() -> None:
    release = read(".github/workflows/release.yml")

    native_job = release.index("native-packages:")
    github_release_job = release.index("github-release:")

    native_section = release[native_job:github_release_job]

    assert "contents: read" in native_section
    assert "id-token: write" in native_section
    assert "attestations: write" in native_section

    assert (
        "actions/attest@"
        "1e69f48acb82d1966a394da916b4c1698aa569d6 # v4"
        in native_section
    )
    assert "subject-path: dist/release/*" in native_section

    package = native_section.index("Package native release")
    smoke = native_section.index("Smoke published-style native release")
    attest = native_section.index("Attest native package provenance")
    upload = native_section.index("Upload native package")

    assert package < smoke < attest < upload


def test_github_release_job_does_not_gain_attestation_permissions() -> None:
    release = read(".github/workflows/release.yml")

    github_release_job = release.index("github-release:")
    github_release_section = release[github_release_job:]

    assert "contents: write" in github_release_section
    assert "id-token: write" not in github_release_section
    assert "attestations: write" not in github_release_section


def test_native_release_integrity_contract_is_documented() -> None:
    contract = read("docs/native-release-integrity.md")

    assert "GitHub Immutable Releases are enabled" in contract
    assert "`v1.11.1`" in contract
    assert "immutable: false" in contract
    assert "SHA-256 digest" in contract
    assert "dist/release/*" in contract
    assert "gh release verify <tag>" in contract
    assert "gh release verify-asset <tag>" in contract
    assert "gh attestation verify" in contract
    assert "docs/native-release-reproducibility.md" in contract
