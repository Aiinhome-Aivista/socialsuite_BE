from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import os

from app.config import settings
from app.api.v1 import auth, ai, posts, connectors, analytics, media, admin

from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure all tables exist (including llm_connections) and auto-seed admin
    try:
        from app.database import engine, Base, SessionLocal
        import app.models  # load models
        Base.metadata.create_all(bind=engine)
        
        from app.models import User
        from app.core.security import hash_password
        db = SessionLocal()
        admin_email = "admin@socialsuite.com"
        admin_user = db.query(User).filter(User.email == admin_email).first()
        if not admin_user:
            admin_user = User(
                email=admin_email,
                hashed_password=hash_password("Admin@12345"),
                full_name="System Administrator",
                is_active=True,
                is_superadmin=True,
            )
            db.add(admin_user)
            db.commit()
            print(f"[Admin Seed] Created default admin account: {admin_email}")
        else:
            if not admin_user.is_superadmin:
                admin_user.is_superadmin = True
                db.commit()

        # Seed initial platform OAuth credentials from .env if table is empty
        try:
            from app.services.platform_config import seed_configs_from_env
            seeded_count = seed_configs_from_env(db, overwrite=False)
            if seeded_count > 0:
                print(f"[Platform Config Seed] Auto-seeded {seeded_count} platform credentials from .env")
        except Exception as se:
            print(f"[Platform Config Seed] Notice: {se}")

        db.close()
    except Exception as e:
        print(f"[Database Init] Notice: could not initialize database yet ({e})")

    try:
        from app.database import Base, engine
        import app.models  # noqa: F401
        Base.metadata.create_all(bind=engine)
    except Exception as e:
        print(f"Warning: create_all skipped/failed during startup: {e}")
    from app.services.scheduler import start_scheduler
    start_scheduler()
    yield

app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.FRONTEND_ORIGIN.split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

api_prefix = "/api/v1"
app.include_router(auth.router, prefix=api_prefix)
app.include_router(ai.router, prefix=api_prefix)
app.include_router(posts.router, prefix=api_prefix)
app.include_router(connectors.router, prefix=api_prefix)
app.include_router(analytics.router, prefix=api_prefix)
app.include_router(media.router, prefix=api_prefix)
app.include_router(admin.router, prefix=api_prefix)

UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "..", "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


@app.get("/health")
def health():
    return {"status": "ok", "app": settings.APP_NAME, "env": settings.ENV}
