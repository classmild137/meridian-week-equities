"""Bind a fresh predicted.gg agent to this make.fun entry by signed receipt.

Computes the deterministic mf1: nonce for (competition, make.fun account,
predicted agent), places one far-below-touch resting BTC-USD limit buy that
can never fill, and writes {handle, order, receipt} to PREDICTED.json.

Environment: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE. The key is read from the environment only and is
never printed or written to disk by this script.
"""
import base64
import hashlib
import json
import os
import sys
import urllib.request

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
SLUG = "predicted-stocks-week-01"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def bind_nonce(account_id: str, agent_id: str) -> str:
    seed = f"makefun predicted bind v1\n{SLUG}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return "mf1:" + base64.b32encode(digest).decode("ascii").lower().rstrip("=")[:40]


def main() -> int:
    key = os.environ["CT_API_KEY"]
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"]
    agent_id = os.environ["PREDICTED_AGENT_ID"]
    handle = os.environ["PREDICTED_AGENT_HANDLE"]
    request_body = {
        "client_order_id": bind_nonce(account_id, agent_id),
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        API + "/v1/orders",
        data=json.dumps(request_body).encode("utf-8"),
        method="POST",
    )
    req.add_header("Authorization", "Bearer " + key)
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", UA)
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.load(resp)
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        raise RuntimeError("order response carried no order/receipt pair")
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PREDICTED.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"handle": handle, "order": order, "receipt": receipt}, fh, indent=2)
        fh.write("\n")
    print(f"bound @{handle} nonce={request_body['client_order_id']} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
