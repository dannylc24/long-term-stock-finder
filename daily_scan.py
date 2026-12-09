from pathlib import Path
from scanner import scan_market

Path("data").mkdir(exist_ok=True)
df, discovered = scan_market(max_symbols=5000, pause=0.2)
if df.empty:
    raise SystemExit("No usable stock data returned; rankings were not overwritten.")
df.to_csv("data/long_term_stock_rankings.csv", index=False)
print(f"Scanned {discovered} discovered symbols; analyzed {len(df)} companies.")
