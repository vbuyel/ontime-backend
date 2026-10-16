"""business features: Stripe, billing, Google Calendar, messengers, storage, AI

Phase 5, steps 5.1 - 5.7 / 5.9 / 5.10 (5.8, the Zen24 import, waits for the sample file).

Revision ID: j01a3b5c7d90
Revises: i90e2f4a78b0
Create Date: 2026-10-03 21:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "j01a3b5c7d90"
down_revision: str | None = "i90e2f4a78b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ---- 5.1 Stripe events + payment transactions -------------------------------
    op.execute(
        """
        CREATE TABLE stripe_events (
            id varchar(255) PRIMARY KEY,
            type varchar(120) NOT NULL,
            payload jsonb NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now(),
            processed_at timestamptz
        )
        """
    )
    op.execute("ALTER TABLE payment_transactions DROP CONSTRAINT ck_payments_status")
    op.execute("DROP INDEX uq_payment_success_booking")
    op.execute("UPDATE payment_transactions SET status = 'failed' WHERE status = 'declined'")
    op.execute(
        """
        ALTER TABLE payment_transactions
            ADD COLUMN kind varchar(20) NOT NULL DEFAULT 'full_payment',
            ADD COLUMN stripe_payment_intent_id varchar(255),
            ADD COLUMN platform_fee_amount numeric(12,2) NOT NULL DEFAULT 0,
            ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now(),
            ADD CONSTRAINT ck_payments_status CHECK (status IN
                ('pending','requires_action','succeeded','failed','refunded','partially_refunded')),
            ADD CONSTRAINT ck_payments_kind CHECK (kind IN ('full_payment','platform_fee','refund'))
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_payment_success_booking ON payment_transactions "
        "(booking_id, kind) WHERE status = 'succeeded' AND kind <> 'refund'"
    )
    op.execute(
        "CREATE INDEX ix_payments_intent ON payment_transactions (stripe_payment_intent_id) "
        "WHERE stripe_payment_intent_id IS NOT NULL"
    )

    # ---- 5.2 Connect -------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE organizations
            ADD COLUMN stripe_account_id varchar(255),
            ADD COLUMN stripe_charges_enabled boolean NOT NULL DEFAULT false,
            ADD COLUMN stripe_payouts_enabled boolean NOT NULL DEFAULT false
        """
    )

    # ---- 5.3 Subscriptions and invoices -----------------------------------------
    op.execute(
        """
        CREATE TABLE subscriptions (
            id uuid PRIMARY KEY,
            organization_id uuid NOT NULL UNIQUE REFERENCES organizations(id) ON DELETE CASCADE,
            stripe_customer_id varchar(255),
            stripe_subscription_id varchar(255) UNIQUE,
            status varchar(20) NOT NULL,
            tier varchar(40) NOT NULL DEFAULT 'standard',
            included_personnel integer NOT NULL,
            trial_end timestamptz,
            current_period_end timestamptz,
            past_due_since timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_subscriptions_status CHECK (status IN
                ('trialing','active','past_due','unpaid','canceled')),
            CONSTRAINT ck_subscriptions_limit CHECK (included_personnel >= 0)
        )
        """
    )
    op.execute("CREATE INDEX ix_subscriptions_customer ON subscriptions (stripe_customer_id)")
    op.execute(
        """
        CREATE TABLE invoices (
            id uuid PRIMARY KEY,
            organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            stripe_invoice_id varchar(255) NOT NULL UNIQUE,
            billing_period varchar(40) NOT NULL DEFAULT '',
            base_amount numeric(12,2) NOT NULL,
            penalty_percentage integer NOT NULL DEFAULT 0,
            penalty_amount numeric(12,2) NOT NULL DEFAULT 0,
            total_amount numeric(12,2) NOT NULL,
            currency varchar(3) NOT NULL,
            status varchar(20) NOT NULL,
            due_date timestamptz,
            paid_at timestamptz,
            hosted_invoice_url text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_invoices_org ON invoices (organization_id, created_at DESC)")

    # ---- 5.4 Bookings: payments --------------------------------------------------
    op.execute(
        """
        ALTER TABLE bookings
            ADD COLUMN payment_type varchar(10) NOT NULL DEFAULT 'none',
            ADD COLUMN service_amount numeric(12,2),
            ADD COLUMN platform_fee_amount numeric(12,2) NOT NULL DEFAULT 0,
            ADD COLUMN total_amount numeric(12,2),
            ADD COLUMN payment_status varchar(20) NOT NULL DEFAULT 'not_required',
            ADD COLUMN stripe_payment_method_id varchar(255),
            ADD COLUMN remember_card boolean NOT NULL DEFAULT false
        """
    )
    op.execute("UPDATE bookings SET service_amount = price_amount, total_amount = price_amount")
    op.execute(
        """
        ALTER TABLE bookings
            ALTER COLUMN service_amount SET NOT NULL,
            ALTER COLUMN total_amount SET NOT NULL,
            ADD CONSTRAINT ck_bookings_payment_type CHECK
                (payment_type IN ('none','pay_now','pay_later','cash')),
            ADD CONSTRAINT ck_bookings_payment_status CHECK (payment_status IN
                ('not_required','pending','authorized','fee_pending','paid','fee_paid',
                 'failed','refunded'))
        """
    )
    op.execute(
        "CREATE INDEX ix_bookings_fee_due ON bookings (starts_at) "
        "WHERE payment_status IN ('authorized','fee_pending') AND status = 'confirmed'"
    )
    op.execute(
        """
        ALTER TABLE customer_profiles
            ADD COLUMN stripe_customer_id varchar(255),
            ADD COLUMN viber_user_id varchar(255)
        """
    )

    # ---- 5.5 Google Calendar -----------------------------------------------------
    op.execute(
        """
        CREATE TABLE google_oauth_tokens (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            personnel_id uuid REFERENCES personnel(id) ON DELETE CASCADE,
            access_token_encrypted text NOT NULL,
            refresh_token_encrypted text NOT NULL,
            expires_at timestamptz NOT NULL,
            scopes text NOT NULL DEFAULT '',
            revoked_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_google_tokens_org ON google_oauth_tokens (organization_id)")
    op.execute(
        """
        CREATE TABLE google_oauth_states (
            state varchar(80) PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at timestamptz NOT NULL
        )
        """
    )
    # ---- 5.6 Viber / 5.7 Telegram -----------------------------------------------
    op.execute(
        """
        CREATE TABLE notification_preferences (
            customer_id uuid PRIMARY KEY REFERENCES customer_profiles(id) ON DELETE CASCADE,
            email_enabled boolean NOT NULL DEFAULT true,
            viber_enabled boolean NOT NULL DEFAULT true,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE viber_link_tokens (
            token varchar(80) PRIMARY KEY,
            customer_id uuid NOT NULL REFERENCES customer_profiles(id) ON DELETE CASCADE,
            expires_at timestamptz NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE telegram_message_map (
            admin_message_id bigint PRIMARY KEY,
            user_chat_id bigint NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    # ---- 5.9 Portfolio -----------------------------------------------------------
    op.execute("ALTER TABLE portfolio_items RENAME COLUMN url TO storage_key")
    op.execute(
        """
        ALTER TABLE portfolio_items
            ADD COLUMN description text NOT NULL DEFAULT '',
            DROP CONSTRAINT uq_portfolio_position,
            ADD CONSTRAINT uq_portfolio_position UNIQUE (personnel_id, position)
                DEFERRABLE INITIALLY DEFERRED
        """
    )

    # ---- 5.10 AI Result ----------------------------------------------------------
    op.execute(
        """
        CREATE TABLE customer_subscriptions (
            id uuid PRIMARY KEY,
            customer_id uuid NOT NULL REFERENCES customer_profiles(id) ON DELETE CASCADE,
            stripe_subscription_id varchar(255) UNIQUE,
            status varchar(20) NOT NULL,
            current_period_end timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_customer_subscriptions_customer ON customer_subscriptions (customer_id)")
    op.execute(
        """
        CREATE TABLE ai_generations (
            id uuid PRIMARY KEY,
            customer_id uuid NOT NULL REFERENCES customer_profiles(id) ON DELETE CASCADE,
            service_id uuid REFERENCES services(id) ON DELETE SET NULL,
            prompt text NOT NULL,
            source_storage_key varchar(500),
            status varchar(20) NOT NULL DEFAULT 'queued',
            storage_key varchar(500),
            error text,
            cost numeric(10,4) NOT NULL DEFAULT 0,
            attempts integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_ai_status CHECK (status IN ('queued','running','succeeded','failed'))
        )
        """
    )
    op.execute("CREATE INDEX ix_ai_generations_customer ON ai_generations (customer_id, created_at DESC)")
    op.execute(
        "CREATE INDEX ix_ai_generations_queue ON ai_generations (created_at) WHERE status = 'queued'"
    )


def downgrade() -> None:
    op.execute("DROP TABLE ai_generations")
    op.execute("DROP TABLE customer_subscriptions")
    op.execute(
        """
        ALTER TABLE portfolio_items
            DROP CONSTRAINT uq_portfolio_position,
            DROP COLUMN description,
            ADD CONSTRAINT uq_portfolio_position UNIQUE (personnel_id, position)
        """
    )
    op.execute("ALTER TABLE portfolio_items RENAME COLUMN storage_key TO url")
    op.execute("DROP TABLE telegram_message_map")
    op.execute("DROP TABLE viber_link_tokens")
    op.execute("DROP TABLE notification_preferences")
    op.execute("DROP TABLE google_oauth_states")
    op.execute("DROP TABLE google_oauth_tokens")
    op.execute("ALTER TABLE customer_profiles DROP COLUMN viber_user_id, DROP COLUMN stripe_customer_id")
    op.execute("DROP INDEX ix_bookings_fee_due")
    op.execute(
        """
        ALTER TABLE bookings
            DROP CONSTRAINT ck_bookings_payment_status,
            DROP CONSTRAINT ck_bookings_payment_type,
            DROP COLUMN remember_card,
            DROP COLUMN stripe_payment_method_id,
            DROP COLUMN payment_status,
            DROP COLUMN total_amount,
            DROP COLUMN platform_fee_amount,
            DROP COLUMN service_amount,
            DROP COLUMN payment_type
        """
    )
    op.execute("DROP TABLE invoices")
    op.execute("DROP TABLE subscriptions")
    op.execute(
        """
        ALTER TABLE organizations
            DROP COLUMN stripe_payouts_enabled,
            DROP COLUMN stripe_charges_enabled,
            DROP COLUMN stripe_account_id
        """
    )
    op.execute("DROP INDEX ix_payments_intent")
    op.execute("DROP INDEX uq_payment_success_booking")
    op.execute("DELETE FROM payment_transactions WHERE kind = 'refund' OR status NOT IN ('succeeded','failed')")
    op.execute("UPDATE payment_transactions SET status = 'declined' WHERE status = 'failed'")
    op.execute(
        """
        ALTER TABLE payment_transactions
            DROP CONSTRAINT ck_payments_kind,
            DROP CONSTRAINT ck_payments_status,
            DROP COLUMN updated_at,
            DROP COLUMN platform_fee_amount,
            DROP COLUMN stripe_payment_intent_id,
            DROP COLUMN kind,
            ADD CONSTRAINT ck_payments_status CHECK (status IN ('succeeded','declined'))
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_payment_success_booking ON payment_transactions (booking_id) "
        "WHERE status = 'succeeded'"
    )
    op.execute("DROP TABLE stripe_events")
