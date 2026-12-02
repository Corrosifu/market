"""Ajoute les rôles S6 à la contrainte des comptes utilisateurs."""
from alembic import op

revision = "0002_user_roles"
down_revision = "0001_users"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("users_role", "users", schema="auth", type_="check")
    op.create_check_constraint(
        "users_role", "users",
        "role IN ('client', 'seller', 'ops', 'admin', 'catalog_manager', 'analyst', 'logistics', 'customer')",
        schema="auth",
    )


def downgrade() -> None:
    op.drop_constraint("users_role", "users", schema="auth", type_="check")
    # PostgreSQL refuse le retour arrière si des comptes portent encore les nouveaux rôles.
    op.create_check_constraint("users_role", "users", "role IN ('client', 'seller', 'ops')", schema="auth")
