"""Isolated build environments for anod."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

import e3.log
import e3.os.process
from e3.anod.buildspace import BuildSpace
from e3.env import Env
from e3.fs import mkdir

logger = e3.log.getLogger("sandbox")


if TYPE_CHECKING:
    from typing import Any


class SandBox:
    """Isolated build environment for Anod operations."""

    def __init__(self, root_dir: str | Path) -> None:
        """SandBox constructor."""
        self.root_dir: str = os.path.realpath(root_dir)
        self.build_id: str | None = None
        self.build_date: str | None = None
        self.build_version: str | None = None

        # Required directories for a sandbox
        self.dirs = (
            "meta",
            "bin",
            "tmp",
            str(Path("tmp", "cache")),
            "src",
            "log",
            "vcs",
            "patch",
        )
        self.meta_dir: str = ""
        self.tmp_dir: str = ""
        self.tmp_cache_dir: str = ""
        self.src_dir: str = ""
        self.log_dir: str = ""
        self.vcs_dir: str = ""
        self.patch_dir: str = ""
        self.bin_dir: str = ""
        self.is_alternate_specs_dir = False
        self.__specs_dir = str(Path(self.root_dir, "specs"))

        # Contains the loaded version of user.yaml if present
        self.user_config: dict[str, Any] | None = None

        # For each directory create an attribute containing its path
        for d in self.dirs:
            setattr(
                self,
                (f"{d}_dir").replace(os.path.sep, "_"),
                str(Path(self.root_dir, d)),
            )

        # specs_dir path can be changed by a configuration in user.yaml
        user_yaml = Path(self.root_dir, "user.yaml")
        if user_yaml.exists():
            with user_yaml.open() as f:
                self.user_config = yaml.safe_load(f)

            # Accept both specs_dir and module_dir key (in that order) to
            # get the path to the anod specification files
            specs_dir = (
                self.user_config.get("specs_dir", self.user_config.get("module_dir"))
                if self.user_config is not None
                else None
            )
            if specs_dir is not None:
                self.specs_dir = specs_dir

        self.default_env = {
            "LANG": "C",
            "LC_ALL": "C",
            "LD_LIBRARY_PATH": "",
            "LIBRARY_PATH": "",
            "DYLD_LIBRARY_PATH": "",
            "DYLD_FALLBACK_LIBRARY_PATH": "",
            "PKG_CONFIG_PATH": "",
            "ADA_PROJECT_PATH": "",
            "GPR_PROJECT_PATH": "",
            "CPATH": "",
            "C_INCLUDE_PATH": "",
            "CPLUS_INCLUDE_PATH": "",
            "OBJC_INCLUDE_PATH": "",
            "GPR_RUNTIME_PATH": "",
        }

    def set_default_env(self) -> None:
        """Reset all env variables that can influence the build outcome."""
        for k, v in self.default_env.items():
            logger.debug('export %s="%s"', k, v)
            os.environ[k] = v

    @property
    def specs_dir(self) -> str:
        """Return where to find anod specification files."""
        return self.__specs_dir

    @specs_dir.setter
    def specs_dir(self, d: str) -> None:
        """Set an alternate specs dir.

        :param d: directory where to find anod specification files
        """
        self.__specs_dir = d
        self.is_alternate_specs_dir = True
        logger.debug("using alternate specs dir %s", d)

    def create_dirs(self) -> None:
        """Create all required sandbox directories."""
        for d in self.dirs:
            mkdir(getattr(self, f"{d}_dir".replace(os.path.sep, "_")))

    def get_build_space(self, name: str, platform: str | None = None) -> BuildSpace:
        """Get build space.

        :param name: build space name
        :param platform: platform name (if None use the default platform)

        :return: A BuildSpace object
        """
        if platform is None:
            platform = Env().platform
        return BuildSpace(root_dir=str(Path(self.root_dir, platform, name)))

    def dump_configuration(self) -> None:
        """Save sandbox configuration to sandbox.yaml metadata file.

        Stores the command line used to create the sandbox with absolute paths.
        """
        # Compute command line for call to e3-sandbox create. Ensure that the
        # paths are made absolute (path to sandbox, script).
        cmd_line = [sys.executable, os.path.abspath(__file__)]
        cmd_line += sys.argv[1:]
        sandbox_conf = Path(self.meta_dir, "sandbox.yaml")
        with sandbox_conf.open("w") as f:
            yaml.safe_dump({"cmd_line": cmd_line}, f)

    def get_configuration(self) -> dict:
        """Load sandbox configuration from metadata file.

        :return: configuration dictionary loaded from sandbox.yaml
        """
        sandbox_conf = Path(self.meta_dir, "sandbox.yaml")
        with sandbox_conf.open() as f:
            return yaml.safe_load(f)
