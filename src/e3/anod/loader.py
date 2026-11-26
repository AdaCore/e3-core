"""Anod specification loader."""

from __future__ import annotations

import inspect
import os
import types
from pathlib import Path
from typing import TYPE_CHECKING

import yaml
from packaging.version import Version

import e3.hash
import e3.log
from e3.anod.error import SandBoxError
from e3.anod.spec import __version__, check_api_version
from e3.fs import ls

logger = e3.log.getLogger("anod.loader")

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType
    from typing import Any

    from e3.anod.spec import Anod


class SpecConfig:
    """Contain specification files configuration.

    :ivar spec_dir: path to the anod specs
    :ivar repositories: dict containing the list of repositories metadata
        (content of config/repositories)
    """

    def __init__(self) -> None:
        """SpecConfig constructor."""
        # Both values are set by AnodSpecRepository init
        self.spec_dir = ""
        self.repositories: dict[str, Any] = {}


class AnodSpecRepository:
    """Anod spec repository.

    :ivar specs: A dictionary of AnodModule objects, indexed by spec name
        (without the spec filename's extension).
    :vartype specs: dict[e3.anod.loader.AnodModule]

    The object represent a set of anod specifications along with their data
    files.
    """

    def __init__(
        self,
        spec_dir: str | Path,
        spec_config: Any = None,  # noqa: ANN401  # plugin-specific configuration
        # Ideally should be spec_config: SpecConfig | None = None,
        # We keep it to Any to avoid mypy issues on other projects
        extra_repositories_config: dict | None = None,
        customize_repo_config: Callable[[str, dict[str, str]], None] | None = None,
    ) -> None:
        """Initialize an AnodSpecRepository.

        :param spec_dir: directory containing the anod specs.
        :param spec_config: dictionary containing the configuration for this
            AnodSpecRepository
        :param extra_repositories_config: first read the configuration from
            <spec_dir>/config/repositories.yaml and update the result with
            extra_repositories_config
        :param customize_repo_config: Optional callback to customize loaded repository
            configurations. It is called on each repository sequentially, excluding
            extra repositories. The callback receives the repository name as its first
            argument and the repository data as its second.
        """
        logger.debug("initialize spec repository (%s)", spec_dir)

        if not Path(spec_dir).is_dir():
            msg = f"spec directory {spec_dir} does not exist"
            raise SandBoxError(msg)
        self.spec_dir = os.fspath(spec_dir)

        # Read the API version file
        version_file = Path(self.spec_dir, "VERSION")
        if version_file.is_file():
            with version_file.open() as f:
                content = f.read().strip()
                if ":" not in content:
                    msg = f"invalid VERSION file in spec dir {self.spec_dir}"
                    raise SandBoxError(msg)
                self.api_version = content.split(":")[1].strip()
            check_api_version(self.api_version)
        else:
            # If no VERSION file is found use the default API VERSION
            self.api_version = __version__

        self.specs = {}
        self.repos: dict[str, dict[str, str]] = {}

        # Look for all spec files and data files
        spec_list = {
            Path(k).stem: {"path": k, "data": []}
            for k in ls(Path(self.spec_dir, "*.anod"), emit_log_record=False)
        }
        logger.debug("found %s specs", len(spec_list))

        # API == 1.4
        if Version(self.api_version) < Version("1.5"):
            yaml_files = ls(Path(self.spec_dir, "*.yaml"), emit_log_record=False)
            data_list = [Path(k).name[:-5] for k in yaml_files]
            logger.debug("found %s yaml files API 1.4 compatible", len(data_list))

            # Match yaml files with associated specifications
            for data in data_list:
                candidate_specs = [
                    spec_file for spec_file in spec_list if data.startswith(spec_file)
                ]
                # We pick the longuest spec name
                candidate_specs.sort(key=len)
                if candidate_specs:
                    spec_list[candidate_specs[-1]]["data"].append(data)  # type: ignore

        # Find yaml files that are API >= 1.5 compatible
        if Version(self.api_version) >= Version("1.5"):
            new_yaml_files = ls(
                Path(self.spec_dir, "*", "*.yaml"), emit_log_record=False
            )
            for yml_f in new_yaml_files:
                associated_spec = Path(yml_f).parent.name

                # Keep only the yaml files associated with an .anod file
                if associated_spec in spec_list:
                    # We're recording the relative path without the extension
                    suffix = Path(yml_f).stem

                    spec_list[associated_spec]["data"].append(  # type: ignore
                        str(Path(associated_spec, suffix))
                    )

        # Create AnodModule objects
        for name, value in spec_list.items():
            self.specs[name] = AnodModule(name, **value)  # type: ignore

        # Load config/repositories.yaml
        repo_file = Path(self.spec_dir, "config", "repositories.yaml")
        if repo_file.is_file():
            with repo_file.open() as fd:
                self.repos = yaml.safe_load(fd)

        # Make sure that all revision are strings and not floats
        for repo_conf in self.repos.values():
            if "revision" in repo_conf:
                repo_conf["revision"] = str(repo_conf["revision"])
        if customize_repo_config:
            for repo_name, repo_data in self.repos.items():
                customize_repo_config(repo_name, repo_data)

        if extra_repositories_config:
            for repo_name, repo_data in extra_repositories_config.items():
                # Make sure that all revision are strings and not floats
                if "revision" in repo_data:
                    repo_data["revision"] = str(repo_data["revision"])

                if repo_name in self.repos:
                    self.repos[repo_name].update(repo_data)
                else:
                    self.repos[repo_name] = repo_data

        if spec_config is None:
            spec_config = SpecConfig()
        spec_config.spec_dir = self.spec_dir
        spec_config.repositories = self.repos

        # Declare spec prolog
        prolog_file = Path(spec_dir, "prolog.py")
        self.prolog_dict = {
            "spec_config": spec_config,
            "__spec_repository": self,
            "spec": self.load,
        }

        if prolog_file.exists():
            with prolog_file.open() as f:
                exec(  # noqa: S102
                    compile(f.read(), prolog_file, "exec"), self.prolog_dict
                )

    def __contains__(self, item: str) -> bool:
        """Check by name if a spec is present in the repository.

        :param item: the spec name to check
        :return: True if present, False otherwise
        """
        return item in self.specs and self.specs[item].module is not None

    def load_all(self, ignore_errors: bool = False) -> None:
        """Load all the specs present in the repository.

        :param ignore_errors: if True don't stop on error.
        """
        for name in self.specs:
            try:
                self.specs[name].load(self)
            except SandBoxError:
                if not ignore_errors:
                    raise

    def load(self, name: str) -> Callable[..., Anod]:
        """Load an anod spec and return the corresponding Anod class.

        :param name: name of the spec to load
        """
        assert name in self.specs, f"spec {name} not found"
        return self.specs[name].load(self)


class AnodModule:
    """Represent a loaded Anod specification module."""

    def __init__(self, name: str, path: str, data: list[str]) -> None:
        """Initialize an AnodModule instance.

        :param name: module name
        :param path: path to the spec
        :param data: list of data files (yaml files) associated with the spec
        """
        self.name = name
        self.data = data
        self.path = path
        self.module: ModuleType | None = None
        self.anod_class: Callable[..., Anod] | None = None
        self.checksum = e3.hash.sha1(self.path)

    @property
    def is_loaded(self) -> bool:
        """Check if a spec is already loaded.

        :return: True if the spec is already loaded, False otherwise
        """
        return self.module is not None

    def load(self, repository: AnodSpecRepository) -> Callable[..., Anod]:
        """Load an anod specification and return the corresponding Anod class.

        :param repository: the anod spec repository of the spec file
        :raise SandBoxError: in case of failure
        """
        if self.is_loaded:
            if TYPE_CHECKING:
                assert self.anod_class is not None
            return self.anod_class

        logger.debug("loading anod spec class: %s", self.name)

        # Create a new module
        mod_name = "anod_" + self.name
        anod_module = types.ModuleType(mod_name)

        try:
            with Path(self.path).open() as fd:
                # Inject the prolog into the new module dict
                anod_module.__dict__.update(repository.prolog_dict)

                # Exec spec code
                code = compile(fd.read(), self.path, "exec")
                exec(code, anod_module.__dict__)  # noqa: S102
        except Exception as e:
            logger.exception("exception occurred")
            logger.exception("cannot load code of %s", self.name)
            raise SandBoxError(
                origin="load", message=f"invalid spec code for {self.name}"
            ) from e

        # At this stage we have loaded completely the module. Now we need to
        # look for a subclass of Anod. Use python inspection features to
        # achieve this.

        for members in inspect.getmembers(anod_module):
            _, value = members
            # Return the first subclass of Anod defined in this module
            if (
                inspect.isclass(value)
                and value.__module__ == mod_name
                and "Anod" in (k.__name__ for k in value.__mro__)
            ):
                # Reject class named "Anod" this is reserved to the base
                # class and can cause some issues when reused
                if value.__name__ == "Anod":
                    msg = f"{self.name}.anod must not use Anod as a class name"
                    raise SandBoxError(msg, "load")

                # This class is a child of Anod so register it.
                # Note that even if we won't use directly the
                # module we need to keep a reference on it in order
                # to avoid garbage collector issues.
                value.spec_checksum = self.checksum

                # Give a name to our Anod class: the basename of the
                # anod spec file (without the .anod extension)
                value.name = self.name
                self.anod_class = value
                self.module = anod_module
                self.anod_class.data_files = self.data  # type: ignore
                self.anod_class.spec_dir = str(Path(self.path).parent)  # type: ignore
                self.anod_class.api_version = repository.api_version  # type: ignore
                return value

        logger.error(f"spec {self.name} does not contains an Anod subclass")
        msg = f"cannot find Anod subclass in {self.path}"
        raise SandBoxError(msg, "load")


def spec(name: str) -> Callable[..., Anod]:
    """Load an Anod spec class.

    Obsolete: keep until all from e3.anod.loader import spec are removed from the
    specs.

    Note that two spec having the same name cannot be loaded in the same
    process as e3 keeps a cache of loaded spec using the spec basename as a
    key.
    :param name: name of the spec to load
    """
    spec_repository: AnodSpecRepository | None = None

    # Implementation note: context=0 means that the no source context is
    # computed for each frame. This improves drastically the performance
    # as it avoids reading the source file for each frame.
    for k in inspect.stack(context=0)[1:]:
        spec_repository = k[0].f_globals.get("__spec_repository")
        if spec_repository is not None:
            break

    assert spec_repository is not None

    if Version(spec_repository.api_version) >= Version("1.6"):
        logger.error("e3.anod.loader.spec is only valid for API VERSION < 1.6")
        msg = "e3.anod.loader.spec is only valid for API VERSION < 1.6"
        raise SandBoxError(msg, "spec")
    return spec_repository.load(name)
