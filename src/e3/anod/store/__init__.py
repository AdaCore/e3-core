"""Anod store integration."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import time
from collections.abc import Sequence
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from packaging.version import Version
from typing_extensions import Self

from e3.anod.store.interface import (
    LocalStoreInterface,
    StoreError,
    StoreReadInterface,
    StoreRWInterface,
    StoreWriteInterface,
)
from e3.event import unique_id
from e3.fs import cp
from e3.log import getLogger

if TYPE_CHECKING:
    from typing import Any, Literal

    from e3.anod.store.buildinfo import BuildInfoDict
    from e3.anod.store.component import ComponentAttachmentDict, ComponentDict
    from e3.anod.store.file import FileDict, ResourceDict
    from e3.anod.store.interface import BuildDataDict


logger = getLogger("anod.store")

# Length of YYYYMMDD date format
DATE_FORMAT_LENGTH = 8


class _Store:
    if TYPE_CHECKING:
        DB_IDType = str | int
        DB_BoolType = bool | int
        DB_OptionalStrType = str | None
        DB_OptionalIDType = DB_IDType | None

        # BuildInfo Types

        BuildInfoField = Literal[
            "id",
            "build_id",
            "build_date",
            "setup",
            "creation_date",
            "build_version",
            "isready",
        ]

        BuildInfoTuple = tuple[
            int,  # id
            DB_IDType,  # build_id
            str,  # build_date
            str,  # setup
            str,  # creation_date
            str,  # build_version
            DB_BoolType,  # isready
        ]

        # Resource Types

        ResourceField = Literal[
            "id",
            "resource_id",
            "path",
            "size",
            "creation_date",
        ]
        ResourceTuple = tuple[
            DB_IDType,  # id
            str,  # resource_id
            str,  # path
            int,  # size
            str,  # creation_date
        ]

        # File Types

        FileField = Literal[
            "id",
            "file_id",
            "name",
            "alias",
            "filename",
            "build_id",
            "kind",
            "resource_id",
            "revision",
            "metadata",
            "creation_date",
        ]
        FileTuple = tuple[
            int,  # id
            DB_IDType,  # file_id
            str,  # name
            str,  # alias
            str,  # filename
            DB_IDType,  # build_id
            str,  # kind
            str,  # resource_id
            str,  # revision
            str,  # metadata
            str,  # creation_date
        ]

        # Component Files Types

        ComponentFileField = Literal[
            "id",
            "kind",
            "file_id",
            "component_id",
            "internal",
            "attachment_name",
        ]
        ComponentFileTuple = tuple[
            DB_IDType,  # id
            str,  # kind
            str,  # file_id
            str,  # component_id
            DB_BoolType,  # internal
            DB_OptionalStrType,  # attachment_name
        ]

        # Component Releases Types

        ComponentReleaseField = Literal[
            "id",
            "name",
            "component_id",
        ]
        ComponentReleaseTuple = tuple[
            DB_IDType,  # id
            str,  # name
            DB_IDType,  # file_id
        ]

        # Component Types

        ComponentField = Literal[
            "id",
            "component_id",
            "name",
            "platform",
            "version",
            "specname",
            "build_id",
            "creation_date",
            "is_valid",
            "is_published",
            "readme_id",
            "metadata",
        ]
        ComponentTuple = tuple[
            int,  # id
            DB_IDType,  # component_id
            str,  # name
            str,  # platform
            str,  # version
            DB_OptionalStrType,  # specname
            DB_IDType,  # build_id
            str,  # creation_date
            DB_BoolType,  # is_valid
            DB_BoolType,  # is_published
            DB_OptionalIDType,  # readme_id
            str,  # metadata
        ]

        AnyField = (
            BuildInfoField
            | ResourceField
            | FileField
            | ComponentFileField
            | ComponentReleaseField
            | ComponentField
        )

        AnyFieldSequence = (
            Sequence[BuildInfoField]
            | Sequence[ResourceField]
            | Sequence[FileField]
            | Sequence[ComponentFileField]
            | Sequence[ComponentReleaseField]
            | Sequence[ComponentField]
        )

        AnyTuple = (
            BuildInfoTuple
            | ResourceTuple
            | FileTuple
            | ComponentFileTuple
            | ComponentReleaseTuple
            | ComponentTuple
        )

        AnyTupleList = (
            list[BuildInfoTuple]
            | list[ResourceTuple]
            | list[FileTuple]
            | list[ComponentFileTuple]
            | list[ComponentReleaseTuple]
            | list[ComponentTuple]
        )

    class TableName(str, Enum):
        buildinfos = "buildinfos"
        resources = "resources"
        files = "files"
        component_files = "component_files"
        component_releases = "component_releases"
        components = "components"

        # !!! We must replace the default TableName.__str__ Otherwise, we are losing the
        # automatic casting ability, forcing us to use the `value` property.
        #
        # Note: Using the `value` property will ask us to rework the typing of this
        # file.
        __str__ = str.__str__

    def __init__(self, db: os.PathLike[str] | str | None = None) -> None:
        """Initialize the Store class.

        This will create the database and its tables (if needed).

        :param db: A path to the database. If None, a new database is created with the
            name `.store.db`.
        """
        self.db_path = os.fspath(db or ".store.db")
        self.connection = sqlite3.connect(self.db_path)
        self._closed = False
        self.cursor = self.connection.cursor()
        self.cursor.execute(
            f"CREATE TABLE IF NOT EXISTS {_Store.TableName.buildinfos}("
            "    id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "    build_id TEXT NOT NULL UNIQUE,"
            "    build_date TEXT NOT NULL,"
            "    setup TEXT NOT NULL,"
            "    creation_date TEXT NOT NULL,"
            "    build_version TEXT NOT NULL,"
            "    isready INTEGER NOT NULL DEFAULT 0 CHECK(isready in (0, 1))"
            ")"
        )
        self.cursor.execute(
            f"CREATE TABLE IF NOT EXISTS {_Store.TableName.resources}("
            "    id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "    resource_id TEXT NOT NULL UNIQUE,"
            "    path TEXT NOT NULL,"
            "    size INTEGER NOT NULL,"
            "    creation_date TEXT NOT NULL"
            ")"
        )
        self.cursor.execute(
            f"CREATE TABLE IF NOT EXISTS {_Store.TableName.files}("
            "    id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "    file_id TEXT NOT NULL UNIQUE,"
            "    name TEXT NOT NULL,"
            "    alias TEXT NOT NULL,"
            "    filename TEXT NOT NULL,"
            "    build_id INTEGER NOT NULL,"
            "    kind TEXT NOT NULL,"
            "    resource_id TEXT NOT NULL,"
            "    revision TEXT NOT NULL,"
            "    metadata TEXT NOT NULL,"
            "    creation_date TEXT NOT NULL"
            ")"
        )
        self.cursor.execute(
            f"CREATE TABLE IF NOT EXISTS {_Store.TableName.component_files}("
            "   id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "   kind TEXT NOT NULL,"
            "   file_id TEXT NOT NULL,"
            "   component_id TEXT NOT NULL,"
            "   internal INTEGER NOT NULL DEFAULT 1 CHECK(internal IN (0, 1)),"
            "   attachment_name TEXT,"
            "   CHECK("
            "       (attachment_name IS NOT NULL AND kind='attachment') "
            "       OR kind IN ('file', 'source')"
            "   )"
            ")"
        )
        self.cursor.execute(
            f"CREATE TABLE IF NOT EXISTS {_Store.TableName.component_releases}("
            "   id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "   name TEXT NOT NULL,"
            "   component_id TEXT NOT NULL"
            ")"
        )
        self.cursor.execute(
            f"CREATE TABLE IF NOT EXISTS {_Store.TableName.components}("
            "    id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "    component_id TEXT NOT NULL UNIQUE,"
            "    name TEXT NOT NULL,"
            "    platform TEXT NOT NULL,"
            "    version TEXT NOT NULL,"
            "    specname TEXT,"  # Can be Null
            "    build_id TEXT NOT NULL,"
            "    creation_date TEXT NOT NULL,"
            "    is_valid INTEGER NOT NULL DEFAULT 1 CHECK(is_valid in (0, 1)),"
            "    is_published INTEGER NOT NULL DEFAULT 0 CHECK(is_published in (0, 1)),"
            # Component has at least one file
            "   readme_id TEXT,"
            "   metadata TEXT NOT NULL"
            ")"
        )
        self.connection.commit()

    def __del__(self) -> None:
        self.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        *args: object,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close commit all changes and close the database connection."""
        if not self._closed:
            self.connection.commit()
            self.cursor.close()
            self.connection.close()
            self._closed = True

    def _select(
        self,
        table: _Store.TableName,
        dynamic_where_rules: _Store.AnyFieldSequence,
        dynamic_where_values: Sequence[int | str | None],
        *,
        static_where_rules: Sequence[str] = (),
        order_by: str = "id DESC",
        use_or_filter: bool = False,
    ) -> _Store.AnyTupleList:
        """SELECT sql wrapper.

        This method is used for two purpose:
            - Factorize some code.
            - Allow static checking on table name.

        :param table: The SQL table to read.
        :param dynamic_where_rules: A str sequence to filter the returning value.
            This sequence can contain '?' which will be replaced accordingly with
            data in where_values. This sequence cannot be empty.
        :param dynamic_where_values: A sequence of values that will replace any '?'
            found in dynamic_where_rules. Can be empty if dynamic_where_rules doesn't
            contain any '?'.
        :param static_where_rules: Others where rules, but without any '?' into.
        :param order_by: A field name to determine the select order.
        :param use_or_filter: If multiple where_rules are provide and if this parameter
            is true, use 'OR' to join all rules together, otherwise 'AND' is used.
        :return: A list of tuple.
        """
        where_rules = [f"{tmp}=?" for tmp in dynamic_where_rules]
        where_rules.extend(static_where_rules)

        join_filter = " OR " if use_or_filter else " AND "
        where_clause = join_filter.join(where_rules)

        sql = f"SELECT * FROM {table} "  # noqa: S608
        if where_clause:
            sql = f"{sql}WHERE {where_clause} "
        sql = f"{sql}ORDER BY {order_by}"

        return self.cursor.execute(sql, dynamic_where_values).fetchall()

    def _select_one(
        self,
        table: _Store.TableName,
        rid: _Store.DB_IDType,
        *,
        field_name: _Store.AnyField = "id",
    ) -> _Store.AnyTuple:
        """SELECT sql wrapper that return only one element.

        This wrapper search for an element with a specific ID on the database.

        :param table: The SQL table to read.
        :param rid: The id to use.
        :param field_name: The 'id' field name in the database.
        :return: A tuple of element.
        :raise anod.store.interface.StoreError: if no or more than one element
            found.
        """
        res = self._select(
            table,
            [field_name],  # type: ignore[arg-type, list-item]
            [rid],
        )
        if not res:
            msg = f"No element with {field_name}={rid} found"
            raise StoreError(msg)
        if len(res) != 1:
            msg = f"Database corrupted: multiple element with {field_name}={rid} found"
            raise StoreError(  # defensive code
                msg
            )
        return res[0]

    @classmethod
    def _tuple_to_buildinfo(cls, req_tuple: _Store.BuildInfoTuple) -> BuildInfoDict:
        """Convert a tuple to a BuildInfoDict.

        :param req_tuple: The result of a database request that should be converted into
            a BuildInfoDict.
        :return: The `dict` representation of a `BuildInfo` object.
        """
        _, bid, bdate, setup, creation_date, bversion, isready = req_tuple
        return {
            "_id": str(bid),
            "setup": setup,
            "isready": bool(isready),
            "build_date": bdate,
            "creation_date": creation_date,
            "build_version": bversion,
        }

    @classmethod
    def _tuple_to_resource(cls, req_tuple: _Store.ResourceTuple) -> ResourceDict:
        """Convert a tuple to a ResourceDict.

        :param req_tuple: The result of a database request that should be converted into
            a ResourceDict.
        :return: The `dict` representation of a resource.
        """
        _, resource_id, path, size, creation_date = req_tuple
        return {
            "id": resource_id,
            "path": path,
            "size": size,
            "creation_date": creation_date,
        }

    def _tuple_to_file(
        self,
        req_tuple: _Store.FileTuple,
        *,
        resource: ResourceDict | None = None,
        buildinfo: BuildInfoDict | None = None,
        internal: bool | None = None,
    ) -> FileDict:
        """Convert a tuple to a FileDict.

        This method takes optional arguments. These arguments are others pre-calculated
        dict. The goal is to avoid making unnecessary request to the database.

        :param req_tuple: The result of a database request that should be converted into
            a FileDict.
        :param resource: The resource dict linked to this file. If None, this dict is
            retrieved from the database.
        :param buildinfo: The buildinfo dict linked to this file. If None, this dict is
            retrieved from the database.
        :param internal: None if unknown, True if the file is intern to a component,
            False otherwise.
        :return: The `dict` representation of a `File` object.
        """
        (
            _,
            fid,
            name,
            alias,
            filename,
            build_id,
            kind,
            resource_id,
            revision,
            metadata,
            _creation_date,
        ) = req_tuple

        # Check that the buildinfo passed is the right one. This is because, when
        # submitting a component, the component buildinfo will be passed to this method.
        #
        # We assume that the component buildinfo will be, most of the time, the same
        # of the associated file buildinfo, allowing us to avoid some call to the
        # database.
        if not buildinfo or buildinfo["_id"] != build_id:
            buildinfo = self._tuple_to_buildinfo(
                self._select_one(  # type: ignore[arg-type]
                    _Store.TableName.buildinfos, build_id, field_name="build_id"
                )
            )

        if not resource or resource["id"] != resource_id:
            resource = self._tuple_to_resource(
                self._select_one(  # type: ignore[arg-type]
                    _Store.TableName.resources, resource_id, field_name="resource_id"
                )
            )

        if internal is None:
            internal = kind != "binary"

        raw_resource_path = resource["path"]
        resource_path = Path(raw_resource_path).resolve()

        return {
            "_id": str(fid),
            "kind": kind,
            "name": name,
            "alias": alias,
            "filename": filename,
            "revision": revision,
            "metadata": json.loads(metadata) if metadata else {},
            "build_id": str(build_id),
            "resource_id": resource_id,
            "build": buildinfo,
            "resource": resource,
            "internal": bool(internal),
            "unpack_dir": (
                str(resource_path)
                # Path("") is equivalent to Path("."). During a file insertion, if
                # `resource_path` is not provided, an empty string is stored to the
                # database. So we have to takes into account `resource_path.is_dir()`
                # only if raw_`resource_path` is not empty because `Path(".").is_dir()`
                # is always true.
                if raw_resource_path and resource_path.is_dir()
                else None
            ),
            # No false positive in that case: if `raw_resource_path` is empty,
            # `resource_path.is_file()` is always false.
            "downloaded_as": str(resource_path) if resource_path.is_file() else None,
        }

    def _tuple_list_to_buildinfo_list(
        self, req_tuples: list[_Store.BuildInfoTuple]
    ) -> list[BuildInfoDict]:
        """Convert a list of tuples into a list of BuildInfoDict.

        :param req_tuples: The list of results of a database request that should be
            converted into a list of BuildInfoDict.
        :return: A list of BuildinfoDict.
        """
        return [self._tuple_to_buildinfo(reqt) for reqt in req_tuples]

    def _tuple_list_to_file_list(
        self,
        req_tuples: list[_Store.FileTuple],
        *,
        buildinfo: BuildInfoDict | None = None,
    ) -> list[FileDict]:
        """Convert a list of tuples into a list of FileDict.

        This method takes optional arguments. These arguments are others
        pre-calculated dict. The goal is to avoid making unnecessary request to the
        database.

        :param req_tuples: The list of results of a database request that should be
            converted into a list of FileDict.
        :param buildinfo: The buildinfo dict linked to these files. If None, this dict
            is retrieved from the database.
        :return: A list of FileDict.
        """
        return [self._tuple_to_file(reqt, buildinfo=buildinfo) for reqt in req_tuples]

    def _select_inner_join(
        self,
        table: _Store.TableName,
        fields: list[tuple[_Store.TableName, _Store.AnyField | Literal["*"]]],
        inner_join: _Store.TableName,
        on: tuple[
            tuple[_Store.TableName, _Store.AnyField],
            tuple[_Store.TableName, _Store.AnyField],
        ],
        dynamic_where_rules: Sequence[tuple[_Store.TableName, _Store.AnyField]],
        dynamic_where_values: Sequence[int | str],
        *,
        static_where_rules: Sequence[str] = (),
        order_by: tuple[_Store.TableName, str] | None = None,
        use_or_filter: bool = False,
    ) -> list[tuple[str | int | None, ...]]:
        """Run a SELECT JOIN request on the database.

        For example, the following call:

        .. code-block:: python

            self._select_inner_join(
                _Store.TableName.files,
                [(_Store.TableName.files, "*")],
                _Store.TableName.component_files,
                (
                    (_Store.TableName.files, "file_id"),
                    (_Store.TableName.component_files, "file_id"),
                ),
                [
                    (_Store.TableName.component_files, "component_id"),
                    (_Store.TableName.component_files, "kind"),
                ],
                [component_id, kind],
            )

        Result into the following SQL request:

        .. code-block:: sql

            SELECT files.* FROM files
                INNER JOIN component_files ON files.file_id=component_files.file_id
                WHERE component_files.component_id=? AND component_files.kind=?

        .. note::
            In the previous query, the `?` will be replaced by, in order of encounter,
            <component_id> and <kind>.


        :param table: The database table name.
        :param fields: The list of tuples representing the database fields to retrieve.
            The tuple should first contain the table name of this field, and next the
            field itself.
        :param inner_join: The table name to inner join.
        :param on: The inner join on condition as a tuple of two tuple.
            This condition is restricted to only one "equal" condition and tuples
            inside it have the same format that the fields parameters. Logically, table
            names in this field should be unique.
        :param dynamic_where_rules: See _select.where_rules. The only difference is that
            here, we want a tuple sequence to be able to specify which table the field
            comes from.
        :param dynamic_where_values: See _select.where_values.
        :param static_where_rules: See _select.static_where_rules.
        :param order_by: A tuple of two element. The first element is one of the "INNER
            JOIN" tables and the second the fields to use. For example, if an "INNER
            JOIN" request between buildinfo and files is used, to sort the output
            depending on the buildinfo creation_date field, the value for this param
            should be ("buildinfos", "creation_date").
        :param use_or_filter: See _select.use_or_filter.
        :return: A list of tuples matching the actual database request.
        """
        selected_field = ",".join([f"{tab}.{field}" for tab, field in fields])
        on_cond = f"{on[0][0]}.{on[0][1]}={on[1][0]}.{on[1][1]}"
        where = [f"{tab}.{field}=?" for tab, field in dynamic_where_rules]
        where.extend(static_where_rules)
        where_clause = " OR ".join(where) if use_or_filter else " AND ".join(where)
        order_by_sql = f" ORDER BY {'.'.join(order_by)}" if order_by else ""

        req = self.cursor.execute(
            f"SELECT {selected_field} FROM {table} "  # nosec B608  # noqa: S608
            f"INNER JOIN {inner_join} ON {on_cond} "
            f"WHERE {where_clause}{order_by_sql}",
            dynamic_where_values,
        )
        return req.fetchall()

    def _list_component_files(
        self,
        kind: Literal["file", "source"],
        component_id: _Store.DB_IDType,
        *,
        component_buildinfo: BuildInfoDict | None = None,
    ) -> list[FileDict]:
        """Retrieve the files of a component.

        :param kind: The file kind to retrieve.
        :param component_id: The component id associated to these files.
        :param component_buildinfo: A buildinfo dict to avoid unnecessary call to the
            database.
        :return: A list of files.
        """
        req = self._select_inner_join(
            _Store.TableName.files,
            [
                (_Store.TableName.component_files, "internal"),
                (_Store.TableName.files, "*"),
            ],
            _Store.TableName.component_files,
            (
                (_Store.TableName.files, "file_id"),
                (_Store.TableName.component_files, "file_id"),
            ),
            [
                (_Store.TableName.component_files, "component_id"),
                (_Store.TableName.component_files, "kind"),
            ],
            [component_id, kind],
        )
        res: list[FileDict] = []
        for req_tuple in req:
            internal, *file_tuple = req_tuple
            res.append(
                self._tuple_to_file(
                    file_tuple,  # type: ignore[arg-type]
                    buildinfo=component_buildinfo,
                    internal=internal,  # type: ignore[arg-type]
                )
            )
        return res

    def _list_component_attachments(
        self,
        component_id: _Store.DB_IDType,
        *,
        component_buildinfo: BuildInfoDict | None = None,
    ) -> dict[str, FileDict]:
        """Retrieve the files of a component.

        :param component_id: The component id associated to these files.
        :param component_buildinfo: A buildinfo dict to avoid unnecessary call to the
            database.
        :return: An attachment dict.
        """
        req = self._select_inner_join(
            _Store.TableName.files,
            [
                (_Store.TableName.component_files, "attachment_name"),
                (_Store.TableName.component_files, "internal"),
                (_Store.TableName.files, "*"),
            ],
            _Store.TableName.component_files,
            (
                (_Store.TableName.files, "file_id"),
                (_Store.TableName.component_files, "file_id"),
            ),
            [
                (_Store.TableName.component_files, "component_id"),
                (_Store.TableName.component_files, "kind"),
            ],
            [component_id, "attachment"],
        )
        res: dict[str, FileDict] = {}
        for req_tuple in req:
            assert len(req_tuple) >= 1, "Should never occur: empty database response"
            name, internal, *file_tuple = req_tuple
            # We are sure here that 'name' is a string.
            res[name] = self._tuple_to_file(  # type: ignore[index]
                file_tuple,  # type: ignore[arg-type]
                buildinfo=component_buildinfo,
                internal=internal,  # type: ignore[arg-type]
            )
        return res

    def _tuple_to_comp(
        self,
        req_tuple: _Store.ComponentTuple,
        *,
        releases: list[str] | None = None,
        files: list[FileDict] | None = None,
        sources: list[FileDict] | None = None,
        attachments: dict[str, FileDict] | None = None,
        readme: FileDict | None = None,
        buildinfo: BuildInfoDict | None = None,
    ) -> ComponentDict:
        """Convert a tuple to component.

        Optional parameters are only used to avoid unnecessary call to the database.

        :param req_tuple: The tuple to convert.
        :param releases: A list of releases linked to the component.
        :param files: A list of files.
        :param sources: A list of sources.
        :param attachments: An attachment dict.
        :param readme: A FileDict.
        :param buildinfo: A BuildInfoDict.
        """
        _unused_values: object
        (
            _,
            comp_id,
            name,
            platform,
            version,
            specname,
            build_id,
            creation_date,
            is_valid,
            is_published,
            readmeid,
            metadata,
            *_unused_values,
        ) = req_tuple

        # If no buildinfo is provided or a wrong one, retrieve the correct buildinfo
        # for this component.
        if not buildinfo or buildinfo["_id"] != build_id:
            buildinfo = self._tuple_to_buildinfo(
                self._select_one(  # type: ignore[arg-type]
                    _Store.TableName.buildinfos, build_id, field_name="build_id"
                )
            )

        # If no releases is provided, retrieve the correct releases for this component.
        if releases is None:
            releases = [  # type: ignore[misc]
                name
                for _, name, _ in self._select(
                    _Store.TableName.component_releases,
                    ["component_id"],  # type: ignore[arg-type]
                    [comp_id],
                )
            ]

        return {
            "_id": str(comp_id),
            "name": name,
            "platform": platform,
            "version": version,
            "specname": specname,
            "releases": releases,
            "build_id": str(build_id),
            "creation_date": creation_date,
            "is_valid": bool(is_valid),
            "is_published": bool(is_published),
            "files": (
                files  # type: ignore[typeddict-item]
                if files is not None
                else self._list_component_files("file", comp_id)
            ),
            # Retrieve component sources if sources is not provided
            "sources": (
                sources  # type: ignore[typeddict-item]
                if sources is not None
                else self._list_component_files(
                    "source", comp_id, component_buildinfo=buildinfo
                )
            ),
            # Retrieve component readme if readme is not provided
            "readme": (
                readme
                or (
                    self._tuple_to_file(
                        self._select_one(  # type: ignore[arg-type]
                            _Store.TableName.files, readmeid, field_name="file_id"
                        ),
                        buildinfo=buildinfo,
                    )
                    if readmeid
                    else None
                )
            ),
            # Retrieve component attachments if attachments is not provided
            "attachments": (
                attachments  # type: ignore[typeddict-item]
                if attachments is not None
                else self._list_component_attachments(
                    comp_id, component_buildinfo=buildinfo
                )
            )
            or None,
            "build": buildinfo,
            "metadata": json.loads(metadata) if metadata else {},
        }

    def _tuple_list_to_comp_list(
        self, req_tuples: list[_Store.ComponentTuple]
    ) -> list[ComponentDict]:
        """Convert a list of tuples into a list of ComponentDict.

        :param req_tuples: The list of tuples to convert.
        :return: A list a ComponentDict.
        """
        return [self._tuple_to_comp(reqt) for reqt in req_tuples]


class _StoreWrite(_Store):
    def _insert_or_update(
        self, table: _Store.TableName, sql: str, values: list[str | int | None]
    ) -> _Store.AnyTuple:
        """Execute an INSERT or UPDATE statement.

        This method will take care of the returning value of this statement.
        If Sqlite version >= 3.35, the code will add the RETURNING keyword to the
        request. Otherwise, an additional select statement is done to retrieve
        the value inserted or updated.

        :param table: The table name.
        :param sql: The sql statement to execute.
        :param values: The values used to fill the potential '?' in the sql statement.
        :return: A tuple.
        """
        # Coverage here is not really relevant because one of these branch will never
        # be executed, depending on the sqlite_version used.
        if Version(sqlite3.sqlite_version) >= Version("3.35"):  # pragma: no cover
            sql += " RETURNING *"
            res = self.cursor.execute(sql, values).fetchone()
        else:  # pragma: no cover
            self.cursor.execute(sql, values)
            if self.cursor.lastrowid is None:
                msg = "sqlite3.cursor.lastrowid return unexpected None"
                raise StoreError(msg)
            res = self._select_one(table, self.cursor.lastrowid)
        return res

    def _insert(
        self,
        table: _Store.TableName,
        fields: _Store.AnyFieldSequence,
        values: list[str | int | None],
    ) -> _Store.AnyTuple:
        """Insert a new row in a table.

        :param table: The table name.
        :param fields: The fields to file in the row.
        :param values: The values to insert.
        :return: A tuple.
        """
        return self._insert_or_update(
            table,
            f"INSERT INTO {table}({','.join(fields)}) "
            f"VALUES({','.join(['?'] * len(fields))})",
            values,
        )

    def _update(
        self,
        table: _Store.TableName,
        rowid: str | int,
        toset: _Store.AnyFieldSequence,
        values: list[str | int | None],
        *,
        id_field: str = "id",
    ) -> _Store.AnyTuple:
        """Update a row in a table.

        :param table: The table name.
        :param rowid: The row id to update.
        :param toset: The list of row fields to update.
        :param values: The values to update.
        :param id_field: The id field to use, in case the `rowid` doesn't reference the
            primary key of the current table.
        :return: A tuple.
        """
        elm_to_set = [f"{tmp}=?" for tmp in toset]
        return self._insert_or_update(
            table,
            f"UPDATE {table} SET {','.join(elm_to_set)} "  # noqa: S608
            f"WHERE {id_field}=?",
            [*values, rowid],
        )


class StoreWriteOnly(_StoreWrite, StoreWriteInterface):
    """Write-only interface to the Anod store for creating and uploading resources."""

    def create_thirdparty(self, file_info: FileDict) -> FileDict:
        """See e3.anod.store.interface.StoreWriteInterface.

        :param file_info: the file information dictionary to create as a thirdparty
        """
        file_info["kind"] = "thirdparty"
        file_info["revision"] = ""
        return self.submit_file(file_info)

    def _insert_to_component_files(
        self,
        kind: Literal["file", "source", "attachment"],
        file_list: Sequence[tuple[str | None, FileDict]],
        component_id: str | int,
    ) -> None:
        """Insert a list of files to the component_files database table.

        :param kind: The kind of file to insert.
        :param file_list: A sequence of tuples. The first element of this tuple must
            be None if the kind != attachment. Otherwise, this represents the
            attachment name. The second element should always be a FileDict.
        :param component_id: The component id linked to these files.
        """
        for att_name, f in file_list:
            internal = f.get("internal", True)
            if internal is None:
                internal = True
            self._insert(
                _Store.TableName.component_files,
                [  # type: ignore[arg-type]
                    "kind",
                    "file_id",
                    "component_id",
                    "internal",
                    "attachment_name",
                ],
                [kind, f["_id"], component_id, internal, att_name],
            )

    def submit_component(self, component_info: ComponentDict) -> ComponentDict:
        """See e3.anod.store.interface.StoreWriteInterface.

        :param component_info: the component information dictionary to submit
        """
        # Upload only readmes, binaries and attachments, as sources are supposed to be
        # already there.

        # Retrieve readme and upload it.
        readme_id = None

        readme = component_info.get("readme")
        if readme:
            readme = self._submit_file(readme)
            readme_id = readme["_id"]

        # Retrieve binaries an upload them.
        files = [self._submit_file(file_info) for file_info in component_info["files"]]

        # Retrieve attachments and upload them.
        attachments_with_name: dict[str, FileDict] = {}

        attachments: dict[str, FileDict] | Sequence[ComponentAttachmentDict] | None
        attachments = component_info.get("attachments")

        if attachments:
            if isinstance(attachments, dict):
                for name, file_dict in attachments.items():
                    attachments_with_name[name] = self._submit_file(file_dict)
            # The Component dict ask for a list in that case, however, from this code
            # point of view, we only need an implementation of __contains__ and
            # __iter__, having a list, a tuple or a set doesn't matter here.
            elif isinstance(attachments, Sequence):
                for att in attachments:
                    if att["name"] in attachments_with_name:
                        msg = "Two attachments cannot use the same name"
                        raise StoreError(msg)
                    attachments_with_name[att["name"]] = self._submit_file(
                        att["att_file"]
                    )
            else:
                msg = (  # type: ignore[unreachable]
                    "Unknown attachments type: expected Sequence or dict, "
                    f"got {type(attachments)}"
                )
                raise TypeError(msg)

        # The buildinfo should already be created at this point. If not, raise an error.
        component_build_id = component_info.get("build", {}).get(
            "_id", component_info.get("build_id")
        )
        if not component_build_id:
            msg = "No build id associate with the component to submit"
            raise StoreError(msg)

        # Insert the component itself.
        req_tuple = self._insert(
            _Store.TableName.components,
            [  # type: ignore[arg-type]
                "component_id",
                "name",
                "platform",
                "version",
                "specname",
                "build_id",
                "creation_date",
                "is_valid",
                "is_published",
                "readme_id",
                "metadata",
            ],
            [
                unique_id(),
                component_info["name"],
                component_info["platform"],
                component_info["version"],
                component_info.get("specname"),
                component_build_id,
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                int(component_info.get("is_valid", True)),
                int(component_info.get("is_published", False)),
                readme_id or None,
                (
                    json.dumps(component_info["metadata"])
                    if component_info.get("metadata")
                    else "{}"
                ),
            ],
        )
        # Create relation between files/sources/attachment and the new component.
        comp_id = req_tuple[1]
        self._insert_to_component_files("file", [(None, f) for f in files], comp_id)
        sources = component_info["sources"]
        self._insert_to_component_files(
            "source", [(None, src) for src in sources], comp_id
        )
        self._insert_to_component_files(
            "attachment", list(attachments_with_name.items()), comp_id
        )
        # Add the list of releases linked to this component.
        #   Note: The releases key can be present, but set to None.
        releases_list = component_info.get("releases") or []
        for release in releases_list:
            self._insert(
                _Store.TableName.component_releases,
                ["name", "component_id"],  # type: ignore[arg-type]
                [release, comp_id],
            )

        # Commit all changes
        self.connection.commit()

        return self._tuple_to_comp(
            req_tuple,  # type: ignore[arg-type]
            releases=releases_list,
            files=files,
            sources=sources,
            attachments=attachments_with_name,
            readme=readme,
            buildinfo=component_info.get("build"),
        )

    def submit_file(self, file_info: FileDict) -> FileDict:
        """See e3.anod.store.interface.StoreWriteInterface.

        :param file_info: the file information dictionary to submit
        """
        res = self._submit_file(file_info)
        self.connection.commit()
        return res

    def mark_build_ready(self, bid: str) -> bool:
        """See e3.anod.store.interface.StoreWriteInterface.

        :param bid: the build ID to mark as ready
        """
        _, _, _, _, _, isready, *_ = self._update(
            _Store.TableName.buildinfos,
            bid,
            ["isready"],  # type: ignore[arg-type]
            [1],
            id_field="build_id",  # type: ignore[misc]
        )
        self.connection.commit()
        return bool(isready)

    def create_build_id(self, setup: str, date: str, version: str) -> BuildInfoDict:
        """See e3.anod.store.interface.StoreWriteInterface.

        :param setup: the build setup name
        :param date: the build date
        :param version: the build version
        """
        req_tuple = self._insert(
            _Store.TableName.buildinfos,
            [  # type: ignore[arg-type]
                "build_id",
                "build_date",
                "setup",
                "creation_date",
                "build_version",
            ],
            [
                unique_id(),
                date,
                setup,
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                version,
            ],
        )
        self.connection.commit()
        return self._tuple_to_buildinfo(req_tuple)  # type: ignore[arg-type]

    def copy_build_id(self, bid: str, dest_setup: str) -> BuildInfoDict:
        """See e3.anod.store.interface.StoreWriteInterface.

        :param bid: the source build ID to copy
        :param dest_setup: the destination setup name
        """
        req_tuple = self._insert_or_update(
            _Store.TableName.buildinfos,
            f"INSERT INTO {_Store.TableName.buildinfos}("  # noqa: S608
            "   build_id, build_date, setup, creation_date, build_version"
            ") "
            "  SELECT ?, build_date, ?, ?, build_version"
            f"       FROM {_Store.TableName.buildinfos} WHERE build_id=?",
            [
                unique_id(),
                dest_setup,
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                bid,
            ],
        )
        self.connection.commit()
        return self._tuple_to_buildinfo(req_tuple)  # type: ignore[arg-type]

    def update_file_metadata(self, file_info: FileDict) -> FileDict:
        """See e3.anod.store.interface.StoreWriteInterface.

        :param file_info: the file information dictionary containing the
            updated metadata
        """
        # Retrieve Buildinfo. At this point of the code, it should be already created.
        buildinfo = file_info.get("build")
        build_id = file_info.get("build_id", buildinfo["_id"] if buildinfo else None)
        if not build_id:
            msg = "No build id associate to this file"
            raise StoreError(msg)

        if buildinfo and build_id != buildinfo["_id"]:
            msg = "Malformed file: build_id field != build._id"
            raise StoreError(msg)

        # Ensure the current file is already uploaded.
        fid = file_info.get("_id")
        if not fid:
            msg = "Cannot update a non uploaded file: id field missing"
            raise StoreError(msg)

        # Update its metadata
        req_tuple = self._update(
            _Store.TableName.files,
            fid,
            ["metadata"],  # type: ignore[arg-type]
            [json.dumps(file_info["metadata"]) if file_info["metadata"] else "{}"],
            id_field="file_id",
        )
        self.connection.commit()
        return self._tuple_to_file(
            req_tuple,  # type: ignore[arg-type]
            buildinfo=buildinfo,
        )

    def _add_component_attachment(
        self, component_id: str, file_id: str, name: str
    ) -> None:
        """See e3.anod.store.interface.StoreWriteInterface.

        :param component_id: the component ID
        :param file_id: the file ID of the attachment
        :param name: the attachment name
        """
        self._insert(
            _Store.TableName.component_files,
            [  # type: ignore[arg-type]
                "kind",
                "file_id",
                "component_id",
                "attachment_name",
            ],
            ["attachment", file_id, component_id, name],
        )

    def add_component_attachment(
        self, component_id: str, file_id: str, name: str
    ) -> None:
        """See e3.anod.store.interface.StoreWriteInterface.

        :param component_id: the component ID
        :param file_id: the file ID of the attachment
        :param name: the attachment name
        """
        self._add_component_attachment(component_id, file_id, name)
        self.connection.commit()

    # PRIVATE

    def _submit_file(self, file_info: FileDict) -> FileDict:
        """Private method.

        Same as self.submit_file except that it does not commit the change.
        Mainly for optimization purpose.

        :param file_info: the file information dictionary to submit
        """
        downloaded_as = file_info.get("downloaded_as", "")
        resource_id: _Store.DB_IDType | None = file_info.get("resource_id", "")

        if not downloaded_as:
            msg = "Trying to submit file without 'downloaded_as' field"
            raise StoreError(msg)
        if not resource_id:
            msg = "Trying to submit file without 'resource_id' field"
            raise StoreError(msg)

        resource_path = os.path.abspath(downloaded_as)
        if not Path(resource_path).is_file():
            msg = f"{resource_path}: not found or is not a file"
            raise StoreError(msg)

        resource_tmp = self._select(
            _Store.TableName.resources,
            ["resource_id"],  # type: ignore[arg-type]
            [resource_id],
        )

        if resource_tmp:
            rid, resource_id, path, *rest = resource_tmp[0]
            # Check if the path is still valid, if not, we got a new valid path,
            # so we just need to update the database.
            if not Path(str(path)).is_file():  # add cast to str to help mypy
                self._update(
                    _Store.TableName.resources,
                    rid,
                    ["path"],  # type: ignore[arg-type]
                    [resource_path],
                )
                path = resource_path
            resource = self._tuple_to_resource(  # type: ignore[arg-type, operator]
                (rid, resource_id, path, *rest)
            )
        else:  # Create the resource entry
            resource = self._tuple_to_resource(
                self._insert(  # type: ignore[arg-type]
                    _Store.TableName.resources,
                    ["resource_id", "path", "size", "creation_date"],  # type: ignore[arg-type]
                    [
                        resource_id,
                        resource_path,
                        Path(resource_path).stat().st_size,
                        datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                    ],
                )
            )

        # Create the file entry
        req_tuple = self._insert(
            _Store.TableName.files,
            [  # type: ignore[arg-type]
                "file_id",
                "name",
                "alias",
                "filename",
                "build_id",
                "kind",
                "resource_id",
                "revision",
                "metadata",
                "creation_date",
            ],
            [
                unique_id(),
                file_info["name"],
                file_info["alias"],
                file_info["filename"],
                file_info["build_id"],
                file_info["kind"],
                resource_id,
                file_info["revision"],
                json.dumps(file_info["metadata"]) if file_info["metadata"] else "{}",
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            ],
        )
        res = self._tuple_to_file(
            req_tuple,  # type: ignore[arg-type]
            resource=resource,
        )
        res["downloaded_as"] = file_info["downloaded_as"]
        return res


class StoreReadOnly(_Store, StoreReadInterface):
    """Read-only interface to the Anod store for querying and downloading resources."""

    def get_build_info(self, bid: str) -> BuildInfoDict:
        """See e3.anod.store.interface.StoreReadInterface.

        :param bid: the build ID
        """
        return self._get_buildinfo(["build_id"], [bid], only_one=True)

    def get_latest_build_info(
        self,
        setup: str,
        date: str | None = "all",
        version: str | None = "all",
        ready_only: bool = True,
    ) -> BuildInfoDict:
        """See e3.anod.store.interface.StoreReadInterface.

        :param setup: the build setup name
        :param date: the build date (default: "all")
        :param version: the build version (default: "all")
        :param ready_only: if True, only return builds marked as ready (default: True)
        """
        dyn_where_rules: list[_Store.BuildInfoField] = ["setup"]
        dyn_where_values: list[str] = [setup]
        static_where_rules: list[str] = []

        if date and date != "all":
            dyn_where_rules.append("build_date")
            dyn_where_values.append(date)
        if version and version != "all":
            dyn_where_rules.append("build_version")
            dyn_where_values.append(version)
        if ready_only:
            static_where_rules.append("isready=1")

        return self._get_buildinfo(
            dyn_where_rules,
            dyn_where_values,
            static_where_rules=static_where_rules,
            only_one=False,
        )

    def list_release_components(
        self,
        name: str,
        component: str = "all",
        version: str = "all",
        platform: str = "all",
    ) -> list[ComponentDict]:
        """See e3.anod.store.interface.StoreReadInterface.

        :param name: the release name
        :param component: the component name filter (default: "all")
        :param version: the version filter (default: "all")
        :param platform: the platform filter (default: "all")
        """
        res = self._tuple_list_to_comp_list(
            self._select_inner_join(  # type: ignore[arg-type]
                _Store.TableName.component_releases,
                [(_Store.TableName.components, "*")],
                _Store.TableName.components,
                (
                    (_Store.TableName.component_releases, "component_id"),
                    (_Store.TableName.components, "component_id"),
                ),
                [(_Store.TableName.component_releases, "name")],
                [name],
            )
        )

        if (
            (component and component != "all")
            or (version and version != "all")
            or (platform and platform != "all")
        ):
            res = [
                elm
                for elm in res
                if not (
                    (component and component != "all" and elm["name"] != component)
                    or (version and version != "all" and elm["version"] != version)
                    or (platform and platform != "all" and elm["platform"] != platform)
                )
            ]
        return res

    def latest_components(
        self,
        setup: str,
        date: str | None = None,
        platform: str = "all",
        component: str = "all",
        specname: str | None = None,
        build_id: str = "all",
    ) -> list[ComponentDict]:
        """See e3.anod.store.interface.StoreReadInterface.

        :param setup: the build setup name
        :param date: the build date filter (default: None)
        :param platform: the platform filter (default: "all")
        :param component: the component name filter (default: "all")
        :param specname: the spec name filter (default: None)
        :param build_id: the build ID filter (default: "all")
        """
        where_rules = [f"{_Store.TableName.buildinfos}.setup=?"]
        where_values = [setup]
        if date and date != "all":
            where_rules.append(f"{_Store.TableName.buildinfos}.build_date=?")
            where_values.append(date)
        if component and component != "all":
            where_rules.append(f"{_Store.TableName.components}.name=?")
            where_values.append(component)
        if platform and platform != "all":
            where_rules.append(f"{_Store.TableName.components}.platform=?")
            where_values.append(platform)
        if specname and specname != "all":
            where_rules.append(f"{_Store.TableName.components}.specname=?")
            where_values.append(specname)
        if build_id and build_id != "all":
            where_rules.append(f"{_Store.TableName.components}.build_id=?")
            where_values.append(build_id)

        # Return "unique" component (aka: Only one component for a given name/platform)
        #
        # The "Readable" SQL request:
        #
        #   WITH latest_components AS (
        #       SELECT components.*, ROW_NUMBER() OVER (
        #           PARTITION BY components.name
        #           ORDER BY components.creation_date DESC
        #       ) AS lc
        #       FROM components
        #       INNER JOIN buildinfos
        #       ON components.build_id=buildinfos.build_id
        #       WHERE {' AND '.join(where_rules)}
        #   )
        #   SELECT * FROM latest_components WHERE lc=1 ORDER BY creation_date DESC
        return self._tuple_list_to_comp_list(
            self.cursor.execute(
                "WITH latest_components AS ("  # nosec: B608  # noqa: S608
                f"SELECT {_Store.TableName.components}.*, ROW_NUMBER() OVER ("
                "PARTITION BY "
                f"{_Store.TableName.components}.name, "
                f"{_Store.TableName.components}.platform "
                f"ORDER BY {_Store.TableName.components}.id DESC"
                ") AS lc "
                f"FROM {_Store.TableName.components} "
                f"INNER JOIN {_Store.TableName.buildinfos} "
                f"ON {_Store.TableName.components}.build_id="
                f"{_Store.TableName.buildinfos}.build_id "
                f"WHERE {' AND '.join(where_rules)}"
                ")"
                "SELECT * FROM latest_components WHERE lc=1 "
                "ORDER BY id DESC",
                where_values,
            ).fetchall()
        )

    def list_components(
        self,
        bid: str,
        component: str = "all",
        platform: str = "all",
    ) -> list[ComponentDict]:
        """See e3.anod.store.interface.StoreReadInterface.

        :param bid: the build ID
        :param component: the component name filter (default: "all")
        :param platform: the platform filter (default: "all")
        """
        where_rules: list[_Store.ComponentField] = ["build_id"]
        where_values: list[str] = [bid]
        if component and component != "all":
            where_rules.append("name")
            where_values.append(component)
        if platform and platform != "all":
            where_rules.append("platform")
            where_values.append(platform)
        return self._tuple_list_to_comp_list(
            self._select(  # type: ignore[arg-type]
                _Store.TableName.components, where_rules, where_values
            )
        )

    def get_build_data(self, bid: str) -> BuildDataDict:
        """See e3.anod.store.interface.StoreReadInterface.

        :param bid: the build ID
        """
        fields: list[Literal["build_id"]] = ["build_id"]
        return {
            "sources": self._tuple_list_to_file_list(
                self._select(  # type: ignore[arg-type]
                    _Store.TableName.files,
                    fields,
                    [bid],
                    static_where_rules=["kind IN ('source', 'thirdparty')"],
                    order_by="id DESC",
                )
            ),
            "components": self._tuple_list_to_comp_list(
                self._select(
                    _Store.TableName.components,
                    fields,
                    [bid],
                    order_by="id DESC",  # type: ignore[arg-type]
                )
            ),
        }

    def get_build_info_list(
        self,
        date: str | None = "all",
        setup: str | None = "all",
        version: str | None = "all",
        nb_days: int = 1,
    ) -> list[BuildInfoDict]:
        """See e3.anod.store.interface.StoreReadInterface.get_build_info_list.

        :param date: the build date filter (default: "all")
        :param setup: the build setup name filter (default: "all")
        :param version: the build version filter (default: "all")
        :param nb_days: number of days to look back from the date (default: 1)
        """
        date = date or "all"

        static_where_rules: tuple[str, ...]
        if not date or date == "all":
            static_where_rules = ()
        else:
            assert len(date) == DATE_FORMAT_LENGTH
            year = date[:4]
            month = date[4:6]
            day = date[6:8]

            date = f"{year}-{month}-{day}"

            static_where_rules = (
                "(substr(build_date, 1, 4) || '-' || substr(build_date, 5, 2) || '-' "
                "|| substr(build_date, 7, 2)) "
                f"BETWEEN date('{date}', '-' || '{nb_days}' || ' days') "
                f"AND date('{date}')",
            )

        setup = setup or "all"
        version = version or "all"

        where_rules: list[_Store.BuildInfoField] = []
        where_values: list[str] = []

        if setup != "all":
            where_rules.append("setup")
            where_values.append(setup)
        if version != "all":
            where_rules.append("build_version")
            where_values.append(version)

        return self._tuple_list_to_buildinfo_list(
            self._select(  # type: ignore[arg-type]
                _Store.TableName.buildinfos,
                dynamic_where_rules=where_rules,
                dynamic_where_values=where_values,
                static_where_rules=static_where_rules,
            )
        )

    def get_source_info(
        self,
        name: str,
        bid: str,
        kind: str = "source",
    ) -> FileDict:
        """See e3.anod.store.interface.StoreReadInterface.

        :param name: the source name
        :param bid: the build ID
        :param kind: the source kind (default: "source")
        """
        # When looking for sources (kind="source"), the build ID doesn't matter that
        # much.
        #
        # New sources should be generated when a change occur, and so may not be
        # linked to a "today" build id.
        #
        # To deal with that, the build id is used as a limit. We are looking for source
        # that match the current build id or that have been generated BEFORE the
        # current build ID.
        #
        # The SQL request to make:
        #
        #   SELECT files.* INNER JOIN buildinfos
        #   ON buildinfos.build_id=files.build_id
        #   WHERE files.name={name} AND files.kind={kind} AND (
        #       files.build_id={bid} OR (
        #           files.kind='source' AND buildinfos.creation_date <= (
        #               SELECT creation_date FROM buildinfos WHERE build_id={bid}
        #           )
        #       )
        #   )
        #
        # Note: According to the presented SQL query, the INNER JOIN is useless when
        # kind is not equal to "source". This doesn't matter because SQLite will
        # optimize the request and will not check the buildinfos table in that case.
        req = self._select_inner_join(
            table=_Store.TableName.files,
            fields=[(_Store.TableName.files, "*")],
            inner_join=_Store.TableName.buildinfos,
            on=(
                (_Store.TableName.buildinfos, "build_id"),
                (_Store.TableName.files, "build_id"),
            ),
            dynamic_where_rules=[
                (_Store.TableName.files, "name"),
                (_Store.TableName.files, "kind"),
            ],
            dynamic_where_values=[name, kind, bid, bid],
            static_where_rules=[
                f"({_Store.TableName.files}.build_id=? "  # noqa: S608
                f"OR ({_Store.TableName.files}.kind IN ('source', 'thirdparty') "
                f"AND {_Store.TableName.buildinfos}.creation_date <= ("
                f"SELECT creation_date FROM {_Store.TableName.buildinfos} "
                "WHERE build_id=?)))"
            ],
            order_by=(_Store.TableName.buildinfos, "creation_date DESC"),
        )
        if not req:
            msg = f"File({name=}, {kind=}, {bid=}) not found"
            raise StoreError(msg)
        return self._tuple_to_file(req[0])  # type: ignore[arg-type]

    def get_latest_file_info(
        self,
        kind: str | None = None,
        setup: str | None = None,
        name: str | None = None,
        build_date: str | None = None,
        fid: str | None = None,
        rid: str | None = None,
    ) -> list[FileDict]:
        """Retrieve the most recent matching file for each name.

        See e3.anod.store.interface.StoreReadInterface.get_latest_file_info.
        """
        candidates: list[tuple[_Store.TableName, _Store.AnyField, str | None]] = [
            (_Store.TableName.files, "kind", kind),
            (_Store.TableName.buildinfos, "setup", setup),
            (_Store.TableName.files, "name", name),
            (_Store.TableName.buildinfos, "build_date", build_date),
            (_Store.TableName.files, "file_id", fid),
            (_Store.TableName.files, "resource_id", rid),
        ]

        filters: list[tuple[_Store.TableName, _Store.AnyField]] = []
        values: list[str] = []
        for table, field, value in candidates:
            if value and value != "all":
                filters.append((table, field))
                values.append(value)

        # The SQL generated by ``_select_inner_join`` is equivalent to:
        #
        #   SELECT files.*
        #   FROM files
        #   INNER JOIN buildinfos ON files.build_id = buildinfos.build_id
        #   WHERE files.kind = ?
        #       AND buildinfos.setup = ?
        #       AND files.name = ?
        #       AND buildinfos.build_date = ?
        #       AND files.file_id = ?
        #       AND files.resource_id = ?
        #       AND 1=1
        #   ORDER BY buildinfos.creation_date DESC, files.id DESC
        rows = self._select_inner_join(
            table=_Store.TableName.files,
            fields=[(_Store.TableName.files, "*")],
            inner_join=_Store.TableName.buildinfos,
            on=(
                (_Store.TableName.files, "build_id"),
                (_Store.TableName.buildinfos, "build_id"),
            ),
            dynamic_where_rules=filters,
            dynamic_where_values=values,
            # With no filters, the WHERE clause is simply '1=1' since
            # __select_inner_join always adds a WHERE clause.
            static_where_rules=("1=1",),
            order_by=(
                _Store.TableName.buildinfos,
                "creation_date DESC, files.id DESC",
            ),
        )
        latest_by_name: dict[str, FileDict] = {}
        # keep the first (latest) matching row per name
        for row in rows:
            name_in_row = str(row[2])
            if name_in_row not in latest_by_name:
                latest_by_name[name_in_row] = self._tuple_to_file(row)  # type: ignore[arg-type]
        return list(latest_by_name.values())

    def download_resource(self, resource_id: str, path: str) -> str:
        """See e3.anod.store.interface.StoreReadInterface.

        :param resource_id: the resource ID
        :param path: the destination path for the downloaded resource
        """
        _, _, resource_path, *_ = self._select_one(
            _Store.TableName.resources, resource_id, field_name="resource_id"
        )
        cp(resource_path, path)  # type: ignore[arg-type]
        return os.path.abspath(path)

    def latest_thirdparty(
        self, name: str, tp_id: str = "all", resource_id: str = "all"
    ) -> FileDict | None:
        """See e3.anod.store.interface.StoreReadInterface.

        :param name: the thirdparty name
        :param tp_id: the thirdparty ID filter (default: "all")
        :param resource_id: the resource ID filter (default: "all")
        """
        return self._get_file(
            name=name,
            kind="thirdparty",
            fid=tp_id,
            rid=resource_id,
            possibly_empty=True,
        )

    def bulk_query(self, queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """See e3.anod.store.interface.StoreReadInterface.

        :param queries: list of query dictionaries to execute
        """
        results = []
        for query in queries:
            result = {"query": query, "response": None, "msg": ""}

            if "query" not in query:
                result["msg"] = "Invalid query: missing 'query' key"

            elif query["query"] == "component":
                mandatory_keys = frozenset(("setup", "platform", "name"))
                if not all(query.get(key) for key in mandatory_keys):
                    result["msg"] = (
                        "Invalid component query: "
                        f"one or more mandatory keys ({', '.join(mandatory_keys)}) is "
                        f"missing from query {query}"
                    )
                else:
                    try:
                        components = self.latest_components(
                            setup=query["setup"],
                            date=query.get("date"),
                            platform=query["platform"],
                            component=query["name"],
                        )
                    except Exception as e:  # noqa: BLE001
                        result["msg"] = str(e)
                    else:
                        if components:
                            comp = components[0]
                            result["response"] = comp  # type: ignore[assignment]
                        else:
                            result["msg"] = "No component matching criteria"

            elif query["query"] == "source":
                if "name" not in query:
                    result["msg"] = "Invalid source query: missing name"
                else:
                    try:
                        if query.get("kind", "source") == "thirdparty":
                            thirdparty = self.latest_thirdparty(name=query["name"])
                            result["response"] = thirdparty  # type: ignore[assignment]
                        elif "bid" not in query:
                            result["msg"] = "Invalid source query: missing build ID"
                        else:
                            source_info = self.get_source_info(
                                bid=query["bid"], name=query["name"]
                            )
                            result["response"] = source_info  # type: ignore[assignment]
                    except Exception as e:  # noqa: BLE001
                        result["msg"] = str(e)
            else:
                result["msg"] = f"Invalid query type {query['query']!r}"

            results.append(result)
        return results

    # PRIVATE

    def _get_file(
        self,
        name: str | None = None,
        fid: str | None = None,
        kind: str | None = None,
        bid: str | None = None,
        rid: str | None = None,
        possibly_empty: bool = False,
    ) -> FileDict | None:
        """Retrieve a file.

        :param name: The file name
        :param fid: The file id
        :param kind: The file kind
        :param bid: The file buildinfo id
        :param rid: The id of the resource of the file
        :param possibly_empty: If true the method can return an empty result. Otherwise,
            if no result is available, this method raises a StoreError.

        :raise anod.store.interface.StoreError: if possibly_empty is False and
            no result is found.
        """
        if (not name or name == "all") and (not fid or fid == "all"):
            msg = "Cannot find file without name or file id"
            raise ValueError(msg)

        where_rules: list[_Store.FileField] = []
        where_values: list[str] = []

        if kind and kind != "all":
            where_rules.append("kind")
            where_values.append(kind)
        if name and name != "all":
            where_rules.append("name")
            where_values.append(name)
        if fid and fid != "all":
            where_rules.append("file_id")
            where_values.append(fid)
        if bid and bid != "all":
            where_rules.append("build_id")
            where_values.append(bid)
        if rid and rid != "all":
            where_rules.append("resource_id")
            where_values.append(rid)

        file_list = self._select(
            _Store.TableName.files,
            where_rules,
            where_values,
            order_by="id DESC",
        )
        if not file_list:
            if not possibly_empty:
                msg = "No file found"
                raise StoreError(msg)
            return None

        return self._tuple_to_file(file_list[0])  # type: ignore[arg-type]

    def _get_buildinfo(
        self,
        dynamic_where_rules: Sequence[_Store.BuildInfoField],
        dynamic_where_values: Sequence[str],
        *,
        static_where_rules: Sequence[str] = (),
        only_one: bool = True,
    ) -> BuildInfoDict:
        """Retrieve a buildinfo.

        :param dynamic_where_rules: See _Store._select
        :param dynamic_where_values: See _Store._select
        :param static_where_rules: See _Store._select
        :param only_one: If true, no multiple results is allowed.

        :raise anod.store.interface.StoreError: Raises a StoreError if no result
            is found or if only_one is true and more than one result is
            available.
        """
        possible_buildinfos = self._select(
            _Store.TableName.buildinfos,
            dynamic_where_rules,
            dynamic_where_values,
            static_where_rules=static_where_rules,
            order_by="build_date DESC, id DESC",
        )

        if not possible_buildinfos:
            msg = "No buildinfo found"
            raise StoreError(msg)
        if only_one and len(possible_buildinfos) != 1:
            # This error should never occur, or it means that the database is corrupted.
            # Can be tested, but it's not an interesting test so skip this line
            # from the coverage.
            msg = "Too many buildinfo found"
            raise StoreError(msg)  # pragma: no cover
        return self._tuple_to_buildinfo(
            possible_buildinfos[0]  # type: ignore[arg-type]
        )


class Store(StoreReadOnly):
    """Read-only Anod store (alias for StoreReadOnly)."""


class StoreRW(StoreRWInterface, Store, StoreWriteOnly):
    """Read-write interface to the Anod store."""


class LocalStore(StoreRW, LocalStoreInterface):
    """Local cache-backed store with optional online store fallback."""

    def __init__(
        self,
        db: os.PathLike[str] | str | None = None,
        online_store: StoreReadInterface | StoreRWInterface | None = None,
    ) -> None:
        """Initialise the LocalStore class.

        :param db: The path to the current sqlite database file.
        :param online_store: A store interface from which data is retrieved if needed.
        """
        super().__init__(db)
        self.online_store = online_store

    def download_resource(
        self,
        resource_id: str,
        path: str,
        *,
        online_store: StoreReadInterface | None = None,
    ) -> str:
        """Interface method implementation.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.download_resource`

        :param resource_id: the resource ID to download
        :param path: the destination path for the downloaded resource
        :param online_store: optional online store interface to use for download
        """
        online_store = online_store or self.online_store

        if online_store is not None:
            return online_store.download_resource(resource_id, path)
        raise NotImplementedError

    def _raw_add_build_info(self, build_info: BuildInfoDict) -> bool:
        """Private interface method implementation.

        This function will not commit the change to the database automatically. Return
        True if something should be committed.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.raw_add_build_info`

        :param build_info: the build information dictionary to add
        :return: True if some change should be committed to the database, False
            otherwise.
        """
        tmp = dict(build_info)
        tmp["build_id"] = build_info["_id"]
        tmp.pop("_id", None)
        tmp.pop("id", None)
        try:
            self._insert(
                _Store.TableName.buildinfos,
                list(tmp.keys()),  # type: ignore[arg-type]
                list(tmp.values()),  # type: ignore[arg-type]
            )
        except sqlite3.IntegrityError as err:
            if "UNIQUE constraint failed: buildinfos.build_id" not in str(err):
                raise
            return False
        else:
            return True

    def raw_add_build_info(self, build_info: BuildInfoDict) -> None:
        """Interface method implementation.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.raw_add_build_info`

        :param build_info: the build information dictionary to add
        """
        if self._raw_add_build_info(build_info):
            self.connection.commit()

    def add_build_info_from_store(
        self, from_store: StoreReadInterface, bid: str
    ) -> None:
        """Interface method implementation.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.add_build_info_from_store`

        :param from_store: the store to retrieve the build info from
        :param bid: the build ID to add
        """
        try:
            _ = self.get_build_info(bid)
        except StoreError:
            self.raw_add_build_info(from_store.get_build_info(bid))

    def _raw_add_file(self, file_info: FileDict) -> bool:
        """Private interface method implementation.

        This function will not commit the change to the database automatically. Return
        True if something should be committed.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.raw_add_file`

        :param file_info: the file information dictionary to add
        :return: True if some change should be committed to the database, False
            otherwise.
        """
        if not file_info.get("metadata"):
            file_info["metadata"] = {}
        if not file_info.get("downloaded_as"):
            file_info["downloaded_as"] = None
        if not file_info.get("unpack_dir"):
            file_info["unpack_dir"] = None

        name = file_info["name"]
        bid = file_info["build_id"]
        kind = file_info["kind"]

        # Check if the file is already in our database.
        try:
            existing_file_info = self.get_source_info(name, bid, kind=kind)
        except StoreError:
            # Not found, we have to insert it.
            pass
        else:
            # The file already exists, so just return.
            file_info.update(existing_file_info)
            return False

        resource_id: _Store.DB_IDType | None = file_info["resource_id"]
        assert resource_id is not None, (
            "Trying to submit file without 'resource_id' field"
        )

        # Create the file entry
        self._insert(
            _Store.TableName.files,
            [  # type: ignore[arg-type]
                "file_id",
                "name",
                "alias",
                "filename",
                "build_id",
                "kind",
                "resource_id",
                "revision",
                "metadata",
                "creation_date",
            ],
            [
                file_info["_id"],
                name,
                file_info["alias"],
                file_info["filename"],
                bid,
                kind,
                resource_id,
                file_info["revision"],
                json.dumps(file_info["metadata"]) if file_info["metadata"] else "{}",
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            ],
        )
        # As get_source_info looks backward the final build id associated  with the
        # returned source may differ from the one in the request. Be sure to register
        # the build id associated with the source.
        self._raw_add_build_info(file_info["build"])

        # Resource path can be a file or a directory.
        downloaded_as = file_info.get("downloaded_as")
        resource_path = os.path.abspath(downloaded_as) if downloaded_as else ""

        unpack_dir = file_info.get("unpack_dir")
        if not resource_path and unpack_dir:
            resource_path = str(Path(unpack_dir).resolve())

        resource_tmp = self._select(
            _Store.TableName.resources,
            ["resource_id"],  # type: ignore[arg-type]
            [resource_id],
        )
        if resource_tmp:
            row_id, resource_id, rpath, *_ = resource_tmp[0]

            # Ignore mypy error: `rpath` is shown as a `str | int` but its garantee to
            # be a string.
            path = Path(rpath)  # type: ignore[arg-type]

            # Check if the path is still valid, if not, we got a new valid path,
            # so we just need to update the database.
            #
            # Note: if no path has been provided, `path` variable will be an empty
            # string and so `path.is_dir()` will return true, which is what is expected.
            if path.exists():
                resource = self._tuple_to_resource(
                    resource_tmp[0]  # type: ignore[arg-type]
                )
            else:
                resource = self._tuple_to_resource(
                    self._update(
                        _Store.TableName.resources,
                        row_id,
                        ["path"],  # type: ignore[arg-type]
                        [resource_path],
                    )
                )
        else:  # Create the resource entry
            resource = self._tuple_to_resource(
                self._insert(  # type: ignore[arg-type]
                    _Store.TableName.resources,
                    [  # type: ignore[arg-type]
                        "resource_id",
                        "path",
                        "size",
                        "creation_date",
                    ],
                    [
                        resource_id,
                        resource_path,
                        Path(resource_path).stat().st_size if resource_path else 0,
                        file_info["resource"]["creation_date"],
                    ],
                )
            )

        file_info["resource"] = resource

        stored_resource_path = resource["path"]
        if stored_resource_path:
            path = Path(stored_resource_path)
            if path.is_file():
                file_info["downloaded_as"] = os.fspath(stored_resource_path)
            elif path.is_dir():
                file_info["unpack_dir"] = os.fspath(stored_resource_path)
        return True

    def raw_add_file(self, file_info: FileDict) -> None:
        """Interface method implementation.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.raw_add_file`

        :param file_info: the file information dictionary to add
        """
        if self._raw_add_file(file_info):
            self.connection.commit()

    def add_source_from_store(
        self,
        from_store: StoreReadInterface,
        name: str,
        bid: str | None = None,
        setup: str | None = None,
        date: str = "all",
        kind: Literal["source", "thirdparty"] = "source",
    ) -> None:
        """Interface method implementation.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.add_source_from_store`

        :param from_store: the store to retrieve the source from
        :param name: the source name
        :param bid: the build ID (default: None)
        :param setup: the build setup name (default: None)
        :param date: the build date (default: "all")
        :param kind: the source kind (default: "source")
        """
        if not bid:
            assert setup is not None
            bi = from_store.get_latest_build_info(setup=setup, date=date)
            self.raw_add_build_info(bi)
        else:
            try:
                bi = self.get_build_info(bid)
            except StoreError:
                bi = from_store.get_build_info(bid)
                self.raw_add_build_info(bi)

        self.raw_add_file(from_store.get_source_info(name, bi["_id"], kind=kind))

    def _raw_add_component(self, component_info: ComponentDict) -> bool:
        """Private interface method implementation.

        This function will not commit the change to the database automatically. Return
        True if something should be committed.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.raw_add_component`

        :param component_info: the component information dictionary to add
        :return: True if some change should be committed to the database, False
            otherwise.
        """
        comp_id: _Store.DB_IDType | None = component_info["_id"]
        assert comp_id is not None, "Trying to submit file without '_id' field"

        # Check if the component is already in our database.
        try:
            tmp = self._tuple_to_comp(
                self._select_one(  # type: ignore[arg-type]
                    Store.TableName.components, comp_id, field_name="component_id"
                )
            )
        except StoreError as err:
            if f"No element with component_id={comp_id} found" not in str(err):
                raise
        else:
            # The file already exists, so just return.
            component_info.update(tmp)
            return False

        if not comp_id:
            msg = "cannot add a raw component without id"
            raise StoreError(msg)

        for file in (*component_info["files"], *component_info["sources"]):
            self._raw_add_file(file)

        # Retrieve attachments and upload them.
        attachments_with_name: dict[str, FileDict] = {}
        attachments: dict[str, FileDict] | Sequence[ComponentAttachmentDict] | None
        attachments = component_info.get("attachments")
        if attachments:
            if isinstance(attachments, dict):
                for name, file_dict in attachments.items():
                    self._raw_add_file(file_dict)
                    attachments_with_name[name] = file_dict
            # The Component dict ask for a list in that case, however, from this code
            # point of view, we only need an implementation of __contains__ and
            # __iter__, having a list, a tuple or a set doesn't matter here.
            elif isinstance(attachments, Sequence):
                for att in attachments:
                    if att["name"] in attachments_with_name:
                        msg = "Two attachments cannot use the same name"
                        raise StoreError(msg)
                    self._raw_add_file(att["att_file"])
                    attachments_with_name[att["name"]] = att["att_file"]
            else:
                msg = (  # type: ignore[unreachable]
                    "Unknown attachments type: expected Sequence or dict, "
                    f"got {type(attachments)}"
                )
                raise TypeError(msg)

        # Add the list of releases linked to this component.
        #   Note: The releases key can be present, but set to None.
        releases_list = component_info.get("releases") or []
        for release in releases_list:
            self._insert(
                _Store.TableName.component_releases,
                ["name", "component_id"],  # type: ignore[arg-type]
                [release, comp_id],
            )

        self._raw_add_build_info(component_info["build"])

        component_build_id = component_info.get("build", {}).get(
            "_id", component_info.get("build_id")
        )
        if not component_build_id:
            msg = "No build id associate with the component to submit"
            raise StoreError(msg)

        readme_id = None
        readme = component_info.get("readme")
        if readme:
            self._raw_add_file(readme)
            readme_id = readme["_id"]

        # Insert the component itself.
        self._insert(
            _Store.TableName.components,
            [  # type: ignore[arg-type]
                "component_id",
                "name",
                "platform",
                "version",
                "specname",
                "build_id",
                "creation_date",
                "is_valid",
                "is_published",
                "readme_id",
                "metadata",
            ],
            [
                component_info["_id"],
                component_info["name"],
                component_info["platform"],
                component_info["version"],
                component_info.get("specname"),
                component_build_id,
                component_info["creation_date"],
                int(component_info.get("is_valid", True)),
                int(component_info.get("is_published", False)),
                readme_id or None,
                (
                    json.dumps(component_info["metadata"])
                    if component_info.get("metadata")
                    else "{}"
                ),
            ],
        )

        # Create relation between files/sources/attachment and the new component.
        self._insert_to_component_files(
            "file", [(None, f) for f in component_info["files"]], comp_id
        )
        sources = component_info["sources"]
        self._insert_to_component_files(
            "source", [(None, src) for src in sources], comp_id
        )
        self._insert_to_component_files(
            "attachment", list(attachments_with_name.items()), comp_id
        )
        # Add the list of releases linked to this component.
        #   Note: The releases key can be present, but set to None.
        releases_list = component_info.get("releases") or []
        for release in releases_list:
            self._insert(
                _Store.TableName.component_releases,
                ["name", "component_id"],  # type: ignore[arg-type]
                [release, comp_id],
            )
        return True

    def raw_add_component(self, component_info: ComponentDict) -> None:
        """Interface method implementation.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.raw_add_component`

        :param component_info: the component information dictionary to add
        """
        if self._raw_add_component(component_info):
            self.connection.commit()

    def add_component_from_store(
        self,
        from_store: StoreReadInterface,
        setup: str,
        name: str = "all",
        platform: str = "all",
        date: str | None = None,
        specname: str | None = None,
    ) -> None:
        """Interface method implementation.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.add_component_from_store`

        :param from_store: the store to retrieve the component from
        :param setup: the build setup name
        :param name: the component name (default: "all")
        :param platform: the platform (default: "all")
        :param date: the build date (default: None)
        :param specname: the spec name (default: None)
        """
        comps = from_store.latest_components(
            setup=setup, date=date, component=name, platform=platform, specname=specname
        )
        if not comps:
            msg = (
                "Cannot find any component matching the following criteria: "
                f"{setup=}, {date=}, {name=}, {platform=}, {specname=}"
            )
            raise StoreError(msg)

        for comp in comps:
            self._raw_add_component(comp)
        self.connection.commit()

    def save(self, filename: Path | str | None = None) -> None:
        """Interface method implementation.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.save`

        :param filename: optional path to save the database to (default: None)
        """
        # Make sure everything is flushed to the database.
        self.connection.commit()
        if filename and filename != self.db_path:
            cp(self.db_path, filename)

    def bulk_update_from_store(
        self, from_store: StoreReadInterface, queries: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Interface method implementation.

        .. seealso::

            :py:meth:`e3.anod.store.interface.LocalStore.bulk_update_from_store`

        :param from_store: the store to retrieve data from
        :param queries: list of query dictionaries to execute
        """
        # List of queries done from store
        queries_done = []
        # Track a list of bid we need inside the database
        required_bids = set()

        local_db_results = []

        for unprocessed_query in queries:
            # First do request preprocessing to ensure that the request is valid from a
            # Store point of view.
            query = unprocessed_query
            if unprocessed_query.get("query", "") == "source":
                query = {"kind": "source", "bid": ""}
                query.update(unprocessed_query)

                if not query["bid"] and "setup" in query:
                    with contextlib.suppress(StoreError):
                        query["bid"] = from_store.get_latest_build_info(
                            setup=query["setup"], date=query.get("date")
                        )["_id"]

                if query.get("bid"):
                    required_bids.add(query["bid"])

            # Then check for entries that are already in the local database
            if query.get("query", "") == "source":
                try:
                    src_info = self.get_source_info(
                        name=query["name"],
                        bid=query["bid"],
                        kind=query["kind"],
                    )
                    # For regular sources consider the query resolved only if
                    # the bid of the returned source correspond to the bid of
                    # the query. For thirdparties source (kind=thirdparty),
                    # checking the presence is enough.
                    if (
                        query["kind"] == "source"
                        and src_info["build"]["_id"] != query["bid"]
                    ):
                        queries_done.append(query)
                    else:
                        local_db_results.append(
                            {"query": query, "msg": "", "response": src_info}
                        )

                except StoreError:
                    # Result is not in the offline db
                    queries_done.append(query)
            else:
                # This is a component query. For the moment we don't know
                # how to cache it.
                queries_done.append(query)

        # Perform online queries

        # Total number of requests
        queries_num = len(queries_done)

        # Compute chunk size and number of chunks
        try:
            chunk_size = int(os.environ.get("E3_CATHOD_BULK_CHUNK_SIZE", "100"))
        except ValueError:
            chunk_size = 100

        if chunk_size <= 0:
            chunk_size = 100

        chunk_num = queries_num // chunk_size + (0 if queries_num % chunk_size else 1)

        logger.info(
            f"Perform {queries_num} queries to Store ({chunk_num} requests of "
            f"size < {chunk_size})"
        )
        all_results = []

        for index, store_queries_chunk in enumerate(
            queries_done[i : i + chunk_size] for i in range(0, queries_num, chunk_size)
        ):
            start_time = time.time()
            logger.debug(f" Query chunk {index + 1}/{chunk_num}")
            results = from_store.bulk_query(store_queries_chunk)
            query_time = time.time() - start_time
            logger.debug(f" Query chunk {index + 1}/{chunk_num} time: {query_time}s")
            all_results.extend(results)

            for result in results:
                if result["response"] is None:
                    continue

                if (
                    result["query"].get("query", "") == "source"
                    or result["query"].get("type", "") == "source"
                ):
                    self.raw_add_file(result["response"])
                else:
                    self.raw_add_component(result["response"])

            for required_bid in required_bids:
                self.add_build_info_from_store(from_store, required_bid)
        return all_results + local_db_results
