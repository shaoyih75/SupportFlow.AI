import os

from dotenv import load_dotenv

load_dotenv()  # reads backend/.env if present; real environment variables win

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://supportflow:supportflow@localhost:5432/supportflow"
)

# JWT signing key. The default is for local development only: anyone who knows it can
# forge tokens, so production must set a long random JWT_SECRET_KEY outside the code.
JWT_SECRET_KEY = os.environ.get("JWT_SECRET_KEY", "dev-only-insecure-secret-change-me-0123456789")
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.environ.get("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))

# Class 6 opening demo only: mounts a deliberately insecure ticket endpoint (IDOR).
# Never enable outside a local classroom demo.
ENABLE_IDOR_DEMO = os.environ.get("ENABLE_IDOR_DEMO") == "1"

# ---------- S3 (document file storage) ----------
# Defaults point at the local S3 from docker compose. For real AWS: set S3_ENDPOINT_URL to an
# empty value and leave the two keys unset, so boto3 uses your normal AWS credentials (AWS_PROFILE etc.).
S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL", "http://localhost:4566") or None
S3_REGION = os.environ.get("S3_REGION", "us-east-1")
S3_BUCKET = os.environ.get("S3_BUCKET", "supportflow-documents")
S3_ACCESS_KEY_ID = os.environ.get("S3_ACCESS_KEY_ID", "test" if S3_ENDPOINT_URL else "") or None
S3_SECRET_ACCESS_KEY = os.environ.get("S3_SECRET_ACCESS_KEY", "test" if S3_ENDPOINT_URL else "") or None

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MiB: the real file size limit
UPLOAD_URL_EXPIRES_SECONDS = 300  # a presigned upload is valid for 5 minutes

# ---------- Redis (cache + rate limiting) ----------
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
# Short on purpose: when Redis is down, a request should fall back quickly, not hang.
REDIS_TIMEOUT_SECONDS = 0.3

# How long a cached value may be stale if an invalidation is missed.
CACHE_TTL_SECONDS = int(os.environ.get("CACHE_TTL_SECONDS", "30"))

# Per user, per workspace. Teaching values; a real quota is a product decision.
AI_ANSWER_LIMIT = int(os.environ.get("AI_ANSWER_LIMIT", "3"))
AI_ANSWER_WINDOW_SECONDS = int(os.environ.get("AI_ANSWER_WINDOW_SECONDS", "10"))
