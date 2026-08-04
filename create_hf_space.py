import os
from huggingface_hub import HfApi

token = os.getenv("HF_TOKEN")
api = HfApi(token=token)

try:
    api.create_repo(
        repo_id="khan9892/nifty-predictor",
        repo_type="space",
        space_sdk="docker",
        private=False,
        exist_ok=True,
    )
    print("Space created!")

    # Upload main files
    import os
    files = [
        "main.py", "config.py", "model.py", "signals.py", "features.py",
        "angel.py", "options_data.py", "journal.py", "Dockerfile",
        "requirements.txt", ".env.example", "fly_entrypoint.py",
        "model.pkl", "model_lstm.h5", "model_lstm.keras",
    ]
    for f in files:
        if os.path.isfile(f):
            print(f"Uploading {f}...")
            api.upload_file(
                path_or_fileobj=f,
                path_in_repo=f,
                repo_id="khan9892/nifty-predictor",
                repo_type="space",
            )

    print("All done! Build will start automatically.")
except Exception as e:
    print(f"Error: {e}")
