"""business card catalog tables and organization fields

Revision ID: e7a4c9b21f08
Revises: d82c6f19a403
Create Date: 2026-12-04 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7a4c9b21f08"
down_revision: str | Sequence[str] | None = "d82c6f19a403"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CITIES = (
    ("Минск", "minsk"),
    ("Гомель", "gomel"),
    ("Брест", "brest"),
    ("Витебск", "vitebsk"),
    ("Гродно", "grodno"),
    ("Могилёв", "mogilev"),
)

CATEGORIES = (
    ("Красота", "beauty", 1),
    ("Медицина и здоровье", "health", 2),
    ("Спорт и фитнес", "sport", 3),
    ("Авто", "auto", 4),
    ("Ремонт и строительство", "repair", 5),
    ("Образование", "education", 6),
    ("Бытовые услуги", "household", 7),
    ("Юридические и финансовые услуги", "legal-finance", 8),
    ("Фото и видео", "photo-video", 9),
    ("Досуг", "leisure", 10),
    ("Животные", "pets", 11),
    ("Прочее", "other", 12),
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
    op.bulk_insert(cities, [{"name": name, "slug": slug} for name, slug in CITIES])

    categories = op.create_table(
        "categories",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("position >= 1", name=op.f("ck_categories_position_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_categories")),
        sa.UniqueConstraint("name", name=op.f("uq_categories_name")),
        sa.UniqueConstraint("slug", name=op.f("uq_categories_slug")),
    )
    op.bulk_insert(categories, [{"name": name, "slug": slug, "position": pos} for name, slug, pos in CATEGORIES])

    op.add_column("organizations", sa.Column("city_id", sa.BigInteger(), nullable=True))
    op.add_column("organizations", sa.Column("description", sa.Text(), server_default="", nullable=False))
    op.create_foreign_key(op.f("fk_organizations_city_id_cities"), "organizations", "cities", ["city_id"], ["id"])
    op.create_check_constraint(
        op.f("ck_organizations_description_length"), "organizations", "char_length(description) <= 2000"
    )

    op.create_table(
        "organization_categories",
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.ForeignKeyConstraint(
            ["category_id"], ["categories.id"], name=op.f("fk_organization_categories_category_id_categories")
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

    op.create_table(
        "photos",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.CheckConstraint("position BETWEEN 0 AND 9", name=op.f("ck_photos_position_range")),
        sa.CheckConstraint("width > 0", name=op.f("ck_photos_width_positive")),
        sa.CheckConstraint("height > 0", name=op.f("ck_photos_height_positive")),
        sa.CheckConstraint("size_bytes > 0 AND size_bytes <= 5242880", name=op.f("ck_photos_size_limit")),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_photos_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_photos")),
        sa.UniqueConstraint("organization_id", "position", name=op.f("uq_photos_organization_id")),
    )

    op.create_table(
        "reviews",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("record_id", sa.BigInteger(), nullable=True),
        sa.Column("client_id", sa.BigInteger(), nullable=True),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("block_reason", sa.Text(), nullable=True),
        sa.Column("complaint_reason", sa.Text(), nullable=True),
        sa.Column("complaint_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name=op.f("ck_reviews_rating_range")),
        sa.CheckConstraint("char_length(text) BETWEEN 1 AND 1000", name=op.f("ck_reviews_text_length")),
        sa.CheckConstraint(
            "status IN ('pending', 'published', 'rejected', 'blocked')", name=op.f("ck_reviews_status_known")
        ),
        sa.ForeignKeyConstraint(
            ["client_id"], ["clients.id"], name=op.f("fk_reviews_client_id_clients"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_reviews_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["record_id"], ["records.id"], name=op.f("fk_reviews_record_id_records"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reviews")),
        sa.UniqueConstraint("record_id", name=op.f("uq_reviews_record_id")),
    )
    op.create_index(
        "ix_reviews_org_published",
        "reviews",
        ["organization_id", "published_at"],
        unique=False,
        postgresql_where=sa.text("status = 'published'"),
    )

    op.create_table(
        "review_replies",
        sa.Column("review_id", sa.BigInteger(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("char_length(text) BETWEEN 1 AND 1000", name=op.f("ck_review_replies_text_length")),
        sa.ForeignKeyConstraint(
            ["review_id"], ["reviews.id"], name=op.f("fk_review_replies_review_id_reviews"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("review_id", name=op.f("pk_review_replies")),
    )


def downgrade() -> None:
    op.drop_table("review_replies")
    op.drop_index("ix_reviews_org_published", table_name="reviews")
    op.drop_table("reviews")
    op.drop_table("photos")
    op.drop_index("uq_organization_categories_primary", table_name="organization_categories")
    op.drop_table("organization_categories")
    op.drop_constraint(op.f("ck_organizations_description_length"), "organizations", type_="check")
    op.drop_constraint(op.f("fk_organizations_city_id_cities"), "organizations", type_="foreignkey")
    op.drop_column("organizations", "description")
    op.drop_column("organizations", "city_id")
    op.drop_table("categories")
    op.drop_table("cities")
