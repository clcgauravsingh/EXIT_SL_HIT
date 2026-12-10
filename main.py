"""SL-Watch: tracks ONLY the stocks listed in positions.txt and alerts when the
Jump-60 stop loss is hit.

Jump-60 rules used:
  bottom      = lowest low of the 500 daily bars up to the entry date
  entry level = bottom x 1.60
  initial SL  = entry level
  trailing SL = max(entry level, peak high since entry - bottom)
SL is HIT when a day's LOW touches/falls below the SL in force (the SL for a day
uses the peak high up to the previous day). Bars after the entry day are checked;
on the entry day itself the latest price is compared with the SL.
"""
import os, re, json, datetime as dt
import requests
import pandas as pd

POS_FILE = "positions.txt"
STATE = "state.json"
LOOKBACK = 500
ENTRY_MULT = 1.60
ANNOUNCE_NEW = True   # one short "tracking started" message per new stock; False = only SL alerts


def parse_date(s):
    for f in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%m-%y"):
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            pass
    raise ValueError(f"date samajh nahi aayi: {s}")


def parse_positions(text):
    out = []
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        parts = [p for p in re.split(r"[,\s]+", line) if p]
        sym = re.sub(r"-(E|BE|BL|BZ|SM|ST)$", "", parts[0].upper().replace(".NS", ""))
        out.append((sym, parse_date(parts[1]) if len(parts) > 1 else None))
    return out


def evaluate(df, entry, arm_from=None):
    """df: daily bars (index = dates, cols High/Low/Close). entry: date of purchase."""
    idx = df.index[df.index <= pd.Timestamp(entry)]
    if len(idx) == 0:
        raise ValueError("entry date se pehle ka data nahi mila")
    pos = df.index.get_loc(idx[-1])
    bottom = float(df["Low"].iloc[: pos + 1].tail(LOOKBACK).min())
    entry_level = bottom * ENTRY_MULT
    peak = float(df["High"].iloc[pos])
    hit = None
    for ts, row in df.iloc[pos + 1:].iterrows():
        sl = max(entry_level, peak - bottom)
        counts = arm_from is None or ts > pd.Timestamp(arm_from)
        if counts and row["Low"] <= sl:
            hit = dict(date=ts.date(), sl=sl, low=float(row["Low"]), close=float(row["Close"]))
            break
        peak = max(peak, float(row["High"]))
    sl_now = max(entry_level, peak - bottom)
    last = float(df["Close"].iloc[-1])
    if arm_from is None and hit is None and pos == len(df) - 1 and last <= sl_now:   # bought today, already below SL
        hit = dict(date=df.index[-1].date(), sl=sl_now, low=float(df["Low"].iloc[-1]), close=last)
    return dict(bottom=bottom, entry_level=entry_level, peak=peak, sl_now=sl_now, last=last, hit=hit)


def get_history(sym):
    import yfinance as yf
    df = yf.Ticker(f"{sym}.NS").history(period="5y", interval="1d", auto_adjust=False)
    if df is None or df.empty:
        raise ValueError("data nahi mila (symbol check karo)")
    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
    return df[["High", "Low", "Close"]].dropna()


def tg(text):
    tok, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print(text); return
    requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                  data={"chat_id": chat, "text": text}, timeout=30)


def tg_many(msgs, limit=3800):
    """Send messages, packing several into one Telegram message (never splitting one)."""
    cur = ""
    for m in msgs:
        if cur and len(cur) + len(m) + 2 > limit:
            tg(cur); cur = ""
        cur = (cur + "\n\n" + m) if cur else m
    if cur:
        tg(cur)


def main():
    ist_today = (dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)).date()
    text = open(POS_FILE).read() if os.path.exists(POS_FILE) else ""
    try:
        positions = parse_positions(text)
    except ValueError as e:
        tg(f"SL-Watch: positions.txt mein galti: {e}"); return
    st = json.load(open(STATE)) if os.path.exists(STATE) else {}
    for k in ("first_seen", "armed", "alerted", "announced", "warned"):
        st.setdefault(k, {} if k in ("first_seen", "armed") else [])
    syms = {s for s, _ in positions}
    st["first_seen"] = {k: v for k, v in st["first_seen"].items() if k in syms}
    st["armed"] = {k: v for k, v in st["armed"].items() if k.split("|")[0] in syms}
    msgs, below = [], []
    for sym, d in positions:
        undated = d is None
        if undated:
            d = parse_date(st["first_seen"].setdefault(sym, ist_today.isoformat()))
        key = f"{sym}|{d.isoformat()}"
        if key in st["alerted"]:
            continue
        try:
            df = get_history(sym)
            r = evaluate(df, d)
            if undated:   # purani holding, khareed ki date nahi pata: alert tabhi jab SL ke upar se girke touch kare
                if key not in st["armed"]:
                    if r["hit"] is None and r["last"] > r["sl_now"]:
                        prev = df.index[-2] if len(df) > 1 else df.index[-1]
                        st["armed"][key] = prev.date().isoformat()
                        r = evaluate(df, d, arm_from=st["armed"][key])
                    else:
                        if key not in st["announced"]:
                            st["announced"].append(key)
                            below.append(f"{sym}: SL {r['sl_now']:.2f} | Last {r['last']:.2f}")
                        continue
                else:
                    r = evaluate(df, d, arm_from=st["armed"][key])
        except Exception as e:
            if sym not in st["warned"]:
                st["warned"].append(sym)
                msgs.append(f"SL-Watch: {sym} track nahi ho pa raha - {e}")
            continue
        if sym in st["warned"]:
            st["warned"].remove(sym)
        if r["hit"]:
            h = r["hit"]
            st["alerted"].append(key)
            msgs.append(
                f"SL HIT | {sym}\n"
                f"  {h['date']}: day low {h['low']:.2f} <= SL {h['sl']:.2f}\n"
                f"  Last price {r['last']:.2f} | Entry level {r['entry_level']:.2f} "
                f"(bottom {r['bottom']:.2f}) | Peak high {r['peak']:.2f}\n"
                f"  Position band ho gayi, positions.txt se {sym} hata do.")
        elif ANNOUNCE_NEW and key not in st["announced"]:
            st["announced"].append(key)
            msgs.append(f"Tracking shuru: {sym} (entry {d}) | SL abhi {r['sl_now']:.2f} | "
                        f"Last {r['last']:.2f} | Bottom {r['bottom']:.2f}")
    # forget state of removed stocks
    st["alerted"] = [k for k in st["alerted"] if k.split("|")[0] in syms]
    st["announced"] = [k for k in st["announced"] if k.split("|")[0] in syms]
    st["warned"] = [s for s in st["warned"] if s in syms]
    if below:   # SL se neeche wale stocks: sabse baad mein, 3 khaali line ke gap ke saath
        msgs.append("\n\n" + f"SL se NEECHE ({len(below)} stocks) - alert tab aayega jab upar jaakar "
                    "wapas SL touch kare:\n" + "\n".join(below))
    if msgs:
        tg_many(msgs)
    json.dump(st, open(STATE, "w"), indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
