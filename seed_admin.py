r"""
Standalone script to create database tables and seed the Superadmin account.
Run with:
    cd socialsuite_BE
    .\venv\Scripts\python seed_admin.py
"""
import sys
import os

# Ensure app is on python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.database import Base, engine, SessionLocal
import app.models as models  # noqa: F401
from app.models import User
from app.core.security import hash_password


def seed_admin():
    print("1. Ensuring all database tables exist...")
    try:
        Base.metadata.create_all(bind=engine)
        print("   Database tables verified/created successfully.")
    except Exception as e:
        print(f"   Error connecting to MySQL: {e}")
        print("   Please make sure your MySQL server is running on 127.0.0.1:3306.")
        return False

    print("\n2. Checking Superadmin account...")
    db = SessionLocal()
    try:
        admin_email = "admin@socialsuite.com"
        admin_pwd_plain = "Admin@12345"
        
        user = db.query(User).filter(User.email == admin_email).first()
        if not user:
            user = User(
                email=admin_email,
                hashed_password=hash_password(admin_pwd_plain),
                full_name="System Administrator",
                is_active=True,
                is_superadmin=True,
            )
            db.add(user)
            db.commit()
            print(f"   [SUCCESS] Created new Superadmin:")
        else:
            user.is_superadmin = True
            user.is_active = True
            user.hashed_password = hash_password(admin_pwd_plain)
            db.commit()
            print(f"   [SUCCESS] Updated existing Superadmin:")

        print(f"   ----------------------------------------")
        print(f"   Email/Username: {admin_email}")
        print(f"   Password:       {admin_pwd_plain}")
        print(f"   Encrypted Hash: {user.hashed_password[:30]}...")
        print(f"   is_superadmin:  {user.is_superadmin}")
        print(f"   ----------------------------------------")
        return True
    except Exception as e:
        print(f"   [ERROR] Failed to seed admin: {e}")
        return False
    finally:
        db.close()


if __name__ == "__main__":
    seed_admin()
