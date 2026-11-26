"""Handling of Store components."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, overload

from dateutil import parser as dateutil_parser
from typing_extensions import Self

import e3.anod.store.buildinfo
import e3.anod.store.file
from e3.anod.store.interface import StoreError, StoreRWInterface
from e3.dsse import DSSE
from e3.log import getLogger

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Literal, TypeVar

    from e3.anod.store.buildinfo import BuildInfo, BuildInfoDict
    from e3.anod.store.file import File, FileDict
    from e3.anod.store.interface import StoreReadInterface
    from e3.archive import RemoveRootDirType

    ComponentType = TypeVar("ComponentType", bound="Component")

    class ComponentAttachmentDict(TypedDict, total=True):
        """Dictionary representation of a component attachment."""

        name: str
        att_file: FileDict

    class ComponentDict(TypedDict, total=False):
        """Dictionary representation of a component."""

        name: str
        specname: str | None
        _id: str | None
        build_id: str
        creation_date: str
        version: str
        is_valid: bool
        is_published: bool
        platform: str
        files: list[FileDict]
        sources: list[FileDict]
        releases: list[str] | None
        readme: FileDict | None
        attachments: dict[str, FileDict] | list[ComponentAttachmentDict] | None
        build: BuildInfoDict
        metadata: dict[str, object]


logger = getLogger("e3.anod.store.component")


class Component:
    """A Store component.

    A component is an entity that regroups binaries, sources and additional
    metadata.

    :ivar str build_id: build id
    :ivar str name: component name
    :ivar str platform: platform
    :ivar str version: version
    :ivar str | None specname: the name of the spec that created the component
    :ivar list[anod.store.file.File] | None files: list of binary files
    :ivar list[anod.store.file.File] | None sources: list of sources
    :ivar anod.store.file.File | None readme: readme file if present
    :ivar list[str] | None releases: list of releases
    :ivar bool is_valid: True if the component is valid
    :ivar bool is_published: True if published
    :ivar str | None component_id: ID of the component if defined
    :ivar datetime.datetime | None creation_date: component creation date
    :ivar BuildInfo | None build_info: build info
    :ivar StoreReadInterface | StoreRWInterface | None | None store: The store
        instance defined for this component
    """

    def __init__(
        self,
        build_id: str,
        name: str,
        platform: str,
        version: str,
        specname: str | None = None,
        files: list[File] | None = None,
        sources: list[File] | None = None,
        readme: File | None = None,
        attachments: dict[str, File] | list[ComponentAttachmentDict] | None = None,
        releases: list[str] | None = None,
        is_valid: bool = True,
        is_published: bool = False,
        component_id: str | None = None,
        creation_date: datetime.datetime | None = None,
        build_info: BuildInfo | None = None,
        store: StoreReadInterface | StoreRWInterface | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        """Initialize a Component.

        :param build_id: the build ID
        :param name: the component name
        :param platform: the platform
        :param version: the version
        :param specname: the name of the spec that created the component
        :param files: list of binary files
        :param sources: list of sources
        :param readme: readme file if present
        :param attachments: attachments as a dict or list
        :param releases: list of releases
        :param is_valid: True if the component is valid
        :param is_published: True if published
        :param component_id: ID of the component if defined
        :param creation_date: component creation date
        :param build_info: build info
        :param store: the store instance defined for this component
        :param metadata: additional metadata dictionary
        """
        self.component_id = component_id
        self.build_id = build_id
        self.name = name
        self.platform = platform
        self.version = version
        self.specname = specname
        self.files = [] if files is None else files
        self.sources = [] if sources is None else sources
        self.readme = readme
        # Using direct access to `attachment` is deprecated.
        # Use the methods
        #   - add_attachment
        #   - get_attachments
        #   - remove_attachment
        #
        # once the attachments are initialized  through the __init__ constructor.
        self.attachments: dict[str, e3.anod.store.file.File]
        if isinstance(attachments, list):
            self.attachments = {
                tmp["name"]: self.file_cls().load(tmp["att_file"])
                for tmp in attachments
            }
        else:
            self.attachments = attachments or {}

        self.releases = releases or []
        self.is_valid = is_valid
        self.is_published = is_published
        self.build_info = build_info

        if creation_date is None:
            now = datetime.datetime.now(datetime.timezone.utc)
            self.creation_date = now.replace(
                microsecond=(now.microsecond // 1000) * 1000
            )
        else:
            assert isinstance(creation_date, datetime.datetime)
            self.creation_date = creation_date

        self.store = store
        self.metadata = metadata or {}

    @classmethod
    def buildinfo_cls(cls) -> type[e3.anod.store.buildinfo.BuildInfo]:
        """Return class to be used to instantiate BuildInfo objects.

        :return: a child class of e3.anod.store.buildinfo.BuildInfo
        """
        return e3.anod.store.buildinfo.BuildInfo

    @classmethod
    def file_cls(cls) -> type[e3.anod.store.file.File]:
        """Return class to be used to instantiate File objects.

        :return: a child class of e3.anod.store.file.File
        """
        return e3.anod.store.file.File

    def set_metadata_statement(self, name: str, data: DSSE) -> None:
        """Set additional metadata statement.

        :param name: Statement name
        :param data: The Dead Simple Signature envelope of the data associated
            with *name*.
        """
        if not isinstance(data, DSSE):
            msg = (  # type: ignore[unreachable]
                f"Metadata statement should be a DSSE envelope. Got {type(data)}"
            )
            raise StoreError(msg)
        self.metadata[name] = data.as_dict()

    def get_metadata_statement(self, name: str) -> DSSE | None:
        """Get metadata statement.

        :param name: statement name
        :return: a DSSE envelope
        """
        result_data = self.metadata.get(name)
        if result_data is None:
            return None

        if not isinstance(result_data, dict):
            try:
                result_data = json.loads(result_data)  # type: ignore[arg-type]
            except Exception:
                logger.exception("failed to load metadata")
                raise
            if not isinstance(result_data, dict):
                msg = "Corrupted metadata: Cannot convert metadata into dictionary"
                raise TypeError(msg)

        return DSSE.load_dict(result_data)

    def add_attachment(
        self, key: str, file: File, overwrite_existing: bool = False
    ) -> str | None:
        """Add a file in this component's attachments.

        Add given *file* to this component's attachments. A key made of
        *key*,*file.filename* is returned if the file was actually attached.

        If ``key,file.filename`` is already in the list of attachments, and
        *overwrite_existing* is **False**, **None** is returned.

        :param key: The key defining the type of attachment. For instance,
            ``"acats"``. A coma and the *file*'s ``filename`` is appended to
            this key to populate the attachment's dictionary.
        :param file: The file to be appended to this component's attachments.
        :param  overwrite_existing: If *True*, the given *file* is added to this
            component's attachments, even if a file with the same *key* and
            *file.filename* is already attached.

        :return: The key of the attached file, or **None** if the file could
            not be attached.
        """
        file_key: str = f"{key},{file.filename}"
        # Add this file to a dict.
        if file_key not in self.attachments or overwrite_existing:
            self.attachments[file_key] = file
        else:
            # File is not added because the attachment is already there,
            # and the `overwrite_existing` parameter is set to False.
            return None

        return file_key

    def get_attachments(self, key: str | None = None) -> dict[str, File]:
        """Get the list of attachments matching *key*.

        If an attachment key starts with ``<key>,``, it is added to the returned
        list.

        If *key* is set to **None**, all elements are returned.

        :param key: The attachment key to match. If set to **None**, all
            attachments are returned.

        :return: A list of dictionaries. Each dictionary is simply made of
            the matching key and the attached file.
        """
        file_key: str = key if key is not None else ""
        # Attachments parsing depends on the attachments type.
        attachments: dict[str, File] = {
            att_key: att_file
            for att_key, att_file in self.attachments.items()
            if not file_key or att_key.startswith(file_key)
        }
        return attachments

    @classmethod
    def metadata_path(cls, dest_dir: str | Path, name: str) -> str:
        """Return path to file containing component metadata.

        :param dest_dir: directory in which the metadata file can be found
        :param name: file basename
        :return: a path to the metadata file
        """
        return str(Path(dest_dir, name + "_component.json"))

    def remove_attachment(self, key: str | None = None) -> bool:
        """Remove an attachment by key.

        To remove all `"spdx"` attachments (for instance), use
        `component.remove_attachment("spdx")`.

        :param key: The attachment key to match. If **None**, all attachments
            are removed.

        :return: **True** if an attachment is actually removed, **False** if
            no attachment matching *key* could be removed.
        """
        removed: bool = False
        if key is None:
            if self.attachments:
                removed = True
            self.attachments.clear()
        else:
            # Use a copy of the keys (hence the use of list()) to avoid
            # iterating on a changing dict.
            for attachment_key in list(self.attachments):
                if attachment_key.startswith(key):
                    del self.attachments[attachment_key]
                    removed = True
        return removed

    def save_to_meta_file(self, dest_dir: str | Path, name: str | None = None) -> None:
        """Dump as json file component information.

        :param dest_dir: directory in which the metadata file should
            be saved
        :param name: file basename
        """
        as_name: str = name or self.name
        with Path(self.metadata_path(dest_dir, as_name)).open("w") as fd:
            fd.write(json.dumps(self.as_dict(), indent=2))

    def submit_attachment(self, key: str, file: File) -> ComponentDict:
        """Submit an attachment to a store component.

        Add an attachment to an existing component, upload the file to Store,
        and update the list of attachments for that component.

        :param key: The type of attachment (`"spdx"` for instance).
        :param file: The file to be uploaded and attached to this component.

        :return: The updated component.

        :raise e3.anod.store.interface.StoreError: If the current store is not a
            writable instance
        :raise e3.anod.store.interface.StoreError: If submitting *file* did not
            return a valid ID
        :raise FileNotFoundError: If *file* has no valid `download_as` field
            (meaning the file does not exist on the file system)
        :raise ValueError: If this component is invalid (no valid ID)
        :raise ValueError: If *file* has no resource ID
        :raise ValueError: If the file could not be added to the attachments
        """
        if not self.component_id:
            msg = f"Invalid component {self.name!r} (no ID)"
            raise ValueError(msg)
        if not file.resource_id:
            msg = f"Missing resource id for {file.name!r}"
            raise ValueError(msg)
        if not file.downloaded_as:
            msg = f"Invalid file {file.name!r}"
            raise FileNotFoundError(msg)

        if not isinstance(self.store, StoreRWInterface):
            msg = "Not a writable store instance"
            raise StoreError(msg)

        att_key: str | None = self.add_attachment(
            key=key, file=file, overwrite_existing=True
        )

        # As overwrite_existing is True, this may not happen.
        if att_key is None:
            msg = f"Could not add {file.name!r} to attachments"
            raise ValueError(msg)

        # Upload file to store.
        submitted_file: FileDict = self.store.submit_file(file.as_dict())

        if not submitted_file["_id"]:
            msg = f"Invalid submitted file ID for {file.name!r}"
            raise StoreError(msg)

        self.store.add_component_attachment(
            component_id=self.component_id, file_id=submitted_file["_id"], name=att_key
        )

        return self.as_dict()

    @overload
    @classmethod
    def load_from_meta_file(
        cls: type[ComponentType],
        dest_dir: str | Path,
        name: str,
        store: StoreReadInterface | None = None,
        ignore_errors: Literal[False] = False,
    ) -> ComponentType: ...

    @overload
    @classmethod
    def load_from_meta_file(
        cls: type[ComponentType],
        dest_dir: str | Path,
        name: str,
        store: StoreReadInterface | None = None,
        ignore_errors: Literal[True] = True,
    ) -> ComponentType | None: ...

    @classmethod
    def load_from_meta_file(
        cls,
        dest_dir: str | Path,
        name: str,
        store: StoreReadInterface | None = None,
        ignore_errors: bool = False,
    ) -> Self | None:
        """Load components from a metadata file.

        :param dest_dir: directory in which the metadata is located
        :param name: file basename
        :param store: a store instance to bind to the returned object
        :param ignore_errors: if True, in case of errors return None.
            Otherwise, StoreError is raised.
        :return: a component instance
        """
        meta_path = cls.metadata_path(dest_dir=dest_dir, name=name)
        if not Path(meta_path).is_file():
            if ignore_errors:
                return None
            msg = f"non existing metafile {meta_path}"
            raise StoreError(msg)
        try:
            with Path(meta_path).open("r") as fd:
                data = json.load(fd)
            return cls.load(data=data, store=store)
        except Exception as e:
            if ignore_errors:
                return None
            logger.exception(f"error while loading component metadata file {meta_path}")
            msg = f"error while loading component metadata file {meta_path} ({e})"
            raise StoreError(msg) from None

    def as_dict(self) -> ComponentDict:
        """Return a dictionary representation of self.

        Feeding to this class' "load" method the value returned by
        this method creates a new Component value that is equal to self.

        :return: The dictionary representation of self.
        :rtype: dict
        """
        result: ComponentDict = {
            "name": self.name,
            "specname": self.specname,
            "_id": self.component_id,
            "build_id": self.build_id,
            "creation_date": self.creation_date.isoformat(timespec="milliseconds"),
            "version": self.version,
            "is_valid": self.is_valid,
            "is_published": self.is_published,
            "platform": self.platform,
            "files": [f.as_dict() for f in self.files],
            "sources": [f.as_dict() for f in self.sources],
            "releases": self.releases,
            "readme": self.readme.as_dict() if self.readme else None,
            "attachments": (
                {name: f.as_dict() for name, f in self.attachments.items()}
                if self.attachments
                else None
            ),
            "metadata": self.metadata,
        }

        if self.build_info is not None:
            result["build"] = self.build_info.as_dict()

        return result

    @classmethod
    def load(
        cls,
        data: ComponentDict,
        store: StoreReadInterface | StoreRWInterface | None = None,
    ) -> Self:
        """Create a Component from the result of a Store request.

        :param data: The dictionary returned by Store.
        :param store: a Store instance
        """
        readme = None
        if data["readme"]:
            readme = cls.file_cls().load(data["readme"], store=store)

        attachments = None
        if data["attachments"]:
            if isinstance(data["attachments"], list):
                attachments = {
                    d["name"]: cls.file_cls().load(d["att_file"], store=store)
                    for d in data["attachments"]
                }
            else:
                attachments = {
                    name: cls.file_cls().load(att, store=store)
                    for name, att in data["attachments"].items()
                }

        build_info = None
        if "build" in data:
            build_info = cls.buildinfo_cls().load(data["build"])

        return cls(
            component_id=str(data["_id"]) if data["_id"] is not None else data["_id"],
            build_id=str(data["build_id"]),
            name=str(data["name"]),
            platform=str(data["platform"]),
            files=[cls.file_cls().load(f, store=store) for f in data["files"]],
            sources=[cls.file_cls().load(f, store=store) for f in data["sources"]],
            releases=data["releases"],
            creation_date=dateutil_parser.parse(data["creation_date"]),
            attachments=attachments,
            version=str(data["version"]),
            specname=data.get("specname"),
            is_valid=bool(data["is_valid"]),
            readme=readme,
            is_published=bool(data["is_published"]),
            build_info=build_info,
            store=store,
            metadata=data.get("metadata"),
        )

    @classmethod
    def latest(
        cls,
        store: StoreReadInterface | StoreRWInterface,
        setup: str,
        date: str | None = None,
        platform: str = "all",
        component: str = "all",
        specname: str | None = None,
        build_id: str = "all",
    ) -> list[Self]:
        """Get a list of latest components.

        :param store: a store instance
        :param setup: setup name
        :param date: a build date. If not None then this means that only
            components from a given build date are considered.
        :param platform: a platform name. If set to ```all``` then latest
            component for each platform is returned.
        :param component: a component name. If set to ```all``` then latest
            component for each component name is returned.
        :param specname: the name of the spec that produced the component. If not None
            then this means that only components generated from the given specname are
            considered.
        :param build_id: the build id to use or "all".
        :return: a list of Components
        """
        comps = store.latest_components(
            setup=setup,
            date=date,
            platform=platform,
            component=component,
            specname=specname,
            build_id=build_id,
        )
        return [cls.load(data=comp, store=store) for comp in comps]

    def download(
        self,
        dest_dir: str | Path | None,
        as_name: str | None = None,
        unpack_dir: str | Path | None = None,
        save_metadata: bool = True,
        remove_root_dir: RemoveRootDirType = True,
        unpack_cmd: Callable[..., None] | None = None,
        delete: bool = True,
        ignore: list[str] | None = None,
        tmp_dir_root: str | Path | None = None,
    ) -> bool | None:
        """Download the binary file associated with a component.

        :param dest_dir: directory in which the archive is kept. If None then
            the archive will be downloaded in a temporary location and deleted
            before the function returns. Having both unpack_dir and dest_dir
            set to None will result in a dummy operation.
        :param as_name: if set to None then the resulting filename is the binary
            'name' + an extension. If not None as_name is used instead. The
            extension used is the extension of the filename attribute. If the
            name attribute or as_name already have the same extension as
            filename then the extension won't be repeated twice.
        :param unpack_dir: if not None a call to unpack_archive is done with
            destination set to unpack_dir.
        :param save_metadata: if True save a metadata file along with the
            downloaded file. Note that the option has no effect if dest_dir is
            set to None
        :param remove_root_dir: see e3.archive.unpack_archive. Relevant only if
            unpack_dir is not None. Default is True
        :param unpack_cmd: see e3.archive.unpack_archive. Relevant only if
            unpack_dir is not None. Default is None
        :param delete: see e3.archive.unpack_archive. Relevant only if
            unpack_dir is not None. Default is True
        :param ignore: see e3.archive.unpack_archive. Relevant only if
            unpack_dir is not None. Default is None
        :param tmp_dir_root: see e3.archive.unpack_archive. Relevant only when
            remove_root_dir is True.

        :return: None if there are no binary associated, True if the file has
            been downloaded, or False if the file was already downloaded
        """
        if len(self.files) == 0:
            return None
        if len(self.files) != 1:
            # If we have several files but only one is not marked internal then
            # consider that file. Otherwise, raise an error
            external_files = [f for f in self.files if not f.internal]
            if len(external_files) == 1:
                binary = external_files[0]
            else:
                msg = "cannot download: multiple external files found"
                raise StoreError(msg)
        else:
            binary = self.files[0]

        return binary.download(
            dest_dir=dest_dir,
            as_name=as_name,
            unpack_dir=unpack_dir,
            save_metadata=save_metadata,
            remove_root_dir=remove_root_dir,
            unpack_cmd=unpack_cmd,
            delete=delete,
            ignore=ignore,
            tmp_dir_root=tmp_dir_root,
        )

    def push(self) -> Self:
        """Push the component to store, using self.store to do so.

        This operation requires self.store to be a StoreRWInterface; otherwise,
        this method will crash.

        :raise AttributeError: If self.store is not a StoreRWInterface interface.
        :return: A newly created Component instance of the final component. The current
            instance is also updated accordingly.
        """
        assert isinstance(self.store, StoreRWInterface), "push need a RW Store"
        result = self.load(
            data=self.store.submit_component(self.as_dict()),
            store=self.store,
        )
        self.__update(result)
        return result

    def __update(self, component: Component) -> None:
        """Update this component data.

        This method is used to update the value of the current component from another.

        This is especially used after a component is pushed to our store to update this
        component with the uploaded one, because after pushing a component,
        some internal values may change (for example, a component_id will be
        generated).

        :param component: The component object used to update the current one.
        """
        self.component_id = component.component_id
        self.build_id = component.build_id
        self.name = component.name
        self.platform = component.platform
        self.version = component.version
        self.specname = component.specname
        self.files = component.files
        self.sources = component.sources
        self.readme = component.readme
        self.attachments = component.attachments
        self.releases = component.releases
        self.is_valid = component.is_valid
        self.is_published = component.is_published
        self.build_info = component.build_info
        self.creation_date = component.creation_date
        self.metadata = component.metadata

    def __eq__(self, other: object) -> bool:
        """Compare two component object.

        :param other: the other object to compare with the current one.
        :return: False if other is not a component or if other is different to the
            current component.
        """
        if not isinstance(other, self.__class__):
            return False
        for attr_name, attr_val in list(self.__dict__.items()):
            if attr_name == "store":
                # The store attribute does not affect the equality when comparing two
                # components.
                continue
            val = getattr(other, attr_name)
            if val != attr_val:
                logger.debug(
                    f"Component attribute {attr_name!r} differ: "
                    f"other.{attr_name} = {val!r}, self.{attr_name} = {attr_val!r}"
                )
                return False
        return True

    __hash__ = None  # type: ignore[assignment]

    def __ne__(self, other: object) -> bool:
        """Inverse of self.__eq__.

        :param other: the object to compare with
        :return: True if not self.__eq__(other).
        """
        return not self.__eq__(other)
