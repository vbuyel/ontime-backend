"""cabinet profiles and record locations

Revision ID: 1b5b69a838d9
Revises: 5015eb1cf839

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "1b5b69a838d9"
down_revision: str | None = "5015eb1cf839"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "media_files",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.CheckConstraint("kind IN ('avatar', 'post', 'highlight')", name=op.f("ck_media_files_kind_known")),
        sa.CheckConstraint("width > 0 AND height > 0", name=op.f("ck_media_files_positive_dimensions")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_media_files_user_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_files")),
    )
    op.create_index(op.f("ix_media_files_user_id"), "media_files", ["user_id"], unique=False)
    op.create_table(
        "profile_highlights",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("cover_media_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.ForeignKeyConstraint(
            ["cover_media_id"], ["media_files.id"], name=op.f("fk_profile_highlights_cover_media_id_media_files")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_profile_highlights_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_profile_highlights")),
    )
    op.create_index(op.f("ix_profile_highlights_user_id"), "profile_highlights", ["user_id"], unique=False)
    op.create_table(
        "profile_posts",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=True),
        sa.Column("caption", sa.Text(), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"], name=op.f("fk_profile_posts_location_id_locations")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_profile_posts_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_profile_posts")),
    )
    op.create_index(op.f("ix_profile_posts_user_id"), "profile_posts", ["user_id"], unique=False)
    op.create_table(
        "user_profiles",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.Text(), nullable=True),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("status_text", sa.Text(), nullable=True),
        sa.Column("avatar_media_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "contacts", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["avatar_media_id"], ["media_files.id"], name=op.f("fk_user_profiles_avatar_media_id_media_files")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_profiles_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_user_profiles")),
    )
    op.create_table(
        "highlight_posts",
        sa.Column("highlight_id", sa.BigInteger(), nullable=False),
        sa.Column("post_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["highlight_id"],
            ["profile_highlights.id"],
            name=op.f("fk_highlight_posts_highlight_id_profile_highlights"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["profile_posts.id"], name=op.f("fk_highlight_posts_post_id_profile_posts"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("highlight_id", "post_id", name=op.f("pk_highlight_posts")),
        sa.UniqueConstraint("highlight_id", "position", name=op.f("uq_highlight_posts_highlight_id")),
    )
    op.create_table(
        "profile_post_media",
        sa.Column("post_id", sa.BigInteger(), nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["media_id"], ["media_files.id"], name=op.f("fk_profile_post_media_media_id_media_files")
        ),
        sa.ForeignKeyConstraint(
            ["post_id"],
            ["profile_posts.id"],
            name=op.f("fk_profile_post_media_post_id_profile_posts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("post_id", "media_id", name=op.f("pk_profile_post_media")),
        sa.UniqueConstraint("post_id", "position", name=op.f("uq_profile_post_media_post_id")),
    )
    op.add_column("records", sa.Column("location_id", sa.BigInteger(), nullable=True))
    op.create_index(op.f("ix_records_location_id"), "records", ["location_id"], unique=False)
    op.create_foreign_key(op.f("fk_records_location_id_locations"), "records", "locations", ["location_id"], ["id"])
    op.execute("""
        WITH single_location AS (
            SELECT staff_id, min(location_id) AS location_id
            FROM staff_locations
            GROUP BY staff_id
            HAVING count(*) = 1
        )
        UPDATE records
        SET location_id = single_location.location_id
        FROM single_location
        WHERE records.staff_id = single_location.staff_id
    """)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("fk_records_location_id_locations"), "records", type_="foreignkey")
    op.drop_index(op.f("ix_records_location_id"), table_name="records")
    op.drop_column("records", "location_id")
    op.drop_table("profile_post_media")
    op.drop_table("highlight_posts")
    op.drop_table("user_profiles")
    op.drop_index(op.f("ix_profile_posts_user_id"), table_name="profile_posts")
    op.drop_table("profile_posts")
    op.drop_index(op.f("ix_profile_highlights_user_id"), table_name="profile_highlights")
    op.drop_table("profile_highlights")
    op.drop_index(op.f("ix_media_files_user_id"), table_name="media_files")
    op.drop_table("media_files")
