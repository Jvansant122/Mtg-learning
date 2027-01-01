# SPDX-License-Identifier: GPL-3.0-or-later
"""Gets Forge and builds the bridge against it.

Forge is downloaded from its own GitHub release, checked against a known checksum and installed
into `.forge/` in this repository. Nothing of Forge is copied into the repository itself, and a
Forge you already have on this computer is left alone.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass
from pathlib import Path

FORGE_VERSION = "2.0.16"
FORGE_URL = (
    "https://github.com/Card-Forge/forge/releases/download/"
    f"forge-{FORGE_VERSION}/forge-installer-{FORGE_VERSION}.jar"
)
FORGE_SHA256 = "8731e0ffee35ea93c6c8dbfabce8a651bdeeb49021da9362e5c1434126d65bd6"
#: The bridge uses Java 17 features, and Forge itself needs 17.
JAVA_RELEASE = "17"

REPOSITORY = Path(__file__).resolve().parents[2]


class SetupError(RuntimeError):
    """Something needed to run Forge is missing."""


@dataclass(frozen=True)
class Install:
    """Where Forge and the compiled bridge live."""

    root: Path

    @classmethod
    def default(cls) -> Install:
        return cls(Path(os.environ.get("MTGL_FORGE_DIR", REPOSITORY / ".forge")))

    @property
    def forge_home(self) -> Path:
        return self.root / f"forge-{FORGE_VERSION}"

    @property
    def forge_jar(self) -> Path:
        return self.forge_home / f"forge-gui-desktop-{FORGE_VERSION}-jar-with-dependencies.jar"

    @property
    def bridge_classes(self) -> Path:
        return self.root / "bridge"

    @property
    def classpath(self) -> str:
        return os.pathsep.join([str(self.bridge_classes), str(self.forge_jar)])

    @property
    def java(self) -> str:
        return java_tool("java")

    def check(self) -> None:
        if not self.forge_jar.exists() or not self.bridge_classes.exists():
            raise SetupError("Forge is not set up yet. Run `mtgl setup` first.")


def java_tool(name: str) -> str:
    home = os.environ.get("JAVA_HOME")
    found = shutil.which(name, path=str(Path(home) / "bin")) if home else None
    found = found or shutil.which(name)
    if found is None:
        raise SetupError(
            f"`{name}` was not found. Install a Java development kit (JDK), version 17 or newer."
        )
    return found


def set_up(install: Install, say=print) -> None:
    javac = java_tool("javac")
    install.root.mkdir(parents=True, exist_ok=True)
    if install.forge_jar.exists():
        say(f"Forge {FORGE_VERSION} is already installed.")
    else:
        installer = install.root / f"forge-installer-{FORGE_VERSION}.jar"
        say(f"Downloading Forge {FORGE_VERSION} (about 310 MB)...")
        download(FORGE_URL, installer, FORGE_SHA256)
        say("Installing Forge...")
        run_installer(install, installer)
        installer.unlink()
    write_profile(install)
    say("Building the bridge...")
    build_bridge(install, javac)
    say("Ready.")


def download(url: str, target: Path, sha256: str) -> None:
    """Downloads to a temporary name, so that a broken download is never mistaken for a good one."""
    partial = target.with_suffix(".part")
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as out:
            while chunk := response.read(1 << 20):
                digest.update(chunk)
                out.write(chunk)
    except OSError as error:
        partial.unlink(missing_ok=True)
        raise SetupError(f"Could not download {url}: {error}") from error
    if digest.hexdigest() != sha256:
        partial.unlink()
        raise SetupError(f"The download from {url} does not match its known checksum.")
    partial.replace(target)


def run_installer(install: Install, installer: Path) -> None:
    options = install.root / "installer.properties"
    write_properties(options, {"INSTALL_PATH": install.forge_home.as_posix()})
    done = subprocess.run(
        [install.java, "-Djava.awt.headless=true", "-jar", str(installer), "-options-auto", str(options)],
        capture_output=True,
        text=True,
    )
    options.unlink()
    if done.returncode != 0 or not install.forge_jar.exists():
        raise SetupError(f"Forge's installer failed:\n{done.stdout}\n{done.stderr}")


def write_profile(install: Install) -> None:
    """Keeps Forge's settings and caches inside our own folder instead of the user's Forge profile."""
    folders = {f"{key}Dir": f"{(install.root / key).as_posix()}/" for key in ("user", "cache")}
    write_properties(install.forge_home / "forge.profile.properties", folders)


def write_properties(path: Path, values: dict[str, str]) -> None:
    """Writes a Java properties file, which only holds plain letters: others become \\uXXXX."""
    text = "".join(f"{key}={value}\n" for key, value in values.items())
    units = text.encode("utf-16-be")
    codes = (int.from_bytes(units[i : i + 2], "big") for i in range(0, len(units), 2))
    path.write_text("".join(chr(c) if c < 128 else f"\\u{c:04x}" for c in codes), encoding="ascii")


def build_bridge(install: Install, javac: str) -> None:
    sources = sorted(str(p) for p in (REPOSITORY / "bridge" / "src").rglob("*.java"))
    if install.bridge_classes.exists():
        shutil.rmtree(install.bridge_classes)
    command = [javac, "--release", JAVA_RELEASE, "-encoding", "UTF-8", "-d", str(install.bridge_classes)]
    done = subprocess.run([*command, "-cp", str(install.forge_jar), *sources], capture_output=True, text=True)
    if done.returncode != 0:
        raise SetupError(f"The bridge did not compile:\n{done.stderr}")
