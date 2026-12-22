import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.update({"ENABLE_EVAL_HOOKS": "1", "OPS_PASSWORD": "test-only", "LLM_DISABLED": "1", "DB_PATH": ":memory:", "SESSION_SECRET": "test-only"})

# TEST_DB=remote runs every test against the hosted-database (libSQL over HTTPS) code path, using an in-process fake.
if os.environ.get("TEST_DB") == "remote":
    os.environ.update({"TURSO_DATABASE_URL": "libsql://fake-db.test", "TURSO_AUTH_TOKEN": "test-token"})
    from app import db as _db
    from tests.fake_libsql import FakeLibsql
    _db.REMOTE_TRANSPORT_FACTORY = FakeLibsql
