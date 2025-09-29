#!/usr/bin/env python3
import argparse, os, re, time, json, pathlib
import requests
from datetime import datetime
from tenacity import retry, wait_exponential, stop_after_attempt, retry_if_exception_type

SEC_BASE = "https://data.sec.gov"
SEC_FILES = "https://www.sec.gov/files"
ARCHIVES = "https://www.sec.gov/Archives/edgar/data"

PROSPECTUS_FORMS_PRIORITY = [
    "497", "497K", "485BPOS", "485APOS",
    "N-1A", "N-2", "N-14",
    "424B1", "424B2", "424B3", "424B4", "424B5", "424B7"
]

DOC_PICK_PATTERNS = [
    r"(?i)\bsummary\b.*\bprospectus\b.*\.(pdf|htm|html)$",
    r"(?i)\bstatutory\b.*\bprospectus\b.*\.(pdf|htm|html)$",
    r"(?i)\bprospectus\b.*\.(pdf|htm|html)$",
    r"(?i)\bprosupp\b.*\.(pdf|htm|html)$",
]

SESSION = requests.Session()

class NotFound(Exception): pass
class NoProspectus(Exception): pass

def user_agent():
    ua = os.getenv("SEC_USER_AGENT")
    if not ua:
        ua = "ProspectusFetcher/0.1 ([email protected])"
    return ua

def headers():
    return {
        "User-Agent": user_agent(),
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
    }

@retry(wait=wait_exponential(multiplier=1, min=1, max=10),
       stop=stop_after_attempt(5),
       retry=retry_if_exception_type((requests.RequestException,)))
def get_json(url):
    r = SESSION.get(url, headers=headers(), timeout=30)
    r.raise_for_status()
    return r.json()

@retry(wait=wait_exponential(multiplier=1, min=1, max=10),
       stop=stop_after_attempt(5),
       retry=retry_if_exception_type((requests.RequestException,)))
def get_bytes(url):
    r = SESSION.get(url, headers=headers(), timeout=60)
    r.raise_for_status()
    return r.content

def zfill_cik(cik_int):
    return f"{int(cik_int):010d}"

def _ingest_rows(rows, maps, ticker_key="ticker", cik_key="cik"):
    def add_row(row):
        t = (row.get(ticker_key) or row.get("Ticker") or row.get("symbol") or "").strip().upper()
        cik_val = row.get(cik_key) or row.get("cik_str") or row.get("CIK")
        if t and cik_val:
            maps[t] = zfill_cik(cik_val)
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict):
                add_row(row)
    elif isinstance(rows, dict):
        for _, row in rows.items():
            if isinstance(row, dict):
                add_row(row)

def load_symbol_maps():
    maps = {}
    try:
        mf = get_json(f"{SEC_FILES}/company_tickers_mf.json")
        _ingest_rows(mf, maps, ticker_key="ticker", cik_key="cik")
    except Exception:
        pass
    try:
        co = get_json(f"{SEC_FILES}/company_tickers.json")
        _ingest_rows(co, maps, ticker_key="ticker", cik_key="cik_str")
    except Exception:
        pass
    try:
        txt = SESSION.get("https://www.sec.gov/include/ticker.txt", headers=headers(), timeout=30)
        if txt.ok:
            for line in txt.text.splitlines():
                parts = line.strip().split("\t")
                if len(parts) == 2:
                    t, cik = parts[0].strip().upper(), parts[1].strip()
                    if t and cik:
                        maps[t] = zfill_cik(cik)
    except Exception:
        pass
    if not maps:
        raise NotFound("Could not load any SEC ticker/CIK maps. Check connectivity and SEC_USER_AGENT.")
    return maps

def symbol_to_cik(symbol, symmap):
    s = symbol.strip().upper()
    if s in symmap:
        return symmap[s]
    raise NotFound(f"CIK not found for symbol {symbol}")

def fetch_submissions(cik_z):
    url = f"{SEC_BASE}/submissions/CIK{cik_z}.json"
    return get_json(url)

def _parse_date(d):
    try:
        return datetime.strptime(d, "%Y-%m-%d")
    except Exception:
        return datetime.min

def choose_latest_prospectus_filing(submissions_json):
    recent = submissions_json.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    accs = recent.get("accessionNumber", [])
    dates = recent.get("filingDate", [])
    prims = recent.get("primaryDocument", [])

    idxs = list(range(len(forms)))

    def form_priority(f):
        return PROSPECTUS_FORMS_PRIORITY.index(f) if f in PROSPECTUS_FORMS_PRIORITY else 999

    idxs.sort(key=lambda i: (form_priority(forms[i]), -_parse_date(dates[i]).timestamp()))
    for i in idxs:
        if forms[i] in PROSPECTUS_FORMS_PRIORITY:
            return {
                "form": forms[i],
                "accession": accs[i],
                "date": dates[i],
                "primary": prims[i]
            }

    idxs2 = sorted(range(len(forms)), key=lambda i: _parse_date(dates[i]), reverse=True)
    for i in idxs2:
        if re.search(r"(?i)prospectus", prims[i] if i < len(prims) else ""):
            return {
                "form": forms[i],
                "accession": accs[i],
                "date": dates[i],
                "primary": prims[i]
            }
    raise NoProspectus("No prospectus-like filing found in recent submissions.")

def filing_index_json(cik_z, accession_no_dashes):
    url = f"{ARCHIVES}/{int(cik_z)}/{accession_no_dashes}/index.json"
    return get_json(url)

def pick_best_document(index_json):
    files = index_json.get("directory", {}).get("item", [])
    for pat in DOC_PICK_PATTERNS:
        rx = re.compile(pat)
        for f in files:
            name = f.get("name", "")
            if rx.search(name):
                return name
    for f in files:
        name = f.get("name", "")
        if re.search(r"(?i)prospectus", name):
            return name
    best = None
    for f in files:
        name = f.get("name", "")
        if name.lower().endswith((".htm", ".html", ".pdf")):
            sz = int(f.get("size", "0"))
            if not best or sz > best[1]:
                best = (name, sz)
    if best:
        return best[0]
    if files:
        return files[0].get("name")
    raise NoProspectus("No documents found in filing index.")

def download_doc(cik_z, accession_no_dashes, filename, out_dir, symbol, date_str, form):
    url = f"{ARCHIVES}/{int(cik_z)}/{accession_no_dashes}/{filename}"
    data = get_bytes(url)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", pathlib.Path(filename).name)
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{symbol.upper()}_{date_str}_{form}_{accession_no_dashes}_{safe_name}"
    out_path.write_bytes(data)
    return str(out_path), url, len(data)

def process_symbol(symbol, out_dir, symmap):
    result = {"symbol": symbol, "status": "error", "path": None, "details": ""}

    try:
        cik = symbol_to_cik(symbol, symmap)
        subs = fetch_submissions(cik)
        filing = choose_latest_prospectus_filing(subs)
        acc_plain = filing["accession"].replace("-", "")
        index = filing_index_json(cik, acc_plain)
        doc = pick_best_document(index)
        saved_path, src_url, nbytes = download_doc(
            cik, acc_plain, doc, out_dir, symbol, filing["date"], filing["form"]
        )
        result.update({
            "status": "ok",
            "path": saved_path,
            "form": filing["form"],
            "filing_date": filing["date"],
            "accession": filing["accession"],
            "document": doc,
            "source_url": src_url,
            "bytes": nbytes
        })
    except NotFound as e:
        result["details"] = str(e)
    except NoProspectus as e:
        result["details"] = str(e)
    except requests.HTTPError as e:
        result["details"] = f"HTTPError: {e}"
    except Exception as e:
        result["details"] = f"{type(e).__name__}: {e}"
    return result

def main():
    p = argparse.ArgumentParser(description="Fetch latest fund prospectus from SEC EDGAR by symbol.")
    p.add_argument("symbols", nargs="+", help="One or more tickers (e.g., VUSXX VTSAX VMFXX SPY QQQ)")
    p.add_argument("-o","--out", default="prospectuses", help="Output directory")
    args = p.parse_args()

    SESSION.headers.update(headers())
    symmap = load_symbol_maps()

    summary = []
    for sym in args.symbols:
        res = process_symbol(sym, args.out, symmap)
        print(json.dumps(res, indent=2))
        summary.append(res)
        time.sleep(0.5)

    ok = [r for r in summary if r["status"]=="ok"]
    err = [r for r in summary if r["status"]!="ok"]
    print("\n=== SUMMARY ===")
    print(f"Saved: {len(ok)} | Failed: {len(err)}")
    if ok:
        print("Successful:")
        for r in ok:
            print(f"  {r['symbol'].upper()}: {r['form']} {r['filing_date']} -> {r['path']}")
    if err:
        print("Failed:")
        for r in err:
            print(f"  {r['symbol'].upper()}: {r.get('details','unknown error')}")

if __name__ == "__main__":
    main()