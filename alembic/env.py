"""Alembic migration environment resolving DATABASE_URL cleanly from application configuration."""

from logging.config import fileConfig
import os
import sys

from alembic import context

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config as app_config  # noqa: E402
from db.database import create_smart_engine  # noqa: E402
from db.models import metadata as target_metadata  # noqa: E402

alembic_cfg = context.config
if alembic_cfg.config_file_name is not None:
    fileConfig(alembic_cfg.config_file_name)


def _resolve_url() -> str:
    return (
        alembic_cfg.attributes.get("target_url")
        or (alembic_cfg.get_main_option("sqlalchemy.url") or "").strip()
        or app_config.get_database_url()
    )


def run_migrations_offline() -> None:
    url = _resolve_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=url.startswith("sqlite:"),
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _resolve_url()
    connectable = create_smart_engine(url)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=url.startswith("sqlite:"),
        )
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
