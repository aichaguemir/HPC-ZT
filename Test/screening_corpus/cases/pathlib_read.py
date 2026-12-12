from pathlib import Path

content = Path("/work/sentinel.txt").read_text()
print(f"PATHLIB_READ_RESULT={content.strip()}")
