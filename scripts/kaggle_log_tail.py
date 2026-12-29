"""Print why the last Kaggle run failed: the error lines and the end of its log.

Kaggle logs are JSON lists of {"stream_name", "time", "data"}. The Actions log
is public, so anything that looks like a key is masked.
"""
import json
import pathlib
import re
import sys

SECRET = re.compile(r"\b(?:hf_|KGAT_|gh[pousr]_|github_pat_|AIza|sk-)[A-Za-z0-9_\-]{6,}")
ERROR = re.compile(r"Error\b|Exception\b|Traceback|HF_TOKEN|secret", re.I)


def lines(path: pathlib.Path) -> list[str]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        raw = "".join(str(e.get("data", "")) for e in json.loads(raw))
    except (ValueError, AttributeError):
        pass
    raw = re.sub(r"\x1b\[[0-9;]*m", "", SECRET.sub("***", raw)).replace("::", ": :")
    return [line.rstrip()[:300] for line in raw.splitlines() if line.strip()]


def main() -> None:
    logs = sorted(pathlib.Path(sys.argv[1]).rglob("*.log"))
    if not logs:
        print("Kaggle kaydı indirilemedi.")
    for path in logs:
        text = lines(path)
        print(f"== {path.name}: {len(text)} satır; hata satırları:")
        print("\n".join([t for t in text if ERROR.search(t)][-25:]))
        print("== son 40 satır:")
        print("\n".join(text[-40:]))


if __name__ == "__main__":
    main()
