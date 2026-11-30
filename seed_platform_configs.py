"""
Standalone utility to seed platform OAuth credentials from .env into MySQL database.

Usage:
    python seed_platform_configs.py
"""
import sys
import os

# Ensure project root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from app.database import Base, engine, SessionLocal
import app.models  # Registers PlatformOAuthConfig on Base
from app.services.platform_config import seed_configs_from_env, get_all_configs_for_admin


def main():
    print("--- Social Suite Platform Credentials Migration Utility ---")
    print("Step 1: Ensuring all database tables exist...")
    Base.metadata.create_all(bind=engine)
    print("✓ Tables verified.")

    db = SessionLocal()
    try:
        print("Step 2: Migrating credentials from .env into platform_oauth_configs table...")
        count = seed_configs_from_env(db, overwrite=True)
        print(f"✓ Processed {count} platform credentials from .env.")

        print("\nStep 3: Current Database Configuration Status:")
        configs = get_all_configs_for_admin(db)
        for cfg in configs:
            plat = cfg['platform'].upper()
            status = "CONFIGURED" if (cfg['client_id'] and (cfg['has_secret'] or plat == "GOOGLE_AUTH")) else "EMPTY"
            active = "ACTIVE" if cfg['is_active'] else "INACTIVE"
            source = cfg['source'].upper()
            secret_preview = cfg['client_secret_masked'] or "(none)"
            print(f"  • [{plat}] Status: {status} | {active} | Source: {source} | Secret: {secret_preview}")

        print("\nMigration completed successfully! You can now manage these directly from the Admin Panel.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
