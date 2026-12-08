"""Optional adapter smoke, synthetic source only; no reviewed code executes."""
import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from daddy_reviews.compiled_semantic import index_compiled
from daddy_reviews.ts_semantic import index_typescript

out = []
with TemporaryDirectory(prefix="daddy-m00-toolchains-") as directory:
    root = Path(directory)
    (root / "Service.java").write_text("public class Service { public static int total(int x) { return x + 1; } }\n")
    (root / "Caller.java").write_text("public class Caller { public int call() { return Service.total(1); } }\n")
    start = time.monotonic()
    result = index_compiled(root, "java", "Service.java", "Service.total")
    out.append({"probe": "java_synthetic_caller", "elapsed_seconds": round(time.monotonic() - start, 3), "result": result})
    (root / "app.ts").write_text("export function total(x: number) { return x + 1; }\n")
    result = index_typescript(root, "app.ts", "total")
    out.append({"probe": "typescript_without_optional_compiler", "result": result})
print(json.dumps(out, indent=2))
