import datetime as dt, pandas as pd, main

def mk(rows, start="2026-01-01"):
    idx = pd.bdate_range(start, periods=len(rows))
    return pd.DataFrame(rows, index=idx, columns=["High", "Low", "Close"])

def base(n=30):   # flat history, lowest low = 100
    return [(110, 100, 105)] * n

def test_parse():
    p = main.parse_positions("# c\nreliance\nTATASTEEL.NS, 2026-12-05  # x\n\nINFY 05-12-2026\n")
    assert p == [("RELIANCE", None), ("TATASTEEL", dt.date(2026, 12, 5)), ("INFY", dt.date(2026, 12, 5))]

def test_trailing_sl_hit():
    rows = base() + [(170, 150, 165)]          # entry bar (index 30): entry level 160
    rows += [(300, 200, 290),                  # peak 300 -> SL for next day = max(160, 300-100)=200
             (250, 199, 220)]                  # low 199 <= 200 -> HIT
    df = mk(rows); entry = df.index[30].date()
    r = main.evaluate(df, entry)
    assert r["bottom"] == 100 and abs(r["entry_level"] - 160) < 1e-9
    assert r["hit"] and abs(r["hit"]["sl"] - 200) < 1e-9 and r["hit"]["low"] == 199

def test_initial_sl_and_no_hit():
    rows = base() + [(170, 150, 165), (180, 165, 175), (190, 170, 185)]
    df = mk(rows); r = main.evaluate(df, df.index[30].date())
    assert r["hit"] is None and abs(r["sl_now"] - 160) < 1e-9      # peak-bottom = 90 < 160
    rows[-1] = (190, 159, 160)                                    # low below entry level -> HIT
    r = main.evaluate(mk(rows), df.index[30].date())
    assert r["hit"] and abs(r["hit"]["sl"] - 160) < 1e-9

def test_entry_day_low_ignored_but_price_checked():
    rows = base() + [(170, 120, 165)]          # entry day low 120 < 160, price 165: fine
    df = mk(rows); assert main.evaluate(df, df.index[30].date())["hit"] is None
    rows[-1] = (170, 120, 150)                 # bought today but price already 150 < 160
    df = mk(rows); assert main.evaluate(df, df.index[30].date())["hit"]

if __name__ == "__main__":
    test_parse(); test_trailing_sl_hit(); test_initial_sl_and_no_hit(); test_entry_day_low_ignored_but_price_checked()
    print("OK")
