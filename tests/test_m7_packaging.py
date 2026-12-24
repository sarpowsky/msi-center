from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGING = REPO_ROOT / "packaging" / "arch"
CONTRIB = REPO_ROOT / "contrib"
PACKAGING_AVAILABLE = (PACKAGING / "PKGBUILD").is_file()
RELEASE_TARBALL_SCRIPT = REPO_ROOT / "scripts" / "build-release-tarball.sh"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_app_and_metadata_versions_are_synchronized_semver() -> None:
    from msi_center import __version__
    from msi_center.core.service import API_VERSION

    assert __version__ == "1.3.0"
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)
    pyproject = tomllib.loads(_read(REPO_ROOT / "pyproject.toml"))
    assert pyproject["project"]["version"] == __version__
    assert pyproject["project"]["name"] == "msi-center"
    assert API_VERSION == "1"
    changelog = _read(REPO_ROOT / "CHANGELOG.md")
    assert "## [1.3.0]" in changelog
    assert "API version 1" in changelog or "daemon api v1" in changelog.lower()


@pytest.mark.skipif(
    not PACKAGING_AVAILABLE,
    reason="AUR packaging is not part of the release source tarball",
)
def test_pkgbuild_is_valid_and_installs_expected_layout() -> None:
    pkgbuild_path = PACKAGING / "PKGBUILD"
    assert pkgbuild_path.is_file()
    pkgbuild = _read(pkgbuild_path)
    assert subprocess.run(
        ["bash", "-n", str(pkgbuild_path)], capture_output=True, text=True, check=False
    ).returncode == 0

    script = r'''
set -e
source "$1"
printf "pkgname=%s\npkgver=%s\npkgrel=%s\narch=%s\nlicense=%s\n" \
  "$pkgname" "$pkgver" "$pkgrel" "$arch" "$license"
printf "depends=%s\n" "${depends[*]}"
printf "makedepends=%s\n" "${makedepends[*]}"
printf "checkdepends=%s\n" "${checkdepends[*]}"
printf "optdepends=%s\n" "${optdepends[*]}"
printf "backup=%s\n" "${backup[*]}"
printf "install=%s\n" "$install"
'''
    result = subprocess.run(
        ["bash", "-c", script, "_", str(pkgbuild_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    values: dict[str, str] = {}
    for line in result.stdout.splitlines():
        key, _, value = line.partition("=")
        values[key] = value
    assert values["pkgname"] == "msi-center"
    assert values["pkgver"] == "1.3.0"
    assert values["pkgrel"] == "1"
    assert "any" in values["arch"]
    assert "MIT" in values["license"]
    assert "python-dbus-fast" in values["depends"]
    assert "python-pyudev" in values["depends"]
    assert "python-pyqt6" in values["depends"]
    assert "python-hidapi" in values["depends"]
    for make_dep in ("python-build", "python-installer", "python-setuptools"):
        assert make_dep in values["makedepends"]
    assert "python-wheel" not in values["makedepends"]
    assert "python-pytest" in values["checkdepends"]
    assert "dbus" in values["checkdepends"]
    assert "polkit" in values["depends"]
    assert "hicolor-icon-theme" in values["depends"]
    assert "dbus" in values["depends"]
    assert "msi-ec" in values["optdepends"]
    assert "etc/msi-center/config.toml" in values["backup"]
    assert values["install"] == "msi-center.install"
    assert "check()" in pkgbuild
    assert "QT_QPA_PLATFORM=offscreen" in pkgbuild
    assert "python -m pytest" in pkgbuild

    for path in (
        "/usr/lib/systemd/system/msi-centered.service",
        "/usr/share/dbus-1/system.d/org.msicenter.conf",
        "/usr/share/polkit-1/actions/org.msicenter.policy",
        "/usr/lib/udev/rules.d/70-msi-center.rules",
        "/etc/msi-center/config.toml",
        "/usr/share/applications/msi-center.desktop",
        "/usr/share/icons/hicolor/scalable/apps/msi-center.svg",
    ):
        assert path in pkgbuild, f"missing install path {path}"
    assert 'python -m installer --destdir="$pkgdir"' in pkgbuild
    assert 'python -m build --wheel --no-isolation' in pkgbuild
    assert "sudo" not in pkgbuild
    assert "systemctl enable" not in pkgbuild

    install_script = PACKAGING / "msi-center.install"
    assert install_script.is_file()
    assert subprocess.run(
        ["bash", "-n", str(install_script)],
        capture_output=True,
        text=True,
        check=False,
    ).returncode == 0
    install_text = _read(install_script)
    assert "post_install()" in install_text
    assert "post_upgrade()" in install_text
    assert "msi-center doctor" in install_text
    assert "systemctl enable --now msi-centered" in install_text
    assert "systemctl try-restart msi-centered" in install_text
    assert "systemctl disable --now msi-centered" in install_text

    srcinfo = PACKAGING / ".SRCINFO"
    assert srcinfo.is_file()
    srcinfo_text = _read(srcinfo)
    assert "pkgname = msi-center" in srcinfo_text
    assert "pkgver = 1.3.0" in srcinfo_text
    assert "pkgrel = 1" in srcinfo_text
    assert "arch = any" in srcinfo_text
    assert "depends = python-dbus-fast" in srcinfo_text


def test_contrib_desktop_icon_and_policy_assets_are_valid() -> None:
    desktop_path = CONTRIB / "msi-center.desktop"
    assert desktop_path.is_file()
    desktop = _read(desktop_path)
    assert "[Desktop Entry]" in desktop
    assert "Type=Application" in desktop
    assert "Name=MSI Center" in desktop
    assert "Exec=msi-center-gui" in desktop
    assert "Icon=msi-center" in desktop
    assert "Categories=Settings;HardwareSettings;" in desktop
    validate = shutil.which("desktop-file-validate")
    if validate is not None:
        result = subprocess.run(
            [validate, str(desktop_path)], capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, result.stdout + result.stderr

    icon_path = CONTRIB / "msi-center.svg"
    assert icon_path.is_file()
    root = ET.parse(icon_path).getroot()
    assert root.tag.endswith("svg")
    assert root.attrib.get("viewBox")

    unit_text = _read(CONTRIB / "msi-centered.service")
    assert "ExecStart=/usr/bin/msi-centered" in unit_text
    dbus_root = ET.parse(CONTRIB / "org.msicenter.conf").getroot()
    assert dbus_root.tag == "busconfig"
    policy_root = ET.parse(CONTRIB / "org.msicenter.policy").getroot()
    assert policy_root.tag == "policyconfig"
    assert (CONTRIB / "org.msicenter.policy").is_file()
    udev_rule = CONTRIB / "70-msi-center.rules"
    assert udev_rule.is_file()
    assert not (CONTRIB / "99-msi-center.rules").exists()
    assert (CONTRIB / "config.toml").is_file()


def test_user_guide_release_docs_changelog_and_issue_templates_exist() -> None:
    user_guide = _read(REPO_ROOT / "docs" / "USER_GUIDE.md")
    for term in (
        "Installation",
        "msi-ec",
        "doctor",
        "MControlCenter",
        "isw",
        "ec_sys",
        "TLP",
        "power-profiles-daemon",
        "OpenRGB",
        "migrate-katana-rgb",
        "Profiles",
        "Automation",
        "fan_thermal",
        "Experimental",
        "AUR",
        "Feature matrix",
    ):
        assert term.lower() in user_guide.lower(), f"USER_GUIDE missing {term}"
    assert "99-msi-katana-rgb.rules" in user_guide

    release = _read(REPO_ROOT / "docs" / "RELEASE.md")
    for term in (
        "SemVer",
        "API version",
        "hardware smoke",
        "install",
        "uninstall",
        "changelog",
        "tag",
        "AUR",
        "migration",
        "namcap",
        "systemd-analyze",
    ):
        assert term.lower() in release.lower(), f"RELEASE missing {term}"

    changelog = _read(REPO_ROOT / "CHANGELOG.md")
    assert "Profiles" in changelog and "fan_thermal" in changelog
    assert "Known limitations" in changelog or "Known limitations" in changelog.lower()
    assert "M3.5" in changelog

    migration = _read(REPO_ROOT / "docs" / "MSI_KATANA_RGB_MIGRATION.md")
    for term in (
        "/etc/udev/rules.d/99-msi-katana-rgb.rules",
        "/opt/msi-katana-rgb",
        "/usr/local/bin/msi-katana-rgb",
        "migrate-katana-rgb",
        "msi-center",
        "msi-katana-rgb",
    ):
        assert term in migration

    template_dir = REPO_ROOT / ".github" / "ISSUE_TEMPLATE"
    bug = _read(template_dir / "bug_report_hardware.md")
    assert "doctor --dump" in bug
    lower_bug = bug.lower()
    for term in ("serial", "uuid", "hid_uniq"):
        assert term in lower_bug
    assert "redact" in lower_bug
    feature = _read(template_dir / "feature_request.md")
    assert "Feature request" in feature or "feature" in feature.lower()
    config = _read(template_dir / "config.yml")
    assert "blank_issues_enabled" in config


def test_ci_workflow_covers_arch_packaging_and_quality_checks() -> None:
    workflow = _read(REPO_ROOT / ".github" / "workflows" / "ci.yml")
    for term in (
        "archlinux",
        "pytest",
        "ruff",
        "mypy",
        "desktop-file-validate",
        "systemd-analyze",
        "PKGBUILD",
        "namcap",
    ):
        assert term.lower() in workflow.lower(), f"CI missing {term}"
    assert "python-version" in workflow


def test_migration_command_and_legacy_cleanup_are_documented_and_tested() -> None:
    from msi_center.clients.cli import build_parser

    parser = build_parser()
    args = parser.parse_args(["migrate-katana-rgb", "--yes"])
    assert args.command == "migrate-katana-rgb"
    assert args.yes is True
    readme = _read(REPO_ROOT / "README.md")
    assert "USER_GUIDE.md" in readme
    assert "RELEASE.md" in readme
    assert "CHANGELOG.md" in readme


@pytest.mark.skipif(shutil.which("makepkg") is None, reason="makepkg not installed")
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="makepkg refuses to run as root",
)
@pytest.mark.skipif(
    not PACKAGING_AVAILABLE,
    reason="AUR packaging is not part of the release source tarball",
)
def test_srcinfo_matches_pkgbuild_metadata() -> None:
    result = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; printf "%s %s %s\\n" "$pkgname" "$pkgver" "$pkgrel"',
            "_",
            str(PACKAGING / "PKGBUILD"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == "msi-center 1.3.0 1"
    srcinfo = subprocess.run(
        ["makepkg", "--printsrcinfo"],
        cwd=PACKAGING,
        capture_output=True,
        text=True,
        check=False,
    )
    assert srcinfo.returncode == 0, srcinfo.stderr
    assert srcinfo.stdout == _read(PACKAGING / ".SRCINFO")


@pytest.mark.skipif(
    not PACKAGING_AVAILABLE,
    reason="AUR packaging is not part of the release source tarball",
)
def test_pkgbuild_source_pins_published_release_asset_checksum() -> None:
    result = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; printf "%s\\n%s\\n" "${source[0]}" "${sha256sums[0]}"',
            "_",
            str(PACKAGING / "PKGBUILD"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    source_line, checksum = result.stdout.splitlines()
    assert source_line == (
        "msi-center-1.3.0.tar.gz::"
        "https://github.com/sarpowsky/msi-center/releases/download/v1.3.0/"
        "msi-center-1.3.0.tar.gz"
    )
    assert "archive/refs/tags" not in source_line
    assert re.fullmatch(r"[0-9a-f]{64}", checksum)
    assert checksum != "SKIP"

    srcinfo = _read(PACKAGING / ".SRCINFO")
    assert f"source = {source_line}" in srcinfo
    assert f"sha256sums = {checksum}" in srcinfo
    assert "archive/refs/tags" not in srcinfo
    assert "sha256sums = SKIP" not in srcinfo


@pytest.mark.skipif(
    shutil.which("git") is None or not (REPO_ROOT / ".git").exists(),
    reason="needs a git checkout to build a release tarball from a ref",
)
def test_release_tarball_script_builds_reproducible_excluding_packaging(
    tmp_path: Path,
) -> None:
    assert RELEASE_TARBALL_SCRIPT.is_file()
    assert os.access(RELEASE_TARBALL_SCRIPT, os.X_OK)
    outputs = [
        ("022", tmp_path / "umask022.tar.gz"),
        ("002", tmp_path / "umask002.tar.gz"),
        ("077", tmp_path / "umask077.tar.gz"),
    ]
    for mask, output in outputs:
        result = subprocess.run(
            [
                "bash",
                "-c",
                'umask "$1"; exec "$2" "1.3.0" "HEAD" "$3"',
                "_",
                mask,
                str(RELEASE_TARBALL_SCRIPT),
                str(output),
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        assert digest in result.stdout
    base_bytes = outputs[0][1].read_bytes()
    for mask, output in outputs[1:]:
        assert output.read_bytes() == base_bytes, f"tarball changed under umask {mask}"

    listing = subprocess.run(
        ["tar", "-tzf", str(outputs[0][1])],
        capture_output=True,
        text=True,
        check=False,
    )
    assert listing.returncode == 0, listing.stderr
    names = listing.stdout.splitlines()
    assert "msi-center-1.3.0/pyproject.toml" in names
    assert "msi-center-1.3.0/src/msi_center/__init__.py" in names
    assert "msi-center-1.3.0/tests/test_m7_packaging.py" in names
    assert not any(name.startswith("msi-center-1.3.0/packaging") for name in names)


@pytest.mark.skipif(
    shutil.which("git") is None or not (REPO_ROOT / ".git").exists(),
    reason="needs a git checkout to validate release tarball version",
)
def test_release_tarball_script_rejects_version_mismatch(tmp_path: Path) -> None:
    output = tmp_path / "mismatch.tar.gz"
    result = subprocess.run(
        [str(RELEASE_TARBALL_SCRIPT), "9.9.9", "HEAD", str(output)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "version" in result.stderr.lower()
    assert not output.exists()


@pytest.mark.skipif(
    not PACKAGING_AVAILABLE
    or shutil.which("git") is None
    or not (REPO_ROOT / ".git").exists(),
    reason="needs git checkout and packaging metadata",
)
def test_pkgbuild_checksum_matches_tagged_release_tarball(tmp_path: Path) -> None:
    tag_check = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", "v1.3.0^{commit}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if tag_check.returncode != 0:
        pytest.skip("v1.3.0 tag not created yet")

    pkgbuild_check = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; printf "%s\\n" "${sha256sums[0]}"',
            "_",
            str(PACKAGING / "PKGBUILD"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert pkgbuild_check.returncode == 0, pkgbuild_check.stderr
    pinned = pkgbuild_check.stdout.strip()

    tarball = tmp_path / "msi-center-1.3.0.tar.gz"
    build = subprocess.run(
        [str(RELEASE_TARBALL_SCRIPT), "1.3.0", "v1.3.0", str(tarball)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert build.returncode == 0, build.stderr
    actual = hashlib.sha256(tarball.read_bytes()).hexdigest()
    assert actual == pinned


@pytest.mark.skipif(
    not PACKAGING_AVAILABLE,
    reason="AUR packaging is not part of the release source tarball",
)
def test_gitignore_excludes_makepkg_artifacts() -> None:
    gitignore = _read(REPO_ROOT / ".gitignore")
    for pattern in (
        "packaging/arch/src/",
        "packaging/arch/pkg/",
        "packaging/arch/*.pkg.tar.*",
        "packaging/arch/msi-center-*.tar.gz",
    ):
        assert pattern in gitignore, f".gitignore missing {pattern}"


def test_udev_rule_number_activates_uaccess_before_seat_late(tmp_path: Path) -> None:
    rule_files = sorted(CONTRIB.glob("*-msi-center.rules"))
    assert [path.name for path in rule_files] == ["70-msi-center.rules"]
    match = re.fullmatch(r"(\d+)-msi-center\.rules", rule_files[0].name)
    assert match is not None
    assert int(match.group(1)) < 73
    rule = _read(rule_files[0])
    assert 'TAG+="uaccess"' in rule
    active_lines = [
        line for line in rule.splitlines() if line.strip() and not line.lstrip().startswith("#")
    ]
    assert all("0666" not in line for line in active_lines)

    from msi_test_helpers import write_text

    from msi_center.backends.legacy import scan_legacy_udev_rules

    write_text(
        tmp_path,
        "/etc/udev/rules.d/70-msi-center.rules",
        'KERNEL=="hidraw*", ATTRS{idVendor}=="1462", TAG+="uaccess"\n',
    )
    from msi_center.backends.host import HostSystem

    assert scan_legacy_udev_rules(HostSystem(root=tmp_path)) == ()


def test_arch_ci_uses_valid_package_names_and_nonroot_tests() -> None:
    workflow = _read(REPO_ROOT / ".github" / "workflows" / "ci.yml")
    assert "python-mypy" not in workflow
    arch_job = workflow[workflow.index("arch-packaging:") :]
    assert "useradd -m builder" in arch_job
    assert "su builder" in arch_job
    assert arch_job.index("useradd -m builder") < arch_job.index(
        "offscreen python -m pytest"
    )
    assert "su builder -c 'QT_QPA_PLATFORM=offscreen python -m pytest'" in arch_job
    for package in (
        "python-pytest",
        "python-dbus-fast",
        "python-pyudev",
        "python-pyqt6",
        "python-hidapi",
        "python-build",
        "python-installer",
        "python-setuptools",
        "ruff",
        "mypy",
        "namcap",
        "desktop-file-utils",
    ):
        assert package in arch_job, f"CI missing package {package}"
    assert "pacman -Syu" in arch_job
    assert "desktop-file-validate" in arch_job
    assert "systemd-analyze verify" in arch_job
    assert "namcap packaging/arch/PKGBUILD" in arch_job
    assert "makepkg --printsrcinfo" in arch_job


def test_pyproject_metadata_matches_release_and_desktop_integration() -> None:
    pyproject = tomllib.loads(_read(REPO_ROOT / "pyproject.toml"))
    build_requires = " ".join(pyproject["build-system"]["requires"])
    assert "setuptools>=77" in build_requires
    classifiers = pyproject["project"]["classifiers"]
    assert "Development Status :: 5 - Production/Stable" in classifiers
    assert not any("Pre-Alpha" in item for item in classifiers)
    app_source = _read(REPO_ROOT / "src" / "msi_center" / "clients" / "gui" / "app.py")
    assert 'setDesktopFileName("msi-center")' in app_source

    release = _read(REPO_ROOT / "docs" / "RELEASE.md")
    assert "private vulnerability reporting" in release.lower()
    assert "SQL" not in release
    changelog = _read(REPO_ROOT / "CHANGELOG.md")
    assert "## [Unreleased]" in changelog
    readme = _read(REPO_ROOT / "README.md")
    assert "## Planned modules" not in readme


def test_status_payload_exposes_api_version_for_bug_reports(healthy_root: Path) -> None:

    from msi_trivial_module import RecordingAuthorizer

    from msi_center.backends.host import HostSystem
    from msi_center.core.modules import ModuleRegistry
    from msi_center.core.service import API_VERSION, DaemonService

    service = DaemonService(
        host=HostSystem(root=healthy_root),
        registry=ModuleRegistry([]),
        authorizer=RecordingAuthorizer(),
    )
    status = service.get_status()
    assert status["api_version"] == API_VERSION == "1"
    template = _read(
        REPO_ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report_hardware.md"
    )
    assert "status --json" in template
    assert "api_version" in template
