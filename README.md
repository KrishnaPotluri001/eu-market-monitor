# European Manufacturing Market Monitor

Free dashboard: raw materials in EUR, European steel producer prices, and shipping chokepoint transits (Suez, Bab el-Mandeb, Cape of Good Hope, Panama, Malacca, Hormuz).

## Set up (about 10 minutes, no cost)
1. Create a GitHub repo and upload these files (keep the folder structure, including `.github/workflows`).
2. Repo Settings > Actions > General > Workflow permissions: allow read and write.
3. Actions tab > "Update data" > Run workflow. It fetches the data and commits `data/data.json`. It then runs every Monday.
4. Settings > Pages > Deploy from branch > `main` / root. Your site appears at `https://<you>.github.io/<repo>/`.

Until `data/data.json` exists the page shows synthetic demo data (yellow banner).

## Local run
    pip install -r requirements.txt
    python fetch_data.py
    python -m http.server   # open http://localhost:8000

## Notes
- Each source is fetched independently; if one fails, its previous data is kept and the error is printed in the Actions log.
- If the Pink Sheet link cannot be found automatically, set env `PINK_SHEET_URL` to the current CMO-Historical-Data-Monthly.xlsx link from worldbank.org.
- Not included yet: freight rate indices (check each provider's terms before republishing), lithium/cobalt/graphite, EU carbon and gas prices.
