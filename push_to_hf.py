import os, glob
from huggingface_hub import HfApi

token = os.getenv("HF_TOKEN")
api = HfApi(token=token)

repo_id = "khan9892/nifty-predictor"

try:
    info = api.repo_info(repo_id, repo_type="space")
    print(f"Repo exists: {info.id}")
except Exception as e:
    print(f"Error: {e}")
    exit(1)

# Files to upload (core bot files, exclude large/unnecessary)
allowed = {
    "main.py", "config.py", "model.py", "signals.py", "features.py",
    "angel.py", "options_data.py", "whatsapp_web.py", "whatsapp.py",
    "deep_model.py", "journal.py", "bot_handlers.py", "check_signal.py",
    "keep_alive.py", "news_sentiment.py", "fly_entrypoint.py",
    "requirements.txt", "requirements-vercel.txt",
    ".env.example", "railway.toml", "Dockerfile",
}

for f in glob.glob("*.py"):
    allowed.add(f)

for f in sorted(allowed):
    if os.path.isfile(f):
        print(f"Uploading {f}...")
        api.upload_file(
            path_or_fileobj=f,
            path_in_repo=f,
            repo_id=repo_id,
            repo_type="space",
        )

for f in ("model.pkl", "model_lstm.h5", "model_lstm.keras"):
    if os.path.isfile(f):
        print(f"Uploading {f}...")
        api.upload_file(
            path_or_fileobj=f,
            path_in_repo=f,
            repo_id=repo_id,
            repo_type="space",
        )

print("Done! All files uploaded.")
