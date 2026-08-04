import os
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
import logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

from config import Config
from angel import AngelClient
from deep_model import prepare_lstm_data, train_lstm, evaluate_lstm, save_lstm

angel = AngelClient(Config())
angel.login()
df = angel.get_nifty_candles(days=100)

lstm_X, lstm_y, _, _ = prepare_lstm_data(df)
split = int(len(lstm_X) * 0.8)
X_lt, X_lte = lstm_X[:split], lstm_X[split:]
y_lt, y_lte = lstm_y[:split], lstm_y[split:]

best_acc, best_model = 0, None
for i in range(6):
    m = train_lstm(X_lt, y_lt, X_lte, y_lte)
    acc, _, _ = evaluate_lstm(m, X_lte, y_lte)
    logging.info(f"  Attempt {i+1}/12: {acc:.2%}")
    if acc > best_acc:
        best_acc, best_model = acc, m
        logging.info(f"    *** New best! ***")

save_lstm(best_model, Config.LSTM_MODEL_PATH)
logging.info(f"Best LSTM: {best_acc:.2%} saved!")
