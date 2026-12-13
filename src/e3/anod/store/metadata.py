"""Store metadata Dead Simple Signed Envelope package."""

from __future__ import annotations

import json
import logging
import tempfile

from pathlib import Path

from e3.anod.store.interface import StoreRWInterface, StoreError
from e3.dsse import DSSE
from e3.hash import sha1
from e3.log import getLogger

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from e3.anod.store.component import Component
    from e3.anod.store.file import File, FileDict
    from e3.log import E3LoggerAdapter


logger: E3LoggerAdapter = getLogger("metadata", "e3.anod.store")
net_http_logger: E3LoggerAdapter = getLogger("net.http")


class DSSEMetadata(DSSE):
    """A DSSE implementation with store metadata related methods."""

    # The e3.anod.store.file.FileKind may not be imported here for circular
    # dependencies issue. Define the DSSE metadata file kind as an attachment.
    FILE_LINK_KIND: str = "attachment"

    # When a metadata payload is too big, the payload is updated, and the
    # payload type set to FILE_LINK_TYPE.
    FILE_LINK_TYPE: str = "file-link"

    # The maximum size (in bytes) for a metadata payload. Over this size, a
    # new file is created, and the metadata is replaced by a link to this file.
    PAYLOAD_MAX_SIZE: int = 262144  # 256 kB

    def __init__(
        self, *, name: str, dsse: DSSE, store_element: Component | File
    ) -> None:
        """Initialize this DSSE metadata.

        :param name: The name of the metadata in Store's element metadata.
            This is typically the name of the key when calling for
            `for key in store_element.metadata`.
        :param dsse: The DSSE as it appears in the Store's element metadata.
            This is typically the value associated to *name* in
            `store_element.metadata`.
        :param store_element: The Store element this DSSE metadata is related
            to.
        """
        super().__init__(body=dsse.body, payload_type=dsse.payload_type)
        self.signatures = dsse.signatures
        self.name: str = name
        self.store_element: Component | File = store_element

    def from_store_file_link(self) -> DSSE:
        """Get the DSSE content of a store file link.

        When the `payload_type` of a DSSE is `FILE_LINK_TYPE`, this method
        returns the linked anod file content. For other kind of payload, this
        DSSE is returned.

        :return: The DSSE this DSSE links at, or this DSSE if `payload_type` is
            not `FILE_LINK_TYPE`.
        """
        result_dsse: DSSE = self
        http_log_level: int = net_http_logger.getEffectiveLevel()

        if self.payload_type != self.FILE_LINK_TYPE or not self.store_element.store:
            return result_dsse

        file_data: str = self.body.decode("utf-8")

        try:
            kind, setup, attachment_name, build_date, fid, rid = file_data.split("/")
        except ValueError as err:
            # Convert the ValueError raised when unpacking an unexpected number of
            # fields from `file_data` into a `StoreError`.
            #
            # Note: This case should never occur.
            invalid_file_data = "Invalid file data format"
            raise StoreError(invalid_file_data) from err

        try:
            # Download the file and return its content.
            file_dicts: list[FileDict] = self.store_element.store.get_latest_file_info(  # type: ignore[attr-defined] # noqa: B950
                kind=kind,
                setup=setup,
                name=attachment_name,
                build_date=build_date,
                fid=fid,
                rid=rid,
            )
            if file_dicts:
                store_file_dict: FileDict = file_dicts[0]
                with tempfile.TemporaryDirectory() as tmp_dir:
                    # Even if a tmp_dir has been created, prefer the current
                    # file dir if it exists.
                    dest_dir: Path = (
                        Path(self.store_element.downloaded_as).parent
                        if hasattr(self.store_element, "downloaded_as")
                        and self.store_element.downloaded_as
                        else Path(tmp_dir)
                    )
                    dest_file: Path = Path(dest_dir, store_file_dict["filename"])

                    # No need to display the download INFO messages
                    net_http_logger.setLevel(logging.WARNING)
                    self.store_element.store.download_resource(
                        resource_id=store_file_dict["resource_id"] or "",
                        path=dest_file.as_posix(),
                    )
                    with dest_file.open() as f:
                        result_dsse = DSSE.load_dict(json.load(f))
        except Exception:
            invalid_link_error: str = (
                f"Unable to initialize from Store file at {file_data}"
            )
            logger.exception(invalid_link_error)
        finally:
            net_http_logger.setLevel(level=http_log_level)

        return result_dsse

    def to_store_file_link(self) -> DSSE:
        """Transform this DSSE metadata to a Store file and a link.

        :return: The value to replace current metadata with.
        """
        try:
            assert self.store_element.build_info, "Undefined build information"
            assert isinstance(self.store_element.store, StoreRWInterface), (
                "Store should be a Writable Store"
            )

            attachment_name: str = f"{self.store_element.name}.{self.name}"

            with tempfile.TemporaryDirectory() as tmp_dir:
                # Even if a tmp_dir has been created, prefer the current
                # file dir if it exists.
                dest_dir: Path = (
                    Path(self.store_element.downloaded_as).parent
                    if hasattr(self.store_element, "downloaded_as")
                    and self.store_element.downloaded_as
                    else Path(tmp_dir)
                )
                metadata_path: Path = dest_dir / f"{attachment_name}.json"
                metadata_path.write_text(json.dumps(self.as_dict()))

                resource_id: str = sha1(metadata_path)
                setup: str = self.store_element.build_info.setup
                build_date: str = self.store_element.build_info.build_date

                linked_file_dict: FileDict = {
                    "_id": None,
                    "kind": self.FILE_LINK_KIND,
                    "name": attachment_name,
                    "alias": metadata_path.name,
                    "filename": metadata_path.name,
                    "revision": "",
                    "metadata": {},
                    "build_id": self.store_element.build_id,
                    "resource_id": resource_id,
                    "build": self.store_element.build_info.as_dict(),
                    "internal": True,
                    "downloaded_as": str(metadata_path),
                    "unpack_dir": None,
                }
                file_dict: FileDict = {}

                try:
                    retrieved_file_dicts: list[FileDict] = (
                        self.store_element.store.get_latest_file_info(  # type: ignore[attr-defined]
                            kind=self.FILE_LINK_KIND,
                            setup=setup,
                            name=attachment_name,
                            build_date=build_date,
                            rid=resource_id,
                        )
                    )
                    if retrieved_file_dicts:
                        # This file already exists, no need to upload it to Store.
                        file_dict = retrieved_file_dicts[0]
                except Exception:
                    pass

                if not file_dict:
                    # File is not uploaded yet, do it.
                    file_dict = self.store_element.store.submit_file(linked_file_dict)

                linked_dsse: DSSE = DSSE(
                    body=(
                        f"{self.FILE_LINK_KIND}/{setup}/{attachment_name}/"
                        f"{build_date}/{file_dict['_id']}/{resource_id}"
                    ),
                    payload_type=self.FILE_LINK_TYPE,
                )
        except Exception:
            linked_dsse = self

        return linked_dsse
