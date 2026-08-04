import os, sys
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
from server import app
with app.test_client() as c:
    r = c.get("/api/ranking")
    print("Ranking status:", r.status_code)
    if r.status_code == 200:
        data = r.get_json()
        for item in data.get("ranking", []):
            print(f"  #{item['rank']} {item['name']}: {item['signal']} | Score: {item['score']} | Conf: {item['confidence']}%")
    else:
        print("Error:", r.data[:300])
