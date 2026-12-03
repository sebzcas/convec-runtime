from sqlalchemy.orm.session import Session
import sqlalchemy.dialects
import contextlib
import typing
import uuid

from orm.base_model import BaseModel


@contextlib.contextmanager
def new_session(
        db_or_model_class: typing.Type[BaseModel] | str, transactional: bool = False
) -> typing.Generator[Session, None, None]:
    """
    // commit and rollback manually
    with new_session(Model) as session:
        try:
            result = session.execute(stmt)
            session.commit()
        except Exception as e:
            session.rollback()

    // commit automatically when session exits, rollback when error occurs
    with new_session(Model, transactional=True) as session:
        result = session.execute(stmt)

    :param db_or_model_class: database name or model class
    :param transactional: whether to start a transaction
    :return:
    """
    database = db_or_model_class.__database__ if hasattr(db_or_model_class, "__database__") else db_or_model_class

    from global_context import get_global_context
    g_ctx = get_global_context()
    if (DBSession := g_ctx.db_sessions.get(database)) is None:
        raise RuntimeError(f"No session factory found for database {database}")

    session = DBSession()
    try:
        if transactional:
            with session.begin():
                yield session
        else:
            yield session
    finally:
        session.close()


def get_dialect_component(dialect_name: str, component_name: str):
    dialect_modules = {
        "postgresql": sqlalchemy.dialects.postgresql,
        "mysql": sqlalchemy.dialects.mysql,
        "sqlite": sqlalchemy.dialects.sqlite,
        "mssql": sqlalchemy.dialects.mssql,
        "oracle": sqlalchemy.dialects.oracle,
    }

    dialect_module = dialect_modules.get(dialect_name)
    if dialect_module is None:
        raise ValueError(f'unsupported dialect "{dialect_name}"')

    component = getattr(dialect_module, component_name, None)
    if component is None:
        raise ValueError(f'component "{component_name}" not found in dialect "{dialect_name}"')

    return component


class RecordNotFoundError(Exception):
    """Raised when the requested database record does not exist."""


class ModelCRUD:

    # ------------------------------------------------------------------
    # Internal Utilities
    # ------------------------------------------------------------------

    @staticmethod
    def _run(
            model_class: typing.Type[BaseModel],
            callback: typing.Callable[[Session], BaseModel | typing.Sequence[BaseModel]]
    ) -> BaseModel | typing.Sequence[BaseModel]:
        with new_session(model_class, transactional=True) as session:
            result = callback(session)
            session.flush()
            session.expunge_all()
            return result

    @staticmethod
    def _inspect(model_object: BaseModel):
        state = sqlalchemy.inspect(model_object, raiseerr=False)
        if state is None or not hasattr(state, "mapper"):
            raise TypeError("model_object must be a SQLAlchemy ORM model instance")
        return state

    @staticmethod
    def _get_primary_key_columns(model_class: typing.Type[BaseModel]) -> list:
        return list(sqlalchemy.inspect(model_class).primary_key)

    @staticmethod
    def _get_primary_key_names(model_class: typing.Type[BaseModel]) -> list[str]:
        return [column.key for column in ModelCRUD._get_primary_key_columns(model_class)]

    @staticmethod
    def _get_identity(model_object: BaseModel) -> tuple:
        state = ModelCRUD._inspect(model_object)

        if state.identity is not None:
            return state.identity

        primary_key_columns = ModelCRUD._get_primary_key_columns(type(model_object))
        identity = tuple(getattr(model_object, column.key) for column in primary_key_columns)
        if any(value is None for value in identity):
            raise ValueError("Model instance has no valid primary key")

        return identity

    @staticmethod
    def _get_identity_filter(model_class: typing.Type[BaseModel], identity: tuple):
        primary_key_columns = ModelCRUD._get_primary_key_columns(model_class)
        return sqlalchemy.and_(*[column == value for column, value in zip(primary_key_columns, identity)])

    @staticmethod
    def _get_record(model_object: BaseModel) -> dict:
        state = ModelCRUD._inspect(model_object)
        return {
            attribute.key: getattr(model_object, attribute.key)
            for attribute in state.mapper.column_attrs
            if state.attrs[attribute.key].history.has_changes()
        }

    @staticmethod
    def _get_changed_record(model_object: BaseModel) -> dict:
        state = ModelCRUD._inspect(model_object)
        return {
            attribute.key: getattr(model_object, attribute.key)
            for attribute in state.mapper.column_attrs
            if state.attrs[attribute.key].history.has_changes()
        }

    @staticmethod
    def _get_column(model_class: typing.Type[BaseModel], column_name: str):
        mapper = sqlalchemy.inspect(model_class)
        if column_name not in mapper.column_attrs:
            raise ValueError(f"Invalid column: {column_name}")
        return getattr(model_class, column_name)

    @staticmethod
    def _get_dialect(session: Session, model_class: typing.Type[BaseModel]) -> str:
        return session.get_bind(mapper=model_class).dialect.name

    @staticmethod
    def _validate_model(model_class: typing.Type[BaseModel], model_object: BaseModel):
        if not isinstance(model_object, model_class):
            raise TypeError(f"Expected an instance of {model_class.__name__}")
        return ModelCRUD._inspect(model_object)

    @staticmethod
    def _validate_transient(model_class: typing.Type[BaseModel], model_object: BaseModel):
        state = ModelCRUD._validate_model(model_class, model_object)
        if not state.transient:
            raise ValueError("Insert requires a transient model instance")

    # ------------------------------------------------------------------
    # Insert
    # ------------------------------------------------------------------

    @staticmethod
    def insert(model_class: typing.Type[BaseModel], model_object: BaseModel):
        ModelCRUD._validate_transient(model_class, model_object)

        def operation(session: Session):
            session.add(model_object)
            session.flush()
            return model_object

        return ModelCRUD._run(model_class, operation)

    # ------------------------------------------------------------------
    # Bulk Insert
    # ------------------------------------------------------------------

    @staticmethod
    def bulk_insert(
            model_class: typing.Type[BaseModel], model_objects: typing.Sequence[BaseModel]
    ) -> typing.Sequence[BaseModel]:
        model_objects = list(model_objects)

        for model_object in model_objects:
            ModelCRUD._validate_transient(model_class, model_object)

        def operation(session: Session):
            session.add_all(model_objects)
            session.flush()
            return model_objects

        return ModelCRUD._run(model_class, operation)

    # ------------------------------------------------------------------
    # PostgreSQL Upsert
    # ------------------------------------------------------------------

    @staticmethod
    def _build_pg_upsert_statement(
            model_class: typing.Type[BaseModel], model_object: BaseModel,
            index_elements: str | typing.Sequence[str] = "id", update_columns: typing.Sequence[str] | None = None
    ):
        if isinstance(index_elements, str):
            index_elements = [index_elements]
        else:
            index_elements = list(index_elements)

        if not index_elements:
            raise ValueError("index_elements cannot be empty")

        record = ModelCRUD._get_record(model_object)

        primary_key_columns = ModelCRUD._get_primary_key_columns(model_class)

        for column in primary_key_columns:
            if column.key not in record or record[column.key] is None:
                if column.type.python_type is not uuid.UUID:
                    raise ValueError(f"Cannot automatically generate primary key for non-UUID column: {column.key}")

                value = uuid.uuid4()
                setattr(model_object, column.key, value)
                record[column.key] = value

        conflict_columns = [ModelCRUD._get_column(model_class, column_name) for column_name in index_elements]

        if not set(index_elements).issubset(record):
            raise ValueError("All conflict columns must have values")

        if update_columns is None:
            this_update_columns = [column_name for column_name in record if column_name not in index_elements]
        else:
            this_update_columns = list(update_columns)

        for column_name in this_update_columns:
            ModelCRUD._get_column(model_class, column_name)

        if set(this_update_columns) & set(index_elements):
            raise ValueError("Conflict columns cannot be included in update_columns")

        statement = sqlalchemy.dialects.postgresql.insert(model_class).values(**record)

        if this_update_columns:
            update_values = {
                column_name: getattr(statement.excluded, column_name)
                for column_name in this_update_columns
            }
            statement = statement.on_conflict_do_update(index_elements=conflict_columns, set_=update_values)
        else:
            statement = statement.on_conflict_do_nothing(index_elements=conflict_columns)

        return statement.returning(model_class)

    @staticmethod
    def upsert(
            model_class: typing.Type[BaseModel], model_object: BaseModel,
            index_elements: str | typing.Sequence[str] = "id", update_columns: typing.Sequence[str] | None = None
    ):
        ModelCRUD._validate_model(model_class, model_object)

        def operation(session: Session):
            if ModelCRUD._get_dialect(session, model_class) != "postgresql":
                raise NotImplementedError("Upsert currently supports PostgreSQL only")

            statement = ModelCRUD._build_pg_upsert_statement(model_class, model_object, index_elements, update_columns)
            return session.scalars(statement).first()

        return ModelCRUD._run(model_class, operation)

    # ------------------------------------------------------------------
    # PostgreSQL Bulk Upsert
    # ------------------------------------------------------------------

    @staticmethod
    def pg_bulk_upsert(
            model_class: typing.Type[BaseModel], model_objects: typing.Sequence[BaseModel],
            index_elements: str | typing.Sequence[str] = "id", update_columns: typing.Sequence[str] | None = None
    ):
        model_objects = list(model_objects)

        for model_object in model_objects:
            ModelCRUD._validate_model(model_class, model_object)

        def operation(session: Session):
            if ModelCRUD._get_dialect(session, model_class) != "postgresql":
                raise NotImplementedError("pg_bulk_upsert requires PostgreSQL")

            if not model_objects:
                return []

            if isinstance(index_elements, str):
                this_index_elements = [index_elements]
            else:
                this_index_elements = list(index_elements)

            if not this_index_elements:
                raise ValueError("index_elements cannot be empty")

            primary_key_columns = ModelCRUD._get_primary_key_columns(model_class)
            records = []

            for this_model_object in model_objects:
                record = ModelCRUD._get_record(this_model_object)

                for column in primary_key_columns:
                    if column.key not in record or record[column.key] is None:
                        if column.type.python_type is not uuid.UUID:
                            raise ValueError(
                                f"Cannot automatically generate primary key for non-UUID column: {column.key}")

                        value = uuid.uuid4()
                        setattr(this_model_object, column.key, value)
                        record[column.key] = value

                if not set(this_index_elements).issubset(record):
                    raise ValueError("All conflict columns must have values")

                records.append(record)

            record_keys = set(records[0])

            if any(set(record) != record_keys for record in records):
                raise ValueError("All models must contain the same explicitly assigned fields")

            conflict_columns = [ModelCRUD._get_column(model_class, column_name) for column_name in this_index_elements]

            if update_columns is None:
                this_update_columns = [column_name for column_name in records[0] if
                                       column_name not in this_index_elements]
            else:
                this_update_columns = list(update_columns)

            for column_name in this_update_columns:
                ModelCRUD._get_column(model_class, column_name)

            if set(this_update_columns) & set(this_index_elements):
                raise ValueError("Conflict columns cannot be included in update_columns")

            statement = sqlalchemy.dialects.postgresql.insert(model_class).values(records)

            if this_update_columns:
                update_values = {
                    column_name: getattr(statement.excluded, column_name)
                    for column_name in this_update_columns
                }
                statement = statement.on_conflict_do_update(index_elements=conflict_columns, set_=update_values)
            else:
                statement = statement.on_conflict_do_nothing(index_elements=conflict_columns)

            statement = statement.returning(model_class).execution_options(populate_existing=True)
            return session.scalars(statement).all()

        return ModelCRUD._run(model_class, operation)

    # ------------------------------------------------------------------
    # Update
    # ------------------------------------------------------------------

    @staticmethod
    def update(model_class: typing.Type[BaseModel], model_object: BaseModel):
        ModelCRUD._validate_model(model_class, model_object)

        ModelCRUD._inspect(model_object)
        identity = ModelCRUD._get_identity(model_object)
        record = ModelCRUD._get_changed_record(model_object)

        primary_key_names = ModelCRUD._get_primary_key_names(model_class)

        for column_name in primary_key_names:
            record.pop(column_name, None)

        if not record:
            raise ValueError("No changed fields found for update")

        def operation(session: Session):
            condition = ModelCRUD._get_identity_filter(model_class, identity)
            instance = session.scalars(sqlalchemy.select(model_class).where(condition)).first()
            if instance is None:
                raise LookupError(f"{model_class.__name__} record not found: {identity}")

            for this_column_name, value in record.items():
                if this_column_name not in sqlalchemy.inspect(model_class).column_attrs:
                    raise ValueError(f"Invalid column: {this_column_name}")
                setattr(instance, this_column_name, value)

            session.flush()
            return instance

        return ModelCRUD._run(model_class, operation)

    # ------------------------------------------------------------------
    # Bulk Update
    # ------------------------------------------------------------------

    @staticmethod
    def bulk_update(model_class: typing.Type[BaseModel], model_objects: typing.Sequence[BaseModel]):
        model_objects = list(model_objects)

        if not model_objects:
            return []

        primary_key_names = ModelCRUD._get_primary_key_names(model_class)
        records = []

        for model_object in model_objects:
            ModelCRUD._validate_model(model_class, model_object)

            identity = ModelCRUD._get_identity(model_object)
            record = ModelCRUD._get_changed_record(model_object)

            for column_name in primary_key_names:
                record.pop(column_name, None)

            if not record:
                raise ValueError("No changed fields found for bulk update")

            for column_name, value in zip(primary_key_names, identity):
                record[column_name] = value

            records.append(record)

        groups = dict()

        for record in records:
            update_fields = tuple(sorted(key for key in record if key not in primary_key_names))
            groups.setdefault(update_fields, []).append(record)

        def operation(session: Session):
            for group_records in groups.values():
                session.execute(sqlalchemy.update(model_class), group_records)

            identities = [
                tuple(this_record[this_column_name] for this_column_name in primary_key_names)
                for this_record in records
            ]
            conditions = [
                ModelCRUD._get_identity_filter(model_class, this_identity)
                for this_identity in identities
            ]
            instances = session.scalars(
                sqlalchemy.select(model_class)
                .where(sqlalchemy.or_(*conditions))
                .execution_options(populate_existing=True)
            ).all()

            instance_map = {ModelCRUD._get_identity(instance): instance for instance in instances}
            if len(instance_map) != len(identities):
                raise LookupError("Some records were not found during bulk update")

            return [instance_map[this_identity] for this_identity in identities]

        return ModelCRUD._run(model_class, operation)

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------

    @staticmethod
    def delete(model_class: typing.Type[BaseModel], model_object: BaseModel):
        ModelCRUD._validate_model(model_class, model_object)
        identity = ModelCRUD._get_identity(model_object)

        def operation(session: Session):
            condition = ModelCRUD._get_identity_filter(model_class, identity)
            instance = session.scalars(sqlalchemy.select(model_class).where(condition)).first()
            if instance is None:
                raise LookupError(f"{model_class.__name__} record not found: {identity}")

            session.delete(instance)
            session.flush()
            return instance

        return ModelCRUD._run(model_class, operation)

    # ------------------------------------------------------------------
    # Bulk Delete
    # ------------------------------------------------------------------

    @staticmethod
    def bulk_delete(model_class: typing.Type[BaseModel], *whereclause):
        if not whereclause:
            raise ValueError("At least one WHERE condition is required")

        def operation(session: Session):
            instances = session.scalars(
                sqlalchemy.select(model_class).where(*whereclause)
            ).all()

            for instance in instances:
                session.delete(instance)

            session.flush()
            return instances

        return ModelCRUD._run(model_class, operation)


if __name__ == '__main__':
    ...
    # import time
    #
    # from orm.models.cloud import AssetServer
    # from global_context import init_global_context
    # init_global_context("local", "", "", ["shenyang"])

    # assetServer = ModelCRUD.insert(AssetServer, AssetServer(platform_name="o1"))
    # print("inserted", assetServer.dict())
    #
    # assetServer = ModelCRUD.upsert(AssetServer, AssetServer(platform_name="o5"))
    # print("upsert-ed", assetServer.dict())
    #
    # assetServer.biz_status = "ACTIVE"
    # ModelCRUD.update(AssetServer, assetServer)
    # print("updated", assetServer.dict())
    #
    # time.sleep(10)
    # ModelCRUD.delete(AssetServer, assetServer)
    # print("deleted", assetServer.dict())
    # exit()

    # assetServers = ModelCRUD.bulk_insert(AssetServer, [
    #     AssetServer(platform_name="o2"),
    #     AssetServer(platform_name="o3")
    # ])
    # print("bulk inserted", assetServers)
    #
    # time.sleep(10)
    # for thisAssetServer in list(assetServers):
    #     thisAssetServer.biz_status = AssetServer.BizStatus.DECOMMISSIONED
    # ModelCRUD.bulk_update(AssetServer, assetServers)
    # print("bulk updated")
    #
    # time.sleep(10)
    # task_executions = ModelCRUD.bulk_delete(
    #     AssetServer, AssetServer.biz_status == AssetServer.BizStatus.DECOMMISSIONED
    # )
    # print("bulk deleted")
