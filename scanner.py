
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

BASE_URL = "https://fapi.binance.com"
LIMIT = 500
EMA_PERIOD = 25
STATE_FILE = Path("state.json")


def get_json(path, params=None):
    url = BASE_URL + path
    if params:
        url += "?" + urlencode(params)

    for attempt in range(5):
        try:
            req = Request(url, headers={"User-Agent": "EMA25-Scanner"})
            with urlopen(req, timeout=25) as response:
                return json.loads(response.read().decode())
        except HTTPError as e:
            if e.code in (418, 429, 500, 502, 503, 504):
                time.sleep(min(10 * (attempt + 1), 60))
                continue
            raise
        except (URLError, TimeoutError):
            time.sleep(3 * (attempt + 1))

    raise RuntimeError("Binance API khong phan hoi")


def send_telegram(message):
    token = os.environ["TELEGRAM_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urlencode({
        "chat_id": chat_id,
        "text": message
    }).encode()

    req = Request(url, data=data, method="POST")
    with urlopen(req, timeout=20) as response:
        result = json.loads(response.read().decode())

    if not result.get("ok"):
        raise RuntimeError("Telegram gui tin nhan that bai")


def calculate_ema(closes):
    if len(closes) < EMA_PERIOD:
        return None

    alpha = 2 / (EMA_PERIOD + 1)

    # Khoi tao EMA bang SMA 25 nen dau tien
    ema = sum(closes[:EMA_PERIOD]) / EMA_PERIOD

    for price in closes[EMA_PERIOD:]:
        ema = price * alpha + ema * (1 - alpha)

    return ema


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save_state(state):
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2)
    )


def get_symbols():
    info = get_json("/fapi/v1/exchangeInfo")

    allowed_types = {
        "PERPETUAL",
        "CURRENT_QUARTER",
        "NEXT_QUARTER"
    }

    return [
        item["symbol"]
        for item in info["symbols"]
        if item.get("status") == "TRADING"
        and item.get("quoteAsset") == "USDT"
        and item.get("contractType") in allowed_types
    ]


def scan(interval):
    server_time = get_json("/fapi/v1/time")["serverTime"]
    symbols = get_symbols()
    state = load_state()

    alerts = []
    errors = 0

    print(f"Quet {len(symbols)} san pham - {interval}")

    for index, symbol in enumerate(symbols, start=1):
        try:
            candles = get_json(
                "/fapi/v1/klines",
                {
                    "symbol": symbol,
                    "interval": interval,
                    "limit": LIMIT
                }
            )

            # Chi lay nen da dong
            closed = [
                candle for candle in candles
                if int(candle[6]) < server_time
            ]

            if len(closed) < EMA_PERIOD:
                continue

            closes = [float(c[4]) for c in closed]
            ema = calculate_ema(closes)

            last = closed[-1]
            low = float(last[3])
            high = float(last[2])
            candle_id = str(last[0])

            key = f"{symbol}_{interval}"

            # Wick phai bao gom duong EMA25
            touched = low <= ema <= high

            if touched and state.get(key) != candle_id:
                alerts.append((symbol, key, candle_id))

            if index % 50 == 0:
                print(f"Da quet {index}/{len(symbols)}")

            # Giam toc do goi API
            time.sleep(0.12)

        except Exception as error:
            errors += 1
            print(f"Loi {symbol}: {error}")
            continue

    # Chi gui khi co coin cham EMA25
    if alerts:
        lines = [
            f"🔔 {symbol} - {interval} đã chạm EMA25."
            for symbol, _, _ in alerts
        ]

        # Telegram gioi han 4096 ky tu/tin nhan
        batches = []
        current = []

        for line in lines:
            if len("\n".join(current + [line])) > 3500:
                batches.append(current)
                current = []
            current.append(line)

        if current:
            batches.append(current)

        for batch in batches:
            send_telegram(
                "BINANCE FUTURES EMA25\n\n" + "\n".join(batch)
            )

        # Danh dau nen da thong bao
        for symbol, key, candle_id in alerts:
            state[key] = candle_id

        save_state(state)

    print(
        f"Hoan tat {interval}: "
        f"{len(alerts)} tin hieu, {errors} loi."
    )


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("1d", "1w"):
        raise SystemExit("Su dung: python scanner.py 1d hoac 1w")

    scan(sys.argv[1])
