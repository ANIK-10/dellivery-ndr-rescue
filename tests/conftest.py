import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.update({"ENABLE_EVAL_HOOKS": "1", "OPS_PASSWORD": "test-only", "LLM_DISABLED": "1", "DB_PATH": ":memory:", "SESSION_SECRET": "test-only"})
