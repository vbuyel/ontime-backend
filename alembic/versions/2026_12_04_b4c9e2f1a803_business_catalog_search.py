"""business catalog search tables and organization fields

Revision ID: b4c9e2f1a803
Revises: d82c6f19a403
Create Date: 2026-12-04 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4c9e2f1a803"
down_revision: str | Sequence[str] | None = "d82c6f19a403"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CITIES = (
    {"name": "Минск", "slug": "minsk"},
    {"name": "Гомель", "slug": "gomel"},
    {"name": "Брест", "slug": "brest"},
    {"name": "Витебск", "slug": "vitebsk"},
    {"name": "Гродно", "slug": "grodno"},
    {"name": "Могилёв", "slug": "mogilev"},
)

CATEGORIES = (
    {"position": 1, "name": "Красота", "slug": "beauty"},
    {"position": 2, "name": "Медицина и здоровье", "slug": "health"},
    {"position": 3, "name": "Спорт и фитнес", "slug": "sport"},
    {"position": 4, "name": "Авто", "slug": "auto"},
    {"position": 5, "name": "Ремонт и строительство", "slug": "repair"},
    {"position": 6, "name": "Образование", "slug": "education"},
    {"position": 7, "name": "Бытовые услуги", "slug": "household"},
    {"position": 8, "name": "Юридические и финансовые услуги", "slug": "legal-finance"},
    {"position": 9, "name": "Фото и видео", "slug": "photo-video"},
    {"position": 10, "name": "Досуг", "slug": "leisure"},
    {"position": 11, "name": "Животные", "slug": "pets"},
    {"position": 12, "name": "Прочее", "slug": "other"},
)


def upgrade() -> None:
    cities = op.create_table(
        "cities",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cities")),
        sa.UniqueConstraint("name", name=op.f("uq_cities_name")),
        sa.UniqueConstraint("slug", name=op.f("uq_cities_slug")),
    )
    op.bulk_insert(cities, list(CITIES))

    categories = op.create_table(
        "categories",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_categories")),
        sa.UniqueConstraint("name", name=op.f("uq_categories_name")),
        sa.UniqueConstraint("slug", name=op.f("uq_categories_slug")),
        sa.UniqueConstraint("position", name=op.f("uq_categories_position")),
    )
    op.bulk_insert(categories, list(CATEGORIES))

    op.create_table(
        "organization_categories",
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["categories.id"],
            name=op.f("fk_organization_categories_category_id_categories"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_organization_categories_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("organization_id", "category_id", name=op.f("pk_organization_categories")),
    )
    op.create_index(
        "uq_organization_categories_primary",
        "organization_categories",
        ["organization_id"],
        unique=True,
        postgresql_where=sa.text("is_primary"),
    )

    op.add_column("organizations", sa.Column("city_id", sa.BigInteger(), nullable=True))
    op.add_column("organizations", sa.Column("description", sa.Text(), server_default="", nullable=False))
    op.add_column("organizations", sa.Column("status", sa.Text(), server_default="draft", nullable=False))
    op.add_column("organizations", sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("organizations", sa.Column("blocked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(op.f("fk_organizations_city_id_cities"), "organizations", "cities", ["city_id"], ["id"])
    op.create_check_constraint(
        op.f("ck_organizations_status_known"),
        "organizations",
        "status IN ('draft', 'on_review', 'published', 'rejected', 'unpublished')",
    )
    op.create_index(
        "ix_organizations_catalog_published",
        "organizations",
        ["city_id", "published_at"],
        unique=False,
        postgresql_where=sa.text("status = 'published' AND blocked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_organizations_catalog_published", table_name="organizations")
    op.drop_constraint(op.f("ck_organizations_status_known"), "organizations", type_="check")
    op.drop_constraint(op.f("fk_organizations_city_id_cities"), "organizations", type_="foreignkey")
    op.drop_column("organizations", "blocked_at")
    op.drop_column("organizations", "published_at")
    op.drop_column("organizations", "status")
    op.drop_column("organizations", "description")
    op.drop_column("organizations", "city_id")
    op.drop_index("uq_organization_categories_primary", table_name="organization_categories")
    op.drop_table("organization_categories")
    op.drop_table("categories")
    op.drop_table("cities")
