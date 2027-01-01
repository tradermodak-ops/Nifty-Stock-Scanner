#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MoneyFlow Pro Portal v24.19 — 1D Swing Exact 5M Entry Timestamp + Signal Date/Time + Intraday Cutoff/SqOff
Upgrades in v22.7:
- CLI synced with auto_scan.yml (`--mode scan_5m|scan_1h_nse`, `--force`)
- Market-hours guard (skips off-hours runs; MCX evening runs skip NSE equity fetches)
- ENCRYPTION_KEY support with backward-compatible TELEGRAM_BOT_TOKEN decrypt fallback
- HTTP retry/backoff + Scanner Health diagnostics (`health` object, admin-only in api/portal.js)
- Time-adjusted RVOL using `avg_vol_20d.json` (20 completed trading sessions)
- Bounded intraday `Net_Flow_Cr` (`|Net_Flow_Cr| <= Turnover_Cr`, CLV+body weighted)
- All ~218+ `stock_flows` preserved (no truncation) + `Stock_Count`, `Adv`, `Dec`, `Avg_Flow_Per_Stock_Cr`, `Top_Leader_Bias`
- Fixed `fno_symbols` (equity-verified, removes false NIFTYFPI alert) & cleaned `SECTOR_STOCKS` (`ASTRAZEN` in Pharma & Health)
- Fixed MCX Option Chain (uses each option contract's actual `underlying_key` for exact expiry match)
- Option Chain 1m Live OI schema preserved (`spot_ikey`, `ce_ikey`, `pe_ikey`, `ce_prev_oi`, `pe_prev_oi`) + Window-aligned PCR
- Real intraday `mcx_history` arrays for dynamic MCX sparklines
- `Strategy` & `Initial_SL` journal columns (auto-backfills legacy 27-column rows), real candle `Date_IST`, strict duplicate-tuple guard
- No same-candle fake exits, `max_sl_per_symbol` daily loss guard, realistic 40-98 setup scores
- Exact 0.75R Near-Miss AI Brain (synced with api/portal.js v22.7), parallel 1D Swing refresh
- Unlimited chunked Telegram alerts (removed [:12] cap) & separate NSE (15:30) / MCX (23:30) EOD summaries (`eod_state.json`)
Created by R.Modak, Chandrakona Town
"""

import os
import re
import sys
import json
import io
import gzip
import zipfile
import math
import time
import random
import threading
import csv
import base64
import hashlib
import argparse
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
import numpy as np
import pandas as pd

try:
    from cryptography.fernet import Fernet
except Exception:
    Fernet = None

# ==================== CONSTANTS & PATHS ====================
VERSION = "24.19"
IST = timezone(timedelta(hours=5, minutes=30))

TG_TOKEN         = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT          = os.getenv("TELEGRAM_CHAT_ID", "").strip()
ADMIN_TG_CHAT    = os.getenv("ADMIN_TELEGRAM_CHAT_ID", "").strip()
PORTAL_URL       = os.getenv("PORTAL_URL", "https://moneyflowportal.vercel.app").strip().rstrip("/")
ENV_UPSTOX_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
ENCRYPTION_KEY   = os.getenv("ENCRYPTION_KEY", "").strip()

PORTAL_DATA_FILE = "portal_data.json"
CONFIG_FILE      = "portal_config.json"
TOKEN_VAULT_FILE = "upstox_token.enc"
JOURNAL_FILE     = "trade_journal.csv"
SWING_STATE_FILE = "swing_active_trades.json"
OI_STATE_FILE    = "oi_intraday_state.json"
AVG_VOL_FILE           = "avg_vol_20d.json"
EOD_STATE_FILE         = "eod_state.json"
INSTRUMENTS_CACHE_FILE = "instruments_today.json"
HIST_5M_CACHE_FILE     = "hist_5m_cache.json"
USERS_FILE             = "portal_users.json"
SIGNUP_REQ_FILE        = "signup_requests.json"
AUDIT_LOG_FILE         = "audit_log.json"
SUPPORT_FILE           = "support_tickets.json"
MANAGERS_FILE          = "portal_managers.json"
SENTIMENT_HISTORY_FILE = "sentiment_history.json"
SECTOR_MAP_DYNAMIC_FILE = "sector_map_dynamic.json"
SIGNALS_ARCHIVE_FILE    = "signals_archive_30d.json"
META_MODEL_FILE         = "meta_model.json"
WALK_FORWARD_FILE       = "walk_forward_last.json"

JOURNAL_COLUMNS = [
    "Signal_ID","Date_IST","Candle_Time_IST","Logged_At_IST","Timeframe","Type","Sector","Symbol","Side",
    "Strategy","Setup_Score","Setup_Grade","Signal_Price","Entry_Status","Entry_Price_5EMA","Entry_Time_IST",
    "SL","Initial_SL","TP1","TP2","Breakeven_SL","Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts",
    "R_Factor","ADX","Telegram_Sent","Trade_Tag","Alert_Note",
    "TP3","Peak_TP","Exit_Time_IST","EOD_Max_Move_Pts","Trade_Open","TSL_Active",
    "Signal_Time_IST","Exit_Reason","Hold_Minutes","Hold_Duration","TP_Hits_Pts"
]

EXCLUDED_FNO_TOKENS = {
    "NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50",
    "NIFTYFPI", "SENSEX", "BANKEX", "SENSEX50", "INDIAVIX"
}

# Dedicated emergency fallback universe (~212 genuine active NSE F&O stocks) if BOTH Upstox CDN & local cache fail.
# Prevents non-F&O cash stocks in SECTOR_STOCKS (580+ sector lookup entries) from leaking into Advance/Decline & flows.
FALLBACK_FNO_STOCKS = {
    "360ONE","ABB","ABCAPITAL","ADANIENSOL","ADANIENT","ADANIGREEN","ADANIPORTS","ALKEM","AMBER","AMBUJACEM",
    "ANGELONE","APLAPOLLO","APOLLOHOSP","ASHOKLEY","ASIANPAINT","ASTRAL","AUBANK","AUROPHARMA","AXISBANK","BAJAJ-AUTO",
    "BAJAJFINSV","BAJFINANCE","BANDHANBNK","BANKBARODA","BANKINDIA","BDL","BEL","BHARATFORG","BHEL","BIOCON",
    "BLUESTARCO","BOSCHLTD","BPCL","BRITANNIA","BSE","CAMS","CANBK","CDSL","CGPOWER","CHOLAFIN",
    "CIPLA","COALINDIA","COFORGE","COLPAL","CONCOR","CROMPTON","CUMMINSIND","CYIENT","DABUR","DALBHARAT",
    "DELHIVERY","DIVISLAB","DIXON","DLF","DMART","DRREDDY","EICHERMOT","ETERNAL","EXIDEIND","FEDERALBNK",
    "FORTIS","GAIL","GLENMARK","GMRAIRPORT","GODREJCP","GODREJPROP","GRASIM","HAL","HAVELLS","HCLTECH",
    "HDFCAMC","HDFCBANK","HDFCLIFE","HEROMOTOCO","HFCL","HINDALCO","HINDPETRO","HINDUNILVR","HINDZINC","HUDCO",
    "ICICIBANK","ICICIGI","ICICILIFE","IDEA","IDFCFIRSTB","IEX","IGL","IIFL","INDHOTEL","INDIANB",
    "INDIGO","INDUSINDBK","INDUSTOWER","INFY","INOXWIND","IOC","IRCTC","IREDA","IRFC","ITC",
    "JINDALSTEL","JIOFIN","JSWENERGY","JSWSTEEL","JUBLFOOD","KALYANKJIL","KAYNES","KEI","KFINTECH","KOTAKBANK",
    "KPITTECH","LAURUSLABS","LICHSGFIN","LICI","LODHA","LT","LTF","LTM","LUPIN","M&M",
    "MANAPPURAM","MANKIND","MARICO","MARUTI","MAXHEALTH","MAZDOCK","MCX","MFSL","MGL","MOTHERSON",
    "MPHASIS","MUTHOOTFIN","NATIONALUM","NAUKRI","NBCC","NCC","NESTLEIND","NHPC","NMDC","NTPC",
    "NUVAMA","NYKAA","OBEROIRLTY","OFSS","OIL","ONGC","PAGEIND","PATANJALI","PAYTM","PERSISTENT",
    "PETRONET","PFC","PGEL","PHOENIXLTD","PIDILITIND","PIIND","PNB","PNBHOUSING","POLICYBZR","POLYCAB",
    "POWERGRID","PPLPHARMA","PRESTIGE","RBLBANK","RECLTD","RELIANCE","RVNL","SAIL","SAMMAANCAP","SBICARD",
    "SBILIFE","SBIN","SHREECEM","SHRIRAMFIN","SIEMENS","SJVN","SOLARINDS","SONACOMS","SRF","SUNPHARMA",
    "SUPREMEIND","SUZLON","SWIGGY","SYNGENE","TATACONSUM","TATAELXSI","TATAPOWER","TATASTEEL","TATATECH","TCS",
    "TECHM","TIINDIA","TITAGARH","TITAN","TMPV","TORNTPHARM","TORNTPOWER","TRENT","TVSMOTOR","ULTRACEMCO",
    "UNIONBANK","UNITDSPR","UNOMINDA","UPL","VBL","VEDL","VOLTAS","WIPRO","YESBANK","ZYDUSLIFE",
}

SECTOR_STOCKS = {
    "Private Bank": [
        "HDFCBANK","ICICIBANK","KOTAKBANK","AXISBANK","INDUSINDBK","AUBANK",
        "BANDHANBNK","FEDERALBNK","IDFCFIRSTB","RBLBANK","YESBANK","CUB",
        "KARURVYSYA","DCBBANK","J&KBANK","IDBI","UJJIVANSFB"
    ],
    "PSU Bank": [
        "SBIN","BANKBARODA","PNB","CANBK","UNIONBANK","INDIANB","BANKINDIA",
        "MAHABANK","IOB","UCOBANK","CENTRALBK","PSB"
    ],
    "Financial Services": [
        "BAJFINANCE","BAJAJFINSV","BAJAJHLDNG","JIOFIN","SHRIRAMFIN","CHOLAFIN","PFC","RECLTD",
        "SBILIFE","HDFCLIFE","ICICILIFE","ICICIGI","LICI","SBICARD","HDFCAMC",
        "MUTHOOTFIN","MANAPPURAM","M&MFIN","LTF","ABCAPITAL","LICHSGFIN","PNBHOUSING",
        "POONAWALLA","MFSL","BSE","CDSL","CAMS","ANGELONE","MCX","KFINTECH","IIFL",
        "360ONE","HUDCO","IREDA","IRFC","PAYTM","POLICYBZR","NUVAMA","ANANDRATHI",
        "SAMMAANCAP","SUNDARMFIN","BAJAJHFL","MOTILALOFS","CANFINHOME","NAM-INDIA",
        "ABSLAMC","UTIAMC","STARHEALTH","NIACL","GICRE","CREDITACC","APTUS",
        "AADHARHFC","CHOLAHLDNG","JMFINANCIL","FIVESTAR","HOMEFIRST",
        "CHOICEIN","NSDL","CRISIL","ICRA","GODIGIT","NIVABUPA","TATAINVEST","TATACAP"
    ],
    "IT": [
        "TCS","INFY","HCLTECH","WIPRO","TECHM","LTM","COFORGE","PERSISTENT",
        "MPHASIS","KPITTECH","OFSS","TATAELXSI","TATATECH","CYIENT","BSOFT",
        "LTTS","SONATSOFTW","ZENSARTECH","FSL","INTELLECT","HAPPSTMNDS","NEWGEN",
        "AFFLE","ROUTE","TANLA","LATENTVIEW","NETWEB","HEXAWARE","SAGILITY",
        "MASTEK","ECLERX","BIRLASOFT"
    ],
    "Auto": [
        "MARUTI","M&M","TMPV","TMCV","BAJAJ-AUTO","EICHERMOT",
        "HEROMOTOCO","TVSMOTOR","ASHOKLEY","BHARATFORG","BOSCHLTD","ESCORTS",
        "EXIDEIND","BALKRISIND","MOTHERSON","SONACOMS","TIINDIA","UNOMINDA",
        "APOLLOTYRE","MRF","CEATLTD","JKTYRE","ARE&M","SCHAEFFLER",
        "ENDURANCE","SUNDRMFAST","MSUMI","OLECTRA","OLAELEC","FORCEMOT",
        "HYUNDAI","ATHERENERG","CRAFTSMAN","SANSERA","VARROC","GABRIEL"
    ],
    "Pharma & Health": [
        "SUNPHARMA","CIPLA","DRREDDY","DIVISLAB","APOLLOHOSP","LUPIN","AUROPHARMA",
        "ALKEM","TORNTPHARM","ZYDUSLIFE","BIOCON","GLENMARK","GRANULES","LAURUSLABS",
        "SYNGENE","MANKIND","MAXHEALTH","FORTIS","PPLPHARMA","GLAND","IPCALAB",
        "AJANTPHARM","ABBOTINDIA","NATCOPHARM","JBCHEPHARM","LALPATHLAB","METROPOLIS",
        "NH","KIMS","ASTERDM","MEDANTA","GLOBALHLTH","RAINBOW","PFIZER","SANOFI",
        "COHANCE","WOCKPHARMA","CONCORDBIO","EMCURE","ERIS","NEULANDLAB",
        "ALEMBICLTD","APLLTD","JUBLPHARMA","VIJAYA","YATHARTH","POLYMED","ASTRAZEN"
    ],
    "Metal & Mining": [
        "TATASTEEL","HINDALCO","JSWSTEEL","VEDL","JINDALSTEL","NMDC","NATIONALUM",
        "SAIL","HINDCOPPER","HINDZINC","JSL","APLAPOLLO","COALINDIA","LLOYDSME",
        "WELCORP","RATNAMANI","GRAVITA","JINDALSAW","MOIL","GMDCLTD","NSLNISP",
        "SHYAMMETL","GPIL","USHAMART","SARDAEN"
    ],
    "FMCG": [
        "HINDUNILVR","ITC","NESTLEIND","BRITANNIA","TATACONSUM","GODREJCP","DABUR",
        "MARICO","COLPAL","VBL","UNITDSPR","PATANJALI","UBL","RADICO","EMAMILTD",
        "PGHH","GILLETTE","JYOTHYLAB","BIKAJI","AWL","CCL","DOMS",
        "HONASA","GODFRYPHLP","ZYDUSWELL","RENUKA","BALRAMCHIN","TRIVENI",
        "LTFOODS","KRBL","GOKULAGRO","BECTORFOOD","HATSUN"
    ],
    "Energy & Power": [
        "NTPC","POWERGRID","TATAPOWER","ADANIPOWER","ADANIGREEN","ADANIENSOL","JSWENERGY",
        "TORNTPOWER","NHPC","SJVN","CESC","IEX","INOXWIND","SUZLON","PREMIERENE",
        "WAAREEENER","NTPCGREEN","ACMESOLAR","NLCINDIA","JPPOWER","RPOWER",
        "SWSOLAR","KPIGREEN","RELINFRA","RTNPOWER","GVT&D","GEPIL","PTC"
    ],
    "Oil & Gas": [
        "RELIANCE","ONGC","IOC","BPCL","HINDPETRO","GAIL","OIL","PETRONET",
        "IGL","MGL","ATGL","GUJGASLTD","GSPL","MRPL","CHENNPETRO","CASTROLIND",
        "AEGISLOG","AEGISVOPAK","GULFOILLUB","CONFIPET"
    ],
    "Infra & Capital Goods": [
        "LT","HAL","BEL","SIEMENS","ENRIN","ABB","CGPOWER","CUMMINSIND",
        "BHEL","ADANIPORTS","ADANIENT","BDL","MAZDOCK","RVNL","NBCC","NCC","IRB",
        "GMRAIRPORT","CONCOR","TITAGARH","POLYCAB","KEI","ASTRAL",
        "SUPREMEIND","SOLARINDS","POWERINDIA","THERMAX","COCHINSHIP","GRSE",
        "DATAPATTNS","PARAS","BEML","IRCON","RITES","JSWINFRA","KEC","KPIL",
        "APARINDS","TRITURBINE","INOXINDIA","AIAENG","CARBORUNIV","TIMKEN",
        "SKFINDIA","ELGIEQUIP","GRINDWELL","HONAUT","FINCABLES","FINPIPE",
        "KNRCON","PNCINFRA","GESHIP","SCI","DELHIVERY","BLUEDART","TCIEXP",
        "ACE","JYOTICNC","KIRLOSBROS","KIRLOSENG","ELECON","TECHNOE",
        "TARIL","VOLTAMP","SCHNEIDER","ZENTEC",
        "ASTRAMICRO","MTARTECH","KALYANIFRG","JWL","TEXRAIL","RKFORGE"
    ],
    "Cement": [
        "ULTRACEMCO","GRASIM","AMBUJACEM","SHREECEM","ACC","DALBHARAT","JKCEMENT",
        "RAMCOCEM","JKLAKSHMI","INDIACEM","NUVOCO","BIRLACORPN","STARCEMENT",
        "PRSMJOHNSN","HEIDELBERG","ORIENTCEM","SAGCEM","MANGALAM"
    ],
    "Consumer Durables": [
        "TITAN","DIXON","HAVELLS","VOLTAS","BLUESTARCO","CROMPTON","KAYNES",
        "AMBER","PGEL","KALYANKJIL","BATAINDIA","WHIRLPOOL","VGUARD","SYRMA",
        "CENTURYPLY","KAJARIACER","CERA","METROBRAND","RELAXO","TTKPRESTIG",
        "BAJAJELEC","ORIENTELEC","SYMPHONY","EUREKAFORB","SENCO","PNGJL",
        "ASIANPAINT","BERGEPAINT","KANSAINER","AKZOINDIA","INDIGOPNTS",
        "CAMPUS","SAFARI","VIPIND","GREENPANEL"
    ],
    "Telecom": [
        "BHARTIARTL","INDUSTOWER","IDEA","TATACOMM","HFCL","TEJASNET",
        "BHARTIHEXA","ITI","MTNL","TTML","RAILTEL","STLTECH","ONMOBILE","TATATELE"
    ],
    "Realty": [
        "DLF","GODREJPROP","LODHA","OBEROIRLTY","PRESTIGE","PHOENIXLTD",
        "BRIGADE","SOBHA","MAHLIFE","SUNTECK","ANANTRAJ","SIGNATURE",
        "IBREALEST","EMBASSY","MINDSPACE","BIRET","NXST","VALOR"
    ],
    "Chemicals": [
        "PIDILITIND","SRF","PIIND","UPL","DEEPAKNTR","AARTIIND","TATACHEM","ACUTAAS",
        "CHAMBLFERT","NAVINFLUOR","COROMANDEL","ATUL","FLUOROCHEM","GNFC","GSFC",
        "FACT","RCF","SUMICHEM","CLEAN","FINEORG","VINATIORGA","ALKYLAMINE",
        "BALAMINES","PCBL","HSCL","LINDEINDIA","DEEPAKFERT","BAYERCROP","RALLIS",
        "ANURAS","EPIGRAL","JUBLINGREA","LXCHEM","ROSSARI","NOCIL","SUDARSCHEM",
        "GUJALKALI","GHCL","AETHER","TATVA","NEOGEN","PARADEEP","NFL","MADRASFERT"
    ],
    "Consumer & Retail": [
        "TRENT","DMART","ETERNAL","SWIGGY","INDIGO","IRCTC","INDHOTEL",
        "ITCHOTELS","JUBLFOOD","NYKAA","NAUKRI","ABFRL","ABLBL","PAGEIND",
        "DEVYANI","WESTLIFE","SAPPHIRE","CHALET","EIHOTEL","LEMONTREE","MANYAVAR",
        "RAYMOND","RAYMONDLSL","PVRINOX","SUNTV","ZEEL","NAZARA","SAREGAMA",
        "NETWORK18","TV18BRDCST","DISHTV","TIPSMUSIC","FIRSTCRY","BRAINBEES",
        "VMM","IXIGO","EASEMYTRIP","THOMASCOOK","TBOTEK","KPRMILL","TRIDENT",
        "WELSPUNLIV","ARVIND","SHOPERSTOP","VMART","JUSTDIAL","INDIAMART",
        "CARTRADE","MAPMYINDIA","ZAGGLE","MEDPLUS"
    ]
}

LEGACY_SYMBOL_SECTORS = {
    "LTIM": "IT",
    "TATAMOTORS": "Auto",
    "ZOMATO": "Consumer & Retail",
    "ICICIPRULI": "Financial Services",
    "AMARAJABAT": "Auto",
    "GMRINFRA": "Infra & Capital Goods",
    "ADANIWILMAR": "FMCG",
    "SIEMENSENE": "Infra & Capital Goods",
    "SUVENPHAR": "Pharma & Health",
    "HITACHI": "Infra & Capital Goods",
    "TRIL": "Infra & Capital Goods",
    "ZEN": "Infra & Capital Goods",
    "KPI": "Energy & Power",
    "USHA": "Metal & Mining",
    "GMDC": "Metal & Mining",
    "IDFC": "Financial Services",
    "PEL": "Financial Services",
}

STOCK_TO_SECTOR = {sym: sec for sec, syms in SECTOR_STOCKS.items() for sym in syms}
STOCK_TO_SECTOR.update(LEGACY_SYMBOL_SECTORS)
VALID_SECTORS = list(SECTOR_STOCKS.keys())
STATIC_STOCK_TO_SECTOR = dict(STOCK_TO_SECTOR)

SECTOR_KEYWORD_RULES = [
    ("PSU Bank", ["state bank", "bank of baroda", "punjab national", "canara bank", "union bank", "indian bank", "bank of india", "bank of maharashtra", "indian overseas", "uco bank", "central bank of india", "punjab & sind"]),
    ("Private Bank", ["bank", "small finance"]),
    ("Financial Services", ["finance", "finserv", "capital", "insurance", "life", "amc", "asset management", "housing", "securities", "broking", "exchange", "depository", "credit", "microfinance", "holding", "invest", "wealth", "fintech", "payment", "rating", "reinsur", "general insur", "mutual fund"]),
    ("IT", ["software", "infotech", "technologies", "tech", "systems", "digital", "it services", "data", "cloud", "cyber", "analytics", "semiconductor", "computer", "consultancy"]),
    ("Pharma & Health", ["pharma", "health", "hospital", "diagnostic", "labs", "laborator", "med", "bio", "drug", "lifesciences", "life sciences", "healthcare", "clinic", "therapeut", "surgical"]),
    ("Auto", ["motor", "auto", "tyre", "tire", "wheels", "tractor", "scooter", "electric vehicle", "mobility", "forging", "axle", "battery", "batteries", "gear", "bearing", "ancillar", "component"]),
    ("Metal & Mining", ["steel", "aluminium", "aluminum", "copper", "zinc", "metal", "mining", "mineral", "coal", "iron", "ore", "alloy", "smelt", "tubes", "pipes", "sponge", "ferro"]),
    ("Oil & Gas", ["petro", "oil", "gas", "refiner", "lubricant", "hydrocarbon", "lng", "cng", "pipeline"]),
    ("Energy & Power", ["power", "energy", "solar", "wind", "renewable", "grid", "ntpc", "nhpc", "hydro", "green energy", "electric", "utility", "utilities"]),
    ("Cement", ["cement", "clinker", "concrete", "refractor"]),
    ("Telecom", ["telecom", "airtel", "tower", "communication", "broadband", "wireless", "5g", "optic", "fiber"]),
    ("Realty", ["realty", "real estate", "propert", "developer", "housing", "estate", "reit", "buildtech", "dlf", "lodha", "brigade", "sobha", "prestige"]),
    ("Chemicals", ["chem", "fertiliz", "agro", "pesticide", "fluor", "alkali", "acid", "resin", "polymer", "pigment", "dye", "specialty", "crop", "carbon black", "soda ash", "urea"]),
    ("FMCG", ["consumer", "foods", "food", "beverag", "brewer", "distiller", "spirit", "dairy", "sugar", "edible", "personal care", "tobacco", "tea", "coffee", "biscuit", "noodle", "agro food", "fmcg", "soap", "detergent", "beauty", "cosmetic"]),
    ("Consumer Durables", ["paint", "jewel", "gold", "watch", "eyewear", "appliance", "cooling", "air condition", "fan", "light", "electrical", "cable", "wire", "footwear", "shoe", "luggage", "plywood", "tile", "ceramic", "sanitary", "electronic", "ems", "kitchen", "mattress"]),
    ("Consumer & Retail", ["retail", "mart", "hotel", "resort", "aviation", "airline", "travel", "tourism", "restaurant", "qsr", "pizza", "burger", "media", "entertain", "cinema", "music", "fashion", "apparel", "textile", "garment", "ecommerce", "e-commerce", "delivery", "swiggy", "zomato", "eternal", "nykaa", "matrimony"]),
    ("Infra & Capital Goods", ["infra", "engineering", "construct", "defence", "defense", "aerospace", "shipyard", "ship", "port", "logistics", "rail", "turbine", "transformer", "switchgear", "pump", "compressor", "machinery", "industrial", "capital goods", "heavy", "epc", "highway", "road", "airport", "container", "courier"]),
]

def _extract_isin_from_ikey(ikey):
    s = str(ikey or "").strip().upper()
    if "|" in s:
        cand = s.split("|", 1)[1].strip()
        if cand.startswith("INE") and len(cand) >= 10:
            return cand
    return ""

def _classify_by_keywords(text):
    low = str(text or "").lower()
    if not low:
        return None
    for sec, kws in SECTOR_KEYWORD_RULES:
        for kw in kws:
            if kw in low:
                return sec
    return None

def _classify_batch_gemini(items_list):
    """Single batched Gemini Flash call for newly listed unmapped NSE F&O stocks."""
    gem_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not gem_key or not items_list:
        return {}
    lines = [f"- {sym}: {name or sym}" for sym, name in items_list[:40]]
    prompt = (
        "Classify each Indian NSE stock into EXACTLY ONE sector from this allowed list:\n"
        + json.dumps(VALID_SECTORS)
        + "\n\nStocks to classify:\n"
        + "\n".join(lines)
        + "\n\nReturn ONLY a raw valid JSON object mapping SYMBOL -> exact sector name from the allowed list. "
        'No markdown, no explanation. Example: {"INFY": "IT"}'
    )
    valid_set = set(VALID_SECTORS)
    for model in ("gemini-2.5-flash", "gemini-2.0-flash"):
        try:
            r = SESSION.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"Content-Type": "application/json", "x-goog-api-key": gem_key},
                json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.0, "maxOutputTokens": 1024}},
                timeout=18,
            )
            if r.status_code != 200:
                continue
            j = r.json()
            parts = (((j.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
            raw_txt = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
            m = re.search(r"\{[\s\S]*\}", raw_txt)
            if not m:
                continue
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                out = {}
                for k, v in parsed.items():
                    ku = str(k).strip().upper()
                    vs = str(v).strip()
                    if vs in valid_set:
                        out[ku] = vs
                if out:
                    return out
        except Exception:
            continue
    return {}

def _classify_yahoo_fallback(sym, company_name=""):
    """Fallback classifier via Yahoo Finance search + keyword rules."""
    url = f"https://query1.finance.yahoo.com/v1/finance/search?q={requests.utils.quote(sym + '.NS', safe='')}&quotesCount=3&newsCount=0"
    j, _ = http_get_json(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10, retries=1)
    if j and isinstance(j.get("quotes"), list):
        for q in j["quotes"]:
            if not isinstance(q, dict):
                continue
            qsym = str(q.get("symbol") or "").upper()
            if qsym in (f"{sym}.NS", f"{sym}.BO", sym):
                blob = " ".join(str(q.get(k) or "") for k in ("sectorDisp", "sector", "industryDisp", "industry", "longname", "shortname"))
                sec = _classify_by_keywords(blob)
                if sec:
                    return sec, "AUTO_YAHOO"
    sec_kw = _classify_by_keywords(f"{sym} {company_name}")
    if sec_kw:
        return sec_kw, "AUTO_KEYWORD"
    return None, ""

def load_and_sync_dynamic_sector_map(fno_symbols, nse_eq, nse_eq_meta, health=None):
    """3-Tier Auto-Mapping: 1) Admin Locked Override -> 2) ISIN Rename Match -> 3) Gemini Batch + Yahoo/Keyword Fallback."""
    dyn = safe_load_json(SECTOR_MAP_DYNAMIC_FILE, {})
    if not isinstance(dyn, dict):
        dyn = {}
    symbols_map = dyn.get("symbols") if isinstance(dyn.get("symbols"), dict) else {}
    isin_map = dyn.get("isin_map") if isinstance(dyn.get("isin_map"), dict) else {}
    valid_set = set(VALID_SECTORS)
    ts_lbl = fmt_ist_short()
    dirty = False

    # Build clean effective map starting from static dictionary
    STOCK_TO_SECTOR.clear()
    STOCK_TO_SECTOR.update(STATIC_STOCK_TO_SECTOR)

    # Apply saved dynamic entries (locked Admin overrides always win; unlocked entries fill missing)
    for sym_k, rec in list(symbols_map.items()):
        if not isinstance(rec, dict):
            continue
        su = str(sym_k).strip().upper()
        sec = str(rec.get("sector") or "").strip()
        if sec not in valid_set:
            continue
        if rec.get("locked") is True or su not in STOCK_TO_SECTOR:
            STOCK_TO_SECTOR[su] = sec
        rec_isin = str(rec.get("isin") or "").strip().upper()
        if rec_isin and isin_map.get(rec_isin) != sec:
            isin_map[rec_isin] = sec
            dirty = True

    # Seed ISIN map for all currently known F&O symbols so future symbol renames auto-resolve in 0ms
    for sym in sorted(fno_symbols):
        sec = STOCK_TO_SECTOR.get(sym)
        if not sec or sec not in valid_set:
            continue
        meta = (nse_eq_meta or {}).get(sym) or {}
        isin = str(meta.get("isin") or "").strip().upper() or _extract_isin_from_ikey((nse_eq or {}).get(sym, ""))
        if isin and isin_map.get(isin) != sec:
            isin_map[isin] = sec
            dirty = True

    missing = sorted([s for s in fno_symbols if s not in STOCK_TO_SECTOR])
    newly_mapped = []

    if missing:
        still_need_ai = []
        # Tier 1: Instant ISIN match (handles company ticker renames like ZOMATO -> ETERNAL automatically!)
        for sym in missing:
            meta = (nse_eq_meta or {}).get(sym) or {}
            isin = str(meta.get("isin") or "").strip().upper() or _extract_isin_from_ikey((nse_eq or {}).get(sym, ""))
            cname = str(meta.get("name") or "").strip()
            if isin and isin in isin_map and isin_map[isin] in valid_set:
                sec = isin_map[isin]
                STOCK_TO_SECTOR[sym] = sec
                symbols_map[sym] = {
                    "sector": sec, "source": "AUTO_ISIN", "locked": False,
                    "isin": isin, "company_name": cname, "updated_at_ist": ts_lbl
                }
                newly_mapped.append((sym, sec, "AUTO_ISIN"))
                dirty = True
            else:
                still_need_ai.append((sym, cname, isin))

        # Tier 2: Single Batched Gemini Flash call for genuinely new F&O listings
        if still_need_ai:
            gem_res = _classify_batch_gemini([(s, cn) for s, cn, _ in still_need_ai])
            rem_after_gem = []
            for sym, cname, isin in still_need_ai:
                sec = gem_res.get(sym)
                if sec and sec in valid_set:
                    STOCK_TO_SECTOR[sym] = sec
                    symbols_map[sym] = {
                        "sector": sec, "source": "AUTO_GEMINI", "locked": False,
                        "isin": isin, "company_name": cname, "updated_at_ist": ts_lbl
                    }
                    if isin:
                        isin_map[isin] = sec
                    newly_mapped.append((sym, sec, "AUTO_GEMINI"))
                    dirty = True
                else:
                    rem_after_gem.append((sym, cname, isin))

            # Tier 3: Yahoo Finance + Company Name Keyword fallback
            for sym, cname, isin in rem_after_gem:
                sec, src_lbl = _classify_yahoo_fallback(sym, cname)
                if sec and sec in valid_set:
                    STOCK_TO_SECTOR[sym] = sec
                    symbols_map[sym] = {
                        "sector": sec, "source": src_lbl, "locked": False,
                        "isin": isin, "company_name": cname, "updated_at_ist": ts_lbl
                    }
                    if isin:
                        isin_map[isin] = sec
                    newly_mapped.append((sym, sec, src_lbl))
                    dirty = True

    if dirty or not os.path.exists(SECTOR_MAP_DYNAMIC_FILE):
        dyn_out = {
            "version": VERSION,
            "updated_at_ist": ts_lbl,
            "symbols": symbols_map,
            "isin_map": isin_map,
        }
        safe_save_json(SECTOR_MAP_DYNAMIC_FILE, dyn_out)

    if newly_mapped:
        print(f"[AutoMap] Auto-mapped {len(newly_mapped)} new F&O stock(s): {newly_mapped}")
        if health is not None:
            health["auto_mapped_count"] = len(newly_mapped)
        lines = [f"🧩 *Auto-Mapped New F&O Stocks ({len(newly_mapped)})*", f"🕒 `{ts_lbl}`", ""]
        for sym, sec, src in newly_mapped[:25]:
            lines.append(f"• `{esc_md(sym)}` → *{esc_md(sec)}* (`{src}`)")
        lines.append("\n_You can adjust or lock any stock's sector in 1 click from Admin → Sector Mapping._")
        send_admin_telegram("\n".join(lines))

    return {"symbols": symbols_map, "count": len(symbols_map), "auto_mapped_now": [x[0] for x in newly_mapped]}

MAJOR_INDICES = {
    "NIFTY 50":       {"ikey": "NSE_INDEX|Nifty 50",          "yf": "^NSEI",                "oc": True},
    "BANK NIFTY":     {"ikey": "NSE_INDEX|Nifty Bank",        "yf": "^NSEBANK",             "oc": True},
    "FIN NIFTY":      {"ikey": "NSE_INDEX|Nifty Fin Service", "yf": "NIFTY_FIN_SERVICE.NS", "oc": True},
    "MIDCAP NIFTY":   {"ikey": "NSE_INDEX|NIFTY MID SELECT",  "yf": "NIFTY_MID_SELECT.NS",  "oc": True},
    "SENSEX":         {"ikey": "BSE_INDEX|SENSEX",            "yf": "^BSESN",               "oc": True},
    "INDIA VIX":      {"ikey": "NSE_INDEX|India VIX",         "yf": "^INDIAVIX",            "oc": False},
    "NIFTY IT":       {"ikey": "NSE_INDEX|Nifty IT",          "yf": "^CNXIT",               "oc": False},
    "NIFTY PHARMA":   {"ikey": "NSE_INDEX|Nifty Pharma",      "yf": "^CNXPHARMA",           "oc": False},
    "NIFTY AUTO":     {"ikey": "NSE_INDEX|Nifty Auto",        "yf": "^CNXAUTO",             "oc": False},
    "NIFTY METAL":    {"ikey": "NSE_INDEX|Nifty Metal",       "yf": "^CNXMETAL",            "oc": False},
    "NIFTY FMCG":     {"ikey": "NSE_INDEX|Nifty FMCG",        "yf": "^CNXFMCG",             "oc": False},
    "NIFTY ENERGY":   {"ikey": "NSE_INDEX|Nifty Energy",      "yf": "^CNXENERGY",           "oc": False},
    "NIFTY PSU BANK": {"ikey": "NSE_INDEX|Nifty PSU Bank",    "yf": "^CNXPSUBANK",          "oc": False},
    "NIFTY REALTY":   {"ikey": "NSE_INDEX|Nifty Realty",      "yf": "^CNXREALTY",           "oc": False},
}

# Official NSE Sectoral Indices mapped to Portal Sectors (auto-verified against Upstox NSE.json.gz)
SECTOR_INDEX_DEFAULTS = {
    "Private Bank":          {"sym": "NIFTY PVT BANK",    "ikey": "NSE_INDEX|Nifty Pvt Bank",        "match": ["pvt bank", "private bank"]},
    "PSU Bank":              {"sym": "NIFTY PSU BANK",    "ikey": "NSE_INDEX|Nifty PSU Bank",        "match": ["psu bank"]},
    "Financial Services":    {"sym": "FIN NIFTY",         "ikey": "NSE_INDEX|Nifty Fin Service",     "match": ["fin service", "financial service"]},
    "IT":                    {"sym": "NIFTY IT",          "ikey": "NSE_INDEX|Nifty IT",              "match": ["nifty it"]},
    "Auto":                  {"sym": "NIFTY AUTO",        "ikey": "NSE_INDEX|Nifty Auto",            "match": ["nifty auto"]},
    "Pharma & Health":       {"sym": "NIFTY PHARMA",      "ikey": "NSE_INDEX|Nifty Pharma",          "match": ["nifty pharma"]},
    "Metal & Mining":        {"sym": "NIFTY METAL",       "ikey": "NSE_INDEX|Nifty Metal",           "match": ["nifty metal"]},
    "FMCG":                  {"sym": "NIFTY FMCG",        "ikey": "NSE_INDEX|Nifty FMCG",            "match": ["nifty fmcg"]},
    "Energy & Power":        {"sym": "NIFTY ENERGY",      "ikey": "NSE_INDEX|Nifty Energy",          "match": ["nifty energy"]},
    "Oil & Gas":             {"sym": "NIFTY OIL & GAS",   "ikey": "NSE_INDEX|Nifty Oil and Gas",     "match": ["oil and gas", "oil & gas"]},
    "Infra & Capital Goods": {"sym": "NIFTY INFRA",       "ikey": "NSE_INDEX|Nifty Infra",           "match": ["nifty infra"]},
    "Consumer Durables":     {"sym": "NIFTY CONSR DURBL", "ikey": "NSE_INDEX|Nifty Con Durables",    "match": ["consumer durable", "con durables", "consr durbl"]},
    "Realty":                {"sym": "NIFTY REALTY",      "ikey": "NSE_INDEX|Nifty Realty",          "match": ["nifty realty"]},
    "Consumer & Retail":     {"sym": "NIFTY CONSUMPTION", "ikey": "NSE_INDEX|Nifty Consumption",     "match": ["consumption"]},
}

MCX_TARGETS = [
    ("GOLD (MCX)",       "GOLD"),
    ("GOLDM (MCX)",      "GOLDM"),
    ("CRUDEOIL (MCX)",   "CRUDEOIL"),
    ("CRUDEOILM (MCX)",  "CRUDEOILM"),
    ("NATURALGAS (MCX)", "NATURALGAS"),
    ("NATGASMINI (MCX)", "NATGASMINI"),
]

DEFAULT_STRATEGIES = {
    "apex_pulse": {
        "enabled": True, "name": "Apex Pulse Strategy", "markets": "BOTH",
        "instruments": ["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"],
        "max_per_symbol": 1, "max_sl_per_symbol": 1, "use_filters": True,
        "show_name_to_users": True, "be_rr": 1.0, "ema10_exit_after_be": True,
        "ref_start": "09:20", "mcx_ref_start": "09:05",
        "cutoff_ist": "12:00", "mcx_cutoff_ist": "22:00",
        "atr_mult": 1.2, "min_candle_pct": 0.15, "max_candle_pct": 1.5,
        "skip_first_bar": True, "retest_5ema_entry": True, "retest_bars": 8
    },
    "red_bar": {
        "enabled": True, "name": "Red Bar Strategy", "markets": "BOTH",
        "instruments": ["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"],
        "max_per_symbol": 1, "max_sl_per_symbol": 1, "use_filters": True,
        "show_name_to_users": True, "be_rr": 1.0, "ema10_exit_after_be": True,
        "cutoff_ist": "12:30", "retest_bars": 8
    }
}

STRAT_PREFIX_MAP = {
    "APEX_PULSE": "Apex Pulse Strategy",
    "APX": "Apex Pulse Strategy",
    "APX_OI": "Apex Pulse Strategy",
    "RED_BAR": "Red Bar Strategy",
    "SWING1D": "MoneyFlow Pro 1D",
}

SESSION = requests.Session()
SESSION.mount("https://", HTTPAdapter(pool_connections=12, pool_maxsize=12))
SESSION.headers.update({"User-Agent": f"MoneyFlow-v{VERSION}-Scanner"})

_UPSTOX_RATE_LOCK = threading.Lock()
_LAST_UPSTOX_TS = 0.0

# ==================== TIME, FILE, HTTP & MARKDOWN HELPERS ====================
def now_ist():
    return datetime.now(IST)

def fmt_ist_full(dt=None):
    dt = dt or now_ist()
    return dt.strftime("%d-%b-%Y %I:%M %p IST")

def fmt_ist_short(dt=None):
    dt = dt or now_ist()
    return dt.strftime("%d-%b %I:%M %p IST")

def fmt_candle_ist(ts):
    if hasattr(ts, "tzinfo") and ts.tzinfo is not None:
        ts = ts.astimezone(IST)
    return ts.strftime("%d-%b %H:%M")

def norm_hhmm(val, fallback):
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(val or "").strip())
    if not m:
        return fallback
    h, mn = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 23 and 0 <= mn <= 59:
        return f"{h:02d}:{mn:02d}"
    return fallback

def esc_md(s):
    return re.sub(r"([_*`\[\]])", r"\\\1", str(s or ""))

def safe_load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def safe_save_json(path, obj, compact=False):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        if compact:
            json.dump(obj, f, separators=(",", ":"), ensure_ascii=False)
        else:
            json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)

def http_get_json(url, headers=None, timeout=14, retries=4):
    global _LAST_UPSTOX_TS
    last_err = None
    is_upstox = "api.upstox.com" in str(url or "")
    for attempt in range(retries):
        if is_upstox:
            with _UPSTOX_RATE_LOCK:
                gap = 0.065 - (time.monotonic() - _LAST_UPSTOX_TS)
                if gap > 0:
                    time.sleep(gap)
                _LAST_UPSTOX_TS = time.monotonic()
        try:
            r = SESSION.get(url, headers=headers, timeout=timeout)
            if r.status_code == 200:
                return r.json(), None
            if r.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                ra = r.headers.get("Retry-After")
                if ra and str(ra).strip().isdigit():
                    wait = min(10.0, float(ra))
                else:
                    wait = min(8.0, 0.9 * (2 ** attempt) + random.uniform(0.15, 0.45))
                time.sleep(wait)
                continue
            return None, f"HTTP {r.status_code}"
        except Exception as e:
            last_err = str(e)
            if attempt < retries - 1:
                time.sleep(min(6.0, 0.6 * (2 ** attempt) + random.uniform(0.1, 0.3)))
    return None, (last_err or "Request failed")

def load_portal_config():
    cfg = safe_load_json(CONFIG_FILE, {})
    if not isinstance(cfg, dict):
        cfg = {}
    strats = {}
    raw_s = cfg.get("strategies") if isinstance(cfg.get("strategies"), dict) else {}
    for k, d in DEFAULT_STRATEGIES.items():
        merged = dict(d)
        if isinstance(raw_s.get(k), dict):
            merged.update(raw_s[k])
        if k == "red_bar":
            merged["cutoff_ist"] = norm_hhmm(merged.get("cutoff_ist"), d["cutoff_ist"])
        if k == "mid_day":
            merged["ref_start"] = norm_hhmm(merged.get("ref_start"), d["ref_start"])
            merged["ref_end"] = norm_hhmm(merged.get("ref_end"), d["ref_end"])
        if k == "apex_pulse":
            merged["ref_start"] = norm_hhmm(merged.get("ref_start"), d["ref_start"])
            merged["mcx_ref_start"] = norm_hhmm(merged.get("mcx_ref_start"), d["mcx_ref_start"])
            merged["cutoff_ist"] = norm_hhmm(merged.get("cutoff_ist"), d["cutoff_ist"])
            merged["mcx_cutoff_ist"] = norm_hhmm(merged.get("mcx_cutoff_ist"), d["mcx_cutoff_ist"])
            merged["skip_first_bar"] = bool(merged.get("skip_first_bar", True))
            merged["retest_5ema_entry"] = bool(merged.get("retest_5ema_entry", True))
            try:
                merged["retest_bars"] = max(2, min(20, int(merged.get("retest_bars", d.get("retest_bars", 8)) or 8)))
            except Exception:
                merged["retest_bars"] = 8
            try:
                merged["atr_mult"] = max(0.5, min(4.0, float(merged.get("atr_mult", d["atr_mult"]))))
            except Exception:
                merged["atr_mult"] = 1.2
            try:
                merged["min_candle_pct"] = max(0.05, min(1.0, float(merged.get("min_candle_pct", d["min_candle_pct"]))))
            except Exception:
                merged["min_candle_pct"] = 0.15
            try:
                merged["max_candle_pct"] = max(0.5, min(5.0, float(merged.get("max_candle_pct", d["max_candle_pct"]))))
            except Exception:
                merged["max_candle_pct"] = 1.5
            if merged["min_candle_pct"] >= merged["max_candle_pct"]:
                merged["min_candle_pct"], merged["max_candle_pct"] = 0.15, 1.5
        strats[k] = merged
    cfg["strategies"] = strats
    cfg.setdefault("sentiment_mode", "ALL")
    cfg.setdefault("top_sectors", 5)
    cfg.setdefault("min_adx", 20.0)
    cfg.setdefault("min_rvol", 1.5)
    cfg["nse_open"] = norm_hhmm(cfg.get("nse_open"), "09:15")
    cfg["nse_close"] = norm_hhmm(cfg.get("nse_close"), "15:45")
    cfg["nse_no_new_entry"] = norm_hhmm(cfg.get("nse_no_new_entry"), "14:45")
    cfg["nse_square_off"] = norm_hhmm(cfg.get("nse_square_off"), "15:15")
    cfg["mcx_open"] = norm_hhmm(cfg.get("mcx_open"), "09:00")
    cfg["mcx_close"] = norm_hhmm(cfg.get("mcx_close"), "23:55")
    cfg["mcx_no_new_entry"] = norm_hhmm(cfg.get("mcx_no_new_entry"), "23:00")
    cfg["mcx_square_off"] = norm_hhmm(cfg.get("mcx_square_off"), "23:25")
    cfg.setdefault("nse_tp1_rr", float(cfg.get("tp1_rr", 2.0)))
    cfg.setdefault("nse_early_be_rr", float(cfg.get("early_be_rr", 1.0)))
    cfg.setdefault("mcx_tp1_rr", 1.5)
    cfg.setdefault("mcx_early_be_rr", 1.0)
    cfg.setdefault("link_sectors", True)
    cfg.setdefault("send_headsup_alerts", False)
    cfg.setdefault("send_status_alerts", True)
    cfg.setdefault("send_eod_summary", True)
    cfg.setdefault("data_source_pref", "AUTO")
    cfg.setdefault("ai_ml_enabled", True)
    cfg.setdefault("ai_ml_mode", "SHADOW")
    cfg.setdefault("ai_min_win_prob", 55)
    # Apex Pulse configurable settings (Cutoff < Square-Off <= NSE Close)
    ap_cut = norm_hhmm(cfg.get("apex_cutoff_ist"), "12:00")
    ap_sq  = norm_hhmm(cfg.get("apex_squareoff_ist"), "15:15")
    nse_cl = cfg["nse_close"]
    if not (ap_cut < ap_sq <= nse_cl):
        ap_cut, ap_sq = "12:00", min("15:15", nse_cl)
    cfg["apex_cutoff_ist"] = ap_cut
    cfg["apex_squareoff_ist"] = ap_sq
    try:
        cfg["apex_atr_mult"] = max(0.5, min(4.0, float(cfg.get("apex_atr_mult", 1.2))))
    except Exception:
        cfg["apex_atr_mult"] = 1.2
    try:
        cfg["apex_min_candle_pct"] = max(0.05, min(1.0, float(cfg.get("apex_min_candle_pct", 0.15))))
    except Exception:
        cfg["apex_min_candle_pct"] = 0.15
    try:
        cfg["apex_max_candle_pct"] = max(0.5, min(5.0, float(cfg.get("apex_max_candle_pct", 1.5))))
    except Exception:
        cfg["apex_max_candle_pct"] = 1.5
    if cfg["apex_min_candle_pct"] >= cfg["apex_max_candle_pct"]:
        cfg["apex_min_candle_pct"], cfg["apex_max_candle_pct"] = 0.15, 1.5
    _ap_raw_s = raw_s.get("apex_pulse") if isinstance(raw_s.get("apex_pulse"), dict) else {}
    _ap_s = strats["apex_pulse"]
    if "cutoff_ist" in _ap_raw_s and _ap_s["cutoff_ist"] < cfg["apex_squareoff_ist"] <= nse_cl:
        cfg["apex_cutoff_ist"] = _ap_s["cutoff_ist"]
    else:
        _ap_s["cutoff_ist"] = cfg["apex_cutoff_ist"]
    if "atr_mult" in _ap_raw_s:
        cfg["apex_atr_mult"] = _ap_s["atr_mult"]
    else:
        _ap_s["atr_mult"] = cfg["apex_atr_mult"]
    if "min_candle_pct" in _ap_raw_s and "max_candle_pct" in _ap_raw_s and _ap_s["min_candle_pct"] < _ap_s["max_candle_pct"]:
        cfg["apex_min_candle_pct"] = _ap_s["min_candle_pct"]
        cfg["apex_max_candle_pct"] = _ap_s["max_candle_pct"]
    else:
        _ap_s["min_candle_pct"] = cfg["apex_min_candle_pct"]
        _ap_s["max_candle_pct"] = cfg["apex_max_candle_pct"]
    try:
        _def_rv_g = float(cfg.get("min_rvol", 1.5) if cfg.get("min_rvol") is not None else 1.5)
        _raw_ap_rv = cfg.get("apex_min_rvol")
        cfg["apex_min_rvol"] = max(0.0, min(10.0, float(_raw_ap_rv) if _raw_ap_rv not in (None, "") else _def_rv_g))
    except Exception:
        cfg["apex_min_rvol"] = 1.2
    try:
        _def_adx_g = float(cfg.get("min_adx", 20.0) if cfg.get("min_adx") is not None else 20.0)
        _raw_ap_adx = cfg.get("apex_min_adx")
        cfg["apex_min_adx"] = max(0.0, min(60.0, float(_raw_ap_adx) if _raw_ap_adx not in (None, "") else _def_adx_g))
    except Exception:
        cfg["apex_min_adx"] = 20.0

    # Institutional accuracy parameters (Phase 1, 2 & 3 — NSE + MCX)
    cfg.setdefault("breakout_body_ratio_min", 0.55)
    cfg.setdefault("retest_body_ratio_min", 0.35)
    cfg.setdefault("require_adx_slope_di", True)
    cfg.setdefault("apex_max_chase_mult", 1.0)
    cfg.setdefault("active_max_chase_atr_mult", 1.5)
    cfg.setdefault("pdh_pdl_min_r", 1.5)
    cfg.setdefault("atr_retest_band_mult", 0.20)
    cfg.setdefault("atr_retest_ema_mult", 0.15)
    cfg.setdefault("max_per_sector_open", 2)
    cfg.setdefault("oi_level_rejection_confirm", True)
    cfg.setdefault("swing_require_nifty_regime", True)
    cfg.setdefault("swing_require_weekly_ema20", True)
    cfg.setdefault("swing_require_rs", True)
    cfg.setdefault("swing_strict_eod", True)
    cfg.setdefault("vix_regime_enabled", True)
    cfg.setdefault("vix_block_nse_opt_buy_panic", True)
    # Approximate round-trip slippage + brokerage + STT/CTT/taxes in bps (100 bps = 1%)
    cfg.setdefault("cost_bps_nse_eq", 8.0)
    cfg.setdefault("cost_bps_fut", 5.0)
    cfg.setdefault("cost_bps_opt", 60.0)
    cfg.setdefault("cost_bps_mcx", 6.0)
    cfg.setdefault("cost_bps_swing", 25.0)
    # AI Brain & Meta-Labeling (200+ closed trades -> Logistic / LightGBM)
    cfg.setdefault("ai_min_bucket_samples", 25)
    cfg.setdefault("ai_bayes_alpha", 15.0)
    cfg.setdefault("meta_min_closed_trades", 200)
    cfg.setdefault("meta_prob_threshold", 0.58)
    # Walk-Forward Out-of-Sample Backtest settings
    cfg.setdefault("wf_max_trades", 400)
    cfg.setdefault("wf_is_ratio", 0.70)
    return cfg

def load_upstox_token():
    meta = {}
    if os.path.exists(TOKEN_VAULT_FILE) and Fernet is not None:
        meta = safe_load_json(TOKEN_VAULT_FILE, {})
        enc = meta.get("enc") if isinstance(meta, dict) else None
        if enc:
            for secret in [ENCRYPTION_KEY, TG_TOKEN]:
                if not secret:
                    continue
                try:
                    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
                    tok = Fernet(key).decrypt(enc.encode("utf-8")).decode("utf-8").strip()
                    if tok:
                        return tok, meta
                except Exception:
                    continue
    if ENV_UPSTOX_TOKEN:
        return ENV_UPSTOX_TOKEN, {"updated_at_ist": "Env Secret", "validity_days": 365}
    return None, (meta if isinstance(meta, dict) else {})

def send_telegram(text, button_url=None, button_text=None, add_footer=True):
    if not TG_TOKEN or not TG_CHAT or not text:
        return False
    full_text = str(text)
    if add_footer and PORTAL_URL and PORTAL_URL not in full_text:
        full_text = f"{full_text}\n\n━━━━━━━━━━━━━━━━━━━━\n🌐 Live Terminal: {PORTAL_URL}"
    btn_u = button_url or PORTAL_URL
    btn_t = button_text or "🚀 Open MoneyFlow Pro Terminal"
    reply_markup = {"inline_keyboard": [[{"text": btn_t, "url": btn_u}]]} if btn_u else None
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    chunks = [full_text[i:i + 3800] for i in range(0, len(full_text), 3800)]
    ok_all = True
    for idx, chunk in enumerate(chunks):
        is_last = (idx == len(chunks) - 1)
        payload = {
            "chat_id": TG_CHAT,
            "text": chunk,
            "parse_mode": "Markdown",
            "disable_web_page_preview": True,
        }
        if is_last and reply_markup:
            payload["reply_markup"] = reply_markup
        sent = False
        for _ in range(2):
            try:
                r = SESSION.post(url, json=payload, timeout=12)
                if r.status_code == 400:
                    fb_payload = {"chat_id": TG_CHAT, "text": chunk, "disable_web_page_preview": True}
                    if is_last and reply_markup:
                        fb_payload["reply_markup"] = reply_markup
                    r = SESSION.post(url, json=fb_payload, timeout=12)
                if r.status_code == 200:
                    sent = True
                    break
            except Exception:
                time.sleep(0.5)
        if not sent:
            ok_all = False
    return ok_all

def send_telegram_batches(items, header, max_chars=3400, default_url=None, default_btn_text=None):
    if not items:
        return True
    norm_items = []
    for it in items:
        if isinstance(it, dict):
            norm_items.append(it)
        else:
            norm_items.append({"text": str(it), "url": default_url or PORTAL_URL, "btn_text": default_btn_text or "🚀 Open MoneyFlow Pro Terminal"})
    cur = header
    batch_items = []
    ok_all = True

    def _flush(msg_txt, b_items):
        if len(b_items) == 1:
            u = b_items[0].get("url") or default_url or PORTAL_URL
            bt = b_items[0].get("btn_text") or default_btn_text or "🚀 Open MoneyFlow Pro Terminal"
        else:
            u = default_url or f"{PORTAL_URL}/?tab=active"
            bt = default_btn_text or "🚀 Open MoneyFlow Pro Terminal"
        return send_telegram(msg_txt, button_url=u, button_text=bt, add_footer=True)

    for it in norm_items:
        txt = it.get("text", "")
        block = f"\n\n{txt}"
        if len(cur) + len(block) > max_chars and cur != header:
            ok_all = _flush(cur, batch_items) and ok_all
            cur = f"{header} (cont.)\n\n{txt}"
            batch_items = [it]
        else:
            cur += block
            batch_items.append(it)
    if cur and batch_items:
        ok_all = _flush(cur, batch_items) and ok_all
    return ok_all

def send_admin_telegram(text):
    if not TG_TOKEN or not ADMIN_TG_CHAT or not text:
        return False
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    ok_all = True
    for i in range(0, len(text), 3800):
        chunk = text[i:i + 3800]
        sent = False
        for _ in range(2):
            try:
                r = SESSION.post(url, json={"chat_id": ADMIN_TG_CHAT, "text": chunk, "parse_mode": "Markdown"}, timeout=12)
                if r.status_code == 400:
                    r = SESSION.post(url, json={"chat_id": ADMIN_TG_CHAT, "text": chunk}, timeout=12)
                if r.status_code == 200:
                    sent = True
                    break
            except Exception:
                time.sleep(0.5)
        if not sent:
            ok_all = False
    return ok_all

def send_admin_document(file_bytes, filename, caption="", mime="application/zip", chat_id=None):
    target_chat = chat_id or ADMIN_TG_CHAT
    if not TG_TOKEN or not target_chat or not file_bytes:
        return False
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendDocument"
    try:
        r = SESSION.post(
            url,
            data={"chat_id": target_chat, "caption": caption[:900]},
            files={"document": (filename, io.BytesIO(file_bytes), mime)},
            timeout=30,
        )
        return r.status_code == 200
    except Exception as e:
        print(f"[TelegramDoc] sendDocument error: {e}")
        return False

# Official Indian Market Holidays (2026 & 2027): FULL = NSE & MCX closed; NSE_ONLY = NSE closed, MCX Evening open 17:00-23:55 IST
MARKET_HOLIDAYS = {
    # 2026
    "2026-01-26": {"name": "Republic Day",               "type": "FULL"},
    "2026-03-03": {"name": "Holi",                       "type": "NSE_ONLY"},
    "2026-03-26": {"name": "Shri Ram Navami",            "type": "NSE_ONLY"},
    "2026-03-31": {"name": "Shri Mahavir Jayanti",       "type": "NSE_ONLY"},
    "2026-04-03": {"name": "Good Friday",                "type": "FULL"},
    "2026-04-14": {"name": "Dr. Baba Saheb Ambedkar Jayanti", "type": "NSE_ONLY"},
    "2026-05-01": {"name": "Maharashtra Day",            "type": "NSE_ONLY"},
    "2026-05-28": {"name": "Bakri Id",                   "type": "NSE_ONLY"},
    "2026-06-26": {"name": "Muharram",                   "type": "NSE_ONLY"},
    "2026-09-14": {"name": "Ganesh Chaturthi",           "type": "NSE_ONLY"},
    "2026-10-02": {"name": "Mahatma Gandhi Jayanti",     "type": "FULL"},
    "2026-10-20": {"name": "Dussehra",                   "type": "NSE_ONLY"},
    "2026-11-10": {"name": "Diwali Balipratipada",       "type": "NSE_ONLY"},
    "2026-11-24": {"name": "Prakash Gurpurb Sri Guru Nanak Dev", "type": "NSE_ONLY"},
    "2026-12-25": {"name": "Christmas",                  "type": "FULL"},
    # 2027
    "2027-01-26": {"name": "Republic Day",               "type": "FULL"},
    "2027-03-22": {"name": "Holi",                       "type": "NSE_ONLY"},
    "2027-03-26": {"name": "Good Friday",                "type": "FULL"},
    "2027-04-14": {"name": "Dr. Baba Saheb Ambedkar Jayanti", "type": "NSE_ONLY"},
    "2027-04-15": {"name": "Shri Ram Navami",            "type": "NSE_ONLY"},
    "2027-04-19": {"name": "Shri Mahavir Jayanti",       "type": "NSE_ONLY"},
    "2027-05-17": {"name": "Bakri Id",                   "type": "NSE_ONLY"},
    "2027-06-15": {"name": "Muharram",                   "type": "NSE_ONLY"},
    "2027-10-02": {"name": "Mahatma Gandhi Jayanti",     "type": "FULL"},
    "2027-10-11": {"name": "Dussehra",                   "type": "NSE_ONLY"},
    "2027-10-29": {"name": "Diwali Balipratipada",       "type": "NSE_ONLY"},
    "2027-11-15": {"name": "Guru Nanak Jayanti",         "type": "NSE_ONLY"},
    "2027-12-25": {"name": "Christmas",                  "type": "FULL"},
}

def get_holiday_info(now_dt, cfg):
    today_iso = now_dt.strftime("%Y-%m-%d")
    sp_date = str((cfg or {}).get("special_trading_date") or "").strip()
    sp_lbl = str((cfg or {}).get("special_trading_label") or "").strip()
    if sp_date and sp_date == today_iso:
        return {
            "date": today_iso, "is_holiday": False, "type": "SPECIAL",
            "name": sp_lbl or "Special Trading Session",
            "mcx_evening_open": True, "special_override": True,
        }
    hol = MARKET_HOLIDAYS.get(today_iso)
    if hol:
        return {
            "date": today_iso, "is_holiday": True, "type": hol["type"],
            "name": hol["name"],
            "mcx_evening_open": (hol["type"] == "NSE_ONLY"),
            "special_override": False,
        }
    return {"date": today_iso, "is_holiday": False, "type": "NONE", "name": "", "mcx_evening_open": False, "special_override": False}

def check_market_windows(now_dt, cfg):
    hol = get_holiday_info(now_dt, cfg)
    hhmm = now_dt.strftime("%H:%M")
    nse_o = cfg.get("nse_open", "09:15")
    nse_c = max(cfg.get("nse_close", "15:45"), "16:45")
    mcx_o = cfg.get("mcx_open", "09:00")
    mcx_c = max(cfg.get("mcx_close", "23:55"), "23:59")
    if hol.get("special_override"):
        # Special Trading Day (e.g. Budget Saturday / Muhurat Sunday): allow active scan during session hours
        return (nse_o <= hhmm <= max(nse_c, "20:30")), (mcx_o <= hhmm <= mcx_c)
    if now_dt.weekday() >= 5:
        return False, False
    if hol.get("is_holiday"):
        if hol["type"] == "FULL":
            return False, False
        if hol["type"] == "NSE_ONLY":
            return False, ("17:00" <= hhmm <= mcx_c)
    nse_active = (nse_o <= hhmm <= nse_c)
    mcx_active = (mcx_o <= hhmm <= mcx_c)
    return nse_active, mcx_active

def _record_err(health, msg):
    if health is None:
        return
    errs = health.setdefault("errors_sample", [])
    if len(errs) < 6:
        errs.append(str(msg)[:160])

# ==================== UPSTOX MASTER & CANDLE FETCHERS ====================
MCX_UNIT_MULTIPLIERS = {
    "GOLD": 100, "GOLDM": 10, "CRUDEOIL": 100, "CRUDEOILM": 10,
    "NATURALGAS": 1250, "NATGASMINI": 250,
}

def load_upstox_instruments(token, health, force_refresh=False):
    nse_eq, nse_fut, mcx_fut, fno_symbols = {}, {}, {}, set()
    oc_expiries, mcx_opt_underlyings, mcx_opt_contracts, sec_idx_keys, nse_eq_meta, lot_sizes = {}, {}, {}, {}, {}, {}
    for _sec, _meta in SECTOR_INDEX_DEFAULTS.items():
        sec_idx_keys[_meta["sym"]] = _meta["ikey"]

    today_dt = now_ist()
    today_iso = today_dt.strftime("%Y-%m-%d")
    cached = safe_load_json(INSTRUMENTS_CACHE_FILE, {})
    cache_valid_struct = (
        isinstance(cached, dict)
        and isinstance(cached.get("nse_eq"), dict)
        and 100 <= len(cached["nse_eq"]) <= 300
        and isinstance(cached.get("fno_symbols"), list)
        and 100 <= len(cached["fno_symbols"]) <= 300
        and isinstance(cached.get("mcx_fut"), dict)
        and isinstance(cached.get("lot_sizes"), dict)
        and len(cached.get("lot_sizes") or {}) >= 10
    )
    if (not force_refresh) and cache_valid_struct and cached.get("date_ist") == today_iso:
        if health is not None:
            health["inst_cache_hit"] = True
            health["fno_universe_source"] = "CACHE_TODAY"
        print(f"[Cache] Loaded {INSTRUMENTS_CACHE_FILE} for {today_iso} ({len(cached['nse_eq'])} NSE F&O stocks, {len(cached['lot_sizes'])} lot sizes)")
        return (
            cached["nse_eq"],
            cached.get("nse_fut") or {},
            cached["mcx_fut"],
            set(cached["fno_symbols"]),
            cached.get("oc_expiries") or {},
            cached.get("mcx_opt_underlyings") or {},
            cached.get("mcx_opt_contracts") or {},
            cached.get("sec_idx_keys") or sec_idx_keys,
            cached.get("nse_eq_meta") or {},
            cached.get("lot_sizes") or {},
        )

    if health is not None:
        health["inst_cache_hit"] = False
    today_ms = int(today_dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)

    def fetch_gz_json(url):
        for attempt in range(3):
            try:
                r = SESSION.get(url, timeout=30)
                if r.status_code == 200:
                    return json.loads(gzip.decompress(r.content).decode("utf-8"))
            except Exception as e:
                if attempt == 2:
                    _record_err(health, f"Instrument gz {url.rsplit('/',1)[-1]}: {e}")
                time.sleep(0.6)
        return []

    nse_list = fetch_gz_json("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz")
    bse_list = fetch_gz_json("https://assets.upstox.com/market-quote/instruments/exchange/BSE.json.gz")
    mcx_list = fetch_gz_json("https://assets.upstox.com/market-quote/instruments/exchange/MCX.json.gz")

    eq_map, eq_meta_all, fut_candidates, raw_fno, idx_exp = {}, {}, {}, set(), {}
    lot_candidates = {}  # usym -> list of (exp, lot_size)

    nse_index_rows = []
    for row in nse_list:
        seg = row.get("segment", "")
        itype = row.get("instrument_type", "")
        tsym = str(row.get("trading_symbol", "")).upper().strip()
        ikey = row.get("instrument_key", "")
        if seg == "NSE_INDEX" and ikey:
            nse_index_rows.append((str(row.get("name") or tsym or ikey).lower(), str(tsym).lower(), ikey))
        if seg == "NSE_EQ" and itype == "EQ" and tsym and ikey:
            eq_map[tsym] = ikey
            eq_meta_all[tsym] = {
                "isin": str(row.get("isin") or "").strip().upper() or _extract_isin_from_ikey(ikey),
                "name": str(row.get("name") or "").strip(),
            }
        elif seg == "NSE_FO" and itype == "FUT":
            usym = str(row.get("underlying_symbol", "")).upper().strip()
            utype = str(row.get("underlying_type", "")).upper().strip()
            exp = int(row.get("expiry") or 0)
            lot = int(row.get("lot_size") or 0)
            if usym and exp >= today_ms:
                if usym not in EXCLUDED_FNO_TOKENS and utype in ("", "EQUITY", "EQ"):
                    raw_fno.add(usym)
                fut_candidates.setdefault(usym, []).append((exp, ikey, tsym))
                if lot > 0:
                    lot_candidates.setdefault(usym, []).append((exp, lot))
        elif seg == "NSE_FO" and itype in ("CE", "PE"):
            usym = str(row.get("underlying_symbol", "")).upper().strip()
            exp = int(row.get("expiry") or 0)
            lot = int(row.get("lot_size") or 0)
            if usym in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY") and exp >= today_ms:
                idx_exp.setdefault(usym, set()).add(exp)
                if lot > 0:
                    lot_candidates.setdefault(usym, []).append((exp, lot))

    for row in bse_list:
        if row.get("segment") == "BSE_FO" and row.get("instrument_type") in ("CE", "PE", "FUT"):
            usym = str(row.get("underlying_symbol", "")).upper().strip()
            exp = int(row.get("expiry") or 0)
            lot = int(row.get("lot_size") or 0)
            if usym == "SENSEX" and exp >= today_ms:
                if row.get("instrument_type") in ("CE", "PE"):
                    idx_exp.setdefault("SENSEX", set()).add(exp)
                if lot > 0:
                    lot_candidates.setdefault("SENSEX", []).append((exp, lot))
            elif usym == "BANKEX" and exp >= today_ms and lot > 0:
                lot_candidates.setdefault("BANKEX", []).append((exp, lot))

    for sym in raw_fno:
        if sym in eq_map:
            nse_eq[sym] = eq_map[sym]
            if sym in eq_meta_all:
                nse_eq_meta[sym] = eq_meta_all[sym]
            fno_symbols.add(sym)

    idx_fut_map = {"NIFTY": "NIFTY FUT", "BANKNIFTY": "BANKNIFTY FUT", "FINNIFTY": "FINNIFTY FUT"}
    for usym, label in idx_fut_map.items():
        cands = sorted(fut_candidates.get(usym, []), key=lambda x: x[0])
        if cands:
            nse_fut[label] = cands[0][1]

    idx_name_map = {
        "NIFTY": "NIFTY 50", "BANKNIFTY": "BANK NIFTY",
        "FINNIFTY": "FIN NIFTY", "MIDCPNIFTY": "MIDCAP NIFTY", "SENSEX": "SENSEX"
    }
    for usym, disp in idx_name_map.items():
        exps = sorted(idx_exp.get(usym, set()))
        if exps:
            oc_expiries[disp] = datetime.fromtimestamp(exps[0] / 1000, IST).strftime("%Y-%m-%d")

    mcx_cands, mcx_opt_meta = {}, {}
    target_roots = {root for _, root in MCX_TARGETS}
    for row in mcx_list:
        if row.get("segment") != "MCX_FO":
            continue
        itype = str(row.get("instrument_type", "")).upper().strip()
        usym = str(row.get("underlying_symbol") or row.get("asset_symbol") or row.get("name") or "").upper().strip()
        exp = int(row.get("expiry") or 0)
        if usym not in target_roots or exp < today_ms:
            continue
        if itype == "FUT":
            _mlot = int(row.get("lot_size") or 0)
            _qmul = int(float(row.get("qty_multiplier") or 0) or 0)
            mcx_cands.setdefault(usym, []).append((exp, row.get("instrument_key", ""), _mlot, _qmul))
        elif itype in ("CE", "PE"):
            uk = str(row.get("underlying_key") or "").strip()
            strike = float(row.get("strike_price") or 0.0)
            ikey = str(row.get("instrument_key") or "").strip()
            if strike > 0 and ikey:
                mcx_opt_meta.setdefault(usym, []).append((exp, uk, strike, itype, ikey))

    # Build canonical live server lot_sizes map (nearest expiry contract lot size from Upstox master)
    for usym, lc_list in lot_candidates.items():
        lc_sorted = sorted(lc_list, key=lambda x: x[0])
        if lc_sorted and lc_sorted[0][1] > 0:
            lot_sizes[usym] = int(lc_sorted[0][1])
    for usym, disp in idx_name_map.items():
        if usym in lot_sizes:
            lot_sizes[disp] = lot_sizes[usym]
    for usym, label in idx_fut_map.items():
        if usym in lot_sizes:
            lot_sizes[label] = lot_sizes[usym]

    for disp, root in MCX_TARGETS:
        cands = sorted(mcx_cands.get(root, []), key=lambda x: x[0])
        if cands:
            mcx_fut[disp] = cands[0][1]
            _ml = int(cands[0][2] or 0)
            _qm = int(cands[0][3] or 0)
            # In Upstox MCX master, lot_size is often 1 (1 contract); use qty_multiplier or contract unit multiplier
            eff_mcx_lot = _ml if _ml > 1 else (_qm if _qm > 1 else MCX_UNIT_MULTIPLIERS.get(root, 1))
            lot_sizes[disp] = int(eff_mcx_lot)
            lot_sizes[root] = int(eff_mcx_lot)
        opt_rows = sorted(mcx_opt_meta.get(root, []), key=lambda x: x[0])
        if opt_rows:
            near_exp = opt_rows[0][0]
            oc_expiries[disp] = datetime.fromtimestamp(near_exp / 1000, IST).strftime("%Y-%m-%d")
            near_opts = [r for r in opt_rows if r[0] == near_exp]
            uk_match = next((r[1] for r in near_opts if r[1]), "")
            if uk_match:
                mcx_opt_underlyings[disp] = uk_match
            elif mcx_fut.get(disp):
                mcx_opt_underlyings[disp] = mcx_fut[disp]
            mcx_opt_contracts[disp] = [
                {"strike": r[2], "type": r[3], "ikey": r[4], "underlying_key": r[1]}
                for r in near_opts
            ]

    # Self-heal sectoral index instrument keys directly from Upstox NSE.json.gz
    for _sec, _meta in SECTOR_INDEX_DEFAULTS.items():
        _matched_key = None
        for _pat in _meta["match"]:
            for _nm, _ts, _ik in nse_index_rows:
                if _nm == _pat or _ts == _pat or _ik.lower().endswith("|" + _pat):
                    _matched_key = _ik
                    break
            if _matched_key:
                break
        if not _matched_key:
            for _pat in _meta["match"]:
                for _nm, _ts, _ik in nse_index_rows:
                    if _pat in _nm or _pat in _ts or _pat in _ik.lower():
                        _matched_key = _ik
                        break
                if _matched_key:
                    break
        if _matched_key:
            sec_idx_keys[_meta["sym"]] = _matched_key

    if 100 <= len(nse_eq) <= 300:
        if health is not None:
            health["fno_universe_source"] = "UPSTOX_MASTER"
        safe_save_json(INSTRUMENTS_CACHE_FILE, {
            "date_ist": today_iso,
            "nse_eq": nse_eq,
            "nse_fut": nse_fut,
            "mcx_fut": mcx_fut,
            "fno_symbols": sorted(fno_symbols),
            "oc_expiries": oc_expiries,
            "mcx_opt_underlyings": mcx_opt_underlyings,
            "mcx_opt_contracts": mcx_opt_contracts,
            "sec_idx_keys": sec_idx_keys,
            "nse_eq_meta": nse_eq_meta,
            "lot_sizes": lot_sizes,
        }, compact=True)
        print(f"[Cache] Saved {INSTRUMENTS_CACHE_FILE} for {today_iso} ({len(nse_eq)} NSE F&O stocks, {len(sec_idx_keys)} sector indices, {len(lot_sizes)} lot sizes)")
    elif cache_valid_struct:
        # CDN fetch failed or returned invalid count — safely fall back to last good F&O cache instead of 585 cash stocks!
        if health is not None:
            health["inst_cache_hit"] = True
            health["fno_universe_source"] = "CACHE_STALE_FALLBACK"
        print(f"[Cache] Upstox CDN returned {len(nse_eq)} stocks; falling back to saved {INSTRUMENTS_CACHE_FILE} ({len(cached['nse_eq'])} NSE F&O stocks)")
        return (
            cached["nse_eq"],
            cached.get("nse_fut") or {},
            cached["mcx_fut"],
            set(cached["fno_symbols"]),
            cached.get("oc_expiries") or {},
            cached.get("mcx_opt_underlyings") or {},
            cached.get("mcx_opt_contracts") or {},
            cached.get("sec_idx_keys") or sec_idx_keys,
            cached.get("nse_eq_meta") or {},
            cached.get("lot_sizes") or {},
        )

    return nse_eq, nse_fut, mcx_fut, fno_symbols, oc_expiries, mcx_opt_underlyings, mcx_opt_contracts, sec_idx_keys, nse_eq_meta, lot_sizes

def _candles_to_df(candles):
    if not candles:
        return pd.DataFrame()
    rows = []
    for c in candles:
        if len(c) < 6:
            continue
        rows.append((c[0], float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5])))
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["Time", "Open", "High", "Low", "Close", "Volume"])
    df["Time"] = pd.to_datetime(df["Time"], utc=True).dt.tz_convert(IST)
    return df.sort_values("Time").drop_duplicates(subset=["Time"], keep="last").set_index("Time")

def _df_to_compact_bars(df, max_bars=35):
    if df is None or df.empty:
        return []
    sub = df.tail(max_bars)
    out = []
    for ts, r in sub.iterrows():
        out.append([
            int(ts.timestamp()),
            round(float(r["Open"]), 2),
            round(float(r["High"]), 2),
            round(float(r["Low"]), 2),
            round(float(r["Close"]), 2),
            int(round(float(r["Volume"]))),
        ])
    return out

def _compact_bars_to_df(bars):
    if not bars:
        return pd.DataFrame()
    rows = []
    for b in bars:
        if len(b) < 6:
            continue
        rows.append((datetime.fromtimestamp(int(b[0]), IST), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5])))
    if not rows:
        return pd.DataFrame()
    return (
        pd.DataFrame(rows, columns=["Time", "Open", "High", "Low", "Close", "Volume"])
        .sort_values("Time").drop_duplicates(subset=["Time"], keep="last").set_index("Time")
    )

def load_hist_5m_cache(force_refresh=False):
    today_iso = now_ist().strftime("%Y-%m-%d")
    if force_refresh:
        return {"date_ist": today_iso, "bars": {}}, False
    cached = safe_load_json(HIST_5M_CACHE_FILE, {})
    if isinstance(cached, dict) and cached.get("date_ist") == today_iso and isinstance(cached.get("bars"), dict) and len(cached["bars"]) >= 50:
        return cached, True
    return {"date_ist": today_iso, "bars": {}}, False

def fetch_candles_upstox(ikey, token, interval="5m", days_back=6, prior_bars_cache=None, cache_key=None):
    if not token or not ikey:
        return pd.DataFrame(), False
    hdr = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    today_dt = now_ist()
    today = today_dt.strftime("%Y-%m-%d")
    today_date = today_dt.date()
    frm = (today_dt - timedelta(days=days_back)).strftime("%Y-%m-%d")
    enc = requests.utils.quote(ikey, safe="")
    candles = []
    used_intraday_only = False

    if interval == "5m":
        cached_bars = prior_bars_cache.get(cache_key) if (isinstance(prior_bars_cache, dict) and cache_key) else None
        if cached_bars and len(cached_bars) >= 15:
            # Single-call intraday fast path (halves Upstox API usage!)
            j2, _ = http_get_json(f"https://api.upstox.com/v3/historical-candle/intraday/{enc}/minutes/5", headers=hdr, timeout=14, retries=4)
            intra_c = ((j2.get("data") or {}).get("candles") or []) if j2 else []
            if intra_c:
                df_prev = _compact_bars_to_df(cached_bars)
                df_intra = _candles_to_df(intra_c)
                merged = pd.concat([df_prev, df_intra]).sort_index()
                merged = merged[~merged.index.duplicated(keep="last")]
                return merged, True
            # Fallback to historical-candle if intraday came back empty (e.g., holiday/off-hours)
            j1, _ = http_get_json(f"https://api.upstox.com/v3/historical-candle/{enc}/minutes/5/{today}/{frm}", headers=hdr, timeout=14, retries=4)
            if j1:
                candles.extend((j1.get("data") or {}).get("candles") or [])
            return _candles_to_df(candles), False

        j1, _ = http_get_json(f"https://api.upstox.com/v3/historical-candle/{enc}/minutes/5/{today}/{frm}", headers=hdr, timeout=14, retries=4)
        if j1:
            candles.extend((j1.get("data") or {}).get("candles") or [])
        j2, _ = http_get_json(f"https://api.upstox.com/v3/historical-candle/intraday/{enc}/minutes/5", headers=hdr, timeout=14, retries=4)
        if j2:
            candles.extend((j2.get("data") or {}).get("candles") or [])
        df_all = _candles_to_df(candles)
        if not df_all.empty and isinstance(prior_bars_cache, dict) and cache_key:
            past_df = df_all[df_all.index.date < today_date]
            if len(past_df) >= 15:
                prior_bars_cache[cache_key] = _df_to_compact_bars(past_df, max_bars=35)
        return df_all, used_intraday_only

    elif interval == "1d":
        j1, _ = http_get_json(f"https://api.upstox.com/v3/historical-candle/{enc}/days/1/{today}/{frm}", headers=hdr, timeout=16, retries=4)
        if j1:
            candles.extend((j1.get("data") or {}).get("candles") or [])
        j2, _ = http_get_json(f"https://api.upstox.com/v3/historical-candle/intraday/{enc}/days/1", headers=hdr, timeout=12, retries=4)
        if j2:
            candles.extend((j2.get("data") or {}).get("candles") or [])
    return _candles_to_df(candles), False

def fetch_candles_upstox_range(ikey, token, to_date_iso, from_date_iso, interval="5m"):
    """Fetch exact historical candles for any target date range from Upstox V3 (used by Apex Backtest)."""
    if not token or not ikey:
        return pd.DataFrame()
    hdr = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    enc = requests.utils.quote(ikey, safe="")
    candles = []
    if interval == "5m":
        j1, _ = http_get_json(
            f"https://api.upstox.com/v3/historical-candle/{enc}/minutes/5/{to_date_iso}/{from_date_iso}",
            headers=hdr, timeout=16, retries=4
        )
        if j1:
            candles.extend((j1.get("data") or {}).get("candles") or [])
        if to_date_iso == now_ist().strftime("%Y-%m-%d"):
            j2, _ = http_get_json(
                f"https://api.upstox.com/v3/historical-candle/intraday/{enc}/minutes/5",
                headers=hdr, timeout=14, retries=3
            )
            if j2:
                candles.extend((j2.get("data") or {}).get("candles") or [])
    return _candles_to_df(candles)

def fetch_candles_yahoo(yf_sym, interval="5m", range_str="5d"):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(yf_sym, safe='')}?range={range_str}&interval={interval}"
    j, _ = http_get_json(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12, retries=2)
    if not j:
        return pd.DataFrame()
    res = (j.get("chart", {}).get("result") or [None])[0]
    if not res:
        return pd.DataFrame()
    ts = res.get("timestamp") or []
    q = (res.get("indicators", {}).get("quote") or [{}])[0]
    opens, highs, lows, closes = q.get("open") or [], q.get("high") or [], q.get("low") or [], q.get("close") or []
    vols = q.get("volume") or []
    if not ts or not opens:
        return pd.DataFrame()
    rows = []
    for i, t in enumerate(ts):
        if i >= len(opens) or i >= len(highs) or i >= len(lows) or i >= len(closes):
            continue
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        v = vols[i] if i < len(vols) and vols[i] is not None else 0
        if None in (o, h, l, c):
            continue
        rows.append((datetime.fromtimestamp(t, IST), float(o), float(h), float(l), float(c), float(v)))
    if not rows:
        return pd.DataFrame()
    return (
        pd.DataFrame(rows, columns=["Time","Open","High","Low","Close","Volume"])
        .sort_values("Time").drop_duplicates("Time", keep="last").set_index("Time")
    )

def get_candles(symbol, ikey, token, pref="AUTO", interval="5m", days_back=6, prior_bars_cache=None, return_fast_flag=False):
    df, src, fast_hit = pd.DataFrame(), None, False
    if pref != "YAHOO" and token and ikey:
        df, fast_hit = fetch_candles_upstox(
            ikey, token, interval=interval, days_back=days_back,
            prior_bars_cache=prior_bars_cache, cache_key=symbol if interval == "5m" else None
        )
        if not df.empty:
            src = "UPSTOX"
    if df.empty and pref != "UPSTOX" and "(MCX)" not in symbol and not any(x in symbol for x in (" CE", " PE", " FUT")):
        yf_sym = MAJOR_INDICES.get(symbol, {}).get("yf") or f"{symbol}.NS"
        df = fetch_candles_yahoo(yf_sym, interval=interval, range_str=("6mo" if interval == "1d" else "5d"))
        if not df.empty:
            src = "YAHOO"
    if return_fast_flag:
        return df, src, fast_hit
    return df, src

# ==================== 20-DAY AVG VOLUME CACHE (TRUE TIME-ADJUSTED RVOL) ====================
def load_or_refresh_avg_vol_20d(fno_symbols, nse_eq, token, pref, force_refresh=False):
    today_date = now_ist().date()
    today_iso = today_date.strftime("%Y-%m-%d")
    cache = safe_load_json(AVG_VOL_FILE, {})
    vols = dict(cache.get("vols") or {}) if isinstance(cache, dict) else {}
    cache_date = str(cache.get("date_ist") or "") if isinstance(cache, dict) else ""

    missing = [s for s in sorted(fno_symbols) if s not in vols or float(vols.get(s) or 0) <= 0]
    need_full = force_refresh or (cache_date != today_iso and now_ist().weekday() < 5) or (len(missing) > max(15, int(len(fno_symbols) * 0.15)))
    targets = sorted(fno_symbols) if need_full else missing
    if not targets:
        return vols

    print(f"[RVOL] Refreshing 20D avg volume for {len(targets)} symbols...")
    def _fetch_v(sym):
        df_1d, _ = get_candles(sym, nse_eq.get(sym, ""), token, pref=pref, interval="1d", days_back=45)
        if df_1d.empty:
            return sym, None
        past = df_1d[df_1d.index.date < today_date]
        if len(past) < 5:
            past = df_1d
        tail20 = past["Volume"].tail(20)
        mean_v = float(tail20.mean()) if not tail20.empty else 0.0
        return sym, (round(mean_v, 2) if mean_v > 0 else None)

    updated = 0
    with ThreadPoolExecutor(max_workers=5) as ex:
        for fut in as_completed([ex.submit(_fetch_v, s) for s in targets]):
            try:
                sym, mv = fut.result()
                if mv and mv > 0:
                    vols[sym] = mv
                    updated += 1
            except Exception:
                pass

    if updated > 0:
        safe_save_json(AVG_VOL_FILE, {"date_ist": today_iso, "vols": vols})
    return vols

# ==================== TECHNICAL INDICATORS ====================
def calc_ema(series, span):
    return series.ewm(span=span, adjust=False).mean()

def calc_atr(df, period=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    pc = c.shift(1)
    tr = pd.concat([(h - l).abs(), (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()

def calc_rsi(series, period=14):
    delta = series.diff()
    up = delta.clip(lower=0.0)
    dn = (-delta).clip(lower=0.0)
    rs = up.ewm(alpha=1.0 / period, adjust=False).mean() / dn.ewm(alpha=1.0 / period, adjust=False).mean().replace(0, np.nan)
    return (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)

def calc_adx_di(df, period=14):
    """Returns (ADX, +DI, -DI) series using Wilder's smoothing."""
    if df is None or df.empty:
        empty = pd.Series(dtype=float)
        return empty, empty, empty
    h, l = df["High"], df["Low"]
    up_move = h.diff()
    dn_move = -l.diff()
    pdm = np.where((up_move > dn_move) & (up_move > 0), up_move, 0.0)
    ndm = np.where((dn_move > up_move) & (dn_move > 0), dn_move, 0.0)
    atr = calc_atr(df, period).replace(0, np.nan)
    pdi = (100.0 * pd.Series(pdm, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean() / atr).fillna(0.0)
    ndi = (100.0 * pd.Series(ndm, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean() / atr).fillna(0.0)
    dx = (100.0 * (pdi - ndi).abs() / (pdi + ndi).replace(0, np.nan)).fillna(0.0)
    adx = dx.ewm(alpha=1.0 / period, adjust=False).mean().fillna(0.0)
    return adx, pdi, ndi

def calc_adx(df, period=14):
    adx, _, _ = calc_adx_di(df, period=period)
    return adx

def calc_body_range_ratio(o, h, l, c):
    rng = float(h) - float(l)
    if rng <= 1e-9:
        return 0.0
    return max(0.0, min(1.0, abs(float(c) - float(o)) / rng))

def check_adx_slope_di(adx_s, pdi_s, ndi_s, idx_pos, side, min_adx=20.0, require_slope_di=True):
    """Validates ADX >= min_adx, rising ADX (ADX > ADX[t-2]), and directional DI alignment."""
    if adx_s is None or len(adx_s) == 0 or idx_pos < 0 or idx_pos >= len(adx_s):
        return False, 0.0, 0.0, 0.0
    adx_v = float(adx_s.iloc[idx_pos]) if not pd.isna(adx_s.iloc[idx_pos]) else 0.0
    pdi_v = float(pdi_s.iloc[idx_pos]) if (pdi_s is not None and idx_pos < len(pdi_s) and not pd.isna(pdi_s.iloc[idx_pos])) else 0.0
    ndi_v = float(ndi_s.iloc[idx_pos]) if (ndi_s is not None and idx_pos < len(ndi_s) and not pd.isna(ndi_s.iloc[idx_pos])) else 0.0
    adx_prev2 = float(adx_s.iloc[idx_pos - 2]) if (idx_pos >= 2 and not pd.isna(adx_s.iloc[idx_pos - 2])) else adx_v
    adx_slope = round(adx_v - adx_prev2, 2)
    is_buy = str(side).upper() == "BUY"
    di_spread = round((pdi_v - ndi_v) if is_buy else (ndi_v - pdi_v), 2)
    if float(min_adx or 0.0) > 0 and adx_v < float(min_adx):
        return False, round(adx_v, 1), adx_slope, di_spread
    if require_slope_di and idx_pos >= 2:
        if adx_slope <= 0.0:
            return False, round(adx_v, 1), adx_slope, di_spread
        if di_spread <= 0.0:
            return False, round(adx_v, 1), adx_slope, di_spread
    return True, round(adx_v, 1), adx_slope, di_spread

def get_prev_session_hl(df, session_date):
    """Returns (PDH, PDL) from the immediately preceding completed trading session in df."""
    if df is None or df.empty:
        return None, None
    try:
        prev_df = df[df.index.date < session_date]
        if prev_df.empty:
            return None, None
        prev_date = prev_df.index[-1].date()
        last_sess = prev_df[prev_df.index.date == prev_date]
        if last_sess.empty:
            return None, None
        pdh = float(last_sess["High"].max())
        pdl = float(last_sess["Low"].min())
        if pdh > 0 and pdl > 0 and pdh >= pdl:
            return round(pdh, 2), round(pdl, 2)
    except Exception:
        pass
    return None, None

def check_pdh_pdl_headroom(side, entry_px, risk, pdh, pdl, min_r=1.5):
    """
    Requires at least min_r * risk room before overhead PDH (BUY) or underfoot PDL (SELL).
    If price has already cleanly broken beyond PDH/PDL into clear air, passes with headroom_r=99.0.
    """
    ep = float(entry_px or 0.0)
    rk = float(risk or 0.0)
    req_r = float(min_r or 0.0)
    if ep <= 0 or rk <= 0 or req_r <= 0:
        return True, 99.0
    if str(side).upper() == "BUY":
        if pdh is not None and float(pdh) > ep:
            room_r = (float(pdh) - ep) / rk
            return (room_r >= req_r), round(room_r, 2)
        return True, 99.0
    else:
        if pdl is not None and float(pdl) < ep:
            room_r = (ep - float(pdl)) / rk
            return (room_r >= req_r), round(room_r, 2)
        return True, 99.0

def get_corr_bucket(sig):
    """Groups correlated instruments for correlation capping (works for NSE Sectors & MCX Commodity groups)."""
    sym = str(sig.get("Symbol") or "").upper()
    if _is_mcx_row(sig):
        if "GOLD" in sym:
            return "MCX:PreciousMetals"
        if "CRUDE" in sym:
            return "MCX:CrudeEnergy"
        if "NATGAS" in sym or "NATURALGAS" in sym:
            return "MCX:NatGas"
        return "MCX:Commodity"
    sec = str(sig.get("Sector") or "").strip()
    if sec in ("Index", "Major Index", "Index Future"):
        return f"IDX:{sym}"
    return sec or STOCK_TO_SECTOR.get(sym, "Others")

def apply_sector_correlation_cap(signals, max_per_bucket=2, locked_ids=None):
    """
    Limits open same-side signals per correlated sector / MCX commodity group.
    Already-locked signals (in locked_ids) are ALWAYS preserved; only new entries beyond cap are skipped,
    prioritizing highest (Setup_Score, R_Factor).
    """
    cap = int(max_per_bucket or 0)
    if cap <= 0 or not signals:
        return list(signals or []), 0
    locked_ids = set(locked_ids or set())
    locked_list = [s for s in signals if s.get("Signal_ID") in locked_ids]
    fresh_list = [s for s in signals if s.get("Signal_ID") not in locked_ids]
    counts = {}
    for s in locked_list:
        if str(s.get("Trade_Open") or "Yes").lower() != "no" and str(s.get("Entry_Status") or "").upper() != "EXPIRED":
            k = (get_corr_bucket(s), str(s.get("Side") or "BUY").upper())
            counts[k] = counts.get(k, 0) + 1
    fresh_sorted = sorted(
        fresh_list,
        key=lambda x: (float(x.get("Setup_Score") or 0.0), float(x.get("R_Factor") or 0.0), int(x.get("Created_TS") or 0)),
        reverse=True,
    )
    kept_fresh = []
    dropped = 0
    for s in fresh_sorted:
        st_u = str(s.get("Entry_Status") or "").upper()
        tr_open = str(s.get("Trade_Open") or "Yes").lower() != "no"
        if not tr_open or st_u in ("SL HIT", "BE EXIT", "TSL EXIT", "EMA10 EXIT", "EOD CLOSED", "EXPIRED"):
            kept_fresh.append(s)
            continue
        bkt = get_corr_bucket(s)
        if bkt.startswith("IDX:"):
            kept_fresh.append(s)
            continue
        k = (bkt, str(s.get("Side") or "BUY").upper())
        if counts.get(k, 0) >= cap:
            dropped += 1
            continue
        counts[k] = counts.get(k, 0) + 1
        kept_fresh.append(s)
    return locked_list + kept_fresh, dropped

def calc_trade_cost_pts(entry_price, asset_type="STOCK", is_mcx=False, timeframe="5M", cfg=None):
    """Estimates approximate round-trip brokerage + STT/CTT + taxes + slippage in price points."""
    ep = float(entry_price or 0.0)
    if ep <= 0:
        return 0.0
    c = cfg or {}
    at = str(asset_type or "STOCK").upper()
    tf = str(timeframe or "5M").upper()
    if at == "OPTION":
        bps = float(c.get("cost_bps_opt", 60.0) or 60.0)
        return round(max(0.50, ep * (bps / 10000.0)), 2)
    if tf == "1D" and (not is_mcx) and at == "STOCK":
        bps = float(c.get("cost_bps_swing", 25.0) or 25.0)
        return round(ep * (bps / 10000.0), 2)
    if is_mcx or at == "COMMODITY":
        bps = float(c.get("cost_bps_mcx", 6.0) or 6.0)
        return round(ep * (bps / 10000.0), 2)
    if at in ("FUTURE", "INDEX"):
        bps = float(c.get("cost_bps_fut", 5.0) or 5.0)
        return round(ep * (bps / 10000.0), 2)
    bps = float(c.get("cost_bps_nse_eq", 8.0) or 8.0)
    return round(ep * (bps / 10000.0), 2)

def attach_cost_metrics(sig, cfg=None):
    """Attaches Est_Cost_Pts and Net_PnL_Pts_After_Cost without altering EOD_PnL_Pts."""
    if not isinstance(sig, dict):
        return sig
    ep = float(sig.get("Entry_Price_5EMA") or sig.get("Signal_Price") or sig.get("LTP") or 0.0)
    is_mcx_f = _is_mcx_row(sig)
    cost_pts = calc_trade_cost_pts(ep, sig.get("Type", "STOCK"), is_mcx_f, sig.get("Timeframe", "5M"), cfg)
    sig["Est_Cost_Pts"] = cost_pts
    raw_pnl = sig.get("EOD_PnL_Pts")
    if raw_pnl not in ("", None):
        try:
            sig["Net_PnL_Pts_After_Cost"] = round(float(raw_pnl) - cost_pts, 2)
        except Exception:
            sig["Net_PnL_Pts_After_Cost"] = ""
    else:
        sig["Net_PnL_Pts_After_Cost"] = ""
    return sig

def classify_vix_regime(level, chg_pct=0.0, cfg=None, source="DEFAULT"):
    """Classifies India VIX into actionable regime adjustments for NSE signals."""
    lv = float(level or 15.0)
    cp = float(chg_pct or 0.0)
    c = cfg or {}
    enabled = bool(c.get("vix_regime_enabled", True))
    if not enabled:
        return {
            "enabled": False, "level": round(lv, 2), "chg_pct": round(cp, 2), "regime": "NORMAL",
            "adx_add": 0.0, "rvol_add": 0.0, "chase_mult_scale": 1.0,
            "block_nse_opt_buy": False, "source": source
        }
    if lv >= 24.0 or cp >= 12.0:
        return {
            "enabled": True, "level": round(lv, 2), "chg_pct": round(cp, 2), "regime": "HIGH_PANIC",
            "adx_add": 5.0, "rvol_add": 0.5, "chase_mult_scale": 0.75,
            "block_nse_opt_buy": bool(c.get("vix_block_nse_opt_buy_panic", True)), "source": source
        }
    if lv >= 18.0:
        return {
            "enabled": True, "level": round(lv, 2), "chg_pct": round(cp, 2), "regime": "ELEVATED",
            "adx_add": 2.0, "rvol_add": 0.3, "chase_mult_scale": 0.85,
            "block_nse_opt_buy": False, "source": source
        }
    if lv < 12.0:
        return {
            "enabled": True, "level": round(lv, 2), "chg_pct": round(cp, 2), "regime": "LOW",
            "adx_add": 2.0, "rvol_add": 0.0, "chase_mult_scale": 1.0,
            "block_nse_opt_buy": False, "source": source
        }
    return {
        "enabled": True, "level": round(lv, 2), "chg_pct": round(cp, 2), "regime": "NORMAL",
        "adx_add": 0.0, "rvol_add": 0.0, "chase_mult_scale": 1.0,
        "block_nse_opt_buy": False, "source": source
    }

def fetch_india_vix_regime(token, cfg, prev_portal=None):
    """Fetches live INDIA VIX quote via Upstox -> Yahoo fallback -> cached prev_portal."""
    vix_ikey = MAJOR_INDICES.get("INDIA VIX", {}).get("ikey", "NSE_INDEX|India VIX")
    if token:
        try:
            hdr = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
            qj, _ = http_get_json(
                f"https://api.upstox.com/v2/market-quote/quotes?instrument_key={requests.utils.quote(vix_ikey, safe='')}",
                headers=hdr, timeout=10, retries=2
            )
            if qj and isinstance(qj.get("data"), dict):
                for it in qj["data"].values():
                    if not isinstance(it, dict):
                        continue
                    lp = float(it.get("last_price") or 0.0)
                    if lp > 0:
                        nc = it.get("net_change")
                        oc = float((it.get("ohlc") or {}).get("close") or 0.0)
                        pc = (lp - float(nc)) if nc is not None else oc
                        cp = ((lp - pc) / pc) * 100.0 if pc > 0 else 0.0
                        return classify_vix_regime(lp, cp, cfg, source="UPSTOX")
        except Exception:
            pass
    try:
        j, _ = http_get_json("https://query1.finance.yahoo.com/v8/finance/chart/%5EINDIAVIX?range=2d&interval=5m", timeout=8, retries=1)
        m = ((j or {}).get("chart") or {}).get("result", [{}])[0].get("meta", {})
        lp = float(m.get("regularMarketPrice") or 0.0)
        if lp > 0:
            pc = float(m.get("chartPreviousClose") or m.get("previousClose") or lp)
            cp = ((lp - pc) / pc) * 100.0 if pc > 0 else 0.0
            return classify_vix_regime(lp, cp, cfg, source="YAHOO")
    except Exception:
        pass
    prev_v = (prev_portal or {}).get("vix_regime")
    if isinstance(prev_v, dict) and prev_v.get("level"):
        return classify_vix_regime(prev_v.get("level"), prev_v.get("chg_pct", 0.0), cfg, source="CACHE")
    return classify_vix_regime(15.0, 0.0, cfg, source="DEFAULT")

def calc_mcx_vol_regime(df_5m, cfg=None):
    """Independent MCX commodity volatility regime using ATR(14)/Close percentile (decoupled from India VIX)."""
    if df_5m is None or df_5m.empty or len(df_5m) < 25:
        return {"regime": "MCX_NORMAL", "pct_rank": 50.0, "adx_add": 0.0, "rvol_add": 0.0, "chase_mult_scale": 1.0}
    try:
        atr_pct = (calc_atr(df_5m, 14) / df_5m["Close"].replace(0, np.nan)).dropna() * 100.0
        if len(atr_pct) < 15:
            return {"regime": "MCX_NORMAL", "pct_rank": 50.0, "adx_add": 0.0, "rvol_add": 0.0, "chase_mult_scale": 1.0}
        cur_v = float(atr_pct.iloc[-1])
        hist = atr_pct.iloc[:-1]
        pct_rank = float((hist <= cur_v).mean() * 100.0)
        if pct_rank >= 80.0:
            return {"regime": "MCX_HIGH", "pct_rank": round(pct_rank, 1), "adx_add": 3.0, "rvol_add": 0.3, "chase_mult_scale": 0.85}
        if pct_rank <= 25.0:
            return {"regime": "MCX_LOW", "pct_rank": round(pct_rank, 1), "adx_add": 2.0, "rvol_add": 0.0, "chase_mult_scale": 1.0}
        return {"regime": "MCX_NORMAL", "pct_rank": round(pct_rank, 1), "adx_add": 0.0, "rvol_add": 0.0, "chase_mult_scale": 1.0}
    except Exception:
        return {"regime": "MCX_NORMAL", "pct_rank": 50.0, "adx_add": 0.0, "rvol_add": 0.0, "chase_mult_scale": 1.0}

def calc_supertrend(df, period=10, mult=3.0):
    n = len(df)
    if n == 0:
        return pd.Series(dtype=int)
    atr = calc_atr(df, period)
    hl2 = (df["High"] + df["Low"]) / 2.0
    ub = (hl2 + mult * atr).to_numpy(dtype=float)
    lb = (hl2 - mult * atr).to_numpy(dtype=float)
    cl = df["Close"].to_numpy(dtype=float)
    f_ub, f_lb, trend = np.copy(ub), np.copy(lb), np.ones(n, dtype=int)
    for i in range(1, n):
        f_ub[i] = ub[i] if (ub[i] < f_ub[i-1] or cl[i-1] > f_ub[i-1]) else f_ub[i-1]
        f_lb[i] = lb[i] if (lb[i] > f_lb[i-1] or cl[i-1] < f_lb[i-1]) else f_lb[i-1]
        if trend[i-1] == -1 and cl[i] > f_ub[i-1]:
            trend[i] = 1
        elif trend[i-1] == 1 and cl[i] < f_lb[i-1]:
            trend[i] = -1
        else:
            trend[i] = trend[i-1]
    return pd.Series(trend, index=df.index)

# ==================== TRADE LIFECYCLE SIMULATOR (NO SAME-CANDLE FAKE EXIT) ====================
def _fmt_hold_dur(mins):
    if mins is None or mins == "":
        return ""
    try:
        m = max(0, int(round(float(mins))))
    except Exception:
        return ""
    if m <= 0:
        return "0m"
    if m >= 1440:
        d = m // 1440
        h = (m % 1440) // 60
        return f"{d}d {h}h" if h else f"{d}d"
    if m >= 60:
        h = m // 60
        rem = m % 60
        return f"{h}h {rem}m" if rem else f"{h}h"
    return f"{m}m"

def _parse_ist_dt_any(ts_s):
    s = str(ts_s or "").strip()
    if not s:
        return None
    s_clean = s.replace(" IST", "").replace("•", " ").replace("(1D)", "").strip()
    s_clean = re.sub(r"\s+", " ", s_clean)
    yr = now_ist().year
    for fmt_s, needs_yr in (
        ("%d-%b %H:%M", True),
        ("%d-%b %I:%M %p", True),
        ("%d-%b-%Y %H:%M", False),
        ("%d-%b-%Y %I:%M %p", False),
        ("%Y-%m-%d %H:%M", False),
        ("%Y-%m-%d", False),
        ("%d-%b-%Y", False),
        ("%d-%b", True),
    ):
        try:
            dt = datetime.strptime(s_clean, fmt_s)
            if needs_yr:
                dt = dt.replace(year=yr)
            return dt.replace(tzinfo=IST)
        except Exception:
            continue
    return None

def _short_hhmm(ts_s):
    s = str(ts_s or "").strip()
    m12 = re.search(r"(\d{1,2}:\d{2}\s*[AP]M)", s, re.I)
    if m12:
        return m12.group(1).upper()
    m24 = re.search(r"(\d{1,2}:\d{2})", s)
    if m24:
        return m24.group(1)
    return s

def _infer_exit_reason(status, pnl_val, is_open, highest_tp_num=0, be_active=False, eod_sqoff=False):
    st = str(status or "").upper().strip()
    try:
        pnl = float(pnl_val) if pnl_val not in (None, "") else None
    except Exception:
        pnl = None
    if st in ("PENDING_5EMA", "WAIT 5 EMA"):
        return "Waiting Entry"
    if st == "EXPIRED":
        return "Expired (No Fill)"
    if is_open:
        if highest_tp_num >= 1:
            return f"Running (TSL → TP{highest_tp_num + 1})"
        if be_active:
            return "Running (BE)"
        return "Running"
    if eod_sqoff or st == "EOD CLOSED":
        if pnl is not None and pnl > 0:
            return f"TP {highest_tp_num} • EOD Profit Booked" if highest_tp_num >= 1 else "EOD Profit Booked"
        if pnl is not None and pnl < 0:
            return "EOD Loss Booked"
        return "EOD Flat (0 pts)"
    if st == "SL HIT":
        return "SL Loss Booked"
    if st == "BE EXIT":
        return "BE Exit (0 pts)"
    if st in ("TSL EXIT", "EMA10 EXIT"):
        if pnl is not None and pnl > 0:
            return f"TP {highest_tp_num} • TSL Profit Booked" if highest_tp_num >= 1 else "TSL Profit Booked"
        return "BE Exit (0 pts)"
    if st.startswith("TP "):
        if pnl is not None and pnl > 0:
            return f"TP {highest_tp_num or st.split()[1]} • TSL Profit Booked"
        if pnl is not None and pnl < 0:
            return "SL Loss Booked"
        return f"TP {highest_tp_num or st.split()[1]} • BE Exit"
    return st or "—"

def simulate_intraday_trade(df_after, side, entry_price, sl_price, tp1_rr, be_rr, ema10_exit_after_be, square_off_hhmm="", prev_ema10_init=None, entry_bar_ts=None):
    """Causal Stepped + EMA10 Trailing Stop Loss Simulator:
    - BE Trigger (be_rr, e.g. 1.0R): Moves SL to Entry (no premature EMA10 exit before TP1!)
    - TP1 (tp1_rr): Locks max(0, tp1_rr - 1.0)R (2.0R -> +1.0R, 1.5R -> +0.5R), rides toward TP2
    - TP2 (tp1_rr + 1R): Does NOT exit — locks TP1, rides toward TP3
    - TP3+ (tp1_rr + 2R, 3R...): Does NOT exit — locks TP_{k-1}, rides higher
    - Optional prev-candle EMA10 trail (ema10_exit_after_be=True): strictly AFTER TP1, monotonically tightens SL in profit
    - Tracks both Max_Move_Pts (while trade/TSL active) and EOD_Max_Move_Pts (full day peak till square-off)
    """
    risk = abs(entry_price - sl_price)
    if risk <= 0:
        return None
    is_buy = (side == "BUY")
    tp1 = entry_price + tp1_rr * risk if is_buy else entry_price - tp1_rr * risk
    tp2 = entry_price + (tp1_rr + 1.0) * risk if is_buy else entry_price - (tp1_rr + 1.0) * risk
    tp3 = entry_price + (tp1_rr + 2.0) * risk if is_buy else entry_price - (tp1_rr + 2.0) * risk
    be_trigger = entry_price + be_rr * risk if is_buy else entry_price - be_rr * risk

    status = "ENTERED"
    be_active = False
    tsl_active = False
    trade_closed = False
    highest_tp_num = 0
    active_sl = sl_price
    max_move = 0.0
    eod_max_move = 0.0
    eod_pnl = ""
    dist_tp1_before_sl = ""
    exit_bar_ts = None
    exit_reason = ""
    tp_bar_ts = {}
    tp_hits_pts = []
    prev_e10 = float(prev_ema10_init) if prev_ema10_init is not None else None

    for bar_ts, row in df_after.iterrows():
        hi, lo, cl, e10 = float(row["High"]), float(row["Low"]), float(row["Close"]), float(row["EMA10"])
        fav = (hi - entry_price) if is_buy else (entry_price - lo)
        if fav > eod_max_move:
            eod_max_move = fav

        if not trade_closed:
            if fav > max_move:
                max_move = fav

            # Step A: Check previous candle's SL / Trailing SL (zero look-ahead)
            if (is_buy and lo <= active_sl) or ((not is_buy) and hi >= active_sl):
                trade_closed = True
                exit_bar_ts = bar_ts
                if be_active:
                    pnl = (active_sl - entry_price) if is_buy else (entry_price - active_sl)
                    eod_pnl = round(pnl, 2)
                    if highest_tp_num >= 1:
                        status = f"TP {highest_tp_num} HIT"
                        exit_reason = f"TP {highest_tp_num} • TSL Profit Booked" if pnl > 0 else f"TP {highest_tp_num} • BE Exit"
                    elif pnl > 0:
                        status = "TSL EXIT"
                        exit_reason = "TSL Profit Booked"
                    else:
                        status = "BE EXIT"
                        exit_reason = "BE Exit (0 pts)"
                else:
                    status = "SL HIT"
                    exit_reason = "SL Loss Booked"
                    gap = abs(tp1 - entry_price) - max_move
                    dist_tp1_before_sl = round(max(0.0, gap), 2)
                    eod_pnl = round(-risk, 2)
            else:
                # Step B: Breakeven lock at be_rr (no premature EMA10 exit before TP1)
                if not be_active and be_rr > 0:
                    if (is_buy and hi >= be_trigger) or ((not is_buy) and lo <= be_trigger):
                        be_active = True
                        if (is_buy and entry_price > active_sl) or ((not is_buy) and entry_price < active_sl):
                            active_sl = entry_price

                # Step C: Stepped TP1 -> TP2 -> TP3 -> TP4+ Trailing Stop Loss (ride trend, do not exit at TP2)
                fav_r = max(0.0, fav) / risk
                if fav_r + 1e-9 >= tp1_rr:
                    reached_k = int(math.floor((fav_r - tp1_rr) + 1e-9)) + 1
                    if reached_k > highest_tp_num:
                        for mk in range(highest_tp_num + 1, reached_k + 1):
                            tp_bar_ts[mk] = bar_ts
                            mk_pts = round((tp1_rr + (mk - 1)) * risk, 2)
                            tp_hits_pts.append(f"TP{mk}:+{mk_pts:g}")
                        highest_tp_num = reached_k
                        status = f"TP {highest_tp_num} HIT"
                    lock_r = max(0.0, tp1_rr - 1.0) if highest_tp_num == 1 else (tp1_rr + (highest_tp_num - 2))
                    step_sl = (entry_price + lock_r * risk) if is_buy else (entry_price - lock_r * risk)
                    be_active = True
                    if lock_r > 0:
                        tsl_active = True
                    if is_buy and step_sl > active_sl:
                        active_sl = round(step_sl, 2)
                    elif (not is_buy) and step_sl < active_sl:
                        active_sl = round(step_sl, 2)

                # Step D: Causal prior-bar EMA10 trail strictly AFTER TP1 (monotonically tightens SL)
                if ema10_exit_after_be and highest_tp_num >= 1 and prev_e10 is not None:
                    e10_cand = round(prev_e10, 2)
                    if is_buy and e10_cand > active_sl:
                        active_sl = e10_cand
                        tsl_active = True
                    elif (not is_buy) and e10_cand < active_sl:
                        active_sl = e10_cand
                        tsl_active = True

                # Step E: Intraday Auto Square-Off
                if square_off_hhmm and hasattr(bar_ts, "strftime") and bar_ts.strftime("%H:%M") >= square_off_hhmm:
                    pnl = (cl - entry_price) if is_buy else (entry_price - cl)
                    eod_pnl = round(pnl, 2)
                    status = f"TP {highest_tp_num} HIT" if highest_tp_num >= 1 else "EOD CLOSED"
                    exit_reason = _infer_exit_reason(status, eod_pnl, False, highest_tp_num, be_active, eod_sqoff=True)
                    exit_bar_ts = bar_ts
                    trade_closed = True

        prev_e10 = e10
        if square_off_hhmm and hasattr(bar_ts, "strftime") and bar_ts.strftime("%H:%M") >= square_off_hhmm:
            break

    if eod_pnl == "" and not df_after.empty:
        last_cl = float(df_after.iloc[-1]["Close"])
        eod_pnl = round((last_cl - entry_price) if is_buy else (entry_price - last_cl), 2)

    if not exit_reason:
        exit_reason = _infer_exit_reason(status, eod_pnl, not trade_closed, highest_tp_num, be_active, eod_sqoff=False)

    ref_end_ts = exit_bar_ts if exit_bar_ts is not None else (df_after.index[-1] if not df_after.empty else None)
    hold_mins = ""
    hold_dur = ""
    if entry_bar_ts is not None and ref_end_ts is not None:
        try:
            hold_mins = max(1, int(round((ref_end_ts - entry_bar_ts).total_seconds() / 60.0)))
            hold_dur = _fmt_hold_dur(hold_mins)
        except Exception:
            hold_mins = ""
            hold_dur = ""

    return {
        "Entry_Status": status,
        "SL": round(active_sl if be_active else sl_price, 2),
        "Initial_SL": round(sl_price, 2),
        "TP1": round(tp1, 2),
        "TP2": round(tp2, 2),
        "TP3": round(tp3, 2),
        "Peak_TP": f"TP{highest_tp_num}" if highest_tp_num >= 1 else "",
        "Breakeven_SL": "Yes" if be_active else "No",
        "TSL_Active": "Yes" if tsl_active else "No",
        "Trade_Open": "No" if trade_closed else "Yes",
        "Max_Move_Pts": round(max(0.0, max_move), 2),
        "EOD_Max_Move_Pts": round(max(0.0, eod_max_move), 2),
        "Dist_To_TP1_Before_SL": dist_tp1_before_sl,
        "EOD_PnL_Pts": eod_pnl,
        "Exit_Time_IST": fmt_candle_ist(exit_bar_ts) if exit_bar_ts is not None else "",
        "Exit_Reason": exit_reason,
        "Hold_Minutes": hold_mins,
        "Hold_Duration": hold_dur,
        "TP_Hits_Pts": "|".join(tp_hits_pts),
    }

# ==================== PURE 3-STRATEGY ENGINE (5-MINUTE) ====================
def _scan_breakout_retest_entries(today_df, start_pos, upper_lvl, lower_lvl, mid_lvl, strat_cfg, is_mcx, cfg, require_mid_hold=True, pdh=None, pdl=None, chase_scale=1.0):
    results = []
    max_sigs = int(strat_cfg.get("max_per_symbol", 1))
    max_sl = int(strat_cfg.get("max_sl_per_symbol", 1))
    retest_bars = int(strat_cfg.get("retest_bars", 8))
    be_rr = float(strat_cfg.get("be_rr", cfg.get("mcx_early_be_rr" if is_mcx else "nse_early_be_rr", 1.0)))
    tp1_rr = float(cfg.get("mcx_tp1_rr" if is_mcx else "nse_tp1_rr", 2.0))
    ema10_exit = bool(strat_cfg.get("ema10_exit_after_be", True))
    no_entry_hhmm = norm_hhmm(cfg.get("mcx_no_new_entry" if is_mcx else "nse_no_new_entry"), "23:00" if is_mcx else "14:45")
    sq_off_hhmm = norm_hhmm(cfg.get("mcx_square_off" if is_mcx else "nse_square_off"), "23:25" if is_mcx else "15:15")

    body_min = float(cfg.get("breakout_body_ratio_min", 0.55) or 0.55)
    ret_body_min = float(cfg.get("retest_body_ratio_min", 0.35) or 0.35)
    band_atr_m = float(cfg.get("atr_retest_band_mult", 0.20) or 0.20)
    ema_atr_m = float(cfg.get("atr_retest_ema_mult", 0.15) or 0.15)
    chase_atr_m = float(cfg.get("active_max_chase_atr_mult", 1.5) or 1.5) * float(chase_scale or 1.0)
    pdh_min_r = float(cfg.get("pdh_pdl_min_r", 1.5) or 1.5)

    n = len(today_df)
    i = start_pos
    sl_count = 0
    while i < n and len(results) < max_sigs:
        if max_sl > 0 and sl_count >= max_sl:
            break
        row = today_df.iloc[i]
        o, h, l, c = float(row["Open"]), float(row["High"]), float(row["Low"]), float(row["Close"])
        side = "BUY" if (c > upper_lvl and c > o) else ("SELL" if (c < lower_lvl and c < o) else None)
        if not side:
            i += 1
            continue

        # Phase 1: Clean Breakout Body/Range >= 0.55
        bo_body_ratio = calc_body_range_ratio(o, h, l, c)
        if body_min > 0 and bo_body_ratio < body_min:
            i += 1
            continue

        # Phase 1: Anti-Chase extension cap (<= active_max_chase_atr_mult * ATR14 beyond band)
        atr_i = float(row["ATR14"]) if ("ATR14" in row and not pd.isna(row["ATR14"])) else abs(upper_lvl - lower_lvl)
        if atr_i > 0 and chase_atr_m > 0:
            ext = (c - upper_lvl) if side == "BUY" else (lower_lvl - c)
            if ext > chase_atr_m * atr_i:
                i += 1
                continue

        retest_idx = None
        for j in range(i + 1, min(n, i + 1 + retest_bars)):
            rj = today_df.iloc[j]
            jo, jl, jh, jc = float(rj["Open"]), float(rj["Low"]), float(rj["High"]), float(rj["Close"])
            je5, je10 = float(rj["EMA5"]), float(rj["EMA10"])
            atr_j = float(rj["ATR14"]) if ("ATR14" in rj and not pd.isna(rj["ATR14"])) else (jc * 0.004)
            # Phase 2: ATR-scaled retest tolerance (replaces fixed 0.15% / 0.10%)
            band_tol = max(0.0, band_atr_m * atr_j)
            ema_tol = max(0.0, ema_atr_m * atr_j)
            ret_br = calc_body_range_ratio(jo, jh, jl, jc)
            if side == "BUY":
                touched = (jl <= upper_lvl + band_tol) or (jl <= je5 + ema_tol) or (jl <= je10 + ema_tol)
                valid_hold = (jc >= mid_lvl) if require_mid_hold else (jc >= lower_lvl)
                if jc > jo and touched and valid_hold and ret_br >= ret_body_min:
                    retest_idx = j
                    break
                if jc < lower_lvl:
                    break
            else:
                touched = (jh >= lower_lvl - band_tol) or (jh >= je5 - ema_tol) or (jh >= je10 - ema_tol)
                valid_hold = (jc <= mid_lvl) if require_mid_hold else (jc <= upper_lvl)
                if jc < jo and touched and valid_hold and ret_br >= ret_body_min:
                    retest_idx = j
                    break
                if jc > upper_lvl:
                    break

        if retest_idx is None:
            i += 1
            continue

        r_bar = today_df.iloc[retest_idx]
        entry_lvl = float(r_bar["High"]) if side == "BUY" else float(r_bar["Low"])
        sl_lvl = float(r_bar["Low"]) if side == "BUY" else float(r_bar["High"])
        risk = abs(entry_lvl - sl_lvl)
        if risk <= 0 or (entry_lvl > 0 and risk / entry_lvl > 0.045):
            i = retest_idx + 1
            continue

        # Phase 2: PDH / PDL Headroom >= 1.5R (works for NSE & MCX prior session H/L)
        hr_ok, hr_r = check_pdh_pdl_headroom(side, entry_lvl, risk, pdh, pdl, min_r=pdh_min_r)
        if not hr_ok:
            i = retest_idx + 1
            continue

        trig_idx = None
        for k in range(retest_idx + 1, min(n, retest_idx + 5)):
            rk = today_df.iloc[k]
            kh, kl = float(rk["High"]), float(rk["Low"])
            if side == "BUY":
                if kl <= sl_lvl:
                    break
                if kh > entry_lvl:
                    trig_idx = k
                    break
            else:
                if kh >= sl_lvl:
                    break
                if kl < entry_lvl:
                    trig_idx = k
                    break

        if trig_idx is not None:
            trig_ts = today_df.index[trig_idx]
            if no_entry_hhmm and trig_ts.strftime("%H:%M") > no_entry_hhmm:
                i = trig_idx + 1
                continue
            r_ts_sig = today_df.index[retest_idx]
            sim = simulate_intraday_trade(today_df.iloc[trig_idx + 1:], side, entry_lvl, sl_lvl, tp1_rr, be_rr, ema10_exit, square_off_hhmm=sq_off_hhmm, prev_ema10_init=float(today_df.iloc[trig_idx]["EMA10"]), entry_bar_ts=trig_ts)
            if sim:
                if sim["Entry_Status"] == "SL HIT":
                    sl_count += 1
                results.append({
                    "Side": side,
                    "Candle_TS": trig_ts,
                    "Signal_Time_IST": fmt_candle_ist(r_ts_sig),
                    "Signal_Price": round(float(r_bar["Close"]), 2),
                    "Entry_Price_5EMA": round(entry_lvl, 2),
                    "Entry_Time_IST": fmt_candle_ist(trig_ts),
                    "ADX": round(float(today_df.iloc[trig_idx]["ADX"]), 1),
                    "Body_Ratio": round(bo_body_ratio, 2),
                    "PDH_PDL_R": hr_r,
                    "_df_pos": trig_idx,
                    **sim
                })
            i = trig_idx + 2
        else:
            if retest_idx >= n - 2:
                r_ts = today_df.index[retest_idx]
                if no_entry_hhmm and r_ts.strftime("%H:%M") > no_entry_hhmm:
                    i = retest_idx + 1
                    continue
                tp1 = entry_lvl + tp1_rr * risk if side == "BUY" else entry_lvl - tp1_rr * risk
                tp2 = entry_lvl + (tp1_rr + 1.0) * risk if side == "BUY" else entry_lvl - (tp1_rr + 1.0) * risk
                tp3 = entry_lvl + (tp1_rr + 2.0) * risk if side == "BUY" else entry_lvl - (tp1_rr + 2.0) * risk
                results.append({
                    "Side": side,
                    "Candle_TS": r_ts,
                    "Signal_Time_IST": fmt_candle_ist(r_ts),
                    "Signal_Price": round(float(r_bar["Close"]), 2),
                    "Entry_Price_5EMA": round(entry_lvl, 2),
                    "Entry_Time_IST": "",
                    "Entry_Status": "PENDING_5EMA",
                    "SL": round(sl_lvl, 2),
                    "Initial_SL": round(sl_lvl, 2),
                    "TP1": round(tp1, 2),
                    "TP2": round(tp2, 2),
                    "TP3": round(tp3, 2),
                    "Peak_TP": "",
                    "Breakeven_SL": "No",
                    "TSL_Active": "No",
                    "Trade_Open": "Yes",
                    "Max_Move_Pts": 0.0,
                    "EOD_Max_Move_Pts": 0.0,
                    "Dist_To_TP1_Before_SL": "",
                    "EOD_PnL_Pts": "",
                    "Exit_Time_IST": "",
                    "Exit_Reason": "Waiting Entry",
                    "Hold_Minutes": "",
                    "Hold_Duration": "",
                    "TP_Hits_Pts": "",
                    "ADX": round(float(r_bar["ADX"]), 1),
                    "Body_Ratio": round(bo_body_ratio, 2),
                    "PDH_PDL_R": hr_r,
                    "_df_pos": retest_idx,
                })
            i = retest_idx + 1
    return results

def _build_30m_blocks(today_df, start_hhmm="09:15"):
    if today_df.empty:
        return []
    sh, sm = map(int, start_hhmm.split(":"))
    base = today_df.index[0].replace(hour=sh, minute=sm, second=0, microsecond=0)
    blocks = []
    cur = base
    end_limit = today_df.index[-1]
    while cur <= end_limit:
        nxt = cur + timedelta(minutes=30)
        sub = today_df[(today_df.index >= cur) & (today_df.index < nxt)]
        if len(sub) >= 4 and (today_df.index[-1] >= nxt or len(sub) >= 6):
            blocks.append({
                "start": cur, "end": nxt,
                "Open": float(sub.iloc[0]["Open"]),
                "High": float(sub["High"].max()),
                "Low": float(sub["Low"].min()),
                "Close": float(sub.iloc[-1]["Close"]),
            })
        cur = nxt
    return blocks

def compute_setup_score(adx_v, rvol_val, asset_type, sector, side, top_bull, top_bear, entry_status, risk_pct):
    score = 48
    if adx_v >= 30:
        score += 16
    elif adx_v >= 22:
        score += 10
    elif adx_v >= 18:
        score += 4
    elif adx_v < 15:
        score -= 8

    if asset_type == "STOCK" and rvol_val is not None:
        if rvol_val >= 2.5:
            score += 12
        elif rvol_val >= 1.8:
            score += 8
        elif rvol_val >= 1.2:
            score += 4
        elif rvol_val < 0.8:
            score -= 5
    else:
        score += 4

    if asset_type == "STOCK":
        if (side == "BUY" and sector in top_bull) or (side == "SELL" and sector in top_bear):
            score += 10
        elif (side == "BUY" and sector in top_bear) or (side == "SELL" and sector in top_bull):
            score -= 7
        else:
            score += 2
    else:
        score += 4

    if entry_status in ("ENTERED", "EMA10 EXIT", "TSL EXIT") or str(entry_status or "").upper().startswith("TP "):
        score += 6
    elif entry_status == "PENDING_5EMA":
        score += 2

    if 0.0015 <= risk_pct <= 0.018:
        score += 4
    elif risk_pct > 0.03:
        score -= 4

    score = int(max(40, min(98, score)))
    grade = "A+" if score >= 82 else ("A" if score >= 70 else ("B" if score >= 56 else "C"))
    return score, grade

def _find_apex_5ema_retest(t_df, bo_idx, cand_side, ref_hi, ref_lo, ref_rng, ema5_all=None, atr14_all=None, ret_bars=8, ema_atr_m=0.15, sq_off_hh="15:15"):
    """
    Shared 5 EMA Retest Entry finder used identically across:
      1) Active Signals (_scan_apex_breakout_entries)
      2) Apex Pulse Tab (run_apex_pulse_scan)
      3) Backtest -> TG (evaluate_apex_pulse_on_date)
    After breakout candle bo_idx, waits up to ret_bars closed candles for price to touch 5 EMA within tolerance.
    Invalidates if candle closes past opposite edge of Reference Red candle or reaches sq_off_hh.
    Clamps fill price inside the retest candle's real [Low, High] and tightens SL bounded by Ref Red edge.
    Returns (ent_idx, entry_px, init_sl) or None.
    """
    n_bars = len(t_df)
    is_buy = (str(cand_side).upper() == "BUY")
    max_wait = max(2, int(ret_bars or 8))
    for r_i in range(bo_idx + 1, min(n_bars, bo_idx + 1 + max_wait)):
        r_ts = t_df.index[r_i]
        if sq_off_hh and r_ts.strftime("%H:%M") >= sq_off_hh:
            break
        rr = t_df.iloc[r_i]
        r_hi, r_lo, r_cl = float(rr["High"]), float(rr["Low"]), float(rr["Close"])
        e5_raw = ema5_all.get(r_ts, np.nan) if ema5_all is not None else (rr["EMA5"] if "EMA5" in rr else np.nan)
        if pd.isna(e5_raw):
            continue
        r_e5 = float(e5_raw)
        atr_raw = atr14_all.get(r_ts, np.nan) if atr14_all is not None else (rr["ATR14"] if "ATR14" in rr else np.nan)
        r_atr = float(atr_raw) if (not pd.isna(atr_raw) and float(atr_raw) > 0) else max(0.05, ref_rng * 0.5)
        tol = max(0.0, float(ema_atr_m or 0.15) * r_atr)

        if (is_buy and r_cl < ref_lo) or ((not is_buy) and r_cl > ref_hi):
            break

        touched = (r_lo <= r_e5 + tol) if is_buy else (r_hi >= r_e5 - tol)
        if not touched:
            continue

        entry_px = round(max(r_lo, min(r_hi, r_e5)), 2)
        if is_buy:
            init_sl = round(max(ref_lo, r_lo - 0.1 * r_atr), 2)
            if init_sl >= entry_px:
                init_sl = round(ref_lo, 2)
            if init_sl >= entry_px:
                continue
        else:
            init_sl = round(min(ref_hi, r_hi + 0.1 * r_atr), 2)
            if init_sl <= entry_px:
                init_sl = round(ref_hi, 2)
            if init_sl <= entry_px:
                continue
        return r_i, entry_px, init_sl
    return None

def _scan_apex_breakout_entries(full_df, today_df, atr5_all, ap_cfg, is_mcx, cfg, pdh=None, pdl=None, chase_scale=1.0, rvol_val=None, asset_type="STOCK", avg20=0.0, p_df=None):
    """Universal Apex Pulse 5M First-Red-Candle Breakout engine for NSE & MCX."""
    results = []
    if today_df is None or today_df.empty or len(today_df) < 2:
        return results

    at_u = str(asset_type or "STOCK").upper()
    skip_first = bool(ap_cfg.get("skip_first_bar", True))
    default_start = ("09:05" if skip_first else "09:00") if is_mcx else ("09:20" if skip_first else "09:15")
    ref_start = norm_hhmm(ap_cfg.get("mcx_ref_start" if is_mcx else "ref_start"), default_start)
    if skip_first:
        min_floor = "09:05" if is_mcx else "09:20"
        if ref_start < min_floor:
            ref_start = min_floor
    cutoff_hh = norm_hhmm(ap_cfg.get("mcx_cutoff_ist" if is_mcx else "cutoff_ist"), "22:00" if is_mcx else norm_hhmm(cfg.get("apex_cutoff_ist"), "12:00"))
    sq_off_hh = norm_hhmm(cfg.get("mcx_square_off" if is_mcx else "apex_squareoff_ist"), "23:25" if is_mcx else norm_hhmm(cfg.get("nse_square_off"), "15:15"))
    atr_m = float(ap_cfg.get("atr_mult", cfg.get("apex_atr_mult", 1.2)) or 1.2)
    trail_on = bool(ap_cfg.get("ema10_exit_after_be", True))
    be_rr = float(ap_cfg.get("be_rr", cfg.get("mcx_early_be_rr" if is_mcx else "nse_early_be_rr", 1.0)) or 1.0)
    tp1_rr = float(cfg.get("mcx_tp1_rr" if is_mcx else "nse_tp1_rr", 1.5 if is_mcx else 2.0) or 2.0)
    max_sigs = max(1, int(ap_cfg.get("max_per_symbol", 1) or 1))
    max_sl = int(ap_cfg.get("max_sl_per_symbol", 1) if ap_cfg.get("max_sl_per_symbol") is not None else 1)

    base_min_pc = float(ap_cfg.get("min_candle_pct", cfg.get("apex_min_candle_pct", 0.15)) or 0.15)
    base_max_pc = float(ap_cfg.get("max_candle_pct", cfg.get("apex_max_candle_pct", 1.5)) or 1.5)
    if at_u == "OPTION":
        min_pc, max_pc = max(0.4, base_min_pc), max(30.0, base_max_pc * 12.0)
    elif at_u == "INDEX":
        min_pc, max_pc = min(base_min_pc, 0.06), max(base_max_pc, 1.5)
    elif is_mcx and at_u == "COMMODITY":
        min_pc, max_pc = min(base_min_pc, 0.08), max(base_max_pc, 2.0)
    else:
        min_pc, max_pc = base_min_pc, base_max_pc

    body_min = float(cfg.get("breakout_body_ratio_min", 0.55) or 0.55)
    chase_mult = float(cfg.get("apex_max_chase_mult", 1.0) or 1.0) * float(chase_scale or 1.0)
    pdh_min_r = float(cfg.get("pdh_pdl_min_r", 1.5) or 1.5)
    _raw_ap_rv = cfg.get("apex_min_rvol")
    base_rv = float(_raw_ap_rv) if _raw_ap_rv not in (None, "") else float(cfg.get("min_rvol", 1.5) if cfg.get("min_rvol") is not None else 1.5)

    ref_pos = None
    for idx_p in range(len(today_df)):
        b_hh = today_df.index[idx_p].strftime("%H:%M")
        if b_hh < ref_start:
            continue
        if b_hh > cutoff_hh:
            break
        if float(today_df.iloc[idx_p]["Close"]) < float(today_df.iloc[idx_p]["Open"]):
            ref_pos = idx_p
            break
    if ref_pos is None:
        return results

    ref_ts = today_df.index[ref_pos]
    ref_row = today_df.iloc[ref_pos]
    ref_hi = float(ref_row["High"])
    ref_lo = float(ref_row["Low"])
    ref_vol = float(ref_row["Volume"] or 0.0)
    if ref_hi <= ref_lo or ref_lo <= 0:
        return results
    ref_rng = ref_hi - ref_lo
    ref_rng_pct = round((ref_rng / ref_lo) * 100.0, 2)
    if ref_rng_pct < min_pc or ref_rng_pct > max_pc:
        return results

    sl_count = 0
    j = ref_pos + 1
    while j < len(today_df) and len(results) < max_sigs:
        if max_sl > 0 and sl_count >= max_sl:
            break
        j_ts = today_df.index[j]
        j_hh = j_ts.strftime("%H:%M")
        if j_hh > cutoff_hh:
            break
        j_row = today_df.iloc[j]
        j_op, j_hi, j_lo, j_cl = float(j_row["Open"]), float(j_row["High"]), float(j_row["Low"]), float(j_row["Close"])
        j_vol = float(j_row["Volume"] or 0.0)
        if j_cl <= ref_hi and j_cl >= ref_lo:
            j += 1
            continue
        cand_side = "BUY" if j_cl > ref_hi else "SELL"
        if (cand_side == "BUY" and j_cl <= j_op) or (cand_side == "SELL" and j_cl >= j_op):
            j += 1
            continue
        j_br = calc_body_range_ratio(j_op, j_hi, j_lo, j_cl)
        if body_min > 0 and j_br < body_min:
            j += 1
            continue
        ext_pts = (j_cl - ref_hi) if cand_side == "BUY" else (ref_lo - j_cl)
        if chase_mult > 0 and ext_pts > chase_mult * ref_rng:
            j += 1
            continue
        # Optional 5 EMA Retest Entry (shared logic: tighter SL & fresh TP1/TP2/TP3/R on retest fill!)
        use_ret5 = bool(ap_cfg.get("retest_5ema_entry", True))
        ret_bars = max(2, int(ap_cfg.get("retest_bars", 8) or 8))
        ema_atr_m = float(cfg.get("atr_retest_ema_mult", 0.15) or 0.15)
        ent_idx = j
        entry_px = round(j_cl, 2)
        init_sl = round(ref_lo if cand_side == "BUY" else ref_hi, 2)
        if use_ret5 and "EMA5" in today_df.columns:
            ret_hit = _find_apex_5ema_retest(
                today_df, j, cand_side, ref_hi, ref_lo, ref_rng,
                ema5_all=None, atr14_all=None, ret_bars=ret_bars,
                ema_atr_m=ema_atr_m, sq_off_hh=sq_off_hh
            )
            if ret_hit is None:
                j += 1
                continue
            ent_idx, entry_px, init_sl = ret_hit

        ent_ts = today_df.index[ent_idx]
        risk = abs(entry_px - init_sl)
        if risk <= 0:
            j += 1
            continue
        hr_ok, hr_r = check_pdh_pdl_headroom(cand_side, entry_px, risk, pdh, pdl, min_r=pdh_min_r)
        if not hr_ok:
            j += 1
            continue

        rv_j = rvol_val
        if j_vol > 0:
            if avg20 and float(avg20) > 0:
                cum_v = float(today_df.iloc[:j + 1]["Volume"].sum())
                open_min = (9 * 60) if is_mcx else (9 * 60 + 15)
                sess_len = 895.0 if is_mcx else 375.0
                mins_el = max(5, (j_ts.hour * 60 + j_ts.minute) - open_min + 5)
                el_frac = max(0.05, min(1.0, mins_el / sess_len))
                rv_j = round(max(0.05, min(25.0, cum_v / max(1.0, float(avg20) * el_frac))), 2)
            elif p_df is not None and not p_df.empty:
                avg_now = float(today_df.iloc[:j + 1]["Volume"].mean() or 0.0)
                p_slot = p_df[p_df.index.strftime("%H:%M") <= j_hh]
                avg_prev = float(p_slot["Volume"].mean()) if not p_slot.empty else float(p_df["Volume"].mean() or 0.0)
                if avg_prev > 0 and avg_now > 0:
                    rv_j = round(max(0.05, min(25.0, avg_now / avg_prev)), 2)

        vol_ok = (ref_vol <= 0 or j_vol <= 0 or j_vol > ref_vol)
        if base_rv > 0 and rv_j is not None and float(rv_j) < base_rv:
            vol_ok = False
        if not vol_ok:
            j += 1
            continue

        sim = simulate_apex_pulse_trade(
            today_df.iloc[ent_idx + 1:], cand_side, entry_px, init_sl,
            atr5_all if trail_on else None,
            atr_mult=(atr_m if trail_on else 0.0),
            square_off_hhmm=sq_off_hh, entry_ts=ent_ts,
            tp1_rr=tp1_rr, be_rr=be_rr, trail_atr=trail_on
        )
        if sim:
            if sim.get("Entry_Status") == "SL HIT":
                sl_count += 1
            ret_tag = " • 5EMA Retest" if (use_ret5 and ent_idx != j) else ""
            results.append({
                "Side": cand_side,
                "Candle_TS": ent_ts,
                "Signal_Time_IST": fmt_candle_ist(j_ts),
                "Signal_Price": round(j_cl, 2),
                "Entry_Price_5EMA": entry_px,
                "Entry_Time_IST": fmt_candle_ist(ent_ts),
                "ADX": round(float(today_df.iloc[ent_idx]["ADX"]), 1),
                "Body_Ratio": round(j_br, 2),
                "PDH_PDL_R": hr_r,
                "Ref_Red_Time_IST": ref_ts.strftime("%H:%M"),
                "Ref_Red_High": round(ref_hi, 2),
                "Ref_Red_Low": round(ref_lo, 2),
                "Ref_Red_Range_Pct": ref_rng_pct,
                "ATR_Mult": atr_m,
                "_rv_override": rv_j,
                "_df_pos": ent_idx,
                "_note_extra": f"(Red {ref_ts.strftime('%H:%M')} {ref_lo:.1f}-{ref_hi:.1f}{ret_tag} • ATR5×{atr_m})",
                **sim
            })
        j = ent_idx + 2
    return results

def run_three_strategies_on_df(df_5m, symbol, asset_type, sector, is_mcx, rvol_val, cfg, top_bull, top_bear, bull_pct=50.0, now_dt=None, existing_today_map=None, vix_regime=None, oc_bias=None, avg_vol_20d_val=0.0):
    if df_5m.empty or len(df_5m) < 20:
        return []

    now_dt = now_dt or now_ist()
    df = df_5m.copy()
    df["EMA5"] = calc_ema(df["Close"], 5)
    df["EMA10"] = calc_ema(df["Close"], 10)
    df["ATR14"] = calc_atr(df, 14)
    adx_s, pdi_s, ndi_s = calc_adx_di(df, 14)
    df["ADX"] = adx_s
    df["PDI"] = pdi_s
    df["NDI"] = ndi_s

    today_date = now_dt.date()
    today_df = df[df.index.date == today_date]
    if today_df.empty:
        last_date = df.index[-1].date()
        today_df = df[df.index.date == last_date]
    if today_df.empty:
        return []

    session_d = today_df.index[0].date()
    pdh, pdl = get_prev_session_hl(df, session_d)

    # Preserve live close price for display while running strategies ONLY on confirmed closed 5M candles
    ltp = round(float(today_df.iloc[-1]["Close"]), 2)
    if today_df.index[-1].date() == today_date:
        closed_cutoff = now_dt + timedelta(seconds=2)
        today_df = today_df[today_df.index + timedelta(minutes=5) <= closed_cutoff]
    if len(today_df) < 4:
        return []

    # Independent Volatility Regime Switch: NSE uses India VIX, MCX uses its own ATR(14)/Close percentile!
    if is_mcx:
        vol_reg = calc_mcx_vol_regime(df, cfg)
        reg_tag = vol_reg["regime"]
        adx_add = float(vol_reg["adx_add"])
        rvol_add = float(vol_reg["rvol_add"])
        chase_scale = float(vol_reg["chase_mult_scale"])
        block_opt_buy = False
    else:
        vr = vix_regime if isinstance(vix_regime, dict) else classify_vix_regime(15.0, 0.0, cfg, source="DEFAULT")
        reg_tag = f"VIX_{vr.get('regime', 'NORMAL')}"
        adx_add = float(vr.get("adx_add", 0.0))
        rvol_add = float(vr.get("rvol_add", 0.0))
        chase_scale = float(vr.get("chase_mult_scale", 1.0))
        block_opt_buy = bool(vr.get("block_nse_opt_buy", False))

    strats = cfg.get("strategies", DEFAULT_STRATEGIES)
    mkt_tag = "MCX" if is_mcx else "NSE"
    out_signals = []

    def _lookup_mcx_oc_bias():
        if not isinstance(oc_bias, dict):
            return "NEUTRAL"
        sym_u = str(symbol).upper()
        for k, v in oc_bias.items():
            if not isinstance(v, dict):
                continue
            root = str(k).upper().replace(" (MCX)", "").strip()
            if root and sym_u.startswith(root):
                return str(v.get("bias") or "NEUTRAL").upper()
        return "NEUTRAL"

    def strat_allowed(scfg):
        if not scfg.get("enabled", True):
            return False
        m = str(scfg.get("markets", "BOTH")).upper()
        if m != "BOTH" and m != mkt_tag:
            return False
        insts = [str(x).upper() for x in (scfg.get("instruments") or [])]
        return asset_type.upper() in insts

    def passes_optional_filters(scfg, side):
        if not scfg.get("use_filters", False):
            return True
        smode = str(cfg.get("sentiment_mode", "ALL")).upper()
        if smode == "AUTO":
            if is_mcx:
                # Independent MCX Option-Chain bias check (never blocked by NSE bull_pct!)
                mcx_b = _lookup_mcx_oc_bias()
                if mcx_b == "BULLISH" and side != "BUY":
                    return False
                if mcx_b == "BEARISH" and side != "SELL":
                    return False
            else:
                if bull_pct >= 55.0 and side != "BUY":
                    return False
                if bull_pct <= 45.0 and side != "SELL":
                    return False
        elif smode == "BULLISH" and side != "BUY":
            return False
        elif smode == "BEARISH" and side != "SELL":
            return False
        if cfg.get("link_sectors", True) and asset_type == "STOCK" and not is_mcx:
            if side == "BUY" and top_bull and sector not in top_bull:
                return False
            if side == "SELL" and top_bear and sector not in top_bear:
                return False
        return True

    require_slope_di = bool(cfg.get("require_adx_slope_di", True))

    def emit(strat_key, scfg, hits, note_extra=""):
        if strat_key == "apex_pulse":
            _ra = cfg.get("apex_min_adx")
            _rr = cfg.get("apex_min_rvol")
            base_adx = float(_ra) if _ra not in (None, "") else float(cfg.get("min_adx", 20.0) if cfg.get("min_adx") is not None else 20.0)
            base_rv  = float(_rr) if _rr not in (None, "") else float(cfg.get("min_rvol", 1.5) if cfg.get("min_rvol") is not None else 1.5)
        else:
            base_adx = float(cfg.get("min_adx", 20.0) if cfg.get("min_adx") is not None else 20.0)
            base_rv  = float(cfg.get("min_rvol", 1.5) if cfg.get("min_rvol") is not None else 1.5)
        min_adx_req = (base_adx + adx_add) if base_adx > 0 else 0.0
        min_rv_req  = (base_rv + rvol_add) if base_rv > 0 else 0.0
        for h in hits:
            cts = h["Candle_TS"]
            sig_id = f"{strat_key.upper()}|{symbol}|{h['Side']}|{cts.strftime('%Y%m%d_%H%M')}"
            prev_rec = (existing_today_map or {}).get(sig_id)
            df_pos = int(h.get("_df_pos", max(0, len(today_df) - 1)))
            eff_rv = h.get("_rv_override") if h.get("_rv_override") is not None else rvol_val
            adx_ok, adx_v, adx_slope, di_spread = check_adx_slope_di(
                today_df["ADX"], today_df["PDI"], today_df["NDI"],
                df_pos, h["Side"], min_adx=min_adx_req, require_slope_di=require_slope_di
            )
            if prev_rec is None:
                if block_opt_buy and (not is_mcx) and asset_type.upper() == "OPTION" and h["Side"] == "BUY":
                    continue
                if not adx_ok:
                    continue
                if min_rv_req > 0 and eff_rv is not None and float(eff_rv) < min_rv_req:
                    continue
                if not passes_optional_filters(scfg, h["Side"]):
                    continue
            disp_rvol = eff_rv
            if prev_rec and prev_rec.get("R_Factor") not in (None, ""):
                try:
                    disp_rvol = float(prev_rec["R_Factor"])
                except Exception:
                    pass
            ep = float(h.get("Entry_Price_5EMA") or 1.0)
            init_sl = float(h.get("Initial_SL") or h.get("SL") or ep)
            risk_pct = abs(ep - init_sl) / ep if ep > 0 else 0.0
            score, grade = compute_setup_score(adx_v, disp_rvol, asset_type, sector, h["Side"], top_bull, top_bear, h["Entry_Status"], risk_pct)
            sig_obj = attach_cost_metrics({
                "Signal_ID": sig_id,
                "Strategy_Key": strat_key,
                "Strategy": scfg.get("name", strat_key),
                "Source": scfg.get("name", strat_key),
                "Symbol": symbol,
                "Type": asset_type,
                "Option_Category": "MCX" if is_mcx else "NSE",
                "Sector": sector,
                "Side": h["Side"],
                "Timeframe": "5M",
                "LTP": ltp,
                "Signal_Price": h["Signal_Price"],
                "Entry_Price_5EMA": h["Entry_Price_5EMA"],
                "Entry_Time_IST": h["Entry_Time_IST"],
                "Entry_Status": h["Entry_Status"],
                "SL": h["SL"],
                "Initial_SL": h["Initial_SL"],
                "TP1": h["TP1"],
                "TP2": h["TP2"],
                "TP3": h.get("TP3", ""),
                "Peak_TP": h.get("Peak_TP", ""),
                "Breakeven_SL": h["Breakeven_SL"],
                "TSL_Active": h.get("TSL_Active", "No"),
                "Trade_Open": h.get("Trade_Open", "Yes"),
                "Max_Move_Pts": h["Max_Move_Pts"],
                "EOD_Max_Move_Pts": h.get("EOD_Max_Move_Pts", h["Max_Move_Pts"]),
                "Dist_To_TP1_Before_SL": h["Dist_To_TP1_Before_SL"],
                "EOD_PnL_Pts": h["EOD_PnL_Pts"],
                "Exit_Time_IST": h.get("Exit_Time_IST", ""),
                "Exit_Reason": h.get("Exit_Reason", ""),
                "Hold_Minutes": h.get("Hold_Minutes", ""),
                "Hold_Duration": h.get("Hold_Duration", ""),
                "TP_Hits_Pts": h.get("TP_Hits_Pts", ""),
                "Signal_Time_IST": h.get("Signal_Time_IST") or fmt_candle_ist(cts),
                "R_Factor": round(disp_rvol, 2) if disp_rvol is not None else "",
                "ADX": round(adx_v, 1),
                "Setup_Score": score,
                "Setup_Grade": grade,
                "Date_IST": cts.strftime("%d-%b-%Y"),
                "Candle_IST": fmt_candle_ist(cts),
                "Timestamp_IST": fmt_ist_short(cts),
                "Created_TS": int(cts.timestamp() * 1000),
                "Body_Ratio": h.get("Body_Ratio", ""),
                "ADX_Slope": adx_slope,
                "DI_Spread": di_spread,
                "PDH_PDL_R": h.get("PDH_PDL_R", ""),
                "Vol_Regime": reg_tag,
                "Ref_Red_Time_IST": h.get("Ref_Red_Time_IST", ""),
                "Ref_Red_High": h.get("Ref_Red_High", ""),
                "Ref_Red_Low": h.get("Ref_Red_Low", ""),
                "Ref_Red_Range_Pct": h.get("Ref_Red_Range_Pct", ""),
                "ATR_Mult": h.get("ATR_Mult", ""),
                "Alert_Note": f"{scfg.get('name')} {h.get('_note_extra') or note_extra}".strip()
            }, cfg)
            out_signals.append(sig_obj)

    ap_cfg = strats.get("apex_pulse", DEFAULT_STRATEGIES["apex_pulse"])
    if strat_allowed(ap_cfg):
        atr5_all = calc_atr(df, period=5)
        p_df_ap = df[df.index.date < session_d]
        hits_ap = _scan_apex_breakout_entries(
            df, today_df, atr5_all, ap_cfg, is_mcx, cfg,
            pdh=pdh, pdl=pdl, chase_scale=chase_scale,
            rvol_val=rvol_val, asset_type=asset_type,
            avg20=float(avg_vol_20d_val or 0.0), p_df=p_df_ap
        )
        emit("apex_pulse", ap_cfg, hits_ap)

    rb_cfg = strats.get("red_bar", DEFAULT_STRATEGIES["red_bar"])
    if strat_allowed(rb_cfg):
        cutoff_str = norm_hhmm(rb_cfg.get("cutoff_ist"), "12:30")
        blocks = _build_30m_blocks(today_df, start_hhmm=("09:00" if is_mcx else "09:15"))
        red_blk = next((b for b in blocks if b["start"].strftime("%H:%M") <= cutoff_str and b["Close"] < b["Open"]), None)
        if red_blk and red_blk["High"] > red_blk["Low"]:
            rng = red_blk["High"] - red_blk["Low"]
            fib56, fib50, fib44 = red_blk["Low"] + 0.56 * rng, red_blk["Low"] + 0.50 * rng, red_blk["Low"] + 0.44 * rng
            after_pos = int(today_df.index.searchsorted(red_blk["end"]))
            if after_pos < len(today_df):
                hits = _scan_breakout_retest_entries(today_df, after_pos, fib56, fib44, fib50, rb_cfg, is_mcx, cfg, require_mid_hold=True, pdh=pdh, pdl=pdl, chase_scale=chase_scale)
                emit("red_bar", rb_cfg, hits, f"(30m Red {red_blk['start'].strftime('%H:%M')} Fib {fib44:.1f}/{fib56:.1f})")

    # Early Bird & Mid-Day removed: only Apex Pulse & Red Bar remain active.

    return out_signals

# ==================== 1D DAILY SWING ENGINE (PARALLEL REFRESH) ====================

# ==================== APEX PULSE (22 INDICES × TOP 5 UNIQUE HEAVYWEIGHTS • ATR(5) TSL) ====================
MAJOR_5_INDICES = ("NIFTY 50", "BANK NIFTY", "FIN NIFTY", "MIDCAP NIFTY", "SENSEX")
INDEX_SHORT_LABELS = {
    "NIFTY 50": "N50", "BANK NIFTY": "BN", "FIN NIFTY": "FIN", "MIDCAP NIFTY": "MID", "SENSEX": "SX",
    "Private Bank": "PvtBk", "PSU Bank": "PSUBk", "Financial Services": "FinSrv", "IT": "IT",
    "Auto": "Auto", "Pharma & Health": "Pharma", "Metal & Mining": "Metal", "FMCG": "FMCG",
    "Energy & Power": "Energy", "Oil & Gas": "OilGas", "Infra & Capital Goods": "Infra",
    "Cement": "Cem", "Consumer Durables": "Durab", "Telecom": "Telco", "Realty": "Realty",
    "Chemicals": "Chem", "Consumer & Retail": "Retail"
}

APEX_22_INDEX_TOP5 = {
    # 5 Major Indices
    "NIFTY 50":              [("HDFCBANK", 11.7), ("ICICIBANK", 8.4), ("RELIANCE", 8.2), ("INFY", 5.6), ("BHARTIARTL", 4.3)],
    "BANK NIFTY":            [("HDFCBANK", 20.0), ("ICICIBANK", 15.0), ("SBIN", 10.0), ("KOTAKBANK", 9.0), ("AXISBANK", 8.8)],
    "FIN NIFTY":             [("HDFCBANK", 20.0), ("ICICIBANK", 16.0), ("KOTAKBANK", 8.5), ("AXISBANK", 8.0), ("SBIN", 7.0)],
    "MIDCAP NIFTY":          [("PERSISTENT", 6.2), ("DIXON", 5.8), ("COFORGE", 5.2), ("FEDERALBNK", 5.0), ("AUROPHARMA", 4.6)],
    "SENSEX":                [("HDFCBANK", 14.5), ("ICICIBANK", 9.6), ("RELIANCE", 9.4), ("INFY", 6.6), ("BHARTIARTL", 5.0)],
    # 17 Sectors
    "Private Bank":          [("HDFCBANK", 38.0), ("ICICIBANK", 25.0), ("AXISBANK", 13.0), ("KOTAKBANK", 12.5), ("INDUSINDBK", 5.5)],
    "PSU Bank":              [("SBIN", 36.0), ("BANKBARODA", 15.5), ("PNB", 13.5), ("CANBK", 13.0), ("UNIONBANK", 10.0)],
    "Financial Services":    [("HDFCBANK", 24.0), ("ICICIBANK", 18.0), ("BAJFINANCE", 14.0), ("BAJAJFINSV", 8.5), ("SBIN", 8.0)],
    "IT":                    [("TCS", 26.5), ("INFY", 25.5), ("HCLTECH", 11.0), ("WIPRO", 8.5), ("TECHM", 8.0)],
    "Auto":                  [("M&M", 24.5), ("MARUTI", 19.0), ("BAJAJ-AUTO", 13.5), ("TMPV", 12.0), ("EICHERMOT", 10.0)],
    "Pharma & Health":       [("SUNPHARMA", 27.5), ("CIPLA", 13.0), ("DRREDDY", 12.0), ("DIVISLAB", 11.5), ("APOLLOHOSP", 11.0)],
    "Metal & Mining":        [("TATASTEEL", 22.0), ("HINDALCO", 19.5), ("JSWSTEEL", 18.0), ("VEDL", 14.0), ("COALINDIA", 12.5)],
    "FMCG":                  [("ITC", 31.5), ("HINDUNILVR", 23.0), ("NESTLEIND", 11.5), ("TATACONSUM", 9.5), ("VBL", 8.5)],
    "Energy & Power":        [("NTPC", 26.0), ("POWERGRID", 24.5), ("TATAPOWER", 12.5), ("ADANIGREEN", 10.5), ("ADANIPOWER", 10.0)],
    "Oil & Gas":             [("RELIANCE", 46.0), ("ONGC", 16.5), ("IOC", 10.5), ("BPCL", 10.0), ("GAIL", 9.5)],
    "Infra & Capital Goods": [("LT", 26.0), ("HAL", 16.5), ("BEL", 15.0), ("ADANIPORTS", 12.0), ("SIEMENS", 10.5)],
    "Cement":                [("ULTRACEMCO", 34.0), ("GRASIM", 24.0), ("AMBUJACEM", 16.5), ("SHREECEM", 13.5), ("ACC", 12.0)],
    "Consumer Durables":     [("TITAN", 36.0), ("DIXON", 17.5), ("HAVELLS", 14.5), ("ASIANPAINT", 12.0), ("VOLTAS", 10.0)],
    "Telecom":               [("BHARTIARTL", 52.0), ("INDUSTOWER", 18.0), ("IDEA", 12.0), ("TATACOMM", 10.0), ("HFCL", 8.0)],
    "Realty":                [("DLF", 25.0), ("GODREJPROP", 21.0), ("LODHA", 19.5), ("OBEROIRLTY", 14.0), ("PRESTIGE", 11.0)],
    "Chemicals":             [("PIDILITIND", 30.0), ("SRF", 22.0), ("PIIND", 18.5), ("UPL", 16.0), ("DEEPAKNTR", 13.5)],
    "Consumer & Retail":     [("TRENT", 27.0), ("INDIGO", 20.0), ("ETERNAL", 18.5), ("DMART", 14.5), ("SWIGGY", 11.0)],
}

APEX_UNIQUE_MEMBERSHIPS = {}
for _idx_name, _top5_list in APEX_22_INDEX_TOP5.items():
    for _sym_item, _wt_val in _top5_list:
        APEX_UNIQUE_MEMBERSHIPS.setdefault(_sym_item, []).append({
            "idx": _idx_name,
            "short": INDEX_SHORT_LABELS.get(_idx_name, _idx_name[:6]),
            "wt": round(float(_wt_val), 1)
        })
APEX_UNIQUE_STOCKS = sorted(APEX_UNIQUE_MEMBERSHIPS.keys())


def simulate_apex_pulse_trade(df_after, side, entry_price, init_sl, atr5_series, atr_mult=1.2, square_off_hhmm="15:15", entry_ts=None, tp1_rr=2.0, be_rr=1.0, trail_atr=True):
    """
    Apex Pulse trade simulator on confirmed closed 5M OHLC bars:
      - Initial SL = Reference Red Candle Low (BUY) / High (SELL)
      - First Target TP1 = 1:2 (TP2 = 1:3, TP3 = 1:4)
      - Once price hits 1:1, SL moves to Breakeven (Entry) and trails ONE-WAY using ATR(5) * atr_mult
      - Auto Square-Off at square_off_hhmm (default 15:15 IST)
    """
    is_buy = str(side).upper() == "BUY"
    ep = float(entry_price)
    sl0 = float(init_sl)
    risk = abs(ep - sl0)
    if risk <= 0:
        return None

    _tp1_rr = max(1.0, float(tp1_rr or 2.0))
    _be_rr = max(0.0, float(be_rr if be_rr is not None else 1.0))
    tp1 = round(ep + _tp1_rr * risk, 2) if is_buy else round(ep - _tp1_rr * risk, 2)
    tp2 = round(ep + (_tp1_rr + 1.0) * risk, 2) if is_buy else round(ep - (_tp1_rr + 1.0) * risk, 2)
    tp3 = round(ep + (_tp1_rr + 2.0) * risk, 2) if is_buy else round(ep - (_tp1_rr + 2.0) * risk, 2)
    one_r = (ep + _be_rr * risk) if is_buy else (ep - _be_rr * risk)

    cur_sl = sl0
    be_active = False
    tsl_active = False
    max_move = 0.0
    highest_tp = 0
    tp_hits = {}
    status = "ENTERED"
    trade_open = True
    exit_price = None
    exit_ts = None
    eod_sqoff = False

    def _rec_tp(k, ts_v):
        nonlocal highest_tp
        if k > highest_tp:
            highest_tp = k
        lbl = f"TP{k}"
        if lbl not in tp_hits:
            pts_k = round((_tp1_rr + (k - 1)) * risk, 2)
            tp_hits[lbl] = f"{lbl}:+{pts_k:.1f}@{ts_v.strftime('%H:%M')}"

    for ts_i, row in df_after.iterrows():
        hh = ts_i.strftime("%H:%M")
        hi, lo, cl = float(row["High"]), float(row["Low"]), float(row["Close"])
        atr5_v = float(atr5_series.get(ts_i, 0.0) or 0.0) if atr5_series is not None else 0.0
        if np.isnan(atr5_v) or atr5_v <= 0:
            atr5_v = risk * 0.5

        if square_off_hhmm and hh >= square_off_hhmm:
            fav = max(0.0, (hi - ep) if is_buy else (ep - lo))
            if fav > max_move:
                max_move = fav
            exit_price = cl
            exit_ts = ts_i
            trade_open = False
            eod_sqoff = True
            status = "EOD CLOSED"
            break

        # 1. Check stop / trailing stop hit on this closed bar
        sl_hit = (lo <= cur_sl) if is_buy else (hi >= cur_sl)
        if sl_hit:
            exit_price = cur_sl
            exit_ts = ts_i
            trade_open = False
            if tsl_active or (is_buy and cur_sl > ep) or ((not is_buy) and cur_sl < ep):
                status = f"TP {highest_tp}" if highest_tp >= 1 else "TSL EXIT"
            elif be_active and abs(cur_sl - ep) <= 1e-4:
                status = "BE EXIT"
            else:
                status = "SL HIT"
            break

        # 2. Update favorable move & TP hits (TP1=2R, TP2=3R, TP3=4R, TP4+...)
        fav = max(0.0, (hi - ep) if is_buy else (ep - lo))
        if fav > max_move:
            max_move = fav
        if max_move + 1e-6 >= _tp1_rr * risk:
            k_hit = int(math.floor((max_move - _tp1_rr * risk + 1e-6) / risk)) + 1
            for k in range(1, min(k_hit, 8) + 1):
                _rec_tp(k, ts_i)
            status = f"TP {highest_tp}"

        # 3. BE Trigger + ATR(5) One-Way Trailing SL (respects trail_atr)
        if not be_active and _be_rr > 0:
            if (is_buy and hi >= one_r) or ((not is_buy) and lo <= one_r):
                be_active = True
                cur_sl = ep
        if be_active and trail_atr and atr_mult > 0:
            if is_buy:
                cand_sl = round(max(cur_sl, ep, cl - atr5_v * atr_mult), 2)
                if cand_sl > cur_sl:
                    cur_sl = cand_sl
                if cur_sl > ep:
                    tsl_active = True
            else:
                cand_sl = round(min(cur_sl, ep, cl + atr5_v * atr_mult), 2)
                if cand_sl < cur_sl:
                    cur_sl = cand_sl
                if cur_sl < ep:
                    tsl_active = True

    last_cl = float(df_after.iloc[-1]["Close"]) if len(df_after) > 0 else ep
    ref_ex = exit_price if (not trade_open and exit_price is not None) else last_cl
    pnl_pts = round((ref_ex - ep) if is_buy else (ep - ref_ex), 2)
    if (not trade_open) and status == "SL HIT" and pnl_pts > 0:
        pnl_pts = -round(risk, 2)

    hold_mins = ""
    hold_dur = ""
    if entry_ts is not None:
        end_t = exit_ts if exit_ts is not None else (df_after.index[-1] if len(df_after) > 0 else entry_ts)
        try:
            hm = max(0, int(round((end_t - entry_ts).total_seconds() / 60.0)))
            hold_mins = hm
            hold_dur = _fmt_hold_dur(hm)
        except Exception:
            pass

    exit_reason = _infer_exit_reason(status, pnl_pts, trade_open, highest_tp, be_active, eod_sqoff)
    if (not trade_open) and tsl_active and (not eod_sqoff):
        exit_reason = "ATR(5) TSL Profit" if pnl_pts > 0 else "ATR(5) TSL Exit"

    dist_tp1 = round(max(0.0, (_tp1_rr * risk) - max_move), 2)
    return {
        "Entry_Status": status,
        "SL": round(cur_sl, 2),
        "Initial_SL": round(sl0, 2),
        "TP1": tp1,
        "TP2": tp2,
        "TP3": tp3,
        "Peak_TP": f"TP{highest_tp}" if highest_tp >= 1 else "",
        "Breakeven_SL": "Yes" if be_active else "No",
        "TSL_Active": "Yes" if tsl_active else "No",
        "Trade_Open": "Yes" if trade_open else "No",
        "Max_Move_Pts": round(max_move, 2),
        "EOD_Max_Move_Pts": round(max_move, 2),
        "Dist_To_TP1_Before_SL": dist_tp1,
        "EOD_PnL_Pts": pnl_pts,
        "Exit_Price": round(exit_price, 2) if exit_price is not None else "",
        "Exit_Time_IST": fmt_ist_short(exit_ts) if exit_ts is not None else "",
        "Exit_Reason": exit_reason,
        "Hold_Minutes": hold_mins,
        "Hold_Duration": hold_dur,
        "TP_Hits_Pts": " | ".join(tp_hits.values())
    }


def calc_5m_rvol_for_df(df, now_dt=None):
    """Compute live intraday 5M RVOL for Futures, Options, and MCX Commodities that have real volume."""
    if df is None or df.empty or "Volume" not in df.columns:
        return None
    now_dt = now_dt or now_ist()
    today_d = now_dt.date()
    t_df = df[df.index.date == (today_d if (df.index.date == today_d).any() else df.index[-1].date())]
    if t_df.empty:
        return None
    tot_v = float(t_df["Volume"].sum() or 0.0)
    if tot_v <= 0:
        return None
    p_df = df[df.index.date < t_df.index[0].date()]
    cur_hhmm = t_df.index[-1].strftime("%H:%M")
    if not p_df.empty:
        p_slot = p_df[p_df.index.strftime("%H:%M") <= cur_hhmm]
        avg_today = float(t_df["Volume"].mean() or 0.0)
        avg_prev = float(p_slot["Volume"].mean() or 0.0) if not p_slot.empty else float(p_df["Volume"].mean() or 0.0)
        if avg_prev > 0 and avg_today > 0:
            return round(max(0.05, min(25.0, avg_today / avg_prev)), 2)
    # Newly listed option contract without prior-day bars: compare recent 3-bar avg vs session avg
    if len(t_df) >= 4:
        base_v = float(t_df["Volume"].iloc[:-1].mean() or 0.0)
        rec_v = float(t_df["Volume"].tail(3).mean() or 0.0)
        if base_v > 0 and rec_v > 0:
            return round(max(0.05, min(25.0, rec_v / base_v)), 2)
    return 1.0


def calc_index_proxy_rvol(idx_name, extra_metrics=None, rvol_lookup=None):
    """Real RVOL proxy for Major Spot Indices (spot indices report 0 vol): Future RVOL -> Top-5 Constituent Weighted RVOL."""
    fut_alias = {"NIFTY 50": "NIFTY FUT", "BANK NIFTY": "BANKNIFTY FUT", "FIN NIFTY": "FINNIFTY FUT"}
    f_sym = fut_alias.get(idx_name)
    if f_sym and isinstance(extra_metrics, dict):
        f_rv = (extra_metrics.get(f_sym) or {}).get("rvol")
        if f_rv is not None and float(f_rv) > 0:
            return round(float(f_rv), 2)
    top5 = APEX_22_INDEX_TOP5.get(idx_name) or []
    if top5 and isinstance(rvol_lookup, dict):
        num, den = 0.0, 0.0
        for s, wt in top5:
            rv = rvol_lookup.get(s)
            if rv is not None and float(rv) > 0:
                num += float(rv) * float(wt)
                den += float(wt)
        if den > 0:
            return round(num / den, 2)
    return None


def run_apex_pulse_scan(eq_df_map, rvol_lookup, cfg, now_dt, prev_portal, stock_flows, avg_vol_20d=None, vix_regime=None):
    """
    Scans 22 Indices × Top 5 Heavyweights (de-duplicated unique stock list):
      - Skips 09:15-09:20 5M candle; finds first closed Red 5M candle (>= 09:20)
      - Filters out too-small (< apex_min_candle_pct) or too-large (> apex_max_candle_pct) red candles
      - Breakout BUY (Close > Ref High) or SELL (Close < Ref Low) strictly up to apex_cutoff_ist (12:00)
      - Volume confirmation: Breakout Volume > Ref Red Volume AND point-in-time RVOL >= apex_min_rvol (1.2x)
      - PERMANENT DAILY LOCK: Once a signal is generated today, it NEVER disappears on later scans
        (even if RVOL later dips or a fetch fails). It stays locked all day and only exits on
        SL Hit, ATR(5) TSL / Target Hit, BE Exit, or 15:15 Auto Square-Off.
    """
    ap_scfg = (cfg.get("strategies") or {}).get("apex_pulse") or DEFAULT_STRATEGIES["apex_pulse"]
    ap_enabled = bool(ap_scfg.get("enabled", True)) and str(ap_scfg.get("markets", "BOTH")).upper() in ("BOTH", "NSE") and ("STOCK" in [str(x).upper() for x in (ap_scfg.get("instruments") or ["STOCK"])])
    ap_cut = norm_hhmm(ap_scfg.get("cutoff_ist") or cfg.get("apex_cutoff_ist"), "12:00")
    ap_sq  = norm_hhmm(cfg.get("apex_squareoff_ist"), "15:15")
    atr_m  = float(ap_scfg.get("atr_mult", cfg.get("apex_atr_mult", 1.2)) or 1.2)
    ap_be_rr = float(ap_scfg.get("be_rr", cfg.get("nse_early_be_rr", 1.0)) or 1.0)
    ap_tp1_rr = float(cfg.get("nse_tp1_rr", 2.0) or 2.0)
    ap_trail_on = bool(ap_scfg.get("ema10_exit_after_be", True))
    ap_ref_start = norm_hhmm(ap_scfg.get("ref_start"), "09:20" if ap_scfg.get("skip_first_bar", True) else "09:15")
    if bool(ap_scfg.get("skip_first_bar", True)) and ap_ref_start < "09:20":
        ap_ref_start = "09:20"
    min_pc  = float(ap_scfg.get("min_candle_pct", cfg.get("apex_min_candle_pct", 0.15)) or 0.15)
    max_pc  = float(ap_scfg.get("max_candle_pct", cfg.get("apex_max_candle_pct", 1.5)) or 1.5)
    vr = vix_regime if isinstance(vix_regime, dict) else classify_vix_regime(15.0, 0.0, cfg, source="DEFAULT")
    _raw_ap_rv = cfg.get("apex_min_rvol")
    base_rv = float(_raw_ap_rv) if _raw_ap_rv not in (None, "") else float(cfg.get("min_rvol", 1.5) if cfg.get("min_rvol") is not None else 1.5)
    _raw_ap_adx = cfg.get("apex_min_adx")
    base_adx = float(_raw_ap_adx) if _raw_ap_adx not in (None, "") else float(cfg.get("min_adx", 20.0) if cfg.get("min_adx") is not None else 20.0)
    min_rv  = (base_rv + float(vr.get("rvol_add", 0.0))) if base_rv > 0 else 0.0
    min_adx = (base_adx + float(vr.get("adx_add", 0.0))) if base_adx > 0 else 0.0
    body_min = float(cfg.get("breakout_body_ratio_min", 0.55) or 0.55)
    chase_mult = float(cfg.get("apex_max_chase_mult", 1.0) or 1.0) * float(vr.get("chase_mult_scale", 1.0))
    pdh_min_r = float(cfg.get("pdh_pdl_min_r", 1.5) or 1.5)
    req_slope_di = bool(cfg.get("require_adx_slope_di", True))
    use_ret5 = bool(ap_scfg.get("retest_5ema_entry", True))
    ret_bars = max(2, int(ap_scfg.get("retest_bars", 8) or 8))
    ema_atr_m = float(cfg.get("atr_retest_ema_mult", 0.15) or 0.15)

    today_date = now_dt.date()
    today_disp = now_dt.strftime("%d-%b-%Y")

    # Determine active trading session date (handles market-closed / weekend fallback cleanly)
    session_date = today_date
    has_today_bars = any(
        (df is not None and not df.empty and (df.index.date == today_date).any())
        for df in (eq_df_map or {}).values()
    )
    if not has_today_bars:
        latest_dates = [df.index[-1].date() for df in (eq_df_map or {}).values() if df is not None and not df.empty]
        if latest_dates:
            session_date = max(latest_dates)
    session_disp = session_date.strftime("%d-%b-%Y")

    # Index all already-locked signals for this trading session by Symbol (NEVER drop them!)
    prev_ap_by_sym = {}
    for ps in (prev_portal.get("apex_pulse_signals") or []):
        if not isinstance(ps, dict) or not ps.get("Symbol"):
            continue
        p_date = str(ps.get("Date_IST") or "").strip()
        if p_date in (today_disp, session_disp):
            sym_k = str(ps["Symbol"]).strip().upper()
            if sym_k not in prev_ap_by_sym:
                prev_ap_by_sym[sym_k] = dict(ps)

    flow_map = {str(x.get("Symbol") or "").upper(): x for x in (stock_flows or []) if isinstance(x, dict)}
    out_sigs = []
    watching = []
    handled_syms = set()

    def _build_impacts(sym_u, chg_v):
        memberships = APEX_UNIQUE_MEMBERSHIPS.get(sym_u, [])
        return [
            {"idx": m["idx"], "short": m["short"], "wt": m["wt"], "imp": round((m["wt"] / 100.0) * chg_v, 3)}
            for m in memberships
        ], len(memberships)

    def _attach_pts_fields(sig_obj):
        ep_v = float(sig_obj.get("Entry_Price_5EMA") or sig_obj.get("Signal_Price") or 0.0)
        sl0_v = float(sig_obj.get("Initial_SL") or sig_obj.get("SL") or 0.0)
        t1_v = float(sig_obj.get("TP1") or 0.0)
        t2_v = float(sig_obj.get("TP2") or 0.0)
        t3_v = float(sig_obj.get("TP3") or 0.0)
        sig_obj["SL_Pts"] = round(abs(ep_v - sl0_v), 2) if (ep_v > 0 and sl0_v > 0) else 0.0
        sig_obj["TP1_Pts"] = round(abs(t1_v - ep_v), 2) if (ep_v > 0 and t1_v > 0) else 0.0
        sig_obj["TP2_Pts"] = round(abs(t2_v - ep_v), 2) if (ep_v > 0 and t2_v > 0) else 0.0
        sig_obj["TP3_Pts"] = round(abs(t3_v - ep_v), 2) if (ep_v > 0 and t3_v > 0) else 0.0
        sig_obj["Display_Mode"] = "POINTS_ONLY"
        return sig_obj

    for sym in APEX_UNIQUE_STOCKS:
        handled_syms.add(sym)
        locked_prev = prev_ap_by_sym.get(sym)
        st_flow = flow_map.get(sym, {})
        chg_pct = float(st_flow.get("Chg_Pct") or (locked_prev.get("Chg_Pct") if locked_prev else 0.0) or 0.0)
        impact_list, idx_cnt = _build_impacts(sym, chg_pct)

        df = eq_df_map.get(sym)
        df_c = pd.DataFrame()
        t_df = pd.DataFrame()
        p_df = pd.DataFrame()
        if df is not None and not df.empty and len(df) >= 2:
            df_c = df.copy()
            last_ts = df_c.index[-1]
            if last_ts.date() == today_date:
                cur_slot_min = (now_dt.minute // 5) * 5
                cur_slot = now_dt.replace(minute=cur_slot_min, second=0, microsecond=0)
                if last_ts >= cur_slot:
                    df_c = df_c.iloc[:-1]
            if not df_c.empty:
                t_df = df_c[df_c.index.date == session_date]
                if t_df.empty:
                    latest_d = df_c.index[-1].date()
                    t_df = df_c[df_c.index.date == latest_d]
                if not t_df.empty:
                    p_df = df_c[df_c.index.date < t_df.index[0].date()]

        # ---- CASE A: ALREADY LOCKED SIGNAL TODAY -> NEVER DROP! ONLY UPDATE LIVE LIFECYCLE ----
        if locked_prev is not None:
            sig = dict(locked_prev)
            live_ltp = round(float(t_df.iloc[-1]["Close"]), 2) if not t_df.empty else round(float(st_flow.get("LTP") or sig.get("LTP") or 0.0), 2)
            if live_ltp > 0:
                sig["LTP"] = live_ltp
            sig["Chg_Pct"] = round(chg_pct, 2)
            sig["Index_Impacts"] = impact_list
            sig["Index_Count"] = idx_cnt

            # Re-simulate strictly from locked entry timestamp forward while trade is open (or if closed status needs sync)
            is_already_closed = str(sig.get("Trade_Open") or "Yes").lower() == "no"
            if not is_already_closed and not t_df.empty:
                try:
                    ep_lk = float(sig.get("Entry_Price_5EMA") or sig.get("Signal_Price") or 0.0)
                    sl0_lk = float(sig.get("Initial_SL") or sig.get("SL") or 0.0)
                    side_lk = str(sig.get("Side") or "BUY").upper()
                    cts_ms = int(sig.get("Created_TS") or 0)
                    ent_ts_lk = datetime.fromtimestamp(cts_ms / 1000.0, IST) if cts_ms > 0 else None
                    if ep_lk > 0 and sl0_lk > 0 and ent_ts_lk is not None:
                        atr5_all = calc_atr(df_c, period=5)
                        df_after = t_df[t_df.index > ent_ts_lk]
                        sim = simulate_apex_pulse_trade(
                            df_after, side_lk, ep_lk, sl0_lk,
                            atr5_all, atr_mult=float(sig.get("ATR_Mult") or atr_m),
                            square_off_hhmm=ap_sq, entry_ts=ent_ts_lk,
                            tp1_rr=ap_tp1_rr, be_rr=ap_be_rr, trail_atr=ap_trail_on
                        )
                        if sim:
                            # Never allow Max_Move_Pts to shrink on a locked signal
                            prev_mv = float(sig.get("Max_Move_Pts") or 0.0)
                            if prev_mv > float(sim.get("Max_Move_Pts") or 0.0):
                                sim["Max_Move_Pts"] = round(prev_mv, 2)
                                sim["EOD_Max_Move_Pts"] = round(prev_mv, 2)
                            sig.update(sim)
                except Exception:
                    pass
            out_sigs.append(attach_cost_metrics(_attach_pts_fields(sig), cfg))
            continue

        # ---- CASE B: FRESH SCAN FOR NEW BREAKOUT SIGNAL ----
        if (not ap_enabled) or df_c.empty or len(t_df) < 2:
            continue

        atr5_all = calc_atr(df_c, period=5)
        atr14_all = calc_atr(df_c, period=14)
        ema5_all = calc_ema(df_c["Close"], 5)
        adx_all, pdi_all, ndi_all = calc_adx_di(df_c, period=14)
        pdh_ap, pdl_ap = get_prev_session_hl(df_c, t_df.index[0].date())
        _t_pos_offset = int(df_c.index.get_indexer([t_df.index[0]])[0]) if not t_df.empty else 0
        avg20 = float((avg_vol_20d or {}).get(sym) or 0.0)
        rvol_v = rvol_lookup.get(sym)
        if rvol_v is None and st_flow.get("RVOL") is not None:
            try:
                rvol_v = float(st_flow["RVOL"])
            except Exception:
                rvol_v = None
        rvol_cur = round(float(rvol_v), 2) if rvol_v is not None else 0.0

        # Skip 09:15 bar; find first closed Red candle >= ap_ref_start and <= ap_cut
        ref_pos = None
        for idx_p in range(len(t_df)):
            b_ts = t_df.index[idx_p]
            b_hh = b_ts.strftime("%H:%M")
            if b_hh < ap_ref_start:
                continue
            if b_hh > ap_cut:
                break
            b_o, b_c = float(t_df.iloc[idx_p]["Open"]), float(t_df.iloc[idx_p]["Close"])
            if b_c < b_o:
                ref_pos = idx_p
                break
        if ref_pos is None:
            continue

        ref_ts = t_df.index[ref_pos]
        ref_row = t_df.iloc[ref_pos]
        ref_hi = float(ref_row["High"])
        ref_lo = float(ref_row["Low"])
        ref_vol = float(ref_row["Volume"] or 0.0)
        if ref_hi <= ref_lo or ref_lo <= 0:
            continue
        ref_rng_pct = round(((ref_hi - ref_lo) / ref_lo) * 100.0, 2)
        if ref_rng_pct < min_pc or ref_rng_pct > max_pc:
            continue

        ltp_now = round(float(t_df.iloc[-1]["Close"]), 2)

        # Scan subsequent closed bars strictly up to ap_cut (12:00) using deterministic point-in-time RVOL + 5 EMA Retest Entry
        ent_pos = None
        bo_pos = None
        side = None
        ent_rvol = rvol_cur
        entry_px_sel = None
        init_sl_sel = None
        used_retest_fill = False
        ent_meta_feat = (0.6, 0.0, 0.0, 99.0)
        for j in range(ref_pos + 1, len(t_df)):
            j_ts = t_df.index[j]
            j_hh = j_ts.strftime("%H:%M")
            if j_hh > ap_cut:
                break
            j_row = t_df.iloc[j]
            j_op, j_hi, j_lo, j_cl = float(j_row["Open"]), float(j_row["High"]), float(j_row["Low"]), float(j_row["Close"])
            j_vol = float(j_row["Volume"] or 0.0)
            if j_cl <= ref_hi and j_cl >= ref_lo:
                continue
            cand_side = "BUY" if j_cl > ref_hi else "SELL"
            if (cand_side == "BUY" and j_cl <= j_op) or (cand_side == "SELL" and j_cl >= j_op):
                continue
            j_br = calc_body_range_ratio(j_op, j_hi, j_lo, j_cl)
            if body_min > 0 and j_br < body_min:
                continue
            ref_rng = max(0.01, ref_hi - ref_lo)
            ext_pts = (j_cl - ref_hi) if cand_side == "BUY" else (ref_lo - j_cl)
            if chase_mult > 0 and ext_pts > chase_mult * ref_rng:
                continue

            # Deterministic point-in-time RVOL at exact breakout candle j (matches backtest & prevents flickering!)
            cum_v = float(t_df.iloc[:j + 1]["Volume"].sum())
            mins_el = max(5, (j_ts.hour * 60 + j_ts.minute) - (9 * 60 + 15) + 5)
            el_frac = max(0.05, min(1.0, mins_el / 375.0))
            if avg20 > 0:
                rv_j = cum_v / max(1.0, avg20 * el_frac)
            elif not p_df.empty:
                avg_now = float(t_df.iloc[:j + 1]["Volume"].mean())
                p_slot = p_df[p_df.index.strftime("%H:%M") <= j_hh]
                avg_prev = float(p_slot["Volume"].mean()) if not p_slot.empty else float(p_df["Volume"].mean())
                rv_j = (avg_now / avg_prev) if avg_prev > 0 else rvol_cur
            else:
                rv_j = rvol_cur
            rv_j = round(max(0.05, min(25.0, rv_j)), 2)

            abs_pos_j = max(0, _t_pos_offset + j)
            adx_ok, adx_j, adx_slope_j, di_spread_j = check_adx_slope_di(
                adx_all, pdi_all, ndi_all, abs_pos_j, cand_side, min_adx=min_adx, require_slope_di=req_slope_di
            )
            vol_ok = (ref_vol <= 0 or j_vol > ref_vol) and (min_rv <= 0 or rv_j >= min_rv)
            if not (vol_ok and adx_ok):
                continue

            cand_ent_pos = j
            cand_ep = round(j_cl, 2)
            cand_sl = round(ref_lo if cand_side == "BUY" else ref_hi, 2)
            cand_retested = False
            if use_ret5:
                ret_hit = _find_apex_5ema_retest(
                    t_df, j, cand_side, ref_hi, ref_lo, ref_rng,
                    ema5_all=ema5_all, atr14_all=atr14_all,
                    ret_bars=ret_bars, ema_atr_m=ema_atr_m, sq_off_hh=ap_sq
                )
                if ret_hit is None:
                    continue
                cand_ent_pos, cand_ep, cand_sl = ret_hit
                cand_retested = True

            hr_ok, hr_r = check_pdh_pdl_headroom(cand_side, cand_ep, abs(cand_ep - cand_sl), pdh_ap, pdl_ap, min_r=pdh_min_r)
            if not hr_ok:
                continue

            bo_pos = j
            ent_pos = cand_ent_pos
            entry_px_sel = cand_ep
            init_sl_sel = cand_sl
            used_retest_fill = cand_retested
            side = cand_side
            ent_rvol = rv_j
            ent_meta_feat = (j_br, adx_slope_j, di_spread_j, hr_r)
            break

        if ent_pos is None:
            if now_dt.strftime("%H:%M") <= ap_cut:
                watching.append({
                    "Symbol": sym,
                    "Sector": STOCK_TO_SECTOR.get(sym, "Others"),
                    "LTP": ltp_now,
                    "Chg_Pct": round(chg_pct, 2),
                    "R_Factor": rvol_cur,
                    "ADX": round(float(adx_all.iloc[-1] or 0.0), 1) if not adx_all.empty else 0.0,
                    "Ref_Red_Time_IST": ref_ts.strftime("%H:%M"),
                    "Ref_Red_High": round(ref_hi, 2),
                    "Ref_Red_Low": round(ref_lo, 2),
                    "Ref_Red_Range_Pct": ref_rng_pct,
                    "Index_Impacts": impact_list
                })
            continue

        bo_ts = t_df.index[bo_pos]
        bo_cl = round(float(t_df.iloc[bo_pos]["Close"]), 2)
        ent_ts = t_df.index[ent_pos]
        entry_px = entry_px_sel
        init_sl = init_sl_sel
        if abs(entry_px - init_sl) <= 0:
            continue

        df_after = t_df.iloc[ent_pos + 1:]
        sim = simulate_apex_pulse_trade(df_after, side, entry_px, init_sl, atr5_all, atr_mult=atr_m, square_off_hhmm=ap_sq, entry_ts=ent_ts, tp1_rr=ap_tp1_rr, be_rr=ap_be_rr, trail_atr=ap_trail_on)
        if not sim:
            continue

        atr5_entry = round(float(atr5_all.get(ent_ts, 0.0) or 0.0), 2)
        adx_val = round(float(adx_all.get(ent_ts, 20.0) or 20.0), 1)
        sid = f"APX|{ent_ts.strftime('%Y%m%d')}|{sym}|{side}"
        sig_time_bo = fmt_ist_short(bo_ts)
        ent_time_locked = fmt_ist_short(ent_ts)
        score = min(98, int(round(62 + min(18, ent_rvol * 5.0) + min(12, adx_val * 0.35) + (6 if idx_cnt >= 2 else 0))))
        grade = "A+" if score >= 82 else ("A" if score >= 70 else "B")
        ret_note_tag = " • 5EMA Retest" if used_retest_fill else ""

        out_sigs.append(attach_cost_metrics(_attach_pts_fields({
            "Signal_ID": sid,
            "Strategy_Key": "apex_pulse",
            "Strategy": "Apex Pulse (5EMA • ATR5)" if used_retest_fill else "Apex Pulse (ATR5)",
            "Source": "Apex Pulse",
            "Entry_Mode": "5EMA_RETEST" if used_retest_fill else "BREAKOUT_CLOSE",
            "Symbol": sym,
            "Type": "STOCK",
            "Option_Category": "NSE",
            "Sector": STOCK_TO_SECTOR.get(sym, "Others"),
            "Side": side,
            "Timeframe": "5M",
            "LTP": ltp_now,
            "Chg_Pct": round(chg_pct, 2),
            "Signal_Price": bo_cl,
            "Entry_Price_5EMA": entry_px,
            "Entry_Time_IST": ent_time_locked,
            "First_Seen_IST": ent_time_locked,
            "Signal_Time_IST": sig_time_bo,
            "Timestamp_IST": ent_time_locked,
            "Date_IST": ent_ts.strftime("%d-%b-%Y"),
            "Candle_IST": fmt_candle_ist(ent_ts),
            "Created_TS": int(ent_ts.timestamp() * 1000),
            "Ref_Red_Time_IST": ref_ts.strftime("%H:%M"),
            "Ref_Red_High": round(ref_hi, 2),
            "Ref_Red_Low": round(ref_lo, 2),
            "Ref_Red_Range_Pct": ref_rng_pct,
            "ATR5": atr5_entry,
            "ATR_Mult": atr_m,
            "R_Factor": ent_rvol,
            "ADX": adx_val,
            "Setup_Score": score,
            "Setup_Grade": grade,
            "Index_Impacts": impact_list,
            "Index_Count": idx_cnt,
            "Body_Ratio": round(ent_meta_feat[0], 2),
            "ADX_Slope": ent_meta_feat[1],
            "DI_Spread": ent_meta_feat[2],
            "PDH_PDL_R": ent_meta_feat[3],
            "Vol_Regime": f"VIX_{vr.get('regime', 'NORMAL')}",
            "Alert_Note": f"Apex Pulse • Red {ref_ts.strftime('%H:%M')} ({ref_lo:.1f}-{ref_hi:.1f}){ret_note_tag} • ATR5×{atr_m}",
            **sim
        }), cfg))

    # Carry forward any extra locked today signal even if outside universe
    for sym_k, ps in prev_ap_by_sym.items():
        if sym_k not in handled_syms:
            out_sigs.append(_attach_pts_fields(dict(ps)))

    _locked_ap_ids = {ps.get("Signal_ID") for ps in prev_ap_by_sym.values() if ps.get("Signal_ID")}
    out_sigs, _ap_corr_drop = apply_sector_correlation_cap(out_sigs, max_per_bucket=int(cfg.get("max_per_sector_open", 2) or 2), locked_ids=_locked_ap_ids)
    out_sigs.sort(key=lambda x: int(x.get("Created_TS") or 0), reverse=True)
    meta = {
        "indices_count": len(APEX_22_INDEX_TOP5),
        "unique_stocks_count": len(APEX_UNIQUE_STOCKS),
        "signals_count": len(out_sigs),
        "watching_count": len(watching),
        "watching": watching[:30],
        "cutoff_ist": ap_cut,
        "squareoff_ist": ap_sq,
        "atr_mult": atr_m,
        "min_candle_pct": min_pc,
        "max_candle_pct": max_pc,
        "min_rvol": round(min_rv, 2),
        "min_adx": round(min_adx, 1),
        "retest_5ema_entry": use_ret5,
        "retest_bars": ret_bars,
        "corr_capped": _ap_corr_drop,
        "vix_regime": vr.get("regime", "NORMAL")
    }
    return out_sigs, meta



def evaluate_apex_pulse_on_date(eq_df_map, target_date_obj, avg_vol_20d, cfg):
    """
    Zero-lookahead Apex Pulse historical evaluator for a single trading date (target_date_obj):
      - All 22 Indices × Top 5 Heavyweights (86 unique de-duplicated stocks)
      - Skips 09:15-09:20 candle; finds first closed Red 5M candle >= ref_start and <= apex_cutoff_ist
      - Filters ref red candle range % (apex_min_candle_pct .. apex_max_candle_pct)
      - Point-in-time RVOL at exact breakout candle (no EOD volume look-ahead!)
      - Breakout volume > Ref Red volume AND RVOL >= apex_min_rvol AND ADX/DI check
      - 5 EMA Retest Entry (when retest_5ema_entry=True): waits up to retest_bars for 5 EMA touch with tightened SL & fresh R:R
      - Simulates full session till apex_squareoff_ist (1:2 TP1, 1:1 BE + ATR(5) trailing SL)
    """
    ap_scfg = (cfg.get("strategies") or {}).get("apex_pulse") or DEFAULT_STRATEGIES["apex_pulse"]
    ap_ref_start = norm_hhmm(ap_scfg.get("ref_start"), "09:20" if ap_scfg.get("skip_first_bar", True) else "09:15")
    if bool(ap_scfg.get("skip_first_bar", True)) and ap_ref_start < "09:20":
        ap_ref_start = "09:20"
    ap_cut = norm_hhmm(ap_scfg.get("cutoff_ist") or cfg.get("apex_cutoff_ist"), "12:00")
    ap_sq  = norm_hhmm(cfg.get("apex_squareoff_ist"), "15:15")
    atr_m  = float(ap_scfg.get("atr_mult", cfg.get("apex_atr_mult", 1.2)) or 1.2)
    ap_be_rr = float(ap_scfg.get("be_rr", cfg.get("nse_early_be_rr", 1.0)) or 1.0)
    ap_tp1_rr = float(cfg.get("nse_tp1_rr", 2.0) or 2.0)
    ap_trail_on = bool(ap_scfg.get("ema10_exit_after_be", True))
    min_pc  = float(ap_scfg.get("min_candle_pct", cfg.get("apex_min_candle_pct", 0.15)) or 0.15)
    max_pc  = float(ap_scfg.get("max_candle_pct", cfg.get("apex_max_candle_pct", 1.5)) or 1.5)
    _raw_bt_rv = cfg.get("apex_min_rvol")
    min_rv  = float(_raw_bt_rv) if _raw_bt_rv not in (None, "") else float(cfg.get("min_rvol", 1.5) if cfg.get("min_rvol") is not None else 1.5)
    _raw_bt_adx = cfg.get("apex_min_adx")
    min_adx = float(_raw_bt_adx) if _raw_bt_adx not in (None, "") else float(cfg.get("min_adx", 20.0) if cfg.get("min_adx") is not None else 20.0)
    body_min = float(cfg.get("breakout_body_ratio_min", 0.55) or 0.55)
    chase_mult = float(cfg.get("apex_max_chase_mult", 1.0) or 1.0)
    pdh_min_r = float(cfg.get("pdh_pdl_min_r", 1.5) or 1.5)
    req_slope_di = bool(cfg.get("require_adx_slope_di", True))
    use_ret5 = bool(ap_scfg.get("retest_5ema_entry", True))
    ret_bars = max(2, int(ap_scfg.get("retest_bars", 8) or 8))
    ema_atr_m = float(cfg.get("atr_retest_ema_mult", 0.15) or 0.15)

    results = []
    stats = {"fetched": 0, "has_day": 0, "red_found": 0, "range_ok": 0, "bo_found": 0, "retest_skipped": 0}

    for sym in APEX_UNIQUE_STOCKS:
        df = eq_df_map.get(sym)
        if df is None or df.empty or len(df) < 6:
            continue
        stats["fetched"] += 1
        df_upto = df[df.index.date <= target_date_obj]
        t_df = df_upto[df_upto.index.date == target_date_obj]
        if len(t_df) < 3:
            continue
        stats["has_day"] += 1
        p_df = df_upto[df_upto.index.date < target_date_obj]

        atr5_all = calc_atr(df_upto, period=5)
        atr14_all = calc_atr(df_upto, period=14)
        ema5_all = calc_ema(df_upto["Close"], 5)
        adx_all, pdi_all, ndi_all = calc_adx_di(df_upto, period=14)
        pdh_bt, pdl_bt = get_prev_session_hl(df_upto, target_date_obj)
        _bt_pos_off = int(df_upto.index.get_indexer([t_df.index[0]])[0]) if not t_df.empty else 0
        avg20 = float((avg_vol_20d or {}).get(sym) or 0.0)

        # Find first closed Red 5M candle >= ap_ref_start and <= ap_cut
        ref_pos = None
        for idx_p in range(len(t_df)):
            b_hh = t_df.index[idx_p].strftime("%H:%M")
            if b_hh < ap_ref_start:
                continue
            if b_hh > ap_cut:
                break
            if float(t_df.iloc[idx_p]["Close"]) < float(t_df.iloc[idx_p]["Open"]):
                ref_pos = idx_p
                break
        if ref_pos is None:
            continue
        stats["red_found"] += 1

        ref_ts = t_df.index[ref_pos]
        ref_row = t_df.iloc[ref_pos]
        ref_hi = float(ref_row["High"])
        ref_lo = float(ref_row["Low"])
        ref_vol = float(ref_row["Volume"] or 0.0)
        if ref_hi <= ref_lo or ref_lo <= 0:
            continue
        ref_rng_pct = round(((ref_hi - ref_lo) / ref_lo) * 100.0, 2)
        if ref_rng_pct < min_pc or ref_rng_pct > max_pc:
            continue
        stats["range_ok"] += 1

        # Scan subsequent 5M candles <= ap_cut with point-in-time RVOL + 5 EMA Retest Entry
        bo_pos = None
        ent_pos = None
        side = None
        ent_rvol = 0.0
        entry_px_sel = None
        init_sl_sel = None
        used_retest_fill = False
        had_bo_skip = False
        for j in range(ref_pos + 1, len(t_df)):
            j_ts = t_df.index[j]
            j_hh = j_ts.strftime("%H:%M")
            if j_hh > ap_cut:
                break
            j_row = t_df.iloc[j]
            j_op, j_hi, j_lo, j_cl = float(j_row["Open"]), float(j_row["High"]), float(j_row["Low"]), float(j_row["Close"])
            j_vol = float(j_row["Volume"] or 0.0)
            if j_cl <= ref_hi and j_cl >= ref_lo:
                continue
            cand_side = "BUY" if j_cl > ref_hi else "SELL"
            if (cand_side == "BUY" and j_cl <= j_op) or (cand_side == "SELL" and j_cl >= j_op):
                continue
            if body_min > 0 and calc_body_range_ratio(j_op, j_hi, j_lo, j_cl) < body_min:
                continue
            ref_rng = max(0.01, ref_hi - ref_lo)
            ext_pts = (j_cl - ref_hi) if cand_side == "BUY" else (ref_lo - j_cl)
            if chase_mult > 0 and ext_pts > chase_mult * ref_rng:
                continue

            # Point-in-time RVOL at exact breakout candle j (zero look-ahead!)
            cum_v = float(t_df.iloc[:j + 1]["Volume"].sum())
            mins_el = max(5, (j_ts.hour * 60 + j_ts.minute) - (9 * 60 + 15) + 5)
            el_frac = max(0.05, min(1.0, mins_el / 375.0))
            if avg20 > 0:
                rv_j = cum_v / max(1.0, avg20 * el_frac)
            else:
                avg_now = float(t_df.iloc[:j + 1]["Volume"].mean())
                p_slot = p_df[p_df.index.strftime("%H:%M") <= j_hh] if not p_df.empty else p_df
                avg_prev = float(p_slot["Volume"].mean()) if not p_slot.empty else (float(p_df["Volume"].mean()) if not p_df.empty else 0.0)
                rv_j = (avg_now / avg_prev) if avg_prev > 0 else 1.0
            rv_j = round(max(0.05, min(25.0, rv_j)), 2)

            adx_ok, adx_j, _slp, _dis = check_adx_slope_di(
                adx_all, pdi_all, ndi_all, max(0, _bt_pos_off + j), cand_side, min_adx=min_adx, require_slope_di=req_slope_di
            )
            vol_ok = (ref_vol <= 0 or j_vol > ref_vol) and (min_rv <= 0 or rv_j >= min_rv)
            if not (vol_ok and adx_ok):
                continue

            stats["bo_found"] += 1
            cand_ent_pos = j
            cand_ep = round(j_cl, 2)
            cand_sl = round(ref_lo if cand_side == "BUY" else ref_hi, 2)
            cand_retested = False
            if use_ret5:
                ret_hit = _find_apex_5ema_retest(
                    t_df, j, cand_side, ref_hi, ref_lo, ref_rng,
                    ema5_all=ema5_all, atr14_all=atr14_all,
                    ret_bars=ret_bars, ema_atr_m=ema_atr_m, sq_off_hh=ap_sq
                )
                if ret_hit is None:
                    had_bo_skip = True
                    continue
                cand_ent_pos, cand_ep, cand_sl = ret_hit
                cand_retested = True

            hr_ok, _hr_r = check_pdh_pdl_headroom(cand_side, cand_ep, abs(cand_ep - cand_sl), pdh_bt, pdl_bt, min_r=pdh_min_r)
            if not hr_ok:
                continue

            bo_pos = j
            ent_pos = cand_ent_pos
            entry_px_sel = cand_ep
            init_sl_sel = cand_sl
            used_retest_fill = cand_retested
            side = cand_side
            ent_rvol = rv_j
            break

        if ent_pos is None:
            if had_bo_skip:
                stats["retest_skipped"] += 1
            continue

        bo_ts = t_df.index[bo_pos]
        ent_ts = t_df.index[ent_pos]
        entry_px = entry_px_sel
        init_sl = init_sl_sel
        risk_pts = round(abs(entry_px - init_sl), 2)
        if risk_pts <= 0:
            continue

        sim = simulate_apex_pulse_trade(
            t_df.iloc[ent_pos + 1:], side, entry_px, init_sl,
            atr5_all, atr_mult=atr_m, square_off_hhmm=ap_sq, entry_ts=ent_ts,
            tp1_rr=ap_tp1_rr, be_rr=ap_be_rr, trail_atr=ap_trail_on
        )
        if not sim:
            continue

        pnl_pts = float(sim.get("EOD_PnL_Pts") or 0.0)
        est_cost = calc_trade_cost_pts(entry_px, "STOCK", False, "5M", cfg)
        net_pnl_pts = round(pnl_pts - est_cost, 2)
        r_mult = round(net_pnl_pts / risk_pts, 2) if risk_pts > 0 else 0.0
        memberships = APEX_UNIQUE_MEMBERSHIPS.get(sym, [])
        idx_tags = "/".join(m["short"] for m in memberships[:4])
        results.append({
            "Date": target_date_obj.strftime("%d-%b-%Y"),
            "Symbol": sym,
            "Sector": STOCK_TO_SECTOR.get(sym, "Others"),
            "Indices": idx_tags,
            "Side": side,
            "Entry_Mode": "5EMA_RETEST" if used_retest_fill else "BREAKOUT_CLOSE",
            "Ref_Red_Time": ref_ts.strftime("%H:%M"),
            "Ref_Red_High": round(ref_hi, 2),
            "Ref_Red_Low": round(ref_lo, 2),
            "Ref_Red_Pct": ref_rng_pct,
            "Breakout_Time": bo_ts.strftime("%H:%M"),
            "Entry_Time": ent_ts.strftime("%H:%M"),
            "Exit_Time": _short_hhmm(sim.get("Exit_Time_IST") or "") or ap_sq,
            "Hold": sim.get("Hold_Duration") or "—",
            "Entry_Price": entry_px,
            "Initial_SL": init_sl,
            "Final_SL": sim.get("SL"),
            "TP1_1to2": sim.get("TP1"),
            "TP2_1to3": sim.get("TP2"),
            "Exit_Price": sim.get("Exit_Price") if sim.get("Exit_Price") != "" else round(float(t_df.iloc[-1]["Close"]), 2),
            "RVOL": ent_rvol,
            "ATR5": round(float(atr5_all.get(ent_ts, 0.0) or 0.0), 2),
            "ADX": round(float(adx_all.get(ent_ts, 0.0) or 0.0), 1),
            "Risk_Pts": risk_pts,
            "Max_Move_Pts": sim.get("Max_Move_Pts", 0.0),
            "Peak_TP": sim.get("Peak_TP") or "—",
            "PnL_Pts": round(pnl_pts, 2),
            "Est_Cost_Pts": est_cost,
            "Net_PnL_Pts": net_pnl_pts,
            "R_Multiple": r_mult,
            "Status": sim.get("Entry_Status") or "",
            "Exit_Reason": sim.get("Exit_Reason") or "",
            "Breakeven": sim.get("Breakeven_SL") or "No",
            "TSL_Active": sim.get("TSL_Active") or "No",
        })

    results.sort(key=lambda x: (x["Entry_Time"], x["Symbol"]))
    return results, stats


def run_apex_pulse_backtest_date(target_date_iso, token, cfg, prev_portal, send_public=False):
    """Fetches real 5M historical data for target_date_iso, runs Apex Pulse backtest, sends Telegram report + CSV."""
    t0 = time.time()
    try:
        tgt_dt = datetime.strptime(str(target_date_iso).strip(), "%Y-%m-%d").replace(tzinfo=IST)
    except Exception:
        err_msg = f"❌ Invalid backtest date `{target_date_iso}`. Use `YYYY-MM-DD` (e.g. `2026-12-30`)."
        print(err_msg)
        send_admin_telegram(err_msg)
        return []

    tgt_date = tgt_dt.date()
    from_iso = (tgt_dt - timedelta(days=7)).strftime("%Y-%m-%d")
    to_iso = tgt_dt.strftime("%Y-%m-%d")
    date_lbl = tgt_dt.strftime("%d-%b-%Y (%a)")
    pref = cfg.get("data_source_pref", "AUTO")
    print(f"[ApexBacktest] Running real 5M backtest for {to_iso} ({len(APEX_UNIQUE_STOCKS)} unique heavyweight stocks)...")

    # Resolve instrument keys from prev_portal / instruments cache (fast!)
    ikey_map = dict(prev_portal.get("instrument_keys") or {})
    missing_keys = [s for s in APEX_UNIQUE_STOCKS if not ikey_map.get(s)]
    if missing_keys and token:
        nse_eq, *_ = load_upstox_instruments(token, None, force_refresh=False)
        ikey_map.update(nse_eq)

    avg_vol_cache = safe_load_json(AVG_VOL_FILE, {})
    avg_vol_20d = dict(avg_vol_cache.get("vols") or {}) if isinstance(avg_vol_cache, dict) else {}

    eq_df_map = {}
    up_hits, yf_hits, fail_cnt = 0, 0, 0

    def _fetch_hist_one(sym):
        ik = ikey_map.get(sym, "")
        df = pd.DataFrame()
        src = None
        if pref != "YAHOO" and token and ik:
            df = fetch_candles_upstox_range(ik, token, to_iso, from_iso, interval="5m")
            if not df.empty:
                src = "UPSTOX"
        if df.empty and pref != "UPSTOX":
            days_ago = (now_ist().date() - tgt_date).days
            if 0 <= days_ago <= 55:
                rng_str = "5d" if days_ago <= 3 else ("1mo" if days_ago <= 25 else "60d")
                df = fetch_candles_yahoo(f"{sym}.NS", interval="5m", range_str=rng_str)
                if not df.empty:
                    src = "YAHOO"
        return sym, df, src

    with ThreadPoolExecutor(max_workers=5) as ex:
        for fut in as_completed([ex.submit(_fetch_hist_one, s) for s in APEX_UNIQUE_STOCKS]):
            try:
                sym, df, src = fut.result()
                if not df.empty:
                    eq_df_map[sym] = df
                    if src == "UPSTOX":
                        up_hits += 1
                    elif src == "YAHOO":
                        yf_hits += 1
                else:
                    fail_cnt += 1
            except Exception:
                fail_cnt += 1

    results, st = evaluate_apex_pulse_on_date(eq_df_map, tgt_date, avg_vol_20d, cfg)
    dur = round(time.time() - t0, 1)

    ap_scfg = (cfg.get("strategies") or {}).get("apex_pulse") or DEFAULT_STRATEGIES["apex_pulse"]
    ap_cut = norm_hhmm(ap_scfg.get("cutoff_ist") or cfg.get("apex_cutoff_ist"), "12:00")
    ap_sq  = norm_hhmm(cfg.get("apex_squareoff_ist"), "15:15")
    atr_m  = float(ap_scfg.get("atr_mult", cfg.get("apex_atr_mult", 1.2)) or 1.2)
    min_pc  = float(ap_scfg.get("min_candle_pct", cfg.get("apex_min_candle_pct", 0.15)) or 0.15)
    max_pc  = float(ap_scfg.get("max_candle_pct", cfg.get("apex_max_candle_pct", 1.5)) or 1.5)
    min_rv  = cfg.get("apex_min_rvol", cfg.get("min_rvol", 1.5))
    min_adx = cfg.get("apex_min_adx", cfg.get("min_adx", 20.0))
    use_ret5_bt = bool(ap_scfg.get("retest_5ema_entry", True))
    ret_bars_bt = max(2, int(ap_scfg.get("retest_bars", 8) or 8))
    ent_mode_lbl = f"5 EMA Retest (≤{ret_bars_bt}b)" if use_ret5_bt else "Breakout Close"
    ret_skip_part = f" | Retest Skipped: `{st.get('retest_skipped', 0)}`" if use_ret5_bt else ""

    tot = len(results)
    wins = sum(1 for r in results if r["PnL_Pts"] > 0)
    losses = sum(1 for r in results if r["PnL_Pts"] < 0)
    bes = sum(1 for r in results if r["PnL_Pts"] == 0)
    decided = wins + losses
    wr = round((wins / decided) * 100.0, 1) if decided > 0 else 0.0
    gross_p = round(sum(r["PnL_Pts"] for r in results if r["PnL_Pts"] > 0), 2)
    gross_l = round(sum(abs(r["PnL_Pts"]) for r in results if r["PnL_Pts"] < 0), 2)
    gross_net_pts = round(sum(r["PnL_Pts"] for r in results), 2)
    tot_cost_pts = round(sum(float(r.get("Est_Cost_Pts") or 0) for r in results), 2)
    net_pts = round(sum(float(r.get("Net_PnL_Pts", r["PnL_Pts"])) for r in results), 2)
    net_r = round(sum(r["R_Multiple"] for r in results), 2)
    tot_peak = round(sum(float(r["Max_Move_Pts"] or 0) for r in results), 2)
    tp1_plus = sum(1 for r in results if str(r["Peak_TP"]).startswith("TP"))

    header = (
        f"📊 *Apex Pulse — Real 5M Backtest Report*\n"
        f"📅 Date: `{date_lbl}` | Runtime: `{dur}s`\n"
        f"⚙️ Rules: 22 Idx × Top 5 (`{len(APEX_UNIQUE_STOCKS)}` Unique) | Entry: `{ent_mode_lbl}` | Red `{min_pc}%–{max_pc}%` | ADX `≥{min_adx}` | RVOL `≥{min_rv}x` | Cut `{ap_cut}` | SqOff `{ap_sq}` | `ATR(5)×{atr_m}`\n"
        f"📡 Data: `{st['has_day']}/{len(APEX_UNIQUE_STOCKS)}` stocks (`Upstox:{up_hits} Yahoo:{yf_hits}`){ret_skip_part}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"• Total Signals: *{tot}* (BUY: *{sum(1 for r in results if r['Side']=='BUY')}* | SELL: *{sum(1 for r in results if r['Side']=='SELL')}*)\n"
        f"• Profit: *{wins}* | Loss: *{losses}* | BE: *{bes}* | Win Rate: *{wr}%*\n"
        f"• Reached TP1 (1:2)+: *{tp1_plus}* | Total Peak Move: `+{tot_peak:.2f} pts`\n"
        f"• Gross Profit: `+{gross_p:.2f} pts` | Gross Loss: `-{gross_l:.2f} pts`\n"
        f"• *Gross P&L:* `{gross_net_pts:+.2f} pts` | Est. Cost/Slippage: `-{tot_cost_pts:.2f} pts`\n"
        f"• *Net P&L (After Cost):* `{net_pts:+.2f} pts` (`{net_r:+.2f}R`)"
    )

    if st["has_day"] == 0:
        report_txt = header + f"\n\n⚠️ *No 5-minute market data found for `{to_iso}`* (Weekend / Market Holiday / Token expired)."
    elif not results:
        report_txt = header + f"\n\nℹ️ *0 signals qualified* on `{to_iso}` after Red-Candle range (`{min_pc}%–{max_pc}%`), Volume, RVOL (`≥{min_rv}x`) & `{ap_cut}` cutoff filters."
    else:
        lines = [header, "\n📋 *Signal-Wise Breakdown:*"]
        for i, r in enumerate(results, 1):
            emo = "🟢" if r["Side"] == "BUY" else "🔴"
            res_ico = "✅" if r["PnL_Pts"] > 0 else ("🛑" if r["PnL_Pts"] < 0 else "⚪")
            pk_tag = f" ({r['Peak_TP']})" if r["Peak_TP"] != "—" else ""
            bo_tm = r.get("Breakout_Time") or r["Entry_Time"]
            ent_pfx = "5EMA Ent" if r.get("Entry_Mode") == "5EMA_RETEST" else "Ent"
            lines.append(
                f"{i}. {emo} *{esc_md(r['Symbol'])}* — *{r['Side']}* `[{esc_md(r['Indices'])}]`\n"
                f"   Red `{r['Ref_Red_Time']}` (`{r['Ref_Red_Low']}-{r['Ref_Red_High']}`) | BO `{bo_tm}` → {ent_pfx} `{r['Entry_Time']}` → Exit `{r['Exit_Time']}` (`{r['Hold']}`)\n"
                f"   Entry: `{r['Entry_Price']}` | SL→TSL: `{r['Initial_SL']}→{r['Final_SL']}` | TP1: `{r['TP1_1to2']}` | RV: `{r['RVOL']}x`\n"
                f"   Peak: `+{r['Max_Move_Pts']} pts`{pk_tag} | {res_ico} *{esc_md(r['Exit_Reason'])}:* `{r['PnL_Pts']:+.2f} pts` (`{r['R_Multiple']:+.2f}R`)"
            )
        report_txt = "\n".join(lines)

    print(report_txt)

    # Always send to Private Admin Telegram; optionally to Public TG if explicitly requested
    sent_ok = False
    if ADMIN_TG_CHAT:
        sent_ok = send_admin_telegram(report_txt)
    if send_public and TG_CHAT and TG_CHAT != ADMIN_TG_CHAT:
        send_telegram(report_txt, button_url=f"{PORTAL_URL}/?tab=apex", button_text="🔥 Open Apex Pulse")

    # Also build & send detailed CSV attachment to Private Admin Telegram
    if results:
        csv_buf = io.StringIO()
        cols = list(results[0].keys())
        w = csv.DictWriter(csv_buf, fieldnames=cols)
        w.writeheader()
        w.writerows(results)
        csv_bytes = csv_buf.getvalue().encode("utf-8")
        fname = f"ApexPulse_Backtest_{to_iso}.csv"
        if ADMIN_TG_CHAT:
            send_admin_document(csv_bytes, fname, caption=f"📄 Apex Pulse 5M Backtest CSV — {date_lbl} ({tot} signals | Net {net_pts:+.2f} pts / {net_r:+.2f}R)", mime="text/csv")

    print(f"[ApexBacktest] Done {to_iso} in {dur}s | Signals={tot} | WR={wr}% | Net={net_pts:+.2f} pts ({net_r:+.2f}R) | TG_Sent={sent_ok}")
    return results


def generate_major_index_oi_signals(oc_bias, now_dt, prev_portal, cfg, extra_metrics=None, rvol_lookup=None, extra_dfs=None, vix_regime=None):
    """
    Generates & tracks live timestamped signals strictly for the 5 Major Indices
    (NIFTY 50, BANK NIFTY, FIN NIFTY, MIDCAP NIFTY, SENSEX) and their liquid CE/PE strikes
    based on:
      1. OI Unwinding (CALL_UNWINDING / PUT_UNWINDING)
      2. OI Writing (Dominant fresh PE writing / CE writing)
      3. Hitting Level (Spot hitting/crossing Resistance, Support, or ATM Straddle band)
    """
    today_disp = now_dt.strftime("%d-%b-%Y")
    now_hhmm = now_dt.strftime("%H:%M")
    sq_hhmm = norm_hhmm(cfg.get("nse_square_off"), "15:15")
    nse_cut = norm_hhmm(cfg.get("nse_no_new_entry"), "14:45")
    tp1_rr = float(cfg.get("nse_tp1_rr", 2.0) or 2.0)
    min_adx_req = float(cfg.get("min_adx", 20.0) if cfg.get("min_adx") is not None else 20.0)
    min_rv_req  = float(cfg.get("min_rvol", 1.5) if cfg.get("min_rvol") is not None else 1.5)
    extra_metrics = extra_metrics or {}
    extra_dfs = extra_dfs or {}
    vr_oi = vix_regime if isinstance(vix_regime, dict) else classify_vix_regime(15.0, 0.0, cfg, source="DEFAULT")
    block_opt_buy_oi = bool(vr_oi.get("block_nse_opt_buy", False))
    req_lvl_conf = bool(cfg.get("oi_level_rejection_confirm", True))
    body_min_oi = float(cfg.get("breakout_body_ratio_min", 0.55) or 0.55)

    # Preserve today's already-fired OI signals (timestamps permanently locked!)
    existing = {}
    for ps in (prev_portal.get("oi_signals") or []):
        if isinstance(ps, dict) and ps.get("Signal_ID") and str(ps.get("Date_IST") or "") == today_disp:
            existing[ps["Signal_ID"]] = dict(ps)

    def _find_best_strike(strikes, spot, side_opt, want_atm=True):
        cands = []
        for st in (strikes or []):
            ltp = float(st.get("ce_ltp" if side_opt == "CE" else "pe_ltp") or 0.0)
            if ltp <= 2.0:
                continue
            d_spot = abs(float(st.get("strike") or 0.0) - spot)
            delta = abs(float(st.get("ce_delta" if side_opt == "CE" else "pe_delta") or 0.0))
            cands.append((d_spot, abs(delta - 0.50), st, ltp))
        if not cands:
            return None, 0.0
        cands.sort(key=lambda x: (x[0], x[1]) if want_atm else (x[1], x[0]))
        return cands[0][2], round(cands[0][3], 2)

    def _register_or_update(sid, payload_sig, cur_ltp):
        if sid in existing:
            s = existing[sid]
            s["LTP"] = round(cur_ltp, 2) if cur_ltp > 0 else s.get("LTP", 0)
            if str(s.get("Trade_Open") or "Yes").lower() != "no" and cur_ltp > 0:
                ep = float(s.get("Entry_Price_5EMA") or s.get("Signal_Price") or 0.0)
                sl = float(s.get("SL") or 0.0)
                is_b = str(s.get("Side") or "BUY").upper() == "BUY"
                rk = abs(ep - float(s.get("Initial_SL") or sl or ep))
                fav = max(0.0, (cur_ltp - ep) if is_b else (ep - cur_ltp))
                if fav > float(s.get("Max_Move_Pts") or 0.0):
                    s["Max_Move_Pts"] = round(fav, 2)
                    s["EOD_Max_Move_Pts"] = round(fav, 2)
                if now_hhmm >= sq_hhmm:
                    s["Trade_Open"] = "No"
                    s["Entry_Status"] = "EOD CLOSED"
                    s["Exit_Reason"] = "EOD Square-Off"
                    s["Exit_Time_IST"] = fmt_ist_short(now_dt)
                    s["EOD_PnL_Pts"] = round((cur_ltp - ep) if is_b else (ep - cur_ltp), 2)
                elif (is_b and cur_ltp <= sl) or ((not is_b) and cur_ltp >= sl):
                    s["Trade_Open"] = "No"
                    s["Entry_Status"] = "SL HIT"
                    s["Exit_Reason"] = "SL Hit"
                    s["Exit_Time_IST"] = fmt_ist_short(now_dt)
                    s["EOD_PnL_Pts"] = round((sl - ep) if is_b else (ep - sl), 2)
                else:
                    if rk > 0 and fav >= tp1_rr * rk:
                        k_tp = int(math.floor((fav - tp1_rr * rk) / rk)) + 1
                        s["Entry_Status"] = f"TP {min(k_tp, 5)}"
                        s["Peak_TP"] = f"TP{min(k_tp, 5)}"
                        if str(s.get("Breakeven_SL") or "No") != "Yes":
                            s["Breakeven_SL"] = "Yes"
                            s["SL"] = round(ep, 2)
                    elif rk > 0 and fav >= rk and str(s.get("Breakeven_SL") or "No") != "Yes":
                        s["Breakeven_SL"] = "Yes"
                        s["SL"] = round(ep, 2)
                    s["EOD_PnL_Pts"] = round((cur_ltp - ep) if is_b else (ep - cur_ltp), 2)
                ent_dt = _parse_ist_dt_any(s.get("Entry_Time_IST"))
                if ent_dt is not None:
                    hm = max(0, int(round((now_dt - ent_dt).total_seconds() / 60.0)))
                    s["Hold_Minutes"] = hm
                    s["Hold_Duration"] = _fmt_hold_dur(hm)
            return
        if now_hhmm <= nse_cut:
            # Enforce default ADX >= 20 & RVOL >= 1.5 strictly on NEW OI signals (locked signals never drop!)
            _adx_v = payload_sig.get("ADX")
            _rv_v  = payload_sig.get("R_Factor")
            if min_adx_req > 0 and _adx_v not in (None, ""):
                if float(_adx_v) < min_adx_req:
                    return
            if min_rv_req > 0 and _rv_v not in (None, ""):
                if float(_rv_v) < min_rv_req:
                    return
            existing[sid] = payload_sig

    # First refresh live LTP on all previously emitted today's OI signals
    for sid, s in list(existing.items()):
        und = str(s.get("Underlying") or s.get("Sector") or "")
        oc = oc_bias.get(und)
        if not isinstance(oc, dict):
            continue
        cur_p = 0.0
        if str(s.get("Type") or "").upper() == "INDEX":
            cur_p = float(oc.get("spot") or 0.0)
        else:
            st_num = s.get("Strike")
            opt_t = str(s.get("Option_Side") or "").upper()
            for row in (oc.get("strikes") or []):
                if st_num is not None and float(row.get("strike") or -1) == float(st_num):
                    cur_p = float(row.get("ce_ltp" if opt_t == "CE" else "pe_ltp") or 0.0)
                    break
        if cur_p > 0:
            _register_or_update(sid, s, cur_p)

    # Now evaluate fresh OI Unwinding, OI Writing, and Hitting Level triggers on the 5 Major Indices
    for disp in MAJOR_5_INDICES:
        oc = oc_bias.get(disp)
        if not isinstance(oc, dict):
            continue
        spot = float(oc.get("spot") or 0.0)
        if spot <= 0:
            continue
        strikes = oc.get("strikes") or []
        exp = str(oc.get("expiry") or "")
        pcr = float(oc.get("total_pcr") or oc.get("pcr") or 1.0)
        ce_chg = float(oc.get("ce_oi_chg_total") or 0.0)
        pe_chg = float(oc.get("pe_oi_chg_total") or 0.0)
        trap = str(oc.get("trap_alert") or "").upper()
        trap_note = str(oc.get("trap_note") or "")
        res_k = float(oc.get("resistance_strike") or 0.0)
        sup_k = float(oc.get("support_strike") or 0.0)
        atm_ce_st, atm_ce_ltp = _find_best_strike(strikes, spot, "CE", True)
        atm_pe_st, atm_pe_ltp = _find_best_strike(strikes, spot, "PE", True)
        base_lbl = disp.replace(" 50", "")

        triggers = []
        # 1. OI Unwinding
        if trap == "CALL_UNWINDING":
            triggers.append(("OI_UNWINDING", "OI Unwinding", "BUY", f"Call Unwinding ({trap_note or 'Short Squeeze'}) • PCR {pcr:.2f}", 88, "A+"))
        elif trap == "PUT_UNWINDING":
            triggers.append(("OI_UNWINDING", "OI Unwinding", "SELL", f"Put Unwinding ({trap_note or 'Breakdown'}) • PCR {pcr:.2f}", 88, "A+"))

        # 2. OI Writing
        if pe_chg > 0 and (ce_chg <= 0 or pe_chg >= ce_chg * 1.5) and pcr >= 1.10:
            triggers.append(("OI_WRITING", "OI Writing", "BUY", f"Heavy PE Writing • PCR {pcr:.2f}", 80, "A"))
        elif ce_chg > 0 and (pe_chg <= 0 or ce_chg >= pe_chg * 1.5) and pcr <= 0.85:
            triggers.append(("OI_WRITING", "OI Writing", "SELL", f"Heavy CE Writing • PCR {pcr:.2f}", 80, "A"))

        # 3. Hitting Level — requires real closed 5M price rejection wick or breakout close confirmation!
        if req_lvl_conf:
            idx_df_5m = extra_dfs.get(disp)
            if idx_df_5m is not None and not idx_df_5m.empty:
                _dfc = idx_df_5m[idx_df_5m.index + timedelta(minutes=5) <= (now_dt + timedelta(seconds=2))] if (idx_df_5m.index[-1].date() == now_dt.date()) else idx_df_5m
                if not _dfc.empty:
                    _lb = _dfc.iloc[-1]
                    _o, _h, _l, _c = float(_lb["Open"]), float(_lb["High"]), float(_lb["Low"]), float(_lb["Close"])
                    _rng = max(1e-6, _h - _l)
                    _br = calc_body_range_ratio(_o, _h, _l, _c)
                    _up_wick = (_h - max(_o, _c)) / _rng
                    _dn_wick = (min(_o, _c) - _l) / _rng
                    if res_k > 0 and _h >= res_k * 0.9988 and _c < res_k and (_up_wick >= 0.35 or _c < _o) and pcr <= 1.05:
                        triggers.append(("HITTING_LEVEL", "Hitting Level", "SELL", f"Res {int(res_k)} 5M Rejection (Wick {int(_up_wick*100)}%) • PCR {pcr:.2f}", 82, "A+"))
                    elif res_k > 0 and _c > res_k and _c > _o and _br >= body_min_oi and pcr >= 1.05:
                        triggers.append(("HITTING_LEVEL", "Hitting Level", "BUY", f"Res {int(res_k)} 5M Breakout Close • PCR {pcr:.2f}", 80, "A"))
                    elif sup_k > 0 and _l <= sup_k * 1.0012 and _c > sup_k and (_dn_wick >= 0.35 or _c > _o) and pcr >= 0.95:
                        triggers.append(("HITTING_LEVEL", "Hitting Level", "BUY", f"Sup {int(sup_k)} 5M Rejection (Wick {int(_dn_wick*100)}%) • PCR {pcr:.2f}", 82, "A+"))
                    elif sup_k > 0 and _c < sup_k and _c < _o and _br >= body_min_oi and pcr <= 0.95:
                        triggers.append(("HITTING_LEVEL", "Hitting Level", "SELL", f"Sup {int(sup_k)} 5M Breakdown Close • PCR {pcr:.2f}", 80, "A"))
        else:
            if res_k > 0 and abs(spot - res_k) / spot <= 0.0018:
                side_lv = "BUY" if pcr >= 1.0 else "SELL"
                triggers.append(("HITTING_LEVEL", "Hitting Level", side_lv, f"Spot hitting Res {int(res_k)} • PCR {pcr:.2f}", 76, "A"))
            elif sup_k > 0 and abs(spot - sup_k) / spot <= 0.0018:
                side_lv = "SELL" if pcr < 1.0 else "BUY"
                triggers.append(("HITTING_LEVEL", "Hitting Level", side_lv, f"Spot hitting Sup {int(sup_k)} • PCR {pcr:.2f}", 76, "A"))

        ts_str = fmt_ist_short(now_dt)
        created_ms = int(now_dt.timestamp() * 1000)
        idx_adx_v = (extra_metrics.get(disp) or {}).get("adx")
        idx_rvol_v = calc_index_proxy_rvol(disp, extra_metrics, rvol_lookup)

        for trig_key, trig_lbl, bias_side, note_txt, sc_val, gr_val in triggers:
            is_bull = (bias_side == "BUY")
            # A) Major Index signal
            idx_rk = round(max(spot * 0.0022, 15.0), 2)
            idx_sl = round(spot - idx_rk, 2) if is_bull else round(spot + idx_rk, 2)
            idx_tp1 = round(spot + tp1_rr * idx_rk, 2) if is_bull else round(spot - tp1_rr * idx_rk, 2)
            idx_tp2 = round(spot + (tp1_rr + 1.0) * idx_rk, 2) if is_bull else round(spot - (tp1_rr + 1.0) * idx_rk, 2)
            idx_tp3 = round(spot + (tp1_rr + 2.0) * idx_rk, 2) if is_bull else round(spot - (tp1_rr + 2.0) * idx_rk, 2)
            sid_idx = f"OI|{now_dt.strftime('%Y%m%d')}|{disp}|{trig_key}|{bias_side}"
            _register_or_update(sid_idx, {
                "Signal_ID": sid_idx, "Strategy_Key": f"oi_{trig_key.lower()}", "Strategy": f"{trig_lbl}", "Source": trig_lbl,
                "OI_Trigger": trig_key, "Symbol": disp, "Underlying": disp, "Expiry": exp,
                "Type": "INDEX", "Option_Category": "NSE", "Sector": "Major Index", "Side": bias_side,
                "Option_Leg_Type": "Index Bias", "Timeframe": "5M", "LTP": round(spot, 2),
                "Signal_Price": round(spot, 2), "Entry_Price_5EMA": round(spot, 2),
                "Entry_Time_IST": ts_str, "First_Seen_IST": ts_str, "Signal_Time_IST": ts_str, "Timestamp_IST": ts_str,
                "Entry_Status": "ENTERED", "SL": idx_sl, "Initial_SL": idx_sl, "TP1": idx_tp1, "TP2": idx_tp2, "TP3": idx_tp3,
                "Peak_TP": "", "Breakeven_SL": "No", "TSL_Active": "No", "Trade_Open": "Yes",
                "Max_Move_Pts": 0.0, "EOD_Max_Move_Pts": 0.0, "EOD_PnL_Pts": 0.0,
                "Exit_Time_IST": "", "Exit_Reason": "Running Live", "Hold_Minutes": 0, "Hold_Duration": "0m",
                "R_Factor": idx_rvol_v if idx_rvol_v is not None else "", "ADX": idx_adx_v if idx_adx_v is not None else "", "Setup_Score": sc_val, "Setup_Grade": gr_val,
                "Date_IST": today_disp, "Candle_IST": fmt_candle_ist(now_dt), "Created_TS": created_ms,
                "Alert_Note": note_txt
            }, spot)

            # B & C) Options ONLY for NIFTY 50, BANK NIFTY, SENSEX (FIN NIFTY & MIDCAP NIFTY = Index BUY/SELL only)
            if disp in APEX_OPT_INDICES:
                buy_opt_side = "CE" if is_bull else "PE"
                buy_st, buy_ltp = (atm_ce_st, atm_ce_ltp) if buy_opt_side == "CE" else (atm_pe_st, atm_pe_ltp)
                if buy_st and buy_ltp > 2.0 and not block_opt_buy_oi:
                    b_sym = f"{base_lbl} {buy_st['strike']} {buy_opt_side}"
                    b_rk = round(max(buy_ltp * 0.15, 5.0), 2)
                    b_sl = round(max(0.5, buy_ltp - b_rk), 2)
                    sid_ob = f"APX_OI|{now_dt.strftime('%Y%m%d')}|{b_sym}|{trig_key}|BUY"
                    _register_or_update(sid_ob, {
                        "Signal_ID": sid_ob, "Strategy_Key": "apex_pulse", "Strategy": "Apex Pulse (Call BUY)" if is_bull else "Apex Pulse (Put BUY)", "Source": "Apex Pulse",
                        "OI_Trigger": trig_key, "Symbol": b_sym, "Underlying": disp, "Strike": buy_st["strike"], "Option_Side": buy_opt_side,
                        "Expiry": exp, "Type": "OPTION", "Option_Category": "NSE", "Sector": disp, "Side": "BUY",
                        "Option_Leg_Type": "Long Premium", "Timeframe": "5M", "LTP": buy_ltp,
                        "Signal_Price": buy_ltp, "Entry_Price_5EMA": buy_ltp,
                        "Entry_Time_IST": ts_str, "First_Seen_IST": ts_str, "Signal_Time_IST": ts_str, "Timestamp_IST": ts_str,
                        "Entry_Status": "ENTERED", "SL": b_sl, "Initial_SL": b_sl,
                        "TP1": round(buy_ltp + tp1_rr * b_rk, 2), "TP2": round(buy_ltp + (tp1_rr + 1.0) * b_rk, 2), "TP3": round(buy_ltp + (tp1_rr + 2.0) * b_rk, 2),
                        "Peak_TP": "", "Breakeven_SL": "No", "TSL_Active": "No", "Trade_Open": "Yes",
                        "Max_Move_Pts": 0.0, "EOD_Max_Move_Pts": 0.0, "EOD_PnL_Pts": 0.0,
                        "Exit_Time_IST": "", "Exit_Reason": "Running Live", "Hold_Minutes": 0, "Hold_Duration": "0m",
                        "R_Factor": ((extra_metrics.get(b_sym) or {}).get("rvol") if (extra_metrics.get(b_sym) or {}).get("rvol") is not None else (idx_rvol_v if idx_rvol_v is not None else "")), "ADX": ((extra_metrics.get(b_sym) or {}).get("adx") if (extra_metrics.get(b_sym) or {}).get("adx") is not None else (idx_adx_v if idx_adx_v is not None else "")), "Setup_Score": sc_val, "Setup_Grade": gr_val,
                        "Date_IST": today_disp, "Candle_IST": fmt_candle_ist(now_dt), "Created_TS": created_ms - 1,
                        "Alert_Note": f"Apex Pulse • {'Call BUY' if is_bull else 'Put BUY'} • {note_txt}"
                    }, buy_ltp)

                sell_opt_side = "PE" if is_bull else "CE"
                sell_st, sell_ltp = (atm_pe_st, atm_pe_ltp) if sell_opt_side == "PE" else (atm_ce_st, atm_ce_ltp)
                if sell_st and sell_ltp > 2.0:
                    s_sym = f"{base_lbl} {sell_st['strike']} {sell_opt_side}"
                    s_rk = round(max(sell_ltp * 0.18, 6.0), 2)
                    s_sl = round(sell_ltp + s_rk, 2)
                    sid_os = f"APX_OI|{now_dt.strftime('%Y%m%d')}|{s_sym}|{trig_key}|SELL"
                    _register_or_update(sid_os, {
                        "Signal_ID": sid_os, "Strategy_Key": "apex_pulse", "Strategy": "Apex Pulse (Put SELL)" if is_bull else "Apex Pulse (Call SELL)", "Source": "Apex Pulse",
                        "OI_Trigger": trig_key, "Symbol": s_sym, "Underlying": disp, "Strike": sell_st["strike"], "Option_Side": sell_opt_side,
                        "Expiry": exp, "Type": "OPTION", "Option_Category": "NSE", "Sector": disp, "Side": "SELL",
                        "Option_Leg_Type": "Short / Hedge", "Timeframe": "5M", "LTP": sell_ltp,
                        "Signal_Price": sell_ltp, "Entry_Price_5EMA": sell_ltp,
                        "Entry_Time_IST": ts_str, "First_Seen_IST": ts_str, "Signal_Time_IST": ts_str, "Timestamp_IST": ts_str,
                        "Entry_Status": "ENTERED", "SL": s_sl, "Initial_SL": s_sl,
                        "TP1": round(max(0.5, sell_ltp - tp1_rr * s_rk), 2), "TP2": round(max(0.5, sell_ltp - (tp1_rr + 1.0) * s_rk), 2), "TP3": round(max(0.5, sell_ltp - (tp1_rr + 2.0) * s_rk), 2),
                        "Peak_TP": "", "Breakeven_SL": "No", "TSL_Active": "No", "Trade_Open": "Yes",
                        "Max_Move_Pts": 0.0, "EOD_Max_Move_Pts": 0.0, "EOD_PnL_Pts": 0.0,
                        "Exit_Time_IST": "", "Exit_Reason": "Running Live", "Hold_Minutes": 0, "Hold_Duration": "0m",
                        "R_Factor": ((extra_metrics.get(s_sym) or {}).get("rvol") if (extra_metrics.get(s_sym) or {}).get("rvol") is not None else (idx_rvol_v if idx_rvol_v is not None else "")), "ADX": ((extra_metrics.get(s_sym) or {}).get("adx") if (extra_metrics.get(s_sym) or {}).get("adx") is not None else (idx_adx_v if idx_adx_v is not None else "")), "Setup_Score": sc_val, "Setup_Grade": gr_val,
                        "Date_IST": today_disp, "Candle_IST": fmt_candle_ist(now_dt), "Created_TS": created_ms - 2,
                        "Alert_Note": f"Apex Pulse • {'Put SELL' if is_bull else 'Call SELL'} • {note_txt}"
                    }, sell_ltp)

    out_oi = sorted(existing.values(), key=lambda x: int(x.get("Created_TS") or 0), reverse=True)
    return out_oi


def evaluate_daily_moneyflow_pro(df_1d, min_adx=20.0, min_rvol=1.5, asset_type="STOCK", is_mcx=False, nifty_df_1d=None, nifty_regime="NEUTRAL", cfg=None, now_dt=None):
    if df_1d is None or df_1d.empty or len(df_1d) < 55:
        return None
    c_cfg = cfg or {}
    now_ref = now_dt or now_ist()
    df = df_1d.copy()
    if bool(c_cfg.get("swing_strict_eod", True)):
        close_hh = "23:30" if is_mcx else "15:45"
        if df.index[-1].date() == now_ref.date() and now_ref.strftime("%H:%M") < close_hh:
            df = df.iloc[:-1]
    if len(df) < 55:
        return None

    df["EMA5"]  = calc_ema(df["Close"], 5)
    df["EMA10"] = calc_ema(df["Close"], 10)
    df["EMA20"] = calc_ema(df["Close"], 20)
    df["EMA50"] = calc_ema(df["Close"], 50)
    df["ATR"]   = calc_atr(df, 14)
    adx_s, pdi_s, ndi_s = calc_adx_di(df, 14)
    df["ADX"]   = adx_s
    df["PDI"]   = pdi_s
    df["NDI"]   = ndi_s
    df["RSI"]   = calc_rsi(df["Close"], 14)
    df["ST"]    = calc_supertrend(df, 10, 3.0)

    cur, prev = df.iloc[-1], df.iloc[-2]
    adx_thresh = max(0.0, float(min_adx or 0.0))
    bull_now  = (cur["ST"] == 1) and (cur["Close"] > cur["EMA20"]) and (cur["Close"] > cur["EMA50"]) and (cur["EMA5"] > cur["EMA10"]) and (cur["RSI"] >= 52)
    bull_prev = (prev["ST"] == 1) and (prev["Close"] > prev["EMA20"]) and (prev["EMA5"] > prev["EMA10"])
    bear_now  = (cur["ST"] == -1) and (cur["Close"] < cur["EMA20"]) and (cur["Close"] < cur["EMA50"]) and (cur["EMA5"] < cur["EMA10"]) and (cur["RSI"] <= 48)
    bear_prev = (prev["ST"] == -1) and (prev["Close"] < prev["EMA20"]) and (prev["EMA5"] < prev["EMA10"])

    side = "BUY" if (bull_now and not bull_prev) else ("SELL" if (bear_now and not bear_prev) else None)
    if not side:
        return None

    adx_ok, adx_val, adx_slope, di_spread = check_adx_slope_di(
        df["ADX"], df["PDI"], df["NDI"], len(df) - 1, side,
        min_adx=adx_thresh, require_slope_di=bool(c_cfg.get("require_adx_slope_di", True))
    )
    if not adx_ok:
        return None

    weekly_ok = True
    if bool(c_cfg.get("swing_require_weekly_ema20", True)):
        try:
            w_cl = df["Close"].resample("W-FRI").last().dropna()
            if len(w_cl) >= 20:
                w_ema20 = float(calc_ema(w_cl, 20).iloc[-1])
                weekly_ok = (float(cur["Close"]) > w_ema20) if side == "BUY" else (float(cur["Close"]) < w_ema20)
        except Exception:
            weekly_ok = True
    if not weekly_ok:
        return None

    rs_ok = True
    rs_note = ""
    if is_mcx:
        if bool(c_cfg.get("swing_require_rs", True)) and len(df) >= 22:
            c_20 = float(df["Close"].iloc[-21])
            roc20 = ((float(cur["Close"]) - c_20) / c_20) * 100.0 if c_20 > 0 else 0.0
            if (side == "BUY" and roc20 <= 0) or (side == "SELL" and roc20 >= 0):
                rs_ok = False
            rs_note = f"ROC20 {roc20:+.1f}%"
    else:
        if bool(c_cfg.get("swing_require_nifty_regime", True)):
            if side == "BUY" and nifty_regime == "BEAR":
                return None
            if side == "SELL" and nifty_regime == "BULL":
                return None
        if bool(c_cfg.get("swing_require_rs", True)) and asset_type == "STOCK" and nifty_df_1d is not None and not nifty_df_1d.empty:
            try:
                s_ser = pd.Series(df["Close"].to_numpy(dtype=float), index=pd.Index([d.date() for d in df.index]))
                n_ser = pd.Series(nifty_df_1d["Close"].to_numpy(dtype=float), index=pd.Index([d.date() for d in nifty_df_1d.index]))
                s_ser = s_ser[~s_ser.index.duplicated(keep="last")]
                n_ser = n_ser[~n_ser.index.duplicated(keep="last")]
                aligned = pd.concat([s_ser.rename("s"), n_ser.rename("n")], axis=1).dropna()
                if len(aligned) >= 22:
                    rs_ratio = aligned["s"] / aligned["n"].replace(0, np.nan)
                    rs_sma = rs_ratio.rolling(20).mean()
                    r_now, r_avg = float(rs_ratio.iloc[-1]), float(rs_sma.iloc[-1])
                    if not (np.isnan(r_now) or np.isnan(r_avg)):
                        rs_ok = (r_now > r_avg) if side == "BUY" else (r_now < r_avg)
                        rs_diff = ((r_now / r_avg) - 1.0) * 100.0 if r_avg > 0 else 0.0
                        rs_note = f"RS {rs_diff:+.1f}%"
            except Exception:
                rs_ok = True
    if not rs_ok:
        return None

    rvol_1d = None
    if asset_type in ("STOCK", "COMMODITY"):
        prev20 = df["Volume"].iloc[-21:-1]
        avg20_v = float(prev20.mean()) if len(prev20) >= 5 else 0.0
        cur_v = float(cur["Volume"] or 0.0)
        if avg20_v > 0 and cur_v > 0:
            rvol_1d = round(min(25.0, cur_v / avg20_v), 2)
            if float(min_rvol or 0.0) > 0 and rvol_1d < float(min_rvol):
                return None

    sig_price = float(cur["Close"])
    ema5 = float(cur["EMA5"])
    atr = max(float(cur["ATR"]), sig_price * 0.005)
    if side == "BUY":
        raw_sl = float(cur["Low"])
        sl = max(raw_sl, ema5 - 1.5 * atr) if (ema5 - raw_sl) > 2.2 * atr else min(raw_sl, ema5 - 0.6 * atr)
    else:
        raw_sl = float(cur["High"])
        sl = min(raw_sl, ema5 + 1.5 * atr) if (raw_sl - ema5) > 2.2 * atr else max(raw_sl, ema5 + 0.6 * atr)

    risk = abs(ema5 - sl)
    if risk <= 0:
        return None

    body_r = calc_body_range_ratio(cur["Open"], cur["High"], cur["Low"], cur["Close"])
    score = min(98, int(
        64
        + (12 if adx_val >= 28 else (7 if adx_val >= 20 else 2))
        + 8
        + (6 if abs(float(cur["RSI"]) - 50) >= 8 else 2)
        + (4 if body_r >= 0.55 else 0)
        + (4 if adx_slope > 2.0 else 0)
    ))
    c_dt = df.index[-1]
    return {
        "Side": side, "Signal_Price": round(sig_price, 2), "Entry_Price_5EMA": round(ema5, 2),
        "SL": round(sl, 2), "Risk": risk, "ADX": adx_val, "ADX_Slope": adx_slope, "DI_Spread": di_spread,
        "Body_Ratio": round(body_r, 2), "RS_Note": rs_note, "Vol_Regime": ("MCX_SELF" if is_mcx else f"NIFTY_{nifty_regime}"),
        "R_Factor": rvol_1d if rvol_1d is not None else "", "RSI": round(float(cur["RSI"]), 1),
        "Setup_Score": score, "Setup_Grade": "A+" if score >= 82 else ("A" if score >= 70 else "B"),
        "Candle_Date": c_dt.strftime("%Y-%m-%d"), "Date_IST": c_dt.strftime("%d-%b-%Y"),
        "Candle_IST": c_dt.strftime("%d-%b 1D"), "Timestamp_IST": f"{c_dt.strftime('%d-%b')} • {now_ref.strftime('%I:%M %p')}",
        "Signal_Time_IST": f"{c_dt.strftime('%d-%b')} • {now_ref.strftime('%I:%M %p')}",
        "Latest_Close": sig_price,
    }

def _find_5m_entry_time_ist(symbol, ikey, token, pref, entry_date_iso, ep, is_buy):
    """Find the exact first 5-minute candle timestamp on entry_date_iso where 5 EMA Entry filled."""
    try:
        ed = datetime.strptime(entry_date_iso, "%Y-%m-%d").date()
        if (now_ist().date() - ed).days > 6:
            return ""
        df_5m, _ = get_candles(symbol, ikey, token, pref=pref, interval="5m", days_back=6)
        if df_5m.empty:
            return ""
        day_df = df_5m[df_5m.index.strftime("%Y-%m-%d") == entry_date_iso]
        if day_df.empty:
            return ""
        for ts5, r5 in day_df.iterrows():
            hi5, lo5 = float(r5["High"]), float(r5["Low"])
            if (lo5 <= ep <= hi5) or (is_buy and lo5 <= ep) or ((not is_buy) and hi5 >= ep):
                return ts5.strftime("%d-%b • %I:%M %p")
    except Exception:
        pass
    return ""

def update_and_scan_daily_swing(universe, token, cfg, run_new_scan=False):
    state = safe_load_json(SWING_STATE_FILE, [])
    if not isinstance(state, list):
        state = []
    today_iso = now_ist().strftime("%Y-%m-%d")
    pref = cfg.get("data_source_pref", "AUTO")
    open_syms = {(x["Symbol"], x["Side"]) for x in state if str(x.get("Trade_Open") or "").lower() != "no" and str(x.get("Entry_Status") or "").upper() not in ("SL HIT", "BE EXIT", "TSL EXIT", "EXPIRED")}
    seen_ids = {x.get("Signal_ID") for x in state if x.get("Signal_ID")}

    min_adx_1d = float(cfg.get("min_adx", 20.0) if cfg.get("min_adx") is not None else 20.0)
    min_rv_1d  = float(cfg.get("min_rvol", 1.5) if cfg.get("min_rvol") is not None else 1.5)
    now_sw = now_ist()
    if run_new_scan or not state:
        nifty_df_1d, _ = get_candles("NIFTY 50", MAJOR_INDICES["NIFTY 50"]["ikey"], token, pref=pref, interval="1d", days_back=220)
        nifty_regime = "NEUTRAL"
        if nifty_df_1d is not None and len(nifty_df_1d) >= 55:
            _nd = nifty_df_1d.copy()
            if bool(cfg.get("swing_strict_eod", True)) and _nd.index[-1].date() == now_sw.date() and now_sw.strftime("%H:%M") < "15:45":
                _nd = _nd.iloc[:-1]
            if len(_nd) >= 52:
                _e20 = float(calc_ema(_nd["Close"], 20).iloc[-1])
                _e50 = float(calc_ema(_nd["Close"], 50).iloc[-1])
                _cl = float(_nd["Close"].iloc[-1])
                nifty_regime = "BULL" if (_cl > _e50 and _e20 >= _e50) else ("BEAR" if (_cl < _e50 and _e20 <= _e50) else "NEUTRAL")
        print(f"[1D Swing] NIFTY Regime={nifty_regime} | WeeklyEMA20={cfg.get('swing_require_weekly_ema20', True)} | RS={cfg.get('swing_require_rs', True)} | StrictEOD={cfg.get('swing_strict_eod', True)}")
        def _worker(item):
            sym, ikey, atype, sec, is_mcx = item
            df_1d, _ = get_candles(sym, ikey, token, pref=pref, interval="1d", days_back=220)
            res = evaluate_daily_moneyflow_pro(
                df_1d, min_adx=min_adx_1d, min_rvol=min_rv_1d, asset_type=atype,
                is_mcx=is_mcx, nifty_df_1d=nifty_df_1d, nifty_regime=nifty_regime, cfg=cfg, now_dt=now_sw
            )
            return (sym, atype, sec, is_mcx, res) if res else None

        with ThreadPoolExecutor(max_workers=5) as ex:
            for fut in as_completed([ex.submit(_worker, it) for it in universe]):
                try:
                    got = fut.result()
                    if not got:
                        continue
                    sym, atype, sec, is_mcx, res = got
                    sig_id = f"SWING1D|{sym}|{res['Side']}|{res['Candle_Date']}"
                    if (sym, res["Side"]) in open_syms or sig_id in seen_ids:
                        continue
                    tp1_rr = float(cfg.get("mcx_tp1_rr" if is_mcx else "nse_tp1_rr", 2.0))
                    ep, risk = res["Entry_Price_5EMA"], res["Risk"]
                    is_buy = (res["Side"] == "BUY")
                    tp1 = round(ep + tp1_rr * risk if is_buy else ep - tp1_rr * risk, 2)
                    tp2 = round(ep + (tp1_rr + 1.0) * risk if is_buy else ep - (tp1_rr + 1.0) * risk, 2)
                    tp3 = round(ep + (tp1_rr + 2.0) * risk if is_buy else ep - (tp1_rr + 2.0) * risk, 2)
                    state.insert(0, {
                        "Signal_ID": sig_id,
                        "Symbol": sym, "Type": atype, "Option_Category": "MCX" if is_mcx else "NSE",
                        "Sector": sec, "Side": res["Side"], "Timeframe": "1D",
                        "Strategy": "MoneyFlow Pro 1D", "Source": "MoneyFlow Pro 1D",
                        "LTP": res["Latest_Close"], "Signal_Price": res["Signal_Price"],
                        "Entry_Price_5EMA": ep, "Entry_Status": "WAIT 5 EMA", "Entry_Time_IST": "",
                        "SL": res["SL"], "Initial_SL": res["SL"], "TP1": tp1, "TP2": tp2, "TP3": tp3, "Peak_TP": "",
                        "Breakeven_SL": "No", "TSL_Active": "No", "Trade_Open": "Yes",
                        "Max_Move_Pts": 0.0, "EOD_Max_Move_Pts": 0.0, "EOD_PnL_Pts": "", "Exit_Time_IST": "",
                        "Exit_Reason": "Waiting Entry", "Hold_Minutes": "", "Hold_Duration": "", "TP_Hits_Pts": "",
                        "Live_PnL_Pts": 0.0, "Live_PnL_Pct": 0.0,
                        "ADX": res["ADX"], "ADX_Slope": res.get("ADX_Slope", 0.0), "DI_Spread": res.get("DI_Spread", 0.0),
                        "Body_Ratio": res.get("Body_Ratio", ""), "Vol_Regime": res.get("Vol_Regime", ""),
                        "R_Factor": res.get("R_Factor", ""), "Setup_Score": res["Setup_Score"], "Setup_Grade": res["Setup_Grade"],
                        "Candle_Date": res["Candle_Date"], "Date_IST": res["Date_IST"], "Days_Waiting": 0,
                        "Candle_IST": res["Candle_IST"], "Timestamp_IST": res["Timestamp_IST"],
                        "Signal_Time_IST": res.get("Signal_Time_IST", res["Timestamp_IST"]),
                        "Entry_Date": "", "Entry_5m_Locked": False,
                        "Closed_Date": "", "Alert_Note": f"1D MoneyFlow Pro (RSI {res['RSI']}{(' • ' + res['RS_Note']) if res.get('RS_Note') else ''} • W-EMA20)"
                    })
                    open_syms.add((sym, res["Side"]))
                    seen_ids.add(sig_id)
                except Exception:
                    pass

    ikey_lookup = {it[0]: it[1] for it in universe}
    kept, active_to_refresh = [], []
    for tr in state:
        st_prev = str(tr.get("Entry_Status", "WAIT 5 EMA")).upper()
        tr.setdefault("Initial_SL", tr.get("SL"))
        if not tr.get("Date_IST") and tr.get("Candle_Date"):
            try:
                tr["Date_IST"] = datetime.strptime(tr["Candle_Date"], "%Y-%m-%d").strftime("%d-%b-%Y")
            except Exception:
                pass
        if str(tr.get("Trade_Open") or "").lower() == "no" or st_prev in ("SL HIT", "BE EXIT", "TSL EXIT", "EXPIRED"):
            cd = tr.get("Closed_Date") or today_iso
            try:
                if (datetime.strptime(today_iso, "%Y-%m-%d") - datetime.strptime(cd, "%Y-%m-%d")).days <= 3:
                    kept.append(tr)
            except Exception:
                kept.append(tr)
        else:
            active_to_refresh.append(tr)

    def _refresh_one(tr):
        df_1d, _ = get_candles(tr["Symbol"], ikey_lookup.get(tr["Symbol"], ""), token, pref=pref, interval="1d", days_back=60)
        if df_1d.empty:
            return tr
        df_1d = df_1d.copy()
        df_1d["EMA10"] = calc_ema(df_1d["Close"], 10)
        tr["LTP"] = round(float(df_1d.iloc[-1]["Close"]), 2)
        sig_dt = tr.get("Candle_Date", today_iso)
        bars_after = df_1d[df_1d.index.strftime("%Y-%m-%d") > sig_dt]
        is_buy = (tr["Side"] == "BUY")
        ep = float(tr["Entry_Price_5EMA"])
        init_sl = float(tr.get("Initial_SL") or tr["SL"])
        risk = abs(ep - init_sl)
        is_mcx_tr = _is_mcx_row(tr)
        tp1_rr_tr = (abs(float(tr.get("TP1") or 0) - ep) / risk) if (risk > 0 and float(tr.get("TP1") or 0) > 0) else float(cfg.get("mcx_tp1_rr" if is_mcx_tr else "nse_tp1_rr", 2.0))
        be_rr_tr = float(cfg.get("mcx_early_be_rr" if is_mcx_tr else "nse_early_be_rr", 1.0))
        tp1 = float(tr.get("TP1") or (ep + tp1_rr_tr * risk if is_buy else ep - tp1_rr_tr * risk))
        tp2 = float(tr.get("TP2") or (ep + (tp1_rr_tr + 1.0) * risk if is_buy else ep - (tp1_rr_tr + 1.0) * risk))
        tp3 = round(ep + (tp1_rr_tr + 2.0) * risk if is_buy else ep - (tp1_rr_tr + 2.0) * risk, 2) if risk > 0 else float(tr.get("TP3") or 0)
        be_trigger = (ep + be_rr_tr * risk) if is_buy else (ep - be_rr_tr * risk)
        tr["TP3"] = tp3

        if not bars_after.empty and risk > 0:
            cur_st, active_sl, be_flag, tsl_flag = "WAIT 5 EMA", init_sl, False, False
            trade_closed = False
            highest_tp_num = 0
            tp_hits_swg = []
            swg_exit_reason = ""
            max_mv, eod_max_mv, wait_days, last_pnl = 0.0, 0.0, 0, 0.0
            entry_dt_lbl, entry_date_iso, closed_dt, exit_lbl = tr.get("Entry_Time_IST", ""), tr.get("Entry_Date", ""), "", ""
            entry_5m_locked = bool(tr.get("Entry_5m_Locked", False))
            prev_e10 = None

            for bar_ts, bar in bars_after.iterrows():
                hi, lo, cl, e10 = float(bar["High"]), float(bar["Low"]), float(bar["Close"]), float(bar["EMA10"])
                b_iso = bar_ts.strftime("%Y-%m-%d")
                if cur_st == "WAIT 5 EMA":
                    wait_days += 1
                    filled = (lo <= ep <= hi) or (is_buy and lo <= ep) or ((not is_buy) and hi >= ep)
                    if filled:
                        cur_st = "ENTERED"
                        entry_date_iso = b_iso
                        needs_exact = (not entry_dt_lbl) or (not entry_5m_locked and ("1D" in str(entry_dt_lbl) or "•" not in str(entry_dt_lbl)))
                        if needs_exact:
                            exact_5m = _find_5m_entry_time_ist(tr["Symbol"], ikey_lookup.get(tr["Symbol"], ""), token, pref, b_iso, ep, is_buy)
                            if exact_5m:
                                entry_dt_lbl = exact_5m
                                entry_5m_locked = True
                            elif not entry_dt_lbl:
                                entry_dt_lbl = bar_ts.strftime("%d-%b (1D)")
                        fav0 = max(0.0, (hi - ep) if is_buy else (ep - lo))
                        max_mv = max(max_mv, fav0)
                        eod_max_mv = max(eod_max_mv, fav0)
                        last_pnl = (cl - ep) if is_buy else (ep - cl)
                        if (is_buy and cl <= active_sl) or ((not is_buy) and cl >= active_sl):
                            cur_st = "SL HIT"
                            swg_exit_reason = "SL Loss Booked"
                            closed_dt = b_iso
                            exit_lbl = bar_ts.strftime("%d-%b (1D)")
                            trade_closed = True
                            last_pnl = -risk
                        prev_e10 = e10
                        continue
                    elif wait_days >= 3:
                        cur_st = "EXPIRED"
                        swg_exit_reason = "Expired (No Fill)"
                        closed_dt = b_iso
                        exit_lbl = bar_ts.strftime("%d-%b (1D)")
                        trade_closed = True
                        break
                    prev_e10 = e10
                    continue

                fav = (hi - ep) if is_buy else (ep - lo)
                if fav > eod_max_mv:
                    eod_max_mv = fav

                if not trade_closed:
                    if fav > max_mv:
                        max_mv = fav
                    # Step A: Check previous day's SL / Trailing SL (zero look-ahead)
                    if (is_buy and lo <= active_sl) or ((not is_buy) and hi >= active_sl):
                        trade_closed = True
                        closed_dt = b_iso
                        exit_lbl = bar_ts.strftime("%d-%b (1D)")
                        if be_flag:
                            last_pnl = (active_sl - ep) if is_buy else (ep - active_sl)
                            if highest_tp_num >= 1:
                                cur_st = f"TP {highest_tp_num} HIT"
                                swg_exit_reason = f"TP {highest_tp_num} • TSL Profit Booked" if last_pnl > 0 else f"TP {highest_tp_num} • BE Exit"
                            elif last_pnl > 0:
                                cur_st = "TSL EXIT"
                                swg_exit_reason = "TSL Profit Booked"
                            else:
                                cur_st = "BE EXIT"
                                swg_exit_reason = "BE Exit (0 pts)"
                        else:
                            cur_st = "SL HIT"
                            swg_exit_reason = "SL Loss Booked"
                            last_pnl = -risk
                    else:
                        last_pnl = (cl - ep) if is_buy else (ep - cl)
                        # Step B: Breakeven lock at be_rr_tr
                        if not be_flag and be_rr_tr > 0:
                            if (is_buy and hi >= be_trigger) or ((not is_buy) and lo <= be_trigger):
                                be_flag = True
                                if (is_buy and ep > active_sl) or ((not is_buy) and ep < active_sl):
                                    active_sl = ep

                        # Step C: Stepped TP1 -> TP2 -> TP3 -> TP4+ Trailing SL (do NOT hard-close at TP2!)
                        fav_r = max(0.0, fav) / risk
                        if fav_r + 1e-9 >= tp1_rr_tr:
                            reached_k = int(math.floor((fav_r - tp1_rr_tr) + 1e-9)) + 1
                            if reached_k > highest_tp_num:
                                for mk in range(highest_tp_num + 1, reached_k + 1):
                                    mk_pts = round((tp1_rr_tr + (mk - 1)) * risk, 2)
                                    tp_hits_swg.append(f"TP{mk}:+{mk_pts:g}")
                                highest_tp_num = reached_k
                                cur_st = f"TP {highest_tp_num} HIT"
                            lock_r = max(0.0, tp1_rr_tr - 1.0) if highest_tp_num == 1 else (tp1_rr_tr + (highest_tp_num - 2))
                            step_sl = (ep + lock_r * risk) if is_buy else (ep - lock_r * risk)
                            be_flag = True
                            if lock_r > 0:
                                tsl_flag = True
                            if is_buy and step_sl > active_sl:
                                active_sl = round(step_sl, 2)
                            elif (not is_buy) and step_sl < active_sl:
                                active_sl = round(step_sl, 2)

                        # Step D: Causal prior-day EMA10 trail strictly AFTER TP1 (monotonically tightens SL)
                        if highest_tp_num >= 1 and prev_e10 is not None:
                            e10_cand = round(prev_e10, 2)
                            if is_buy and e10_cand > active_sl:
                                active_sl = e10_cand
                                tsl_flag = True
                            elif (not is_buy) and e10_cand < active_sl:
                                active_sl = e10_cand
                                tsl_flag = True

                prev_e10 = e10

            tr["Entry_Status"] = cur_st
            tr["SL"] = round(active_sl, 2)
            tr["Peak_TP"] = f"TP{highest_tp_num}" if highest_tp_num >= 1 else ""
            tr["Breakeven_SL"] = "Yes" if be_flag else "No"
            tr["TSL_Active"] = "Yes" if tsl_flag else "No"
            tr["Trade_Open"] = "No" if trade_closed else "Yes"
            tr["Days_Waiting"] = wait_days
            tr["Entry_Time_IST"] = entry_dt_lbl
            tr["Entry_Date"] = entry_date_iso
            tr["Entry_5m_Locked"] = entry_5m_locked
            tr["Max_Move_Pts"] = round(max_mv, 2)
            tr["EOD_Max_Move_Pts"] = round(eod_max_mv, 2)
            tr["Live_PnL_Pts"] = round(last_pnl, 2)
            tr["EOD_PnL_Pts"] = round(last_pnl, 2) if (cur_st != "WAIT 5 EMA" and cur_st != "EXPIRED") else ""
            tr["Live_PnL_Pct"] = round((last_pnl / ep) * 100.0, 2) if ep > 0 else 0.0
            tr["Exit_Time_IST"] = exit_lbl
            if not swg_exit_reason:
                swg_exit_reason = _infer_exit_reason(cur_st, last_pnl, not trade_closed, highest_tp_num, be_flag, eod_sqoff=False)
            tr["Exit_Reason"] = swg_exit_reason
            tr["TP_Hits_Pts"] = "|".join(tp_hits_swg)
            swg_hold_mins, swg_hold_dur = "", ""
            if cur_st not in ("WAIT 5 EMA", "EXPIRED"):
                dt_e = _parse_ist_dt_any(entry_dt_lbl) or _parse_ist_dt_any(entry_date_iso)
                dt_x = _parse_ist_dt_any(closed_dt) if closed_dt else _parse_ist_dt_any(bars_after.index[-1].strftime("%Y-%m-%d %H:%M"))
                if dt_e and dt_x:
                    swg_hold_mins = max(1, int(round((dt_x - dt_e).total_seconds() / 60.0)))
                    swg_hold_dur = _fmt_hold_dur(swg_hold_mins)
            tr["Hold_Minutes"] = swg_hold_mins
            tr["Hold_Duration"] = swg_hold_dur
            if closed_dt:
                tr["Closed_Date"] = closed_dt
        return tr

    refreshed = []
    if active_to_refresh:
        with ThreadPoolExecutor(max_workers=5) as ex:
            for fut in as_completed([ex.submit(_refresh_one, t) for t in active_to_refresh]):
                try:
                    refreshed.append(fut.result())
                except Exception:
                    pass

    combined = [attach_cost_metrics(x, cfg) for x in (refreshed + kept)]
    _sw_locked = {x.get("Signal_ID") for x in state if x.get("Signal_ID")}
    combined, _sw_drop = apply_sector_correlation_cap(combined, max_per_bucket=int(cfg.get("max_per_sector_open", 2) or 2), locked_ids=_sw_locked)
    combined.sort(key=lambda x: str(x.get("Candle_Date") or ""), reverse=True)
    combined = combined[:80]
    safe_save_json(SWING_STATE_FILE, combined)
    return combined

# ==================== OPTION CHAIN (PORTAL.JS v22.7 1M LIVE OI SCHEMA COMPATIBLE) ====================
def calc_max_pain(strike_oi_list):
    if not strike_oi_list:
        return 0
    best_strike, min_pain = strike_oi_list[0][0], None
    for cand, _, _ in strike_oi_list:
        pain = 0.0
        for k, ce_oi, pe_oi in strike_oi_list:
            if cand > k:
                pain += (cand - k) * ce_oi
            elif cand < k:
                pain += (k - cand) * pe_oi
        if min_pain is None or pain < min_pain:
            min_pain = pain
            best_strike = cand
    return best_strike

def calc_dual_sr_levels(parsed, atm_idx, spot):
    """Dual Directional S/R within ATM +-10 strikes:
    1) Standard Broker Total OI (R >= spot max CE OI, S <= spot max PE OI)
    2) Intraday OI Change / Writing (R >= spot max +CE ΔOI, S <= spot max +PE ΔOI)
    """
    sr_win = parsed[max(0, atm_idx - 10): min(len(parsed), atm_idx + 11)]
    if not sr_win:
        return parsed[0], parsed[0], parsed[0], parsed[0], parsed[0], parsed[0]

    res_pool = [r for r in sr_win if float(r["strike"]) >= spot] if spot > 0 else list(sr_win)
    sup_pool = [r for r in sr_win if float(r["strike"]) <= spot] if spot > 0 else list(sr_win)
    if not res_pool:
        res_pool = list(sr_win)
    if not sup_pool:
        sup_pool = list(sr_win)

    # Method 1: Standard Broker Total OI
    res_row = max(res_pool, key=lambda x: x["ce_oi"])
    sup_row = max(sup_pool, key=lambda x: x["pe_oi"])
    if res_row["strike"] == sup_row["strike"] and spot > 0 and len(sr_win) >= 2:
        strict_sup = [r for r in sup_pool if float(r["strike"]) < spot]
        strict_res = [r for r in res_pool if float(r["strike"]) > spot]
        if res_row["ce_oi"] >= sup_row["pe_oi"] and strict_sup:
            sup_row = max(strict_sup, key=lambda x: x["pe_oi"])
        elif strict_res:
            res_row = max(strict_res, key=lambda x: x["ce_oi"])

    # Method 2: Intraday OI Change (Today's Call Writing / Put Writing)
    pos_ce = [r for r in res_pool if int(r.get("ce_chg") or 0) > 0]
    pos_pe = [r for r in sup_pool if int(r.get("pe_chg") or 0) > 0]
    intra_res_row = max(pos_ce or res_pool, key=lambda x: int(x.get("ce_chg") or 0))
    intra_sup_row = max(pos_pe or sup_pool, key=lambda x: int(x.get("pe_chg") or 0))
    if intra_res_row["strike"] == intra_sup_row["strike"] and spot > 0 and len(sr_win) >= 2:
        s_sup = [r for r in (pos_pe or sup_pool) if float(r["strike"]) < spot]
        s_res = [r for r in (pos_ce or res_pool) if float(r["strike"]) > spot]
        if int(intra_res_row.get("ce_chg") or 0) >= int(intra_sup_row.get("pe_chg") or 0) and s_sup:
            intra_sup_row = max(s_sup, key=lambda x: int(x.get("pe_chg") or 0))
        elif s_res:
            intra_res_row = max(s_res, key=lambda x: int(x.get("ce_chg") or 0))

    # Peak rows across ATM +-5 for unwinding trap detection (includes ATM/ITM unwinding)
    trap_win = parsed[max(0, atm_idx - 5): min(len(parsed), atm_idx + 6)] or sr_win
    res_pk_row = max(trap_win, key=lambda x: x["ce_peak_oi"])
    sup_pk_row = max(trap_win, key=lambda x: x["pe_peak_oi"])
    return sup_row, res_row, intra_sup_row, intra_res_row, sup_pk_row, res_pk_row

def _fetch_mcx_oc_from_quotes(ukey, contracts, hdr, sym_state=None):
    if not ukey or not contracts:
        return []
    # Fetch spot price from underlying future quote
    q_spot, _ = http_get_json(
        f"https://api.upstox.com/v2/market-quote/quotes?instrument_key={requests.utils.quote(ukey, safe='')}",
        headers=hdr, timeout=12, retries=3
    )
    spot = 0.0
    if q_spot and isinstance(q_spot.get("data"), dict):
        for it in q_spot["data"].values():
            if isinstance(it, dict) and float(it.get("last_price") or 0) > 0:
                spot = float(it["last_price"])
                break

    strikes = sorted({float(c["strike"]) for c in contracts if float(c.get("strike") or 0) > 0})
    if not strikes:
        return []
    if spot > 0:
        atm_idx = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))
        win_strikes = set(strikes[max(0, atm_idx - 20): min(len(strikes), atm_idx + 21)])
    else:
        mid = len(strikes) // 2
        win_strikes = set(strikes[max(0, mid - 20): min(len(strikes), mid + 21)])

    sel = [c for c in contracts if float(c["strike"]) in win_strikes]
    ikeys = [c["ikey"] for c in sel if c.get("ikey")]
    if not ikeys:
        return []

    qmap = {}
    for i in range(0, len(ikeys), 100):
        batch = ",".join(ikeys[i:i + 100])
        qj, _ = http_get_json(
            f"https://api.upstox.com/v2/market-quote/quotes?instrument_key={requests.utils.quote(batch, safe='')}",
            headers=hdr, timeout=14, retries=3
        )
        if qj and isinstance(qj.get("data"), dict):
            for it in qj["data"].values():
                if isinstance(it, dict) and it.get("instrument_token"):
                    qmap[it["instrument_token"]] = it

    by_strike = {}
    has_live_data = False
    for c in sel:
        k = float(c["strike"])
        rec = by_strike.setdefault(k, {"strike_price": k, "underlying_spot_price": spot, "call_options": {}, "put_options": {}})
        q = qmap.get(c["ikey"]) or {}
        ltp = float(q.get("last_price") or 0.0)
        net_chg = q.get("net_change")
        ohlc_c = float((q.get("ohlc") or {}).get("close") or 0.0)
        close_p = (ltp - float(net_chg)) if (net_chg is not None and ltp > 0) else ohlc_c
        oi = float(q.get("oi") or 0.0)
        oi_day_hi = float(q.get("oi_day_high") or 0.0)
        if ltp > 0 or oi > 0:
            has_live_data = True
        # Anchor ΔOI to today's opening OI in oi_intraday_state.json so quote fallback tracks real intraday build-up/unwinding
        sk = str(int(k) if k.is_integer() else k)
        st_rec = (sym_state or {}).get(sk) if isinstance(sym_state, dict) else None
        open_key = "ce_open_oi" if c["type"] == "CE" else "pe_open_oi"
        saved_open = float(st_rec.get(open_key) or 0.0) if isinstance(st_rec, dict) else 0.0
        base_prev_oi = saved_open if saved_open > 0 else oi
        opt_obj = {
            "instrument_key": c["ikey"],
            "market_data": {"ltp": ltp, "close_price": round(close_p, 2) if close_p > 0 else 0.0, "oi": oi, "prev_oi": base_prev_oi, "oi_day_high": oi_day_hi},
            "option_greeks": {}
        }
        if c["type"] == "CE":
            rec["call_options"] = opt_obj
        else:
            rec["put_options"] = opt_obj

    if not has_live_data:
        return []
    return [by_strike[k] for k in sorted(by_strike.keys())]

def fetch_option_chain_data(oc_targets, token, prev_oc_bias=None, health=None, mcx_opt_contracts=None):
    if not token or not oc_targets:
        return (prev_oc_bias or {}), []

    hdr = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    today_iso = now_ist().strftime("%Y-%m-%d")
    oi_state = safe_load_json(OI_STATE_FILE, {})
    if not isinstance(oi_state, dict) or oi_state.get("date") != today_iso:
        oi_state = {"date": today_iso, "data": {}, "meta": {}, "pcr_hist": {}}
    state_data = oi_state.setdefault("data", {})
    meta_data = oi_state.setdefault("meta", {})
    pcr_hist_map = oi_state.setdefault("pcr_hist", {})

    oc_out = dict(prev_oc_bias or {})
    opt_scan_targets = []
    ts_lbl = fmt_ist_short()
    mcx_opt_contracts = mcx_opt_contracts or {}

    # Single batched quote call for all OC underlyings to capture exact Previous Day Close, Net Points & % Change
    spot_pc_map = {}
    spot_nc_map = {}
    uniq_ukeys = sorted({uk for _, uk, _, _ in oc_targets if uk})
    if uniq_ukeys:
        qj_u, _ = http_get_json(
            f"https://api.upstox.com/v2/market-quote/quotes?instrument_key={requests.utils.quote(','.join(uniq_ukeys), safe='')}",
            headers=hdr, timeout=12, retries=2
        )
        if qj_u and isinstance(qj_u.get("data"), dict):
            for it in qj_u["data"].values():
                if not isinstance(it, dict) or not it.get("instrument_token"):
                    continue
                lp = float(it.get("last_price") or 0.0)
                nc = it.get("net_change")
                ohlc_c = float((it.get("ohlc") or {}).get("close") or 0.0)
                pc = (lp - float(nc)) if (nc is not None and lp > 0) else ohlc_c
                if pc > 0:
                    spot_pc_map[it["instrument_token"]] = round(pc, 2)
                if nc is not None:
                    spot_nc_map[it["instrument_token"]] = round(float(nc), 2)
                elif lp > 0 and pc > 0:
                    spot_nc_map[it["instrument_token"]] = round(lp - pc, 2)

    for disp, ukey, exp, is_mcx in oc_targets:
        if not ukey or not exp:
            continue
        enc_key = requests.utils.quote(ukey, safe="")
        url = f"https://api.upstox.com/v2/option/chain?instrument_key={enc_key}&expiry_date={exp}"
        j, err = http_get_json(url, headers=hdr, timeout=14, retries=3)
        rows = (j.get("data") or []) if j else []
        sym_state = state_data.setdefault(disp, {})
        used_quote_fallback = False
        if not rows and is_mcx and mcx_opt_contracts.get(disp):
            rows = _fetch_mcx_oc_from_quotes(ukey, mcx_opt_contracts[disp], hdr, sym_state=sym_state)
            used_quote_fallback = bool(rows)
        if not rows:
            if not is_mcx:
                _record_err(health, f"OC {disp} ({exp}): {err or 'empty chain'}")
            continue

        spot = float(rows[0].get("underlying_spot_price") or 0.0)
        parsed, strike_pain_in = [], []

        for it in rows:
            strike = float(it.get("strike_price") or 0.0)
            if strike <= 0:
                continue
            if spot <= 0 and it.get("underlying_spot_price"):
                spot = float(it.get("underlying_spot_price"))

            co = it.get("call_options") or {}
            po = it.get("put_options") or {}
            cm, cg = (co.get("market_data") or {}), (co.get("option_greeks") or {})
            pm, pg = (po.get("market_data") or {}), (po.get("option_greeks") or {})

            ce_oi = float(cm.get("oi") or 0.0)
            pe_oi = float(pm.get("oi") or 0.0)
            ce_prev = float(cm.get("prev_oi") if cm.get("prev_oi") is not None else ce_oi)
            pe_prev = float(pm.get("prev_oi") if pm.get("prev_oi") is not None else pe_oi)
            ce_chg = int(round(ce_oi - ce_prev))
            pe_chg = int(round(pe_oi - pe_prev))
            ce_ltp = round(float(cm.get("ltp") or 0.0), 2)
            pe_ltp = round(float(pm.get("ltp") or 0.0), 2)
            ce_close = float(cm.get("close_price") or 0.0)
            pe_close = float(pm.get("close_price") or 0.0)
            ce_ltp_chg = round(ce_ltp - ce_close, 2) if (ce_close > 0 and ce_ltp > 0) else None
            pe_ltp_chg = round(pe_ltp - pe_close, 2) if (pe_close > 0 and pe_ltp > 0) else None

            ce_iv = round(float(cg["iv"]), 1) if cg.get("iv") not in (None, "") else None
            pe_iv = round(float(pg["iv"]), 1) if pg.get("iv") not in (None, "") else None
            ce_delta = round(float(cg["delta"]), 2) if cg.get("delta") not in (None, "") else None
            pe_delta = round(float(pg["delta"]), 2) if pg.get("delta") not in (None, "") else None

            sk = str(int(strike) if strike.is_integer() else strike)
            st_rec = sym_state.get(sk)
            ce_day_hi = float(cm.get("oi_day_high") or 0.0)
            pe_day_hi = float(pm.get("oi_day_high") or 0.0)
            ce_init_open = ce_prev if ce_prev > 0 else ce_oi
            pe_init_open = pe_prev if pe_prev > 0 else pe_oi
            if not isinstance(st_rec, dict):
                st_rec = {
                    "ce_open_oi": ce_init_open,
                    "ce_peak_oi": max(ce_init_open, ce_oi, ce_day_hi),
                    "pe_open_oi": pe_init_open,
                    "pe_peak_oi": max(pe_init_open, pe_oi, pe_day_hi),
                }
            else:
                if float(st_rec.get("ce_open_oi") or 0.0) <= 0 and ce_init_open > 0:
                    st_rec["ce_open_oi"] = ce_init_open
                if float(st_rec.get("pe_open_oi") or 0.0) <= 0 and pe_init_open > 0:
                    st_rec["pe_open_oi"] = pe_init_open
                ce_cand_pk = max(float(st_rec.get("ce_open_oi") or 0.0), ce_oi, ce_day_hi)
                pe_cand_pk = max(float(st_rec.get("pe_open_oi") or 0.0), pe_oi, pe_day_hi)
                if ce_cand_pk > float(st_rec.get("ce_peak_oi") or 0.0):
                    st_rec["ce_peak_oi"] = ce_cand_pk
                if pe_cand_pk > float(st_rec.get("pe_peak_oi") or 0.0):
                    st_rec["pe_peak_oi"] = pe_cand_pk
            sym_state[sk] = st_rec

            ce_open, ce_peak = float(st_rec["ce_open_oi"]), max(float(st_rec["ce_peak_oi"]), ce_oi)
            pe_open, pe_peak = float(st_rec["pe_open_oi"]), max(float(st_rec["pe_peak_oi"]), pe_oi)
            ce_fade = round(((ce_peak - ce_oi) / ce_peak) * 100.0, 1) if ce_peak > 0 and ce_oi < ce_peak else 0.0
            pe_fade = round(((pe_peak - pe_oi) / pe_peak) * 100.0, 1) if pe_peak > 0 and pe_oi < pe_peak else 0.0
            strike_pcr = round(pe_oi / ce_oi, 2) if ce_oi > 0 else None

            strike_pain_in.append((strike, ce_oi, pe_oi))
            disp_strike = int(strike) if strike.is_integer() else round(strike, 2)
            parsed.append({
                "strike": disp_strike,
                "is_atm": False,
                "strike_pcr": strike_pcr,
                "ce_ikey": str(co.get("instrument_key") or ""),
                "pe_ikey": str(po.get("instrument_key") or ""),
                "ce_ltp": ce_ltp, "ce_ltp_chg": ce_ltp_chg,
                "pe_ltp": pe_ltp, "pe_ltp_chg": pe_ltp_chg,
                "ce_oi": int(round(ce_oi)), "ce_prev_oi": int(round(ce_prev)), "ce_chg": ce_chg,
                "ce_open_oi": int(round(ce_open)), "ce_peak_oi": int(round(ce_peak)), "ce_fade_pct": ce_fade,
                "ce_delta": ce_delta, "ce_iv": ce_iv,
                "pe_oi": int(round(pe_oi)), "pe_prev_oi": int(round(pe_prev)), "pe_chg": pe_chg,
                "pe_open_oi": int(round(pe_open)), "pe_peak_oi": int(round(pe_peak)), "pe_fade_pct": pe_fade,
                "pe_delta": pe_delta, "pe_iv": pe_iv,
            })

        if not parsed:
            continue
        parsed.sort(key=lambda x: x["strike"])

        atm_idx = min(range(len(parsed)), key=lambda i: abs(parsed[i]["strike"] - spot))
        parsed[atm_idx]["is_atm"] = True
        atm_strike = parsed[atm_idx]["strike"]

        win = parsed[max(0, atm_idx - 5): min(len(parsed), atm_idx + 6)]
        # Full Option Chain Totals (100% broker-accurate Total PCR across ALL strikes)
        ce_oi_tot = sum(r["ce_oi"] for r in parsed)
        pe_oi_tot = sum(r["pe_oi"] for r in parsed)
        ce_chg_tot = sum(r["ce_chg"] for r in parsed)
        pe_chg_tot = sum(r["pe_chg"] for r in parsed)
        # ATM +-5 Window PCR for scalping context
        win_ce_oi = sum(r["ce_oi"] for r in win)
        win_pe_oi = sum(r["pe_oi"] for r in win)

        sup_row, res_row, intra_sup_row, intra_res_row, sup_pk_row, res_pk_row = calc_dual_sr_levels(parsed, atm_idx, spot)

        pcr = round(pe_oi_tot / ce_oi_tot, 2) if ce_oi_tot > 0 else 1.0
        atm_pcr = round(win_pe_oi / win_ce_oi, 2) if win_ce_oi > 0 else pcr
        max_pain = calc_max_pain(strike_pain_in)

        atm_row_tmp = parsed[atm_idx]
        ivs = [v for v in (atm_row_tmp.get("ce_iv"), atm_row_tmp.get("pe_iv")) if v is not None and float(v) > 0]
        atm_iv = round(sum(ivs) / len(ivs), 1) if ivs else None
        m_rec = meta_data.get(disp)
        if not isinstance(m_rec, dict):
            m_rec = {"open_max_pain": max_pain, "open_atm_iv": atm_iv, "open_pcr": pcr}
        else:
            if float(m_rec.get("open_max_pain") or 0) <= 0 and max_pain > 0:
                m_rec["open_max_pain"] = max_pain
            if m_rec.get("open_atm_iv") is None and atm_iv is not None:
                m_rec["open_atm_iv"] = atm_iv
            if m_rec.get("open_pcr") is None and pcr > 0:
                m_rec["open_pcr"] = pcr
        meta_data[disp] = m_rec
        open_pcr = float(m_rec.get("open_pcr") or pcr)
        pcr_chg = round(pcr - open_pcr, 2)
        cur_hhmm_oc = now_ist().strftime("%H:%M")
        ph_list = pcr_hist_map.get(disp)
        if not isinstance(ph_list, list):
            ph_list = []
        pt_snap = {"time": cur_hhmm_oc, "spot": round(spot, 2), "pcr": pcr}
        if not ph_list or ph_list[-1].get("time") != cur_hhmm_oc:
            ph_list.append(pt_snap)
            ph_list = ph_list[-120:]
        else:
            ph_list[-1] = pt_snap
        pcr_hist_map[disp] = ph_list
        open_mp = float(m_rec.get("open_max_pain") or max_pain)
        mp_shift = round(max_pain - open_mp, 2) if (max_pain > 0 and open_mp > 0) else 0.0
        open_iv = m_rec.get("open_atm_iv")
        atm_iv_chg_pct = round(((atm_iv - open_iv) / open_iv) * 100.0, 1) if (atm_iv is not None and open_iv and open_iv > 0) else None
        iv_alert = "IV_SPIKE" if (atm_iv_chg_pct is not None and atm_iv_chg_pct >= 12.0) else ("IV_CRUSH" if (atm_iv_chg_pct is not None and atm_iv_chg_pct <= -12.0) else "")

        _prev_cl_val = spot_pc_map.get(ukey) or (prev_oc_bias or {}).get(disp, {}).get("prev_close")
        _spot_chg_pct = (
            round(((spot - float(_prev_cl_val)) / float(_prev_cl_val)) * 100.0, 2)
            if (spot > 0 and _prev_cl_val and float(_prev_cl_val) > 0)
            else float((prev_oc_bias or {}).get(disp, {}).get("chg_pct") or 0.0)
        )
        _now_oc = now_ist()
        _today_iso_oc = _now_oc.strftime("%Y-%m-%d")
        _hhmm_oc = _now_oc.strftime("%H:%M")
        _is_exp_today = bool(exp and str(exp)[:10] == _today_iso_oc)
        _is_exp_late = _is_exp_today and _hhmm_oc >= "13:30"
        _fade_min = 25.0 if _is_exp_late else 15.0

        _raw_call_fade = bool(res_pk_row["ce_peak_oi"] > 0 and float(res_pk_row["ce_fade_pct"] or 0) >= _fade_min)
        _raw_put_fade  = bool(sup_pk_row["pe_peak_oi"] > 0 and float(sup_pk_row["pe_fade_pct"] or 0) >= _fade_min)
        _ce_write_dom = ce_chg_tot > 0 and (pe_chg_tot <= 0 or ce_chg_tot >= pe_chg_tot * 1.5)
        _pe_write_dom = pe_chg_tot > 0 and (ce_chg_tot <= 0 or pe_chg_tot >= ce_chg_tot * 1.5)
        _call_roll_dn = bool(float(intra_res_row["strike"]) < float(res_pk_row["strike"]) and float(intra_res_row.get("ce_chg") or 0) > 0)
        _put_roll_up  = bool(float(intra_sup_row["strike"]) > float(sup_pk_row["strike"]) and float(intra_sup_row.get("pe_chg") or 0) > 0)

        _ce_ltp_chg = res_pk_row.get("ce_ltp_chg")
        _pe_ltp_chg = sup_pk_row.get("pe_ltp_chg")
        _ce_ltp_fall = _ce_ltp_chg is not None and float(_ce_ltp_chg) < 0
        _ce_ltp_rise = _ce_ltp_chg is not None and float(_ce_ltp_chg) > 0
        _pe_ltp_fall = _pe_ltp_chg is not None and float(_pe_ltp_chg) < 0
        _pe_ltp_rise = _pe_ltp_chg is not None and float(_pe_ltp_chg) > 0

        _call_cand = None
        if _raw_call_fade:
            _false_call = (
                (_ce_write_dom and _spot_chg_pct <= -0.25)
                or (_ce_ltp_fall and (_ce_write_dom or _call_roll_dn or _spot_chg_pct <= -0.15 or pcr <= 0.85 or _is_exp_today))
                or (_is_exp_late and _call_roll_dn and pcr <= 0.90)
            )
            if _false_call:
                _cn = (
                    f"{res_pk_row['strike']} CE -{res_pk_row['ce_fade_pct']}% → Roll {intra_res_row['strike']} CE"
                    if _call_roll_dn else f"{res_pk_row['strike']} CE -{res_pk_row['ce_fade_pct']}% (Profit Book)"
                )
                _call_cand = ("CALL_SHIFT", False, float(res_pk_row["ce_fade_pct"] or 0), _cn)
            else:
                _cn = f"{res_pk_row['strike']} CE -{res_pk_row['ce_fade_pct']}% from Peak{' (LTP ▲)' if _ce_ltp_rise else ''}"
                _call_cand = ("CALL_UNWINDING", True, float(res_pk_row["ce_fade_pct"] or 0), _cn)

        _put_cand = None
        if _raw_put_fade:
            _false_put = (
                (_pe_write_dom and _spot_chg_pct >= 0.25)
                or (_pe_ltp_fall and (_pe_write_dom or _put_roll_up or _spot_chg_pct >= 0.15 or pcr >= 1.15 or _is_exp_today))
                or (_is_exp_late and _put_roll_up and pcr >= 1.10)
            )
            if _false_put:
                _pn = (
                    f"{sup_pk_row['strike']} PE -{sup_pk_row['pe_fade_pct']}% → Roll {intra_sup_row['strike']} PE"
                    if _put_roll_up else f"{sup_pk_row['strike']} PE -{sup_pk_row['pe_fade_pct']}% (Profit Book)"
                )
                _put_cand = ("PUT_SHIFT", False, float(sup_pk_row["pe_fade_pct"] or 0), _pn)
            else:
                _pn = f"{sup_pk_row['strike']} PE -{sup_pk_row['pe_fade_pct']}% from Peak{' (LTP ▲)' if _pe_ltp_rise else ''}"
                _put_cand = ("PUT_UNWINDING", True, float(sup_pk_row["pe_fade_pct"] or 0), _pn)

        if _call_cand and _put_cand:
            if _call_cand[1] and not _put_cand[1]:
                _chosen_trap = _call_cand
            elif _put_cand[1] and not _call_cand[1]:
                _chosen_trap = _put_cand
            else:
                _chosen_trap = _call_cand if _call_cand[2] >= _put_cand[2] else _put_cand
        else:
            _chosen_trap = _call_cand or _put_cand

        trap_alert = _chosen_trap[0] if _chosen_trap else ""
        trap_note  = _chosen_trap[3] if _chosen_trap else ""
        call_unwind = bool(_call_cand and _call_cand[1])
        put_unwind  = bool(_put_cand and _put_cand[1])

        _ext_bear_veto = ce_chg_tot > 0 and ce_chg_tot >= max(1, pe_chg_tot) * 1.5 and pcr <= 0.80 and _spot_chg_pct <= -0.25
        _ext_bull_veto = pe_chg_tot > 0 and pe_chg_tot >= max(1, ce_chg_tot) * 1.5 and pcr >= 1.25 and _spot_chg_pct >= 0.25
        _bull_trap_ok = trap_alert == "CALL_UNWINDING" and (not _ext_bear_veto) and (pcr >= 0.85 or pe_chg_tot >= ce_chg_tot or _spot_chg_pct >= 0.15)
        _bear_trap_ok = trap_alert == "PUT_UNWINDING"  and (not _ext_bull_veto) and (pcr <= 1.15 or ce_chg_tot >= pe_chg_tot or _spot_chg_pct <= -0.15)

        pe_strong = pe_chg_tot > 0 and (ce_chg_tot <= 0 or pe_chg_tot > ce_chg_tot * 1.25)
        ce_strong = ce_chg_tot > 0 and (pe_chg_tot <= 0 or ce_chg_tot > pe_chg_tot * 1.25)
        if _bull_trap_ok or (pcr >= 1.15 and pe_chg_tot >= ce_chg_tot) or (pe_strong and pcr >= 0.90):
            bias = "BULLISH"
        elif _bear_trap_ok or (pcr <= 0.85 and ce_chg_tot >= pe_chg_tot) or (ce_strong and pcr <= 1.10):
            bias = "BEARISH"
        else:
            bias = "NEUTRAL"

        atm_row = parsed[atm_idx]
        base_lbl = disp.replace(" (MCX)", "").replace(" 50", "")
        sfx = " (MCX)" if is_mcx else ""
        if atm_row["ce_ikey"] and atm_row["ce_ltp"] > 0:
            opt_scan_targets.append((f"{base_lbl} {atm_row['strike']} CE{sfx}", atm_row["ce_ikey"], "OPTION", disp, is_mcx))
        if atm_row["pe_ikey"] and atm_row["pe_ltp"] > 0:
            opt_scan_targets.append((f"{base_lbl} {atm_row['strike']} PE{sfx}", atm_row["pe_ikey"], "OPTION", disp, is_mcx))

        _eff_pc = spot_pc_map.get(ukey) or (prev_oc_bias or {}).get(disp, {}).get("prev_close")
        _eff_nc = spot_nc_map.get(ukey)
        if _eff_nc is None and spot > 0 and _eff_pc and float(_eff_pc) > 0:
            _eff_nc = round(spot - float(_eff_pc), 2)
        if _eff_nc is None:
            _eff_nc = (prev_oc_bias or {}).get(disp, {}).get("net_change")
        _eff_cp = (
            round(((spot - float(_eff_pc)) / float(_eff_pc)) * 100.0, 2)
            if (spot > 0 and _eff_pc and float(_eff_pc) > 0)
            else (prev_oc_bias or {}).get(disp, {}).get("chg_pct")
        )
        oc_out[disp] = {
            "category": "MCX" if is_mcx else "NSE",
            "spot_ikey": ukey,
            "expiry": exp,
            "spot": round(spot, 2),
            "prev_close": round(float(_eff_pc), 2) if (_eff_pc and float(_eff_pc) > 0) else None,
            "net_change": round(float(_eff_nc), 2) if _eff_nc is not None else None,
            "chg_pct": _eff_cp,
            "atm_strike": atm_strike,
            "pcr": pcr,
            "total_pcr": pcr,
            "atm_pcr": atm_pcr,
            "open_pcr": round(open_pcr, 2),
            "pcr_chg": pcr_chg,
            "pcr_history": ph_list,
            "total_strikes": len(parsed),
            "max_pain": max_pain,
            "open_max_pain": int(open_mp) if float(open_mp).is_integer() else round(open_mp, 2),
            "max_pain_shift": int(mp_shift) if float(mp_shift).is_integer() else mp_shift,
            "atm_iv": atm_iv,
            "open_atm_iv": open_iv,
            "atm_iv_chg_pct": atm_iv_chg_pct,
            "iv_alert": iv_alert,
            "bias": bias,
            "ce_oi_total": int(round(ce_oi_tot)),
            "pe_oi_total": int(round(pe_oi_tot)),
            "ce_oi_chg_total": int(round(ce_chg_tot)),
            "pe_oi_chg_total": int(round(pe_chg_tot)),
            "support_strike": sup_row["strike"],
            "support_oi": sup_row["pe_oi"],
            "support_open_oi": sup_row["pe_open_oi"],
            "support_peak_oi": sup_row["pe_peak_oi"],
            "support_fade_pct": sup_row["pe_fade_pct"],
            "resistance_strike": res_row["strike"],
            "resistance_oi": res_row["ce_oi"],
            "resistance_open_oi": res_row["ce_open_oi"],
            "resistance_peak_oi": res_row["ce_peak_oi"],
            "resistance_fade_pct": res_row["ce_fade_pct"],
            "intraday_support_strike": intra_sup_row["strike"],
            "intraday_support_chg": intra_sup_row["pe_chg"],
            "intraday_support_oi": intra_sup_row["pe_oi"],
            "intraday_resistance_strike": intra_res_row["strike"],
            "intraday_resistance_chg": intra_res_row["ce_chg"],
            "intraday_resistance_oi": intra_res_row["ce_oi"],
            "call_unwinding": call_unwind,
            "put_unwinding": put_unwind,
            "trap_alert": trap_alert,
            "trap_note": trap_note,
            "delta_oi_basis": "intraday_open" if used_quote_fallback else "prev_day",
            "timestamp_ist": ts_lbl,
            "strikes": [r for idx_r, r in enumerate(parsed) if (r["ce_oi"] > 0 or r["pe_oi"] > 0 or r["ce_ltp"] > 0 or r["pe_ltp"] > 0 or abs(idx_r - atm_idx) <= 10)],
        }

    safe_save_json(OI_STATE_FILE, oi_state)
    return oc_out, opt_scan_targets

# ==================== SECTOR MONEY FLOW, TRUE RVOL & FRESH +15M ====================
def compute_elapsed_nse_frac(t_df, today_date):
    if t_df.empty or t_df.index[-1].date() < today_date:
        return 1.0
    now = now_ist()
    mins_since_open = (now.hour * 60 + now.minute) - (9 * 60 + 15)
    if mins_since_open >= 375:
        return 1.0
    if mins_since_open <= 5:
        return max(0.05, len(t_df) / 75.0)
    return max(0.06, min(1.0, mins_since_open / 375.0))

def calc_bounded_money_flow_cr(t_df, chg_pct):
    bar_to = t_df["Close"] * t_df["Volume"]
    turnover_cr = float(bar_to.sum()) / 1e7
    rng = (t_df["High"] - t_df["Low"]).replace(0, np.nan)
    body_ratio = ((t_df["Close"] - t_df["Open"]) / rng).clip(-1.0, 1.0)
    clv_ratio = (((t_df["Close"] - t_df["Low"]) - (t_df["High"] - t_df["Close"])) / rng).clip(-1.0, 1.0)
    fallback_sign = 1.0 if chg_pct > 0 else (-1.0 if chg_pct < 0 else 0.0)
    dir_weight = (0.5 * body_ratio + 0.5 * clv_ratio).fillna(fallback_sign).clip(-1.0, 1.0)
    net_flow_cr = float((dir_weight * bar_to).sum()) / 1e7
    net_flow_cr = max(-turnover_cr, min(turnover_cr, net_flow_cr))
    return turnover_cr, net_flow_cr

def compute_sector_and_stock_flows(eq_df_map, fno_symbols, avg_vol_20d, cfg, prev_portal):
    today_date = now_ist().date()
    today_iso = today_date.strftime("%Y-%m-%d")
    now_ms = int(now_ist().timestamp() * 1000)
    ts_short = fmt_ist_short()

    same_day_prev = (prev_portal.get("date_iso", "") == today_iso)
    rvol_first_seen = dict(prev_portal.get("rvol_first_seen") or {}) if same_day_prev else {}
    movers3x_first_seen = dict(prev_portal.get("movers3x_first_seen") or {}) if same_day_prev else {}
    prev_sf_ts = {}
    if same_day_prev:
        for _ps in (prev_portal.get("stock_flows") or []):
            if isinstance(_ps, dict) and _ps.get("Symbol"):
                prev_sf_ts[_ps["Symbol"]] = _ps.get("First_Seen_IST") or _ps.get("Timestamp_IST") or ts_short

    unmapped_others = sorted([s for s in fno_symbols if s not in STOCK_TO_SECTOR])
    stock_flows, rvol_lookup = [], {}

    for sym, df in eq_df_map.items():
        if df.empty or len(df) < 3:
            continue
        last_dt = df.index[-1].date()
        t_df = df[df.index.date == (today_date if (df.index.date == today_date).any() else last_dt)]
        p_df = df[df.index.date < t_df.index[0].date()]
        if t_df.empty:
            continue

        ltp = float(t_df.iloc[-1]["Close"])
        today_open = float(t_df.iloc[0]["Open"])
        prev_close = float(p_df.iloc[-1]["Close"]) if not p_df.empty else today_open
        chg_pct = ((ltp - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
        gap_pct = ((today_open - prev_close) / prev_close * 100.0) if (not p_df.empty and prev_close > 0) else 0.0
        orb_df = t_df.iloc[:3]
        orb_hi = round(float(orb_df["High"].max()), 2) if not orb_df.empty else round(today_open, 2)
        orb_lo = round(float(orb_df["Low"].min()), 2) if not orb_df.empty else round(today_open, 2)
        if len(t_df) >= 4:
            orb_status = "ORB_UP" if ltp > orb_hi else ("ORB_DOWN" if ltp < orb_lo else "INSIDE")
        else:
            orb_status = "FORMING"
        pdh = round(float(p_df[p_df.index.date == p_df.index[-1].date()]["High"].max()), 2) if not p_df.empty else None
        pdl = round(float(p_df[p_df.index.date == p_df.index[-1].date()]["Low"].min()), 2) if not p_df.empty else None
        vol_sum = float(t_df["Volume"].sum())

        turnover_cr, net_flow_cr = calc_bounded_money_flow_cr(t_df, chg_pct)

        elapsed_frac = compute_elapsed_nse_frac(t_df, today_date)
        avg20 = float(avg_vol_20d.get(sym) or 0.0)
        if avg20 > 0:
            rvol = vol_sum / max(1.0, avg20 * elapsed_frac)
        else:
            avg_today_v = float(t_df["Volume"].mean())
            cur_hhmm = t_df.index[-1].strftime("%H:%M")
            p_slot = p_df[p_df.index.strftime("%H:%M") <= cur_hhmm] if not p_df.empty else p_df
            avg_prev_v = float(p_slot["Volume"].mean()) if not p_slot.empty else (float(p_df["Volume"].mean()) if not p_df.empty else 0.0)
            rvol = (avg_today_v / avg_prev_v) if avg_prev_v > 0 else 1.0

        rvol = max(0.05, min(25.0, rvol))
        rvol_lookup[sym] = round(rvol, 2)

        if rvol >= 1.5 and sym not in rvol_first_seen:
            rvol_first_seen[sym] = ts_short
        if rvol >= 3.0 and sym not in movers3x_first_seen:
            movers3x_first_seen[sym] = ts_short
        locked_ts = rvol_first_seen.get(sym) or prev_sf_ts.get(sym) or ts_short

        sec = STOCK_TO_SECTOR.get(sym, "Others")
        stock_flows.append({
            "Symbol": sym,
            "Sector": sec,
            "LTP": round(ltp, 2),
            "Prev_Close": round(prev_close, 2),
            "Net_Chg": round(ltp - prev_close, 2),
            "Chg_Pct": round(chg_pct, 2),
            "Gap_Pct": round(gap_pct, 2),
            "ORB_High": orb_hi,
            "ORB_Low": orb_lo,
            "ORB_Status": orb_status,
            "PDH": pdh,
            "PDL": pdl,
            "RVOL": round(rvol, 2),
            "Turnover_Cr": round(turnover_cr, 2),
            "Net_Flow_Cr": round(net_flow_cr, 2),
            "Volume": int(round(vol_sum)),
            "First_Seen_IST": locked_ts,
            "First_Seen_3x_IST": movers3x_first_seen.get(sym, ""),
            "Timestamp_IST": locked_ts,
        })

    stock_flows.sort(key=lambda x: x["Turnover_Cr"], reverse=True)
    top_rvol_movers = sorted(stock_flows, key=lambda x: x["RVOL"], reverse=True)[:10]
    for _tm in top_rvol_movers:
        _sym_t = _tm["Symbol"]
        if _sym_t not in rvol_first_seen:
            rvol_first_seen[_sym_t] = _tm["First_Seen_IST"]

    sec_buckets = {}
    for st in stock_flows:
        sec_buckets.setdefault(st["Sector"], []).append(st)

    prev_date = prev_portal.get("date_iso", "")
    sec_flow_hist = list(prev_portal.get("sector_flow_history") or []) if prev_date == today_iso else []
    target_ts = now_ms - (15 * 60 * 1000)
    ref_snap = None
    if sec_flow_hist:
        older = [h for h in sec_flow_hist if isinstance(h, dict) and int(h.get("ts") or 0) <= target_ts]
        ref_snap = older[-1] if older else sec_flow_hist[0]

    sectors, cur_flow_map, inflow, outflow = [], {}, 0.0, 0.0
    for sec, items in sec_buckets.items():
        if sec == "Others" and len(items) < 2:
            continue
        cnt = len(items)
        net_cr = round(sum(x["Net_Flow_Cr"] for x in items), 2)
        to_cr = round(sum(x["Turnover_Cr"] for x in items), 2)
        avg_chg = round(float(np.mean([x["Chg_Pct"] for x in items])), 2)
        avg_rv = round(float(np.mean([x["RVOL"] for x in items])), 2)
        adv_n = sum(1 for x in items if x["Chg_Pct"] > 0)
        dec_n = sum(1 for x in items if x["Chg_Pct"] < 0)
        if net_cr >= 0:
            ldr_item = max(items, key=lambda x: x["Chg_Pct"])
            ldr_bias = "LEADER"
            inflow += net_cr
        else:
            ldr_item = min(items, key=lambda x: x["Chg_Pct"])
            ldr_bias = "DRAG"
            outflow += abs(net_cr)

        cur_flow_map[sec] = net_cr
        fresh_15m = round(net_cr - float(ref_snap["flows"][sec]), 2) if (isinstance(ref_snap, dict) and sec in (ref_snap.get("flows") or {})) else None
        sectors.append({
            "Sector": sec,
            "Net_Money_Flow_Cr": net_cr,
            "Turnover_Cr": to_cr,
            "Avg_Flow_Per_Stock_Cr": round(net_cr / max(1, cnt), 2),
            "Avg_Chg_Pct": avg_chg,
            "Avg_RVOL": avg_rv,
            "Stock_Count": cnt,
            "Adv": adv_n,
            "Dec": dec_n,
            "Top_Leader": ldr_item["Symbol"],
            "Top_Leader_Bias": ldr_bias,
            "Top_Leader_Chg": ldr_item["Chg_Pct"],
            "Fresh_15m_Cr": fresh_15m,
        })

    sectors.sort(key=lambda x: x["Net_Money_Flow_Cr"], reverse=True)
    if not sec_flow_hist or (now_ms - int(sec_flow_hist[-1].get("ts") or 0)) >= 180000:
        sec_flow_hist.append({"ts": now_ms, "flows": cur_flow_map})
        sec_flow_hist = sec_flow_hist[-50:]

    top_n = int(cfg.get("top_sectors", 5))
    top_bull = [s["Sector"] for s in sectors if s["Net_Money_Flow_Cr"] > 0][:top_n]
    top_bear = [s["Sector"] for s in sorted(sectors, key=lambda x: x["Net_Money_Flow_Cr"]) if s["Net_Money_Flow_Cr"] < 0][:top_n]

    tot = inflow + outflow
    bull_pct = round((inflow / tot) * 100.0, 1) if tot > 0 else 50.0
    now_mf = now_ist()
    hol_mf = get_holiday_info(now_mf, cfg)
    cur_hhmm = now_mf.strftime("%H:%M")
    nse_o_mf = norm_hhmm(cfg.get("nse_open"), "09:15")
    nse_c_mf = norm_hhmm(cfg.get("nse_close"), "15:45")
    max_hhmm_mf = max(nse_c_mf, "20:30") if hol_mf.get("special_override") else nse_c_mf
    raw_mf_hist = list(prev_portal.get("moneyflow_history") or []) if prev_date == today_iso else []
    # Strip any legacy post-close spikes beyond NSE closing time
    mf_hist = [x for x in raw_mf_hist if isinstance(x, dict) and nse_o_mf <= str(x.get("time") or "") <= max_hhmm_mf]
    in_nse_hist_win = (nse_o_mf <= cur_hhmm <= max_hhmm_mf) and (hol_mf.get("special_override") or (now_mf.weekday() < 5 and not hol_mf.get("is_holiday")))
    if in_nse_hist_win:
        if not mf_hist or mf_hist[-1].get("time") != cur_hhmm:
            mf_hist.append({"time": cur_hhmm, "bull_pct": bull_pct})
            mf_hist = mf_hist[-120:]
        else:
            mf_hist[-1]["bull_pct"] = bull_pct
    elif not mf_hist:
        mf_hist = [{"time": min(cur_hhmm, max_hhmm_mf) if cur_hhmm >= nse_o_mf else nse_o_mf, "bull_pct": bull_pct}]

    return sectors, stock_flows, top_rvol_movers, top_bull, top_bear, bull_pct, unmapped_others, rvol_lookup, mf_hist, sec_flow_hist, rvol_first_seen, movers3x_first_seen

def prune_stock_flows_to_fno(prev_stock_flows, fno_symbols, cfg, prev_portal):
    """Instantly purges any stale non-F&O cash stocks from prev_portal during off-NSE/MCX-evening runs."""
    fno_set = {str(s).upper() for s in (fno_symbols or set()) if s}
    if not fno_set or not prev_stock_flows:
        return None
    kept = [x for x in prev_stock_flows if isinstance(x, dict) and str(x.get("Symbol") or "").upper() in fno_set]
    if len(kept) == len(prev_stock_flows):
        return None
    if len(kept) < 80:
        return None

    kept.sort(key=lambda x: float(x.get("Turnover_Cr") or 0.0), reverse=True)
    top_rvol_movers = sorted(kept, key=lambda x: float(x.get("RVOL") or 0.0), reverse=True)[:10]
    unmapped_others = sorted([s for s in fno_set if s not in STOCK_TO_SECTOR])

    sec_buckets = {}
    for st in kept:
        sec_buckets.setdefault(st.get("Sector") or STOCK_TO_SECTOR.get(str(st.get("Symbol") or "").upper(), "Others"), []).append(st)

    sectors, inflow, outflow = [], 0.0, 0.0
    for sec, items in sec_buckets.items():
        if sec == "Others" and len(items) < 2:
            continue
        cnt = len(items)
        net_cr = round(sum(float(x.get("Net_Flow_Cr") or 0.0) for x in items), 2)
        to_cr = round(sum(float(x.get("Turnover_Cr") or 0.0) for x in items), 2)
        avg_chg = round(float(np.mean([float(x.get("Chg_Pct") or 0.0) for x in items])), 2)
        avg_rv = round(float(np.mean([float(x.get("RVOL") or 0.0) for x in items])), 2)
        adv_n = sum(1 for x in items if float(x.get("Chg_Pct") or 0.0) > 0)
        dec_n = sum(1 for x in items if float(x.get("Chg_Pct") or 0.0) < 0)
        if net_cr >= 0:
            ldr_item = max(items, key=lambda x: float(x.get("Chg_Pct") or 0.0))
            ldr_bias = "LEADER"
            inflow += net_cr
        else:
            ldr_item = min(items, key=lambda x: float(x.get("Chg_Pct") or 0.0))
            ldr_bias = "DRAG"
            outflow += abs(net_cr)
        sectors.append({
            "Sector": sec,
            "Net_Money_Flow_Cr": net_cr,
            "Turnover_Cr": to_cr,
            "Avg_Flow_Per_Stock_Cr": round(net_cr / max(1, cnt), 2),
            "Avg_Chg_Pct": avg_chg,
            "Avg_RVOL": avg_rv,
            "Stock_Count": cnt,
            "Adv": adv_n,
            "Dec": dec_n,
            "Top_Leader": ldr_item.get("Symbol", ""),
            "Top_Leader_Bias": ldr_bias,
            "Top_Leader_Chg": ldr_item.get("Chg_Pct", 0.0),
            "Fresh_15m_Cr": None,
        })

    sectors.sort(key=lambda x: x["Net_Money_Flow_Cr"], reverse=True)
    top_n = int(cfg.get("top_sectors", 5))
    top_bull = [s["Sector"] for s in sectors if s["Net_Money_Flow_Cr"] > 0][:top_n]
    top_bear = [s["Sector"] for s in sorted(sectors, key=lambda x: x["Net_Money_Flow_Cr"]) if s["Net_Money_Flow_Cr"] < 0][:top_n]
    tot = inflow + outflow
    bull_pct = round((inflow / tot) * 100.0, 1) if tot > 0 else 50.0
    print(f"[Universe] Pruned stale stock_flows from {len(prev_stock_flows)} -> {len(kept)} genuine NSE F&O stocks (inflow={inflow:.1f}, outflow={outflow:.1f}, bull={bull_pct}%)")
    return sectors, kept, top_rvol_movers, top_bull, top_bear, bull_pct, unmapped_others

def fetch_index_chg_map(token, sec_idx_keys, oc_bias):
    """Single batched Upstox quote call for 5 Major Equity Indices + 14 Official NSE Sectoral Indices (% Chg vs Prev Close)."""
    chg_map = {}
    major_eq = ["NIFTY 50", "BANK NIFTY", "FIN NIFTY", "MIDCAP NIFTY", "SENSEX"]
    sym_to_key = {}
    for sym in major_eq:
        ik = (MAJOR_INDICES.get(sym) or {}).get("ikey")
        if ik:
            sym_to_key[sym] = ik
        oc = (oc_bias or {}).get(sym)
        if isinstance(oc, dict) and oc.get("chg_pct") is not None:
            try:
                chg_map[sym] = round(float(oc["chg_pct"]), 2)
            except Exception:
                pass
    for _sec, _meta in SECTOR_INDEX_DEFAULTS.items():
        isym = _meta["sym"]
        ik = (sec_idx_keys or {}).get(isym) or _meta["ikey"]
        if ik:
            sym_to_key[isym] = ik

    if token and sym_to_key:
        uniq_keys = sorted(set(sym_to_key.values()))
        hdr = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        qj, _ = http_get_json(
            f"https://api.upstox.com/v2/market-quote/quotes?instrument_key={requests.utils.quote(','.join(uniq_keys), safe='')}",
            headers=hdr, timeout=12, retries=2
        )
        if qj and isinstance(qj.get("data"), dict):
            key_to_chg = {}
            for it in qj["data"].values():
                if not isinstance(it, dict) or not it.get("instrument_token"):
                    continue
                ltp = float(it.get("last_price") or 0.0)
                nc = it.get("net_change")
                ohlc_c = float((it.get("ohlc") or {}).get("close") or 0.0)
                pc = (ltp - float(nc)) if (nc is not None and ltp > 0) else ohlc_c
                if pc > 0 and ltp > 0:
                    key_to_chg[it["instrument_token"]] = round(((ltp - pc) / pc) * 100.0, 2)
            for sym, ik in sym_to_key.items():
                if ik in key_to_chg:
                    chg_map[sym] = key_to_chg[ik]
    return chg_map

def update_sentiment_history(now_dt, cfg, hol_info, sectors, idx_chg_map, max_days=30):
    """Append compact 5-minute snapshot (5 Major Indices + 17 Sectors % Chg, ₹ Cr, ₹/Stk) to sentiment_history.json (30 trading days)."""
    if not sectors:
        return 0
    today_iso = now_dt.strftime("%Y-%m-%d")
    hhmm = now_dt.strftime("%H:%M")
    nse_o = norm_hhmm(cfg.get("nse_open"), "09:15")
    nse_c = norm_hhmm(cfg.get("nse_close"), "15:45")
    is_special = bool(hol_info.get("special_override"))
    is_trading_day = is_special or (now_dt.weekday() < 5 and not hol_info.get("is_holiday"))

    hist = safe_load_json(SENTIMENT_HISTORY_FILE, {})
    if not isinstance(hist, dict) or not isinstance(hist.get("days"), dict):
        hist = {"version": VERSION, "max_days": max_days, "days": {}}
    days_map = hist["days"]

    if not is_trading_day:
        return len(days_map.get(today_iso) or [])

    max_rec_hhmm = max(nse_c, "20:30") if is_special else nse_c
    if hhmm < nse_o:
        return len(days_map.get(today_iso) or [])
    if hhmm > max_rec_hhmm:
        # Allow a single EOD closing snapshot at 15:30 if scan ran right after close (up to 16:15)
        if hhmm <= "16:15":
            slot_hhmm = max_rec_hhmm
        else:
            return len(days_map.get(today_iso) or [])
    else:
        slot_min = (now_dt.minute // 5) * 5
        slot_hhmm = f"{now_dt.hour:02d}:{slot_min:02d}"
        if slot_hhmm < nse_o:
            slot_hhmm = nse_o

    major_eq = ["NIFTY 50", "BANK NIFTY", "FIN NIFTY", "MIDCAP NIFTY", "SENSEX"]
    idx_snap = {sym: round(float(idx_chg_map.get(sym, 0.0)), 2) for sym in major_eq}
    sec_snap = {}
    for s in sectors:
        sec_name = s.get("Sector")
        if not sec_name:
            continue
        isym = (SECTOR_INDEX_DEFAULTS.get(sec_name) or {}).get("sym")
        chg_v = idx_chg_map.get(isym) if (isym and isym in idx_chg_map) else s.get("Avg_Chg_Pct", 0.0)
        flow_v = s.get("Net_Money_Flow_Cr", 0.0)
        per_v = s.get("Avg_Flow_Per_Stock_Cr", 0.0)
        sec_snap[sec_name] = [round(float(chg_v or 0.0), 2), round(float(flow_v or 0.0), 1), round(float(per_v or 0.0), 2)]

    snap = {"t": slot_hhmm, "i": idx_snap, "s": sec_snap}
    day_list = [x for x in (days_map.get(today_iso) or []) if isinstance(x, dict) and x.get("t")]
    by_t = {x["t"]: x for x in day_list}
    by_t[slot_hhmm] = snap
    sorted_snaps = [by_t[k] for k in sorted(by_t.keys()) if nse_o <= k <= max_rec_hhmm]
    days_map[today_iso] = sorted_snaps

    # Retain strictly the latest 30 trading days
    all_dates = sorted(days_map.keys())
    if len(all_dates) > max_days:
        for old_d in all_dates[:-max_days]:
            days_map.pop(old_d, None)

    hist["version"] = VERSION
    hist["max_days"] = max_days
    hist["updated_at_ist"] = fmt_ist_short(now_dt)
    safe_save_json(SENTIMENT_HISTORY_FILE, hist, compact=True)
    return len(sorted_snaps)

def _is_mcx_signal_row(s):
    if not isinstance(s, dict):
        return False
    cat = str(s.get("Option_Category") or "").strip().upper()
    sym = str(s.get("Symbol") or "").strip().upper()
    tp  = str(s.get("Type") or "").strip().upper()
    if cat == "MCX" or "(MCX)" in sym or tp == "COMMODITY":
        return True
    return sym.startswith(("GOLD ", "GOLDM ", "CRUDEOIL ", "CRUDEOILM ", "NATURALGAS ", "NATGASMINI "))

def _dedup_signal_list(rows):
    seen = set()
    out = []
    for s in (rows or []):
        if not isinstance(s, dict):
            continue
        k = str(s.get("Signal_ID") or "").strip() or f"{s.get('Symbol','')}|{s.get('Side','')}|{s.get('Candle_IST','')}|{s.get('Created_TS','')}"
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
    return out

def _row_matches_disp_date(s, today_disp, today_iso):
    d_ist = str(s.get("Date_IST") or "").strip()
    if d_ist:
        return d_ist == today_disp
    d_iso = str(s.get("date_iso") or "").strip()
    if d_iso:
        return d_iso == today_iso
    c_ts = s.get("Created_TS") or s.get("ts")
    if c_ts:
        try:
            dt = datetime.fromtimestamp(float(c_ts) / 1000.0, tz=IST)
            return dt.strftime("%Y-%m-%d") == today_iso
        except Exception:
            pass
    c_ist = str(s.get("Candle_IST") or s.get("Timestamp_IST") or "").strip()
    if c_ist.startswith(today_disp[:6]):
        return True
    return False

def update_signals_archive(now_dt, cfg, hol_info, signals_5m, oi_signals, apex_pulse_signals, signals_1h, max_days=30):
    """Persist daily rolling 30-day archive for Active Signals (5M+OI), Apex Pulse, and 1D Swing."""
    today_iso = now_dt.strftime("%Y-%m-%d")
    today_disp = now_dt.strftime("%d-%b-%Y")
    is_special = bool((hol_info or {}).get("special_override"))
    is_hol = bool((hol_info or {}).get("is_holiday"))
    hol_type = str((hol_info or {}).get("type") or "").upper()
    is_weekday = now_dt.weekday() < 5
    is_nse_td = is_special or (is_weekday and not is_hol)
    is_mcx_td = is_special or (is_weekday and (not is_hol or hol_type == "NSE_ONLY"))

    arch = safe_load_json(SIGNALS_ARCHIVE_FILE, {})
    if not isinstance(arch, dict) or not isinstance(arch.get("days"), dict):
        arch = {"version": VERSION, "max_days": max_days, "days": {}}
    days_map = arch["days"]

    act_nse_raw = _dedup_signal_list(list(oi_signals or []) + [s for s in (signals_5m or []) if not _is_mcx_signal_row(s)])
    act_mcx_raw = _dedup_signal_list([s for s in (signals_5m or []) if _is_mcx_signal_row(s)])
    apex_raw    = _dedup_signal_list(list(apex_pulse_signals or []))
    swg_nse_raw = _dedup_signal_list([s for s in (signals_1h or []) if not _is_mcx_signal_row(s)])
    swg_mcx_raw = _dedup_signal_list([s for s in (signals_1h or []) if _is_mcx_signal_row(s)])

    act_nse = [s for s in act_nse_raw if _row_matches_disp_date(s, today_disp, today_iso)]
    act_mcx = [s for s in act_mcx_raw if _row_matches_disp_date(s, today_disp, today_iso)]
    apex_td = [s for s in apex_raw if _row_matches_disp_date(s, today_disp, today_iso)]

    existing = days_map.get(today_iso) if isinstance(days_map.get(today_iso), dict) else {}
    day_entry = dict(existing) if existing else {"date_disp": today_disp}
    day_entry["date_disp"] = today_disp
    changed = False

    if is_nse_td or act_nse or apex_td:
        if act_nse or not day_entry.get("active_nse"):
            day_entry["active_nse"] = act_nse
            changed = True
        if apex_td or not day_entry.get("apex_pulse"):
            day_entry["apex_pulse"] = apex_td
            changed = True
        if swg_nse_raw or not day_entry.get("swing_nse"):
            day_entry["swing_nse"] = swg_nse_raw
            changed = True

    if is_mcx_td or act_mcx:
        if act_mcx or not day_entry.get("active_mcx"):
            day_entry["active_mcx"] = act_mcx
            changed = True
        if swg_mcx_raw or not day_entry.get("swing_mcx"):
            day_entry["swing_mcx"] = swg_mcx_raw
            changed = True

    has_any = any(bool(day_entry.get(k)) for k in ("active_nse", "active_mcx", "apex_pulse", "swing_nse", "swing_mcx"))
    if changed and (has_any or is_nse_td or is_mcx_td):
        days_map[today_iso] = day_entry
        all_dates = sorted(days_map.keys())
        if len(all_dates) > max_days:
            for old_d in all_dates[:-max_days]:
                days_map.pop(old_d, None)
        arch["version"] = VERSION
        arch["max_days"] = max_days
        arch["updated_at_ist"] = fmt_ist_full()
        safe_save_json(SIGNALS_ARCHIVE_FILE, arch, compact=True)
    return len(days_map)

# ==================== JOURNAL LOAD / SAVE (BACKFILL, REAL DATE, DEDUP, INITIAL_SL) ====================
def _infer_strategy_name(row):
    if row.get("Strategy"):
        return row["Strategy"]
    sid = str(row.get("Signal_ID") or "")
    for pfx, name in STRAT_PREFIX_MAP.items():
        if sid.upper().startswith(pfx + "|"):
            return name
    note = str(row.get("Alert_Note") or "")
    if "Red Bar" in note:
        return "Red Bar Strategy"
    if "Early Bird" in note:
        return "Early Bird Strategy"
    if "Apex" in note or sid.upper().startswith(("APX|", "APEX_PULSE|")):
        return "Apex Pulse Strategy"
    if "Mid-Day" in note or "Mid Day" in note:
        return "Mid-Day Strategy"
    return "MoneyFlow Pro 1D" if str(row.get("Timeframe") or "").upper() == "1D" else "Active Signal"

def load_journal_rows():
    if not os.path.exists(JOURNAL_FILE):
        return []
    try:
        with open(JOURNAL_FILE, "r", encoding="utf-8", newline="") as f:
            rows = [dict(row) for row in csv.DictReader(f)]
            for r in rows:
                if not r.get("Initial_SL"):
                    r["Initial_SL"] = r.get("SL", "")
                if not r.get("Strategy"):
                    r["Strategy"] = _infer_strategy_name(r)
                if not r.get("Trade_Tag"):
                    r["Trade_Tag"] = "Paper"
                if not r.get("TP3"):
                    try:
                        _t1, _t2 = float(r.get("TP1") or 0), float(r.get("TP2") or 0)
                        if _t1 > 0 and _t2 > 0:
                            r["TP3"] = round(_t2 + (_t2 - _t1), 2)
                    except Exception:
                        pass
                if not r.get("EOD_Max_Move_Pts"):
                    r["EOD_Max_Move_Pts"] = r.get("Max_Move_Pts", "")
                if not r.get("TSL_Active"):
                    r["TSL_Active"] = "No"
                if not r.get("Signal_Time_IST"):
                    r["Signal_Time_IST"] = r.get("Candle_Time_IST", "")
                if not r.get("Exit_Reason"):
                    _is_op = str(r.get("Trade_Open") or "").lower() != "no" and str(r.get("Entry_Status") or "").upper() not in ("SL HIT","BE EXIT","TSL EXIT","EMA10 EXIT","EOD CLOSED","EXPIRED")
                    _pk_m = re.search(r"(\d+)", str(r.get("Peak_TP") or r.get("Entry_Status") or ""))
                    _h_num = int(_pk_m.group(1)) if (_pk_m and ("TP" in str(r.get("Peak_TP") or "") or str(r.get("Entry_Status") or "").upper().startswith("TP "))) else 0
                    r["Exit_Reason"] = _infer_exit_reason(r.get("Entry_Status"), r.get("EOD_PnL_Pts"), _is_op, _h_num, str(r.get("Breakeven_SL") or "") == "Yes", eod_sqoff=(str(r.get("Entry_Status") or "").upper() == "EOD CLOSED"))
                if not r.get("Hold_Minutes") and r.get("Entry_Time_IST") and r.get("Exit_Time_IST"):
                    _de = _parse_ist_dt_any(r.get("Entry_Time_IST"))
                    _dx = _parse_ist_dt_any(r.get("Exit_Time_IST"))
                    if _de and _dx and _dx >= _de:
                        _hm = max(1, int(round((_dx - _de).total_seconds() / 60.0)))
                        r["Hold_Minutes"] = _hm
                        r["Hold_Duration"] = _fmt_hold_dur(_hm)
                elif r.get("Hold_Minutes") and not r.get("Hold_Duration"):
                    r["Hold_Duration"] = _fmt_hold_dur(r.get("Hold_Minutes"))
            return rows
    except Exception as e:
        print(f"[Journal] Read error: {e}")
        return []

APEX_OPT_INDICES = {"NIFTY 50", "BANK NIFTY", "SENSEX"}

def archive_monthly_journal_snapshot(rows, now_dt=None):
    """Archives journal rows by YYYY-MM into monthly_journals_archive.json."""
    if not rows:
        return
    dt = now_dt or now_ist()
    arch_file = "monthly_journals_archive.json"
    arch = safe_load_json(arch_file, {"months": {}})
    if not isinstance(arch, dict):
        arch = {"months": {}}
    months = arch.setdefault("months", {})
    by_ym = {}
    for r in rows:
        d_str = str(r.get("Date_IST") or "").strip()
        ym = dt.strftime("%Y-%m")
        for fmt in ("%d-%b-%Y", "%Y-%m-%d"):
            try:
                ym = datetime.strptime(d_str, fmt).strftime("%Y-%m")
                break
            except Exception:
                pass
        by_ym.setdefault(ym, []).append(r)
    for ym, m_rows in by_ym.items():
        months[ym] = {"month": ym, "count": len(m_rows), "updated_at_ist": fmt_ist_full(dt), "rows": m_rows[:1200]}
    arch["updated_at_ist"] = fmt_ist_full(dt)
    safe_save_json(arch_file, arch, compact=True)

def save_journal_rows(rows):
    tmp = f"{JOURNAL_FILE}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=JOURNAL_COLUMNS, extrasaction="ignore")
            w.writeheader()
            for r in rows[:2500]:
                clean = {col: ("" if r.get(col) is None else r.get(col)) for col in JOURNAL_COLUMNS}
                w.writerow(clean)
        os.replace(tmp, JOURNAL_FILE)
        archive_monthly_journal_snapshot(rows)
    except Exception as e:
        print(f"[Journal] Write error: {e}")

def sync_trade_journal(existing_rows, signals_5m, signals_1h, cfg, apex_signals=None):
    by_id, by_sig_tuple = {}, {}
    for r in existing_rows:
        sid = r.get("Signal_ID")
        if sid:
            by_id[sid] = r
        tup = (r.get("Date_IST", ""), r.get("Candle_Time_IST", ""), r.get("Timeframe", ""), r.get("Symbol", ""), r.get("Side", ""))
        if all(tup):
            by_sig_tuple[tup] = r

    fallback_date_ist = now_ist().strftime("%d-%b-%Y")
    logged_now = fmt_ist_short()
    new_rows, tg_alerts = [], []

    send_hu = bool(cfg.get("send_headsup_alerts", False))
    send_st = bool(cfg.get("send_status_alerts", True))
    ai_on = bool(cfg.get("ai_ml_enabled", True))
    stealth_mode = (str(cfg.get("ai_ml_mode", "SHADOW")).upper() == "STEALTH_FILTER")
    strats_cfg = cfg.get("strategies") or {}

    def queue_tg_if_needed(sig, row, is_new):
        # Strictly send ONLY signals visible to portal users (Stealth AI + ADX/RVOL quality guard)
        if ai_on and stealth_mode and sig.get("AI_Stealth_Block") is True:
            return
        _sk_tg = str(sig.get("Strategy_Key") or "").lower()
        _is_apx_tg = (_sk_tg == "apex_pulse") or str(sig.get("Signal_ID") or "").upper().startswith(("APX|", "APEX_PULSE|"))
        if _is_apx_tg:
            _ra_tg = cfg.get("apex_min_adx")
            _rr_tg = cfg.get("apex_min_rvol")
            _min_adx_tg = float(_ra_tg) if _ra_tg not in (None, "") else float(cfg.get("min_adx", 20.0) if cfg.get("min_adx") is not None else 20.0)
            _min_rv_tg  = float(_rr_tg) if _rr_tg not in (None, "") else float(cfg.get("min_rvol", 1.5) if cfg.get("min_rvol") is not None else 1.5)
        else:
            _min_adx_tg = float(cfg.get("min_adx", 20.0) if cfg.get("min_adx") is not None else 20.0)
            _min_rv_tg  = float(cfg.get("min_rvol", 1.5) if cfg.get("min_rvol") is not None else 1.5)
        if _min_adx_tg > 0 and sig.get("ADX") not in (None, ""):
            try:
                if float(sig["ADX"]) < _min_adx_tg:
                    return
            except Exception:
                pass
        if _min_rv_tg > 0 and sig.get("R_Factor") not in (None, ""):
            try:
                if float(sig["R_Factor"]) < _min_rv_tg:
                    return
            except Exception:
                pass
        st = str(sig.get("Entry_Status") or "PENDING_5EMA").upper()
        tr_open = str(sig.get("Trade_Open") or "Yes").lower() != "no"
        prev_sent = str(row.get("Telegram_Sent") or "")
        is_tsl_close_alert = False
        st_is_milestone = st.startswith("TP ") or st in ("SL HIT", "BE EXIT", "TSL EXIT", "EMA10 EXIT")
        if is_new:
            should = (st == "ENTERED") or (send_hu and st in ("PENDING_5EMA", "WAIT 5 EMA"))
        else:
            should = False
            if st == "ENTERED" and "SENT:ENTERED" not in prev_sent:
                should = True
            elif send_st and st_is_milestone and f"SENT:{st}" not in prev_sent:
                should = True
            elif send_st and (not tr_open) and st.startswith("TP ") and "SENT:TSL_CLOSED" not in prev_sent:
                should = True
                is_tsl_close_alert = True
        if not should:
            return
        sk = sig.get("Strategy_Key", "")
        scfg = strats_cfg.get(sk, {})
        strat_label = sig.get("Strategy", "Pro Setup") if scfg.get("show_name_to_users", True) else "Pro Setup"
        emoji = "🟢" if sig.get("Side") == "BUY" else "🔴"
        sym_raw = str(sig.get("Symbol") or "")
        tf_raw = str(sig.get("Timeframe") or "5M").upper()
        is_mcx_sig = _is_mcx_row(sig)
        tab_slug = "swing" if tf_raw == "1D" else ("apex" if str(sig.get("Signal_ID") or "").upper().startswith("APX|") else "active")
        mkt_slug = "MCX" if is_mcx_sig else "NSE"
        deep_url = f"{PORTAL_URL}/?tab={tab_slug}&mkt={mkt_slug}&sym={quote(sym_raw)}"

        # Compute Achieved R-Multiple & Hold Time for Exit / Target Alerts
        extra_res_line = ""
        if st_is_milestone:
            r_str = ""
            try:
                ep_v = float(sig.get("Entry_Price_5EMA") or sig.get("Signal_Price") or 0)
                sl_init_v = float(sig.get("Initial_SL") or sig.get("SL") or 0)
                pnl_v = sig.get("EOD_PnL_Pts")
                risk_v = abs(ep_v - sl_init_v)
                r_mult = None
                if risk_v > 0:
                    if st == "SL HIT":
                        r_mult = -1.0
                    elif st == "BE EXIT":
                        r_mult = (float(pnl_v) / risk_v) if (pnl_v not in ("", None)) else 0.0
                    elif ((not tr_open) or st in ("EMA10 EXIT", "TSL EXIT")) and pnl_v not in ("", None):
                        r_mult = float(pnl_v) / risk_v
                    elif st.startswith("TP "):
                        mv_v = float(sig.get("Max_Move_Pts") or 0)
                        if mv_v > 0:
                            r_mult = mv_v / risk_v
                if r_mult is not None:
                    r_mult = round(r_mult, 2)
                    if st == "BE EXIT" and abs(r_mult) < 0.05:
                        r_str = "🛡️ Result: `0.0R (Breakeven)`"
                    elif r_mult >= 0:
                        r_str = f"🎯 Result: `+{r_mult:g}R Achieved`"
                    else:
                        r_str = f"🛑 Result: `{r_mult:g}R`"
            except Exception:
                r_str = ""

            hold_str = ""
            try:
                ent_t = str(sig.get("Entry_Time_IST") or row.get("Entry_Time_IST") or sig.get("Candle_IST") or "").strip()
                ext_t = str(sig.get("Exit_Time_IST") or "").strip()
                def _parse_ist_dt(ts_s):
                    if not ts_s:
                        return None
                    yr = now_ist().year
                    for fmt_s, needs_yr in (("%d-%b %H:%M", True), ("%d-%b-%Y %H:%M", False), ("%Y-%m-%d %H:%M", False), ("%d-%b-%Y", False)):
                        try:
                            dt = datetime.strptime(ts_s, fmt_s)
                            if needs_yr:
                                dt = dt.replace(year=yr)
                            return dt.replace(tzinfo=IST)
                        except Exception:
                            continue
                    return None
                dt_ent = _parse_ist_dt(ent_t)
                dt_ext = _parse_ist_dt(ext_t) or now_ist()
                if dt_ent and dt_ext:
                    mins = max(1, int(round((dt_ext - dt_ent).total_seconds() / 60.0)))
                    if mins >= 1440:
                        hold_lbl = f"{mins // 1440}d {(mins % 1440) // 60}h"
                    elif mins >= 60:
                        hold_lbl = f"{mins // 60}h {mins % 60}m"
                    else:
                        hold_lbl = f"{mins}m"
                    hold_str = f"⏱️ Hold Time: `{hold_lbl}`"
            except Exception:
                hold_str = ""

            parts_ex = [p for p in (r_str, hold_str) if p]
            if parts_ex:
                extra_res_line = "\n" + " | ".join(parts_ex)

        sig_t_s = _short_hhmm(sig.get("Signal_Time_IST") or row.get("Signal_Time_IST") or sig.get("Candle_IST"))
        ent_t_s = _short_hhmm(sig.get("Entry_Time_IST") or row.get("Entry_Time_IST"))
        time_line = f"Sig: `{sig_t_s}`" + (f" → Ent: `{ent_t_s}`" if ent_t_s else "")
        ex_rsn = str(sig.get("Exit_Reason") or "").strip()
        st_disp = ex_rsn if (ex_rsn and (not tr_open or is_tsl_close_alert or st_is_milestone)) else (f"{st} (TSL ACTIVE)" if (tr_open and st.startswith("TP ")) else st)
        pk_mv_s = f" | Peak: `+{sig.get('Max_Move_Pts')} pts`" if float(sig.get("Max_Move_Pts") or 0) > 0 else ""
        tp3_s = f" | TP3: `{sig.get('TP3')}`" if sig.get("TP3") not in (None, "") else ""
        tp_hits_s = f"\nTargets Hit: `{str(sig.get('TP_Hits_Pts')).replace('|', ' | ')}`" if sig.get("TP_Hits_Pts") else ""
        sl_lbl = "TSL" if str(sig.get("TSL_Active") or "") == "Yes" else "SL"
        msg_txt = (
            f"{emoji} *{esc_md(sym_raw)}* — *{esc_md(sig.get('Side'))}* ({tf_raw})\n"
            f"Status: `{st_disp}` | Grade: `{sig.get('Setup_Grade','B')} {sig.get('Setup_Score','')}`{pk_mv_s}\n"
            f"{time_line}{extra_res_line}{tp_hits_s}\n"
            f"Entry: `{sig.get('Entry_Price_5EMA','')}` | {sl_lbl}: `{sig.get('SL','')}` | TP1: `{sig.get('TP1','')}` | TP2: `{sig.get('TP2','')}`{tp3_s}\n"
            f"Strategy: _{esc_md(strat_label)}_ | Sector: {esc_md(sig.get('Sector','—'))}"
        )
        tg_alerts.append({
            "text": msg_txt,
            "url": deep_url,
            "btn_text": f"🚀 View {sym_raw[:18]} Live",
        })
        tok_add = "SENT:TSL_CLOSED" if is_tsl_close_alert else f"SENT:{st}"
        row["Telegram_Sent"] = f"{prev_sent};{tok_add}" if prev_sent else tok_add

    apx_seen_day_sym = set()
    for _jr0 in existing_rows:
        _sid0 = str(_jr0.get("Signal_ID") or "").upper()
        if _sid0.startswith(("APX|", "APEX_PULSE|")):
            apx_seen_day_sym.add((_jr0.get("Date_IST", ""), str(_jr0.get("Symbol", "")).upper(), str(_jr0.get("Side", "")).upper(), str(_jr0.get("Timeframe", "5M")).upper()))
    combined = list(signals_5m) + list(apex_signals or []) + list(signals_1h)
    combined.sort(key=lambda s: (0 if str(s.get("Signal_ID") or "").upper().startswith("APEX_PULSE|") else 1, -int(s.get("Created_TS") or 0)))

    for s in combined:
        sid = s.get("Signal_ID")
        if not sid:
            continue
        real_date = s.get("Date_IST") or fallback_date_ist
        tup = (real_date, s.get("Candle_IST", ""), s.get("Timeframe", "5M"), s.get("Symbol", ""), s.get("Side", ""))
        apx_key = (real_date, str(s.get("Symbol", "")).upper(), str(s.get("Side", "")).upper(), str(s.get("Timeframe", "5M")).upper())
        sid_u = str(sid).upper()
        if sid_u.startswith("APX|") and apx_key in apx_seen_day_sym and sid not in by_id:
            continue
        if sid_u.startswith(("APX|", "APEX_PULSE|")):
            apx_seen_day_sym.add(apx_key)
        note_str = str(s.get("Alert_Note") or "")
        if ai_on and stealth_mode and s.get("AI_Stealth_Block") is True and "[STEALTH_BLOCK]" not in note_str:
            note_str = f"{note_str} [STEALTH_BLOCK]".strip()

        existing_row = by_id.get(sid) or (by_sig_tuple.get(tup) if all(tup) else None)
        if existing_row is not None:
            for col in ("Entry_Status","Entry_Price_5EMA","Entry_Time_IST","SL","Initial_SL","TP1","TP2","TP3","Peak_TP","Breakeven_SL","TSL_Active","Trade_Open","Max_Move_Pts","EOD_Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts","Exit_Time_IST","Signal_Time_IST","Exit_Reason","Hold_Minutes","Hold_Duration","TP_Hits_Pts"):
                val = s.get(col)
                if val is not None and val != "":
                    if col in ("Max_Move_Pts", "EOD_Max_Move_Pts"):
                        try:
                            prev_v = float(existing_row.get(col) or 0)
                            existing_row[col] = round(max(prev_v, float(val)), 2)
                        except Exception:
                            existing_row[col] = val
                    else:
                        existing_row[col] = val
            if not existing_row.get("Strategy"):
                existing_row["Strategy"] = s.get("Strategy", "")
            existing_row["Alert_Note"] = note_str
            queue_tg_if_needed(s, existing_row, is_new=False)
        else:
            row = {
                "Signal_ID": sid,
                "Date_IST": real_date,
                "Candle_Time_IST": s.get("Candle_IST", ""),
                "Logged_At_IST": logged_now,
                "Timeframe": s.get("Timeframe", "5M"),
                "Type": s.get("Type", "STOCK"),
                "Sector": s.get("Sector", ""),
                "Symbol": s.get("Symbol", ""),
                "Side": s.get("Side", ""),
                "Strategy": s.get("Strategy", ""),
                "Setup_Score": s.get("Setup_Score", ""),
                "Setup_Grade": s.get("Setup_Grade", ""),
                "Signal_Price": s.get("Signal_Price", ""),
                "Entry_Status": s.get("Entry_Status", "PENDING_5EMA"),
                "Entry_Price_5EMA": s.get("Entry_Price_5EMA", ""),
                "Entry_Time_IST": s.get("Entry_Time_IST", ""),
                "SL": s.get("SL", ""),
                "Initial_SL": s.get("Initial_SL") or s.get("SL", ""),
                "TP1": s.get("TP1", ""),
                "TP2": s.get("TP2", ""),
                "TP3": s.get("TP3", ""),
                "Peak_TP": s.get("Peak_TP", ""),
                "Breakeven_SL": s.get("Breakeven_SL", "No"),
                "TSL_Active": s.get("TSL_Active", "No"),
                "Trade_Open": s.get("Trade_Open", "Yes"),
                "Max_Move_Pts": s.get("Max_Move_Pts", 0.0),
                "EOD_Max_Move_Pts": s.get("EOD_Max_Move_Pts", s.get("Max_Move_Pts", 0.0)),
                "Dist_To_TP1_Before_SL": s.get("Dist_To_TP1_Before_SL", ""),
                "EOD_PnL_Pts": s.get("EOD_PnL_Pts", ""),
                "Exit_Time_IST": s.get("Exit_Time_IST", ""),
                "Signal_Time_IST": s.get("Signal_Time_IST", s.get("Candle_IST", "")),
                "Exit_Reason": s.get("Exit_Reason", ""),
                "Hold_Minutes": s.get("Hold_Minutes", ""),
                "Hold_Duration": s.get("Hold_Duration", ""),
                "TP_Hits_Pts": s.get("TP_Hits_Pts", ""),
                "R_Factor": s.get("R_Factor", ""),
                "ADX": s.get("ADX", ""),
                "Telegram_Sent": "",
                "Trade_Tag": "Paper",
                "Alert_Note": note_str,
            }
            queue_tg_if_needed(s, row, is_new=True)
            new_rows.append(row)
            by_id[sid] = row
            if all(tup):
                by_sig_tuple[tup] = row

    merged = new_rows + existing_rows
    save_journal_rows(merged)
    return merged, tg_alerts

# ==================== LEVEL 1 STEALTH AI BRAIN (0.75R NEAR-MISS SYNCED) ====================
def _time_bucket(ct_str):
    m = re.search(r"(\d{1,2}):(\d{2})", str(ct_str or ""))
    if not m:
        return "Other"
    hhmm = int(m.group(1)) * 60 + int(m.group(2))
    if hhmm < 630:
        return "09:15-10:30"
    if hhmm < 720:
        return "10:30-12:00"
    if hhmm < 810:
        return "12:00-13:30"
    if hhmm <= 930:
        return "13:30-15:30"
    return "MCX Evening"

def _gather_all_closed_trades(journal_rows, extra_rows=None):
    """Collects deduplicated closed trades from trade_journal.csv + signals_archive_30d.json (Active 5M, Apex Pulse, OI, 1D Swing)."""
    seen = set()
    out = []
    sources = [list(journal_rows or [])]
    arch = safe_load_json(SIGNALS_ARCHIVE_FILE, {})
    if isinstance(arch, dict) and isinstance(arch.get("days"), dict):
        for _, d_obj in sorted(arch["days"].items()):
            if not isinstance(d_obj, dict):
                continue
            for bucket in ("active_nse", "active_mcx", "apex_pulse", "swing_nse", "swing_mcx"):
                if isinstance(d_obj.get(bucket), list):
                    sources.append(d_obj[bucket])
    if extra_rows:
        sources.append(list(extra_rows))
    for grp in sources:
        for r in grp:
            if not isinstance(r, dict):
                continue
            sid = str(r.get("Signal_ID") or "").strip()
            if not sid:
                sid = f"{r.get('Date_IST','')}|{r.get('Symbol','')}|{r.get('Side','')}|{r.get('Candle_Time_IST','')}"
            if sid in seen:
                continue
            st = str(r.get("Entry_Status") or "").upper()
            if not (st.startswith("TP ") or st in ("SL HIT", "BE EXIT", "TSL EXIT", "EMA10 EXIT", "EOD CLOSED")):
                continue
            seen.add(sid)
            out.append(r)
    return out

def _trade_sort_ts(r):
    dt = _parse_ist_dt_any(r.get("Entry_Time_IST") or r.get("Signal_Time_IST") or r.get("Candle_Time_IST") or r.get("Date_IST"))
    return dt.timestamp() if dt is not None else 0.0

def _trade_outcome_label(r, cfg=None):
    """Returns (label_y, gross_r, net_r, gross_pnl_pts, net_pnl_pts, cost_pts) or None if unparseable."""
    st = str(r.get("Entry_Status") or "").upper()
    ep_raw = str(r.get("Entry_Price_5EMA") or r.get("Signal_Price") or r.get("LTP") or "").strip()
    sl_raw = str(r.get("Initial_SL") or r.get("SL") or "").strip()
    try:
        ep = float(ep_raw) if ep_raw else 0.0
    except Exception:
        ep = 0.0
    try:
        sl0 = float(sl_raw) if sl_raw else 0.0
    except Exception:
        sl0 = 0.0
    rk = abs(ep - sl0)
    raw_pnl = r.get("EOD_PnL_Pts")
    if raw_pnl in ("", None):
        return None
    try:
        gross_pnl = float(raw_pnl)
    except Exception:
        return None
    if math.isnan(gross_pnl):
        return None
    cost_pts = float(r.get("Est_Cost_Pts")) if r.get("Est_Cost_Pts") not in ("", None) else calc_trade_cost_pts(ep, r.get("Type", "STOCK"), _is_mcx_row(r), r.get("Timeframe", "5M"), cfg)
    net_pnl = gross_pnl - cost_pts
    gross_r = max(-5.0, min(15.0, gross_pnl / rk)) if rk > 0 else (1.0 if gross_pnl > 0 else (-1.0 if gross_pnl < 0 else 0.0))
    net_r = max(-5.5, min(15.0, net_pnl / rk)) if rk > 0 else (1.0 if net_pnl > 0 else (-1.0 if net_pnl < 0 else 0.0))
    is_win = 1 if (st.startswith("TP ") or st in ("TSL EXIT", "EMA10 EXIT") or net_pnl > 0) and st != "SL HIT" else 0
    return is_win, round(gross_r, 3), round(net_r, 3), round(gross_pnl, 2), round(net_pnl, 2), round(cost_pts, 2)

def extract_meta_features(r, vix_level=15.0, vix_chg=0.0):
    """13-dim numeric feature vector for Logistic / LightGBM Meta-Labeling (works for NSE & MCX, legacy rows safe)."""
    def _num(k, default):
        v = r.get(k)
        if v in ("", None):
            return float(default)
        try:
            f = float(v)
            return float(default) if (math.isnan(f) or math.isinf(f)) else f
        except Exception:
            return float(default)
    ep = _num("Entry_Price_5EMA", _num("Signal_Price", 100.0))
    sl0 = _num("Initial_SL", _num("SL", ep * 0.99))
    risk_pct = (abs(ep - sl0) / ep * 100.0) if ep > 0 else 0.8
    risk_pct = max(0.05, min(10.0, risk_pct))
    adx = max(0.0, min(80.0, _num("ADX", 22.0)))
    adx_slope = max(-20.0, min(20.0, _num("ADX_Slope", 0.0)))
    rvol = max(0.1, min(15.0, _num("R_Factor", 1.5)))
    body_r = max(0.0, min(1.0, _num("Body_Ratio", 0.55)))
    pdh_r = max(0.0, min(5.0, _num("PDH_PDL_R", 3.0)))
    ct_str = str(r.get("Candle_Time_IST") or r.get("Candle_IST") or r.get("Signal_Time_IST") or "")
    m = re.search(r"(\d{1,2}):(\d{2})", ct_str)
    mins = (int(m.group(1)) * 60 + int(m.group(2))) if m else 660
    ang = 2.0 * math.pi * (mins / 1440.0)
    is_mcx = 1.0 if _is_mcx_row(r) else 0.0
    is_buy = 1.0 if str(r.get("Side") or "BUY").upper() == "BUY" else 0.0
    sk = str(r.get("Strategy_Key") or r.get("Signal_ID") or "").upper()
    is_apx_oi = 1.0 if ("APEX" in sk or "APX|" in sk or sk.startswith("OI|") or sk.startswith("OI_")) else 0.0
    is_1d = 1.0 if str(r.get("Timeframe") or "5M").upper() == "1D" else 0.0
    vl = max(8.0, min(60.0, float(vix_level or 15.0)))
    return [adx, adx_slope, rvol, body_r, risk_pct, pdh_r, math.sin(ang), math.cos(ang), is_mcx, is_buy, is_apx_oi, is_1d, vl]

META_FEATURE_NAMES = [
    "adx", "adx_slope", "rvol", "body_ratio", "risk_pct", "pdh_pdl_r",
    "time_sin", "time_cos", "is_mcx", "is_buy", "is_apex_or_oi", "is_1d", "vix_level"
]

def _sigmoid(z):
    z = np.clip(z, -35.0, 35.0)
    return 1.0 / (1.0 + np.exp(-z))

def _roc_auc_score(y_true, y_prob):
    """Exact rank-based ROC AUC in pure NumPy (zero sklearn dependency)."""
    y = np.asarray(y_true, dtype=float)
    p = np.asarray(y_prob, dtype=float)
    pos = y == 1.0
    neg = y == 0.0
    n_pos, n_neg = int(pos.sum()), int(neg.sum())
    if n_pos == 0 or n_neg == 0:
        return 0.5
    order = np.argsort(p)
    ranks = np.empty_like(order, dtype=float)
    ranks[order] = np.arange(1, len(p) + 1, dtype=float)
    _, inv, counts = np.unique(p, return_inverse=True, return_counts=True)
    if np.any(counts > 1):
        rank_sums = np.bincount(inv, weights=ranks)
        avg_ranks = rank_sums / counts
        ranks = avg_ranks[inv]
    auc = (ranks[pos].sum() - n_pos * (n_pos + 1) / 2.0) / float(n_pos * n_neg)
    return round(float(max(0.0, min(1.0, auc))), 3)

def _fit_logistic_l2(X_tr, y_tr, l2=2.0, lr=0.12, steps=600):
    """Pure-NumPy L2-regularized Logistic Regression with z-score standardization."""
    mean = X_tr.mean(axis=0)
    std = X_tr.std(axis=0)
    std = np.where(std < 1e-6, 1.0, std)
    Xs = (X_tr - mean) / std
    n, d = Xs.shape
    w = np.zeros(d, dtype=float)
    p0 = float(np.clip(y_tr.mean(), 0.05, 0.95))
    b = float(math.log(p0 / (1.0 - p0)))
    for _ in range(steps):
        p = _sigmoid(Xs @ w + b)
        err = p - y_tr
        gw = (Xs.T @ err) / n + (l2 / n) * w
        gb = float(err.mean())
        w -= lr * gw
        b -= lr * gb
    return {"mean": mean, "std": std, "w": w, "b": b}

def _predict_logistic(model, X):
    Xs = (X - model["mean"]) / model["std"]
    return _sigmoid(Xs @ model["w"] + model["b"])

def train_and_eval_meta_labeler(closed_rows, cfg, vix_level=15.0):
    """
    Trains Meta-Labeler P(TP1 before SL) when closed_trades >= meta_min_closed_trades (default 200).
    Uses chronological 70/30 train/OOS split (zero leakage).
    Tries LightGBM first if installed; always falls back cleanly to pure-NumPy L2 Logistic Regression.
    """
    min_n = int(cfg.get("meta_min_closed_trades", 200) or 200)
    thr = float(cfg.get("meta_prob_threshold", 0.58) or 0.58)
    ordered = sorted(closed_rows, key=_trade_sort_ts)
    Xs, ys, rs = [], [], []
    for r in ordered:
        lab = _trade_outcome_label(r, cfg)
        if lab is None:
            continue
        ys.append(lab[0])
        rs.append(lab[2])
        Xs.append(extract_meta_features(r, vix_level=vix_level))
    n_tot = len(ys)
    if n_tot < min_n:
        return {"active": False, "engine": "Bayesian Quant (Collecting)", "sample_count": n_tot, "required": min_n}, None
    X_arr = np.asarray(Xs, dtype=float)
    y_arr = np.asarray(ys, dtype=float)
    r_arr = np.asarray(rs, dtype=float)
    split = max(int(n_tot * 0.70), min(n_tot - 20, 140))
    X_tr, y_tr = X_arr[:split], y_arr[:split]
    X_te, y_te, r_te = X_arr[split:], y_arr[split:], r_arr[split:]
    if len(np.unique(y_tr)) < 2 or len(np.unique(y_te)) < 2:
        return {"active": False, "engine": "Bayesian Quant (Single Class)", "sample_count": n_tot, "required": min_n}, None

    log_m = _fit_logistic_l2(X_tr, y_tr, l2=3.0)
    log_p = _predict_logistic(log_m, X_te)
    log_auc = _roc_auc_score(y_te, log_p)

    best_name = "Logistic-L2 (NumPy)"
    best_model = log_m
    best_p = log_p
    best_auc = log_auc
    best_kind = "logistic"

    try:
        import lightgbm as lgb
        lgb_clf = lgb.LGBMClassifier(
            n_estimators=80, max_depth=3, learning_rate=0.05, min_child_samples=20,
            subsample=0.8, colsample_bytree=0.8, reg_lambda=2.0, random_state=42, verbose=-1
        )
        lgb_clf.fit(X_tr, y_tr)
        lgb_p = lgb_clf.predict_proba(X_te)[:, 1]
        lgb_auc = _roc_auc_score(y_te, lgb_p)
        if lgb_auc >= log_auc:
            best_name = "LightGBM"
            best_model = lgb_clf
            best_p = lgb_p
            best_auc = lgb_auc
            best_kind = "lightgbm"
    except Exception:
        pass

    oos_acc = round(float(((best_p >= 0.5).astype(float) == y_te).mean() * 100.0), 1)
    oos_brier = round(float(np.mean((best_p - y_te) ** 2)), 4)
    mask = best_p >= thr
    oos_wr_all = round(float(y_te.mean() * 100.0), 1)
    oos_wr_filt = round(float(y_te[mask].mean() * 100.0), 1) if mask.any() else None
    oos_avg_r_filt = round(float(r_te[mask].mean()), 3) if mask.any() else None

    meta_info = {
        "active": True,
        "engine": best_name,
        "kind": best_kind,
        "sample_count": n_tot,
        "train_count": int(len(y_tr)),
        "oos_count": int(len(y_te)),
        "threshold": thr,
        "oos_auc": best_auc,
        "oos_acc_pct": oos_acc,
        "oos_brier": oos_brier,
        "oos_wr_baseline_pct": oos_wr_all,
        "oos_wr_filtered_pct": oos_wr_filt,
        "oos_filtered_trades": int(mask.sum()),
        "oos_avg_net_r_filtered": oos_avg_r_filt,
        "updated_at_ist": fmt_ist_short(),
    }
    if best_kind == "logistic":
        meta_info["feature_weights"] = {META_FEATURE_NAMES[i]: round(float(best_model["w"][i]), 4) for i in range(len(META_FEATURE_NAMES))}
        safe_save_json(META_MODEL_FILE, {
            **meta_info,
            "mean": [round(float(x), 6) for x in best_model["mean"].tolist()],
            "std": [round(float(x), 6) for x in best_model["std"].tolist()],
            "w": [round(float(x), 6) for x in best_model["w"].tolist()],
            "b": round(float(best_model["b"]), 6),
        })
    else:
        safe_save_json(META_MODEL_FILE, meta_info)
    return meta_info, (best_kind, best_model)

def _summarize_trade_metrics(items):
    """Computes Gross & Net Win Rate, Profit Factor, Expectancy (R), Total R, Max Drawdown (R)."""
    if not items:
        return {"trades": 0, "wins": 0, "losses": 0, "wr_pct": 0.0, "gross_total_r": 0.0, "net_total_r": 0.0, "avg_net_r": 0.0, "gross_pf": 0.0, "net_pf": 0.0, "max_dd_r": 0.0}
    wins = sum(1 for x in items if x["y"] == 1)
    losses = len(items) - wins
    gw_g = sum(x["gr"] for x in items if x["gr"] > 0)
    gl_g = sum(abs(x["gr"]) for x in items if x["gr"] < 0)
    gw_n = sum(x["nr"] for x in items if x["nr"] > 0)
    gl_n = sum(abs(x["nr"]) for x in items if x["nr"] < 0)
    eq, peak, max_dd = 0.0, 0.0, 0.0
    for x in items:
        eq += x["nr"]
        if eq > peak:
            peak = eq
        dd = peak - eq
        if dd > max_dd:
            max_dd = dd
    return {
        "trades": len(items),
        "wins": wins,
        "losses": losses,
        "wr_pct": round((wins / len(items)) * 100.0, 1),
        "gross_total_r": round(sum(x["gr"] for x in items), 2),
        "net_total_r": round(sum(x["nr"] for x in items), 2),
        "avg_net_r": round(sum(x["nr"] for x in items) / len(items), 3),
        "gross_pf": round(gw_g / gl_g, 2) if gl_g > 0 else (99.9 if gw_g > 0 else 0.0),
        "net_pf": round(gw_n / gl_n, 2) if gl_n > 0 else (99.9 if gw_n > 0 else 0.0),
        "max_dd_r": round(max_dd, 2),
    }

def run_walk_forward_backtest(journal_rows, cfg, max_trades=400, is_ratio=0.70, vix_level=15.0):
    """
    Chronological Walk-Forward Out-of-Sample Backtest (up to max_trades=400, with slippage + brokerage/STT/CTT).
    Splits data into 70% In-Sample / 30% Out-of-Sample plus 3 rolling expanding folds.
    Reports NSE, MCX, and Combined Net-of-Cost metrics.
    """
    all_closed = _gather_all_closed_trades(journal_rows)
    all_closed.sort(key=_trade_sort_ts)
    lim = max(10, int(max_trades or cfg.get("wf_max_trades", 400) or 400))
    subset = all_closed[-lim:]
    parsed = []
    for r in subset:
        lab = _trade_outcome_label(r, cfg)
        if lab is None:
            continue
        parsed.append({
            "row": r, "y": lab[0], "gr": lab[1], "nr": lab[2],
            "gp": lab[3], "np": lab[4], "cost": lab[5],
            "is_mcx": _is_mcx_row(r),
            "feats": extract_meta_features(r, vix_level=vix_level),
        })
    n = len(parsed)
    if n < 10:
        return {"ok": False, "reason": f"Only {n} closed trades available (need >= 10).", "trades_found": n, "max_trades": lim}
    ratio = max(0.5, min(0.85, float(is_ratio or 0.70)))
    split = int(n * ratio)
    is_set, oos_set = parsed[:split], parsed[split:]

    fold_reports = []
    if n >= 30:
        step = max(1, (n - int(n * 0.40)) // 3)
        for fi in range(3):
            tr_end = int(n * 0.40) + fi * step
            te_end = n if fi == 2 else min(n, tr_end + step)
            tr_f, te_f = parsed[:tr_end], parsed[tr_end:te_end]
            if len(tr_f) < 10 or not te_f:
                continue
            X_tr = np.asarray([x["feats"] for x in tr_f], dtype=float)
            y_tr = np.asarray([x["y"] for x in tr_f], dtype=float)
            X_te = np.asarray([x["feats"] for x in te_f], dtype=float)
            if len(np.unique(y_tr)) >= 2:
                mdl = _fit_logistic_l2(X_tr, y_tr, l2=3.0, steps=400)
                probs = _predict_logistic(mdl, X_te)
                thr = float(cfg.get("meta_prob_threshold", 0.58) or 0.58)
                filt = [te_f[i] for i in range(len(te_f)) if probs[i] >= thr]
            else:
                filt = list(te_f)
            fold_reports.append({
                "fold": fi + 1,
                "train_n": len(tr_f),
                "oos_baseline": _summarize_trade_metrics(te_f),
                "oos_filtered": _summarize_trade_metrics(filt),
            })

    report = {
        "ok": True,
        "generated_at_ist": fmt_ist_full(),
        "max_trades_cap": lim,
        "total_evaluated": n,
        "is_ratio": ratio,
        "in_sample": _summarize_trade_metrics(is_set),
        "out_of_sample": _summarize_trade_metrics(oos_set),
        "nse_all": _summarize_trade_metrics([x for x in parsed if not x["is_mcx"]]),
        "mcx_all": _summarize_trade_metrics([x for x in parsed if x["is_mcx"]]),
        "folds": fold_reports,
        "total_est_cost_pts": round(sum(x["cost"] for x in parsed), 2),
    }
    safe_save_json(WALK_FORWARD_FILE, report)
    return report

def _time_bucket(ct_str):
    m = re.search(r"(\d{1,2}):(\d{2})", str(ct_str or ""))
    if not m:
        return "Other"
    hhmm = int(m.group(1)) * 60 + int(m.group(2))
    if hhmm < 630:
        return "09:15-10:30"
    if hhmm < 720:
        return "10:30-12:00"
    if hhmm < 810:
        return "12:00-13:30"
    if hhmm <= 930:
        return "13:30-15:30"
    return "MCX Evening"

def build_ai_brain_and_score_signals(journal_rows, signals_5m, signals_1h, cfg, apex_signals=None, oi_signals=None, vix_regime=None):
    enabled = bool(cfg.get("ai_ml_enabled", True))
    mode = str(cfg.get("ai_ml_mode", "SHADOW")).upper()
    min_prob = int(cfg.get("ai_min_win_prob", 55))
    min_samples = max(5, int(cfg.get("ai_min_bucket_samples", 25) or 25))
    bayes_alpha = max(1.0, float(cfg.get("ai_bayes_alpha", 15.0) or 15.0))
    vix_lvl = float((vix_regime or {}).get("level") or 15.0)

    all_closed = _gather_all_closed_trades(journal_rows)
    tp_hits, sl_hits, closed, near_miss_cnt = 0, 0, 0, 0
    sl_max_rs, sec_stats, time_stats = [], {}, {}

    for r in all_closed:
        st = str(r.get("Entry_Status") or "").upper()
        closed += 1
        is_win = st.startswith("TP ") or (st in ("EMA10 EXIT", "TSL EXIT"))
        is_loss = (st == "SL HIT")
        if is_win:
            tp_hits += 1
        elif is_loss:
            sl_hits += 1
            try:
                ep = float(r.get("Entry_Price_5EMA") or r.get("Signal_Price") or 0)
                sl_base = float(r.get("Initial_SL") or r.get("SL") or 0)
                mv = float(r.get("Max_Move_Pts") or 0)
                rk = abs(ep - sl_base)
                if rk > 0:
                    mr = mv / rk
                    sl_max_rs.append(mr)
                    if mr >= 0.75:
                        near_miss_cnt += 1
            except Exception:
                pass
        if is_win or is_loss:
            sec = get_corr_bucket(r)
            sec_d = sec_stats.setdefault(sec, {"w": 0, "l": 0})
            sec_d["w" if is_win else "l"] += 1
            tb = _time_bucket(r.get("Candle_Time_IST", "") or r.get("Signal_Time_IST", ""))
            tb_d = time_stats.setdefault(tb, {"w": 0, "l": 0})
            tb_d["w" if is_win else "l"] += 1

    decided = tp_hits + sl_hits
    overall_wr = round((tp_hits / decided) * 100.0, 1) if decided > 0 else 0.0
    base_prior = (overall_wr / 100.0) if decided >= min_samples else 0.56
    near_miss_pct = round((near_miss_cnt / sl_hits) * 100.0, 1) if sl_hits > 0 else 0.0
    avg_max_r_sl = round(float(np.mean(sl_max_rs)), 2) if sl_max_rs else 0.0
    suggested_tp1 = 1.5 if (sl_hits >= 10 and near_miss_pct >= 40.0) else 2.0

    def _rank_buckets(stats):
        out = []
        for k, d in stats.items():
            tot = d["w"] + d["l"]
            if tot >= min_samples:
                sm_wr = ((d["w"] + bayes_alpha * base_prior) / (tot + bayes_alpha)) * 100.0
                out.append({"key": k, "wins": d["w"], "losses": d["l"], "win_rate": round(sm_wr, 1), "raw_wr": round((d["w"] / tot) * 100.0, 1), "count": tot})
        return out

    sec_ranked = _rank_buckets(sec_stats)
    time_ranked = _rank_buckets(time_stats)
    top_win_sectors = sorted([x for x in sec_ranked if x["win_rate"] >= 55.0], key=lambda x: (-x["win_rate"], -x["count"]))[:4]
    sl_prone_sectors = sorted([x for x in sec_ranked if x["win_rate"] <= 45.0], key=lambda x: (x["win_rate"], -x["count"]))[:4]
    sl_prone_times = sorted([x for x in time_ranked if x["win_rate"] <= 45.0], key=lambda x: (x["win_rate"], -x["count"]))[:3]

    meta_info, trained_meta = train_and_eval_meta_labeler(all_closed, cfg, vix_level=vix_lvl)

    brain = {
        "enabled": enabled,
        "engine": (f"Meta-Labeling {meta_info['engine']} v25.0" if meta_info.get("active") else f"Bayesian Quant v25.0 ({meta_info.get('sample_count', closed)}/{meta_info.get('required', 200)} ML)"),
        "mode": mode,
        "min_win_prob": min_prob,
        "min_bucket_samples": min_samples,
        "bayes_alpha": bayes_alpha,
        "total_closed": closed,
        "tp_hits": tp_hits,
        "sl_hits": sl_hits,
        "overall_win_rate": overall_wr,
        "near_miss_count": near_miss_cnt,
        "near_miss_pct": near_miss_pct,
        "avg_max_r_on_sl": avg_max_r_sl,
        "suggested_tp1_rr": suggested_tp1,
        "top_win_sectors": top_win_sectors,
        "sl_prone_sectors": sl_prone_sectors,
        "sl_prone_times": sl_prone_times,
        "meta_model": meta_info,
        "vix_regime": (vix_regime or {}).get("regime", "NORMAL"),
        "updated_at_ist": fmt_ist_short(),
    }

    if enabled:
        sec_wr_map = {x["key"]: x["win_rate"] for x in sec_ranked}
        tb_wr_map = {x["key"]: x["win_rate"] for x in time_ranked}
        prior_pct = base_prior * 100.0
        all_live = list(signals_5m or []) + list(signals_1h or []) + list(apex_signals or []) + list(oi_signals or [])
        for s in all_live:
            if not isinstance(s, dict):
                continue
            notes = []
            if trained_meta is not None:
                kind, mdl = trained_meta
                fv = np.asarray([extract_meta_features(s, vix_level=vix_lvl)], dtype=float)
                p_ml = float(_predict_logistic(mdl, fv)[0]) if kind == "logistic" else float(mdl.predict_proba(fv)[0, 1])
                prob_i = int(round(max(10.0, min(96.0, p_ml * 100.0))))
                notes.append(f"ML({meta_info['engine'].split(' ')[0]})")
            else:
                sc = float(s.get("Setup_Score") or 70.0)
                prob = 48.0 + ((sc - 65.0) * 0.65)
                swr = sec_wr_map.get(get_corr_bucket(s))
                if swr is not None:
                    prob += (swr - prior_pct) * 0.25
                    if swr <= 42.0:
                        notes.append(f"SL-prone bucket ({swr}%)")
                    elif swr >= 62.0:
                        notes.append(f"Strong bucket ({swr}%)")
                twr = tb_wr_map.get(_time_bucket(s.get("Candle_IST", "") or s.get("Signal_Time_IST", "")))
                if twr is not None:
                    prob += (twr - prior_pct) * 0.15
                    if twr <= 42.0:
                        notes.append(f"Choppy window ({twr}%)")
                rv = float(s.get("R_Factor") or 0) if s.get("R_Factor") not in (None, "") else 0.0
                if rv >= 1.8:
                    prob += 4.5
                    notes.append(f"High RVOL {rv}x")
                br = s.get("Body_Ratio")
                if br not in (None, "") and float(br) >= 0.65:
                    prob += 2.5
                    notes.append("Strong body")
                prob_i = int(round(max(18.0, min(95.0, prob))))
            s["AI_Win_Prob"] = prob_i
            s["AI_Risk_Note"] = " • ".join(notes) if notes else "Balanced setup"
            s["AI_Stealth_Block"] = bool(mode == "STEALTH_FILTER" and prob_i < min_prob)

    return brain

# ==================== SEPARATE NSE & MCX EOD TELEGRAM SUMMARIES ====================
def _is_mcx_row(r):
    t = str(r.get("Type") or "").upper()
    sym = str(r.get("Symbol") or "").upper()
    sec = str(r.get("Sector") or "").upper()
    return t == "COMMODITY" or "(MCX)" in sym or "MCX" in sec or bool(re.match(r"^(GOLD|GOLDM|CRUDEOIL|CRUDEOILM|NATURALGAS|NATGASMINI)(\s|\(|$|\d)", sym))

def maybe_send_eod_summaries(journal_rows, sectors, bull_pct, cfg, prev_portal):
    now = now_ist()
    today_iso = now.strftime("%Y-%m-%d")
    today_lbl = now.strftime("%d-%b-%Y")
    eod_state = safe_load_json(EOD_STATE_FILE, {})
    if not isinstance(eod_state, dict):
        eod_state = {}
    nse_sent = str(eod_state.get("nse_date") or prev_portal.get("eod_summary_sent_date") or "")
    mcx_sent = str(eod_state.get("mcx_date") or prev_portal.get("mcx_eod_sent_date") or "")

    hol_eod = get_holiday_info(now, cfg)
    if not cfg.get("send_eod_summary", True):
        return nse_sent, mcx_sent
    if not hol_eod.get("special_override") and (now.weekday() >= 5 or hol_eod.get("type") == "FULL"):
        return nse_sent, mcx_sent

    hhmm = now.strftime("%H:%M")
    nse_sq = norm_hhmm(cfg.get("nse_square_off"), "15:15")
    mcx_sq = norm_hhmm(cfg.get("mcx_square_off"), "23:25")

    def _stats_msg(title, rows_subset, sq_lbl, extra_lines=""):
        ordered = sorted(
            rows_subset,
            key=lambda r: (_parse_ist_dt_any(r.get("Entry_Time_IST") or r.get("Signal_Time_IST") or r.get("Candle_Time_IST")) or now).timestamp()
        )
        tp_wins, sl_losses, be_cnt, wait_cnt, ent_cnt = 0, 0, 0, 0, 0
        gross_profit_pts, gross_loss_pts, net_pts, net_r, peak_sum = 0.0, 0.0, 0.0, 0.0, 0.0
        hold_mins_list = []
        sig_lines = []

        for idx, r in enumerate(ordered, 1):
            st_u = str(r.get("Entry_Status") or "WAIT ENTRY").upper().strip()
            is_wait = st_u in ("PENDING_5EMA", "WAIT 5 EMA", "EXPIRED")
            sym = str(r.get("Symbol") or "—")
            side = str(r.get("Side") or "").upper()
            tf = str(r.get("Timeframe") or "5M").upper()
            gr = f"{r.get('Setup_Grade','')} {r.get('Setup_Score','')}".strip()
            emo = "🟢" if side == "BUY" else "🔴"

            sig_t = _short_hhmm(r.get("Signal_Time_IST") or r.get("Candle_Time_IST")) or "—"
            ent_t = _short_hhmm(r.get("Entry_Time_IST")) or "—"
            ext_t = _short_hhmm(r.get("Exit_Time_IST")) or (sq_lbl if (not is_wait and str(r.get("Trade_Open") or "").lower() != "no") else "")

            if is_wait:
                wait_cnt += 1
                sig_lines.append(
                    f"{idx}. {emo} *{esc_md(sym)}* — {side} ({tf}{' • ' + gr if gr else ''})\n"
                    f"   Sig: `{sig_t}` | ⏳ Not Entered ({st_u})"
                )
                continue

            ent_cnt += 1
            pnl_val = None
            try:
                p_raw = r.get("EOD_PnL_Pts")
                if p_raw not in (None, ""):
                    pnl_val = round(float(p_raw), 2)
            except Exception:
                pnl_val = None

            ep = 0.0
            rk = 0.0
            try:
                ep = float(r.get("Entry_Price_5EMA") or r.get("Signal_Price") or 0)
                slb = float(r.get("Initial_SL") or r.get("SL") or 0)
                rk = abs(ep - slb)
            except Exception:
                rk = 0.0

            r_mult = None
            if pnl_val is not None:
                net_pts += pnl_val
                if pnl_val > 0:
                    gross_profit_pts += pnl_val
                    tp_wins += 1
                elif pnl_val < 0:
                    gross_loss_pts += abs(pnl_val)
                    sl_losses += 1
                else:
                    be_cnt += 1
                if rk > 0:
                    rv = pnl_val / rk
                    if -10.0 <= rv <= 50.0:
                        r_mult = round(rv, 2)
                        net_r += r_mult
            else:
                if st_u.startswith("TP ") or st_u in ("EMA10 EXIT", "TSL EXIT"):
                    tp_wins += 1
                elif st_u == "SL HIT":
                    sl_losses += 1
                elif st_u == "BE EXIT":
                    be_cnt += 1

            peak_mv = 0.0
            try:
                peak_mv = max(0.0, float(r.get("Max_Move_Pts") or 0))
            except Exception:
                peak_mv = 0.0
            peak_sum += peak_mv
            pk_tp = str(r.get("Peak_TP") or "").strip()

            # Resolve Hold Minutes (prefer stored Hold_Minutes; else compute Entry -> Exit/Square-Off)
            hm = None
            try:
                if r.get("Hold_Minutes") not in (None, ""):
                    hm = max(1, int(round(float(r.get("Hold_Minutes")))))
            except Exception:
                hm = None
            if hm is None:
                dt_e = _parse_ist_dt_any(r.get("Entry_Time_IST") or r.get("Candle_Time_IST"))
                dt_x = _parse_ist_dt_any(r.get("Exit_Time_IST"))
                if dt_x is None and dt_e is not None and tf == "5M":
                    try:
                        sh, sm = map(int, sq_lbl.split(":"))
                        dt_x = dt_e.replace(hour=sh, minute=sm, second=0, microsecond=0)
                    except Exception:
                        dt_x = None
                if dt_e and dt_x and dt_x >= dt_e:
                    hm = max(1, int(round((dt_x - dt_e).total_seconds() / 60.0)))
            if hm is not None:
                hold_mins_list.append(hm)
                h_disp = f"{_fmt_hold_dur(hm)} ({hm} min)" if hm >= 60 else f"{hm} min"
            else:
                h_disp = str(r.get("Hold_Duration") or "—")

            # Resolve clear Profit Booked / Loss Booked label
            ex_rsn = str(r.get("Exit_Reason") or "").strip()
            was_open_eod = str(r.get("Trade_Open") or "").lower() != "no"
            if not ex_rsn or ex_rsn.startswith("Running") or (was_open_eod and tf == "5M"):
                _pk_m = re.search(r"(\d+)", pk_tp or st_u)
                _hnum = int(_pk_m.group(1)) if (_pk_m and ("TP" in pk_tp or st_u.startswith("TP "))) else 0
                ex_rsn = _infer_exit_reason(st_u, pnl_val, False, _hnum, str(r.get("Breakeven_SL") or "") == "Yes", eod_sqoff=(tf == "5M"))

            if pnl_val is not None:
                res_ico = "✅" if pnl_val > 0 else ("🛑" if pnl_val < 0 else "⚪")
                r_part = f" ({r_mult:+.2f}R)" if r_mult is not None else ""
                book_line = f"{res_ico} *{esc_md(ex_rsn)}:* `{pnl_val:+.2f} pts`{r_part}"
            else:
                book_line = f"ℹ️ *{esc_md(ex_rsn)}*"

            tp_hits_raw = str(r.get("TP_Hits_Pts") or "").strip()
            tp_hits_disp = f" | TPs: `{tp_hits_raw.replace('|', ' | ')}`" if tp_hits_raw else ""
            pk_line = f"Peak Captured: `+{peak_mv:.2f} pts`{f' ({pk_tp})' if pk_tp else ''}{tp_hits_disp}"

            sig_lines.append(
                f"{idx}. {emo} *{esc_md(sym)}* — {side} ({tf}{' • ' + gr if gr else ''})\n"
                f"   Sig: `{sig_t}` → Ent: `{ent_t}`{f' → Exit: `{ext_t}`' if ext_t else ''} | Hold: `{h_disp}`\n"
                f"   {pk_line}\n"
                f"   {book_line}"
            )

        decided = tp_wins + sl_losses
        wr = round((tp_wins / decided) * 100.0, 1) if decided > 0 else 0.0
        avg_hm = int(round(sum(hold_mins_list) / len(hold_mins_list))) if hold_mins_list else 0
        avg_hold_s = (f"{_fmt_hold_dur(avg_hm)} ({avg_hm} min)" if avg_hm >= 60 else f"{avg_hm} min") if avg_hm > 0 else "—"
        detail_block = ("\n\n📋 *Signal-Wise Breakdown (User-Visible):*\n" + "\n\n".join(sig_lines)) if sig_lines else "\n\n_No user-visible Telegram signals today._"

        return (
            f"📊 *MoneyFlow v{VERSION} — {title}*\n"
            f"📅 Date: `{today_lbl}` | Square-Off: `{sq_lbl} IST`\n"
            f"_(User-Visible Telegram Signals Only)_\n\n"
            f"• Signals: *{len(rows_subset)}* | Entered: *{ent_cnt}* | Wait: *{wait_cnt}*\n"
            f"• Profit Booked: *{tp_wins}* | Loss Booked: *{sl_losses}* | BE: *{be_cnt}* | WR: *{wr}%*\n"
            f"• Gross Profit: `+{gross_profit_pts:.2f} pts` | Gross Loss: `-{gross_loss_pts:.2f} pts`\n"
            f"• Net P&L Booked: `{net_pts:+.2f} pts` (`{net_r:+.2f}R`)\n"
            f"• Total Peak Captured: `+{peak_sum:.2f} pts` | Avg Hold: `{avg_hold_s}`"
            f"{extra_lines}"
            f"{detail_block}"
        )

    # Strictly include ONLY user-visible signals actually sent to Telegram (exclude Stealth AI blocks)
    t_rows = [
        r for r in journal_rows
        if r.get("Date_IST") == today_lbl
        and str(r.get("Telegram_Sent") or "").strip().upper().startswith("SENT:")
        and "[STEALTH_BLOCK]" not in str(r.get("Alert_Note") or "")
    ]

    if nse_sent != today_iso and "15:30" <= hhmm <= "16:45" and (hol_eod.get("special_override") or not hol_eod.get("is_holiday")):
        nse_rows = [r for r in t_rows if not _is_mcx_row(r)]
        net_cr = round(sum(s["Net_Money_Flow_Cr"] for s in sectors), 1)
        top_bu = ", ".join([s["Sector"] for s in sectors if s["Net_Money_Flow_Cr"] > 0][:3]) or "None"
        top_be = ", ".join([s["Sector"] for s in sorted(sectors, key=lambda x: x["Net_Money_Flow_Cr"]) if s["Net_Money_Flow_Cr"] < 0][:3]) or "None"
        mood = "BULLISH" if bull_pct >= 55 else ("BEARISH" if bull_pct <= 45 else "NEUTRAL")
        extra = (
            f"\n\n🧭 Market Flow: *{mood} ({bull_pct}%)* | Net: `₹{net_cr:+} Cr`\n"
            f"🟢 Top Bullish: {esc_md(top_bu)}\n"
            f"🔴 Top Bearish: {esc_md(top_be)}"
        )
        if send_telegram(_stats_msg("NSE EOD Performance Summary", nse_rows, nse_sq, extra), button_url=f"{PORTAL_URL}/?tab=hist&mkt=NSE", button_text="📊 View Full NSE EOD History"):
            nse_sent = today_iso

    if mcx_sent != today_iso and "23:30" <= hhmm <= "23:59":
        mcx_rows = [r for r in t_rows if _is_mcx_row(r)]
        if send_telegram(_stats_msg("MCX EOD Performance Summary", mcx_rows, mcx_sq), button_url=f"{PORTAL_URL}/?tab=hist&mkt=MCX", button_text="📊 View Full MCX EOD History"):
            mcx_sent = today_iso

    if eod_state.get("nse_date") != nse_sent or eod_state.get("mcx_date") != mcx_sent:
        eod_state["nse_date"] = nse_sent
        eod_state["mcx_date"] = mcx_sent
        safe_save_json(EOD_STATE_FILE, eod_state)

    return nse_sent, mcx_sent

def _jwt_days_left(tok):
    try:
        parts = str(tok or "").split(".")
        if len(parts) != 3:
            return None
        b64 = parts[1].replace("-", "+").replace("_", "/")
        b64 += "=" * ((4 - len(b64) % 4) % 4)
        payload = json.loads(base64.b64decode(b64).decode("utf-8"))
        exp = payload.get("exp")
        if isinstance(exp, (int, float)):
            return max(0, math.ceil((exp - time.time()) / 86400.0))
    except Exception:
        pass
    return None

def maybe_run_admin_automation(cfg, tok_meta, token):
    """Daily Expiry Reminder, Token/PAT Watchdog, and Weekly Zip Auto-Backup to Private Admin Telegram."""
    if not TG_TOKEN or not ADMIN_TG_CHAT:
        return
    now = now_ist()
    today_iso = now.strftime("%Y-%m-%d")
    hhmm = now.strftime("%H:%M")
    iso_week = f"{now.isocalendar()[0]}-W{now.isocalendar()[1]:02d}"
    state = safe_load_json(EOD_STATE_FILE, {})
    if not isinstance(state, dict):
        state = {}
    dirty = False

    # 1. Automated Daily User Expiry Reminder (0..3 days left, after 08:45 IST)
    if state.get("expiry_rem_date") != today_iso and hhmm >= "08:45":
        users = safe_load_json(USERS_FILE, [])
        if isinstance(users, list):
            today_d = now.date()
            expiring = []
            for u in users:
                if not isinstance(u, dict) or u.get("active") is False:
                    continue
                exp_s = str(u.get("expiry") or "").strip()
                if not re.match(r"^\d{4}-\d{2}-\d{2}$", exp_s):
                    continue
                try:
                    d_left = (datetime.strptime(exp_s, "%Y-%m-%d").date() - today_d).days
                    if 0 <= d_left <= 3:
                        expiring.append((d_left, u.get("username", ""), u.get("market_access", "BOTH"), u.get("phone", ""), exp_s))
                except Exception:
                    continue
            if expiring:
                expiring.sort(key=lambda x: x[0])
                lines = [f"⏰ *MoneyFlow v{VERSION} — Subscription Expiry Reminder*", f"📅 `{now.strftime('%d-%b-%Y')}`", ""]
                for dl, un, ma, ph, ex in expiring[:30]:
                    lbl = "TODAY" if dl == 0 else f"{dl}d left"
                    lines.append(f"• `{esc_md(un)}` ({ma}) — *{lbl}* (`{ex}`){f' | 📱 `{ph}`' if ph else ''}")
                send_admin_telegram("\n".join(lines))
        state["expiry_rem_date"] = today_iso
        dirty = True

    # 2. Upstox Token & GitHub PAT Expiry Watchdog (once per day)
    if state.get("watchdog_date") != today_iso:
        warns = []
        up_days = _jwt_days_left(token)
        if up_days is None and isinstance(tok_meta, dict) and tok_meta.get("updated_iso"):
            try:
                upd_dt = datetime.fromisoformat(str(tok_meta["updated_iso"]))
                val_d = int(tok_meta.get("validity_days") or 365)
                up_days = max(0, math.ceil(((upd_dt + timedelta(days=val_d)) - now).total_seconds() / 86400.0))
            except Exception:
                up_days = None
        if up_days is not None and up_days <= 7:
            warns.append(f"🔑 *Upstox Analytics Token* expires in *{up_days} day(s)*! Renew in Admin → Overview.")
        pat_exp = str(cfg.get("pat_expiry_date") or "").strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", pat_exp):
            try:
                p_left = (datetime.strptime(pat_exp, "%Y-%m-%d").date() - now.date()).days
                if p_left <= 7:
                    warns.append(f"🛡️ *GitHub PAT (cron-job / Vercel)* expires in *{max(0, p_left)} day(s)* (`{pat_exp}`).")
            except Exception:
                pass
        if warns:
            send_admin_telegram(f"⚠️ *MoneyFlow v{VERSION} Security Watchdog*\n\n" + "\n".join(warns))
        state["watchdog_date"] = today_iso
        dirty = True

    # 3. Weekly Auto-Backup (.zip via Telegram sendDocument — Friday >= 15:35 IST or catch-up)
    prev_bk_iso = str(state.get("last_backup_date") or "").strip()
    bk_overdue = True
    if re.match(r"^\d{4}-\d{2}-\d{2}$", prev_bk_iso):
        try:
            bk_overdue = (now.date() - datetime.strptime(prev_bk_iso, "%Y-%m-%d").date()).days >= 6
        except Exception:
            bk_overdue = True
    should_backup = (state.get("backup_week") != iso_week) and ((now.weekday() == 4 and hhmm >= "15:35") or (now.weekday() == 0 and hhmm >= "09:15" and bk_overdue))
    if should_backup:
        buf = io.BytesIO()
        backed = []
        backup_files = [USERS_FILE, MANAGERS_FILE, CONFIG_FILE, JOURNAL_FILE, SIGNUP_REQ_FILE, AUDIT_LOG_FILE, SUPPORT_FILE, EOD_STATE_FILE, SECTOR_MAP_DYNAMIC_FILE, SIGNALS_ARCHIVE_FILE, META_MODEL_FILE, WALK_FORWARD_FILE]
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for bf in backup_files:
                if os.path.exists(bf):
                    zf.write(bf, arcname=bf)
                    backed.append(bf)
        if backed:
            fname = f"MoneyFlowPro_Backup_{today_iso}.zip"
            cap = f"💾 MoneyFlow v{VERSION} Weekly Auto-Backup ({today_iso})\nFiles ({len(backed)}): " + ", ".join(backed)
            if send_admin_document(buf.getvalue(), fname, cap):
                state["backup_week"] = iso_week
                state["last_backup_date"] = today_iso
                state["last_backup_ist"] = fmt_ist_short(now)
                dirty = True
                print(f"[Backup] Sent weekly backup {fname} ({len(backed)} files)")

    if dirty:
        safe_save_json(EOD_STATE_FILE, state)

# ==================== MAIN SCANNER ENTRY POINT ====================
def main():
    parser = argparse.ArgumentParser(description=f"MoneyFlow Pro v{VERSION} Scanner")
    parser.add_argument("--mode", default=os.getenv("SCAN_MODE", "scan_5m"))
    parser.add_argument("--force", action="store_true", help="Run even outside NSE/MCX market hours")
    parser.add_argument("--backtest-date", default=os.getenv("BACKTEST_DATE", ""), help="Run Apex Pulse historical 5M backtest for YYYY-MM-DD and send Telegram report")
    parser.add_argument("--send-public", action="store_true", help="Also post backtest report to public Telegram channel")
    parser.add_argument("--wf-limit", type=int, default=int(os.getenv("WF_LIMIT", "400")), help="Max closed trades for walk-forward backtest")
    args = parser.parse_args()
    raw_mode = str(args.mode or "scan_5m").strip().lower()
    bt_date = str(args.backtest_date or "").strip()
    if raw_mode in ("walk_forward", "wf", "wf_backtest"):
        args.mode = "walk_forward"
    elif raw_mode in ("apex_backtest", "backtest") or bt_date:
        args.mode = "apex_backtest"
    elif raw_mode in ("scan_1h_nse", "1h_nse", "swing"):
        args.mode = "scan_1h_nse"
    else:
        args.mode = "scan_5m"

    t0 = time.time()
    now_dt = now_ist()
    cfg = load_portal_config()
    pref = cfg.get("data_source_pref", "AUTO")
    token, tok_meta = load_upstox_token()
    prev_portal = safe_load_json(PORTAL_DATA_FILE, {})
    if not isinstance(prev_portal, dict):
        prev_portal = {}

    if args.mode == "walk_forward":
        vix_reg_wf = fetch_india_vix_regime(token, cfg, prev_portal)
        wf = run_walk_forward_backtest(load_journal_rows(), cfg, max_trades=args.wf_limit, is_ratio=float(cfg.get("wf_is_ratio", 0.70)), vix_level=vix_reg_wf.get("level", 15.0))
        if wf.get("ok"):
            ins, oos = wf["in_sample"], wf["out_of_sample"]
            nse_m, mcx_m = wf["nse_all"], wf["mcx_all"]
            rep = (
                f"📊 *Walk-Forward Backtest Report (Cost & Slippage Included)*\n"
                f"Trades: `{wf['total_evaluated']}` (cap `{wf['max_trades_cap']}`) | Split: `70% IS / 30% OOS` | VIX: `{vix_reg_wf['level']} ({vix_reg_wf['regime']})`\n"
                f"• *IS Net:* `{ins['net_total_r']:+.2f}R` | WR `{ins['wr_pct']}%` | PF `{ins['net_pf']}` | DD `{ins['max_dd_r']}R`\n"
                f"• *OOS Net:* `{oos['net_total_r']:+.2f}R` | WR `{oos['wr_pct']}%` | PF `{oos['net_pf']}` | DD `{oos['max_dd_r']}R`\n"
                f"• *NSE All:* `{nse_m['trades']}` tr | Net `{nse_m['net_total_r']:+.2f}R` | PF `{nse_m['net_pf']}`\n"
                f"• *MCX All:* `{mcx_m['trades']}` tr | Net `{mcx_m['net_total_r']:+.2f}R` | PF `{mcx_m['net_pf']}`"
            )
            print(rep)
            if ADMIN_TG_CHAT:
                send_admin_telegram(rep)
        else:
            print(f"[WalkForward] {wf.get('reason')}")
        return

    if args.mode == "apex_backtest":
        if not bt_date:
            d_prev = now_dt - timedelta(days=1)
            while d_prev.weekday() >= 5:
                d_prev -= timedelta(days=1)
            bt_date = d_prev.strftime("%Y-%m-%d")
        send_pub = bool(args.send_public or str(os.getenv("SEND_PUBLIC", "")).strip().lower() in ("1", "true", "yes"))
        run_apex_pulse_backtest_date(bt_date, token, cfg, prev_portal, send_public=send_pub)
        return

    hol_info = get_holiday_info(now_dt, cfg)
    nse_active, mcx_active = check_market_windows(now_dt, cfg)
    health = {
        "version": VERSION, "mode": args.mode, "source_pref": pref,
        "token_active": bool(token), "nse_active": nse_active, "mcx_active": mcx_active,
        "holiday": hol_info["name"] if hol_info.get("is_holiday") else ("SPECIAL: " + hol_info["name"] if hol_info.get("special_override") else ""),
        "forced": bool(args.force), "nse_eq_fetched": 0, "nse_eq_failed": 0,
        "upstox_hits": 0, "yahoo_hits": 0, "oc_count": 0, "mcx_oc_count": 0,
        "inst_cache_hit": False, "hist_cache_hit": False, "intraday_only_hits": 0,
        "closed_candle_cutoff": "", "errors_sample": [], "skipped_off_hours": False, "duration_sec": 0.0,
    }

    if not args.force and prev_portal.get("ready"):
        if args.mode == "scan_5m" and not (nse_active or mcx_active):
            print(f"[MoneyFlow v{VERSION}] Skipped scan_5m ({now_dt.strftime('%a %H:%M IST')} | Holiday={hol_info.get('name') or 'None'}). Use --force or Special Trading Date to override.")
            return
        if args.mode == "scan_1h_nse" and not hol_info.get("special_override"):
            hhmm_now = now_dt.strftime("%H:%M")
            if now_dt.weekday() >= 5 or hol_info.get("type") == "FULL" or (hol_info.get("type") == "NSE_ONLY" and hhmm_now < "17:00"):
                print(f"[MoneyFlow v{VERSION}] Skipped scan_1h_nse ({now_dt.strftime('%a %H:%M IST')} | Holiday={hol_info.get('name') or 'Weekend'}). Use --force or Special Trading Date to override.")
                return

    vix_regime = fetch_india_vix_regime(token, cfg, prev_portal)
    _s_cfg = cfg.get("strategies") or {}
    _mcx_strats_on = [k for k, sc in _s_cfg.items() if sc.get("enabled") and str(sc.get("markets","BOTH")).upper() in ("BOTH","MCX") and "COMMODITY" in [str(x).upper() for x in (sc.get("instruments") or [])]]
    print(f"[MoneyFlow v{VERSION}] Mode={args.mode} | NSE={nse_active} | MCX={mcx_active} | VIX={vix_regime['level']} ({vix_regime['regime']}) | MCX_Strats={_mcx_strats_on}")
    nse_eq, nse_fut, mcx_fut, fno_symbols, oc_expiries, mcx_opt_underlyings, mcx_opt_contracts, sec_idx_keys, nse_eq_meta, lot_sizes = load_upstox_instruments(token, health, force_refresh=args.force)
    if not lot_sizes:
        lot_sizes = dict(prev_portal.get("lot_sizes") or {})
    if not fno_symbols or len(fno_symbols) > 300:
        prev_sf = [str(x.get("Symbol") or "").upper() for x in (prev_portal.get("stock_flows") or []) if isinstance(x, dict) and x.get("Symbol")]
        if 100 <= len(prev_sf) <= 280:
            fno_symbols = set(prev_sf) - EXCLUDED_FNO_TOKENS
            health["fno_universe_source"] = "PREV_PORTAL_FNO"
        else:
            fno_symbols = set(FALLBACK_FNO_STOCKS) - EXCLUDED_FNO_TOKENS
            health["fno_universe_source"] = "FALLBACK_FNO_LIST"
        print(f"[Universe] Using F&O fallback ({health['fno_universe_source']}): {len(fno_symbols)} NSE F&O stocks")
    health["fno_universe_count"] = len(fno_symbols)
    dyn_sector_info = load_and_sync_dynamic_sector_map(fno_symbols, nse_eq, nse_eq_meta, health=health)

    oc_targets = []
    if args.force or nse_active or args.mode == "scan_1h_nse" or not prev_portal.get("option_chain_bias"):
        for disp, meta in MAJOR_INDICES.items():
            if meta.get("oc") and oc_expiries.get(disp):
                oc_targets.append((disp, meta["ikey"], oc_expiries[disp], False))
    if args.force or mcx_active or args.mode == "scan_1h_nse" or not prev_portal.get("option_chain_bias"):
        for disp, _root in MCX_TARGETS:
            uk = mcx_opt_underlyings.get(disp) or mcx_fut.get(disp)
            if uk and oc_expiries.get(disp):
                oc_targets.append((disp, uk, oc_expiries[disp], True))

    oc_bias, opt_scan_targets = fetch_option_chain_data(oc_targets, token, prev_portal.get("option_chain_bias"), health=health, mcx_opt_contracts=mcx_opt_contracts)
    health["oc_count"] = len(oc_bias)
    health["mcx_oc_count"] = sum(1 for v in oc_bias.values() if isinstance(v, dict) and v.get("category") == "MCX")

    instrument_keys = dict(prev_portal.get("instrument_keys") or {})
    for disp, meta in MAJOR_INDICES.items():
        instrument_keys[disp] = meta["ikey"]
    for _isym, _ikey in (sec_idx_keys or {}).items():
        if _isym and _ikey:
            instrument_keys[_isym] = _ikey
    sector_index_map = {sec: meta["sym"] for sec, meta in SECTOR_INDEX_DEFAULTS.items()}
    instrument_keys.update(nse_eq)
    instrument_keys.update(nse_fut)
    instrument_keys.update(mcx_fut)
    for opt_sym, opt_ikey, *_ in opt_scan_targets:
        instrument_keys[opt_sym] = opt_ikey
    for disp, oc in oc_bias.items():
        if isinstance(oc, dict):
            base_lbl = disp.replace(" (MCX)", "").replace(" 50", "")
            sfx = " (MCX)" if oc.get("category") == "MCX" else ""
            for st in (oc.get("strikes") or []):
                if st.get("is_atm"):
                    if st.get("ce_ikey"):
                        instrument_keys[f"{base_lbl} {st['strike']} CE{sfx}"] = st["ce_ikey"]
                    if st.get("pe_ikey"):
                        instrument_keys[f"{base_lbl} {st['strike']} PE{sfx}"] = st["pe_ikey"]

    token_status = {
        "active": bool(token),
        "updated_at_ist": tok_meta.get("updated_at_ist", prev_portal.get("token_status", {}).get("updated_at_ist", "")),
        "updated_iso": tok_meta.get("updated_iso", prev_portal.get("token_status", {}).get("updated_iso", "")),
        "validity_days": int(tok_meta.get("validity_days", 365) or 365),
    }

    swing_universe = [(sym, nse_eq.get(sym, ""), "STOCK", STOCK_TO_SECTOR.get(sym, "Others"), False) for sym in sorted(fno_symbols)]
    for disp in ("NIFTY 50", "BANK NIFTY", "FIN NIFTY", "SENSEX"):
        swing_universe.append((disp, MAJOR_INDICES[disp]["ikey"], "INDEX", "Index", False))
    for disp, ikey in mcx_fut.items():
        swing_universe.append((disp, ikey, "COMMODITY", "MCX Commodity", True))

    if args.mode == "scan_1h_nse":
        signals_1h = update_and_scan_daily_swing(swing_universe, token, cfg, run_new_scan=True)
        existing_j = load_journal_rows()
        signals_5m = prev_portal.get("signals_5m") or []
        build_ai_brain_and_score_signals(existing_j, signals_5m, signals_1h, cfg, vix_regime=vix_regime)
        journal_rows, tg_alerts = sync_trade_journal(existing_j, [], signals_1h, cfg)
        ai_brain = build_ai_brain_and_score_signals(journal_rows, [], [], cfg, vix_regime=vix_regime)
        if tg_alerts:
            send_telegram_batches(tg_alerts, f"⚡ *MoneyFlow v{VERSION} Signal Update* (1D Swing)", default_url=f"{PORTAL_URL}/?tab=swing", default_btn_text="🚀 Open 1D Swing Signals")
        health["duration_sec"] = round(time.time() - t0, 1)
        payload = {
            **prev_portal,
            "version": VERSION, "ready": True, "updated_at_ist": fmt_ist_full(),
            "updated_ms": int(time.time() * 1000),
            "date_iso": now_dt.strftime("%Y-%m-%d"), "signals_1h": signals_1h,
            "option_chain_bias": oc_bias, "instrument_keys": instrument_keys, "lot_sizes": lot_sizes, "sector_index_map": sector_index_map, "holiday_info": hol_info,
            "mcx_ticker_symbols": [d for d, _ in MCX_TARGETS],
            "vix_regime": vix_regime, "ai_brain": ai_brain, "token_status": token_status, "health": health,
        }
        safe_save_json(PORTAL_DATA_FILE, payload)
        print(f"[MoneyFlow v{VERSION}] 1D Swing done in {health['duration_sec']}s | Signals={len(signals_1h)} | OC={len(oc_bias)} (MCX={health['mcx_oc_count']})")
        return

    run_nse_heavy = bool(args.force or nse_active or not prev_portal.get("stock_flows"))
    today_iso = now_dt.strftime("%Y-%m-%d")
    today_disp_ist = now_dt.strftime("%d-%b-%Y")
    existing_j = load_journal_rows()
    existing_today_map = {
        r["Signal_ID"]: r for r in existing_j
        if r.get("Signal_ID") and str(r.get("Date_IST") or "") == today_disp_ist
    }
    for _ps in (prev_portal.get("signals_5m") or []):
        if isinstance(_ps, dict) and _ps.get("Signal_ID") and str(_ps.get("Date_IST") or "") == today_disp_ist:
            existing_today_map.setdefault(_ps["Signal_ID"], _ps)
    hist_5m_obj, hist_cache_hit = load_hist_5m_cache(force_refresh=args.force)
    prior_bars_cache = hist_5m_obj.setdefault("bars", {})
    prior_bars_start_len = len(prior_bars_cache)
    health["hist_cache_hit"] = bool(hist_cache_hit)

    # Calculate latest confirmed closed 5M candle label for Admin health verification
    last_closed_min = (now_dt.minute // 5) * 5 - 5
    last_closed_dt = now_dt.replace(minute=0, second=0, microsecond=0) + timedelta(minutes=last_closed_min)
    health["closed_candle_cutoff"] = last_closed_dt.strftime("%H:%M IST")

    if run_nse_heavy:
        avg_vol_20d = load_or_refresh_avg_vol_20d(fno_symbols, nse_eq, token, pref, force_refresh=args.force)
        eq_df_map = {}
        def _fetch_eq(sym):
            df, src, fast_hit = get_candles(
                sym, nse_eq.get(sym, ""), token, pref=pref, interval="5m", days_back=6,
                prior_bars_cache=prior_bars_cache, return_fast_flag=True
            )
            return sym, df, src, fast_hit

        missing_syms = []
        with ThreadPoolExecutor(max_workers=5) as ex:
            for fut in as_completed([ex.submit(_fetch_eq, s) for s in sorted(fno_symbols)]):
                try:
                    sym, df, src, fast_hit = fut.result()
                    if not df.empty:
                        eq_df_map[sym] = df
                        health["nse_eq_fetched"] += 1
                        if fast_hit:
                            health["intraday_only_hits"] += 1
                        if src == "UPSTOX":
                            health["upstox_hits"] += 1
                        elif src == "YAHOO":
                            health["yahoo_hits"] += 1
                    else:
                        missing_syms.append(sym)
                except Exception:
                    health["nse_eq_failed"] += 1

        if missing_syms:
            time.sleep(2.5)
            with ThreadPoolExecutor(max_workers=3) as ex:
                for fut in as_completed([ex.submit(_fetch_eq, s) for s in missing_syms]):
                    try:
                        sym, df, src, fast_hit = fut.result()
                        if not df.empty:
                            eq_df_map[sym] = df
                            health["nse_eq_fetched"] += 1
                            if fast_hit:
                                health["intraday_only_hits"] += 1
                            if src == "UPSTOX":
                                health["upstox_hits"] += 1
                            elif src == "YAHOO":
                                health["yahoo_hits"] += 1
                        else:
                            health["nse_eq_failed"] += 1
                    except Exception:
                        health["nse_eq_failed"] += 1

        sectors, stock_flows, top_rvol_movers, top_bull, top_bear, bull_pct, unmapped_others, rvol_lookup, mf_hist, sec_flow_hist, rvol_first_seen, movers3x_first_seen = (
            compute_sector_and_stock_flows(eq_df_map, fno_symbols, avg_vol_20d, cfg, prev_portal)
        )
        idx_chg_map = fetch_index_chg_map(token, sec_idx_keys, oc_bias)
        sent_snaps_today = update_sentiment_history(now_dt, cfg, hol_info, sectors, idx_chg_map, max_days=30)
        health["sentiment_snaps_today"] = sent_snaps_today
        nse_signals_5m = []
        for sym, df in eq_df_map.items():
            nse_signals_5m.extend(
                run_three_strategies_on_df(df, sym, "STOCK", STOCK_TO_SECTOR.get(sym, "Others"), False, rvol_lookup.get(sym), cfg, top_bull, top_bear, bull_pct, now_dt=now_dt, existing_today_map=existing_today_map, vix_regime=vix_regime, oc_bias=oc_bias, avg_vol_20d_val=avg_vol_20d.get(sym, 0.0))
            )
        apex_pulse_signals, apex_pulse_meta = run_apex_pulse_scan(eq_df_map, rvol_lookup, cfg, now_dt, prev_portal, stock_flows, avg_vol_20d=avg_vol_20d, vix_regime=vix_regime)
    else:
        sectors = prev_portal.get("sectors") or []
        stock_flows = prev_portal.get("stock_flows") or []
        top_rvol_movers = prev_portal.get("top_rvol_movers") or []
        top_bull = prev_portal.get("top_bullish_sectors") or []
        top_bear = prev_portal.get("top_bearish_sectors") or []
        unmapped_others = prev_portal.get("unmapped_others") or []
        mf_hist = prev_portal.get("moneyflow_history") or []
        sec_flow_hist = prev_portal.get("sector_flow_history") or []
        rvol_first_seen = prev_portal.get("rvol_first_seen") or {}
        movers3x_first_seen = prev_portal.get("movers3x_first_seen") or {}
        bull_pct = float(mf_hist[-1]["bull_pct"]) if mf_hist else 50.0
        pruned = prune_stock_flows_to_fno(stock_flows, fno_symbols, cfg, prev_portal)
        if pruned is not None:
            sectors, stock_flows, top_rvol_movers, top_bull, top_bear, bull_pct, unmapped_others = pruned
            if mf_hist and isinstance(mf_hist[-1], dict):
                mf_hist = list(mf_hist)
                mf_hist[-1] = {**mf_hist[-1], "bull_pct": bull_pct}
        prev_s5 = prev_portal.get("signals_5m") or []
        nse_signals_5m = [s for s in prev_s5 if str(s.get("Option_Category") or "").upper() != "MCX" and "(MCX)" not in str(s.get("Symbol") or "").upper()]
        apex_pulse_signals = prev_portal.get("apex_pulse_signals") or []
        apex_pulse_meta = prev_portal.get("apex_pulse_meta") or {
            "indices_count": len(APEX_22_INDEX_TOP5), "unique_stocks_count": len(APEX_UNIQUE_STOCKS),
            "signals_count": len(apex_pulse_signals), "watching_count": 0, "watching": [],
            "cutoff_ist": cfg.get("apex_cutoff_ist", "12:00"), "squareoff_ist": cfg.get("apex_squareoff_ist", "15:15"),
            "atr_mult": cfg.get("apex_atr_mult", 1.2)
        }

    extra_5m_targets = []
    if run_nse_heavy:
        for disp, meta in MAJOR_INDICES.items():
            if disp != "INDIA VIX":
                extra_5m_targets.append((disp, meta["ikey"], "INDEX", "Index", False))
        for disp, ikey in nse_fut.items():
            extra_5m_targets.append((disp, ikey, "FUTURE", "Index Future", False))
    for disp, ikey in mcx_fut.items():
        if args.force or mcx_active:
            extra_5m_targets.append((disp, ikey, "COMMODITY", "MCX Commodity", True))
    for it in opt_scan_targets:
        if it[4] and (args.force or mcx_active):
            extra_5m_targets.append(it)
        elif (not it[4]) and run_nse_heavy:
            extra_5m_targets.append(it)

    extra_signals_5m = []
    extra_metrics = {}
    extra_dfs = {}
    mcx_history = dict(prev_portal.get("mcx_history") or {}) if prev_portal.get("date_iso") == today_iso else {}

    def _run_extra(item):
        sym, ikey, atype, sec, is_mcx = item
        df, src, fast_hit = get_candles(
            sym, ikey, token, pref=pref, interval="5m", days_back=6,
            prior_bars_cache=prior_bars_cache, return_fast_flag=True
        )
        if df.empty:
            return sym, None, None, [], None, src, fast_hit
        spark = None
        if atype == "COMMODITY":
            last_dt = df.index[-1].date()
            t_df = df[df.index.date == (now_dt.date() if (df.index.date == now_dt.date()).any() else last_dt)]
            closes = [round(float(x), 2) for x in t_df["Close"].tail(24).tolist()]
            if closes:
                spark = (sym, closes)
        # Compute real 5M ADX(14) & RVOL for Futures/Options/MCX (and proxy RVOL for Spot Indices)
        adx_ser = calc_adx(df, 14) if len(df) >= 15 else pd.Series(dtype=float)
        adx_now = round(float(adx_ser.iloc[-1]), 1) if (not adx_ser.empty and not pd.isna(adx_ser.iloc[-1])) else None
        rv_now = calc_5m_rvol_for_df(df, now_dt=now_dt)
        if rv_now is None and atype == "INDEX":
            rv_now = calc_index_proxy_rvol(sym, None, rvol_lookup if run_nse_heavy else None)
        sigs = run_three_strategies_on_df(df, sym, atype, sec, is_mcx, rv_now, cfg, top_bull, top_bear, bull_pct, now_dt=now_dt, existing_today_map=existing_today_map, vix_regime=vix_regime, oc_bias=oc_bias)
        idx_df_keep = df if atype == "INDEX" else None
        return sym, {"adx": adx_now, "rvol": rv_now}, idx_df_keep, sigs, spark, src, fast_hit

    with ThreadPoolExecutor(max_workers=5) as ex:
        for fut in as_completed([ex.submit(_run_extra, it) for it in extra_5m_targets]):
            try:
                sym_e, met_e, df_e, sigs, spark, src, fast_hit = fut.result()
                if met_e is not None:
                    extra_metrics[sym_e] = met_e
                if df_e is not None:
                    extra_dfs[sym_e] = df_e
                extra_signals_5m.extend(sigs)
                if spark:
                    mcx_history[spark[0]] = spark[1]
                if fast_hit:
                    health["intraday_only_hits"] += 1
                if src == "UPSTOX":
                    health["upstox_hits"] += 1
                elif src == "YAHOO":
                    health["yahoo_hits"] += 1
            except Exception:
                pass

    if len(prior_bars_cache) > prior_bars_start_len or (args.force and prior_bars_cache):
        safe_save_json(HIST_5M_CACHE_FILE, {"date_ist": today_iso, "bars": prior_bars_cache}, compact=True)
        print(f"[Cache] Saved {HIST_5M_CACHE_FILE} for {today_iso} ({len(prior_bars_cache)} symbols)")

    oi_signals = generate_major_index_oi_signals(oc_bias, now_dt, prev_portal, cfg, extra_metrics=extra_metrics, rvol_lookup=(rvol_lookup if run_nse_heavy else None), extra_dfs=extra_dfs, vix_regime=vix_regime) if run_nse_heavy else (prev_portal.get("oi_signals") or [])
    signals_5m = nse_signals_5m + extra_signals_5m
    signals_5m, _act_corr_drop = apply_sector_correlation_cap(signals_5m, max_per_bucket=int(cfg.get("max_per_sector_open", 2) or 2), locked_ids=set(existing_today_map.keys()))
    signals_5m.sort(key=lambda x: int(x.get("Created_TS") or 0), reverse=True)
    health["corr_capped_5m"] = _act_corr_drop

    signals_1h = update_and_scan_daily_swing(swing_universe, token, cfg, run_new_scan=False)
    _prev_sig_ts = {}
    for _ps in (prev_portal.get("signals_5m") or []):
        if isinstance(_ps, dict) and _ps.get("Signal_ID"):
            _prev_sig_ts[_ps["Signal_ID"]] = _ps.get("First_Seen_IST") or _ps.get("Timestamp_IST")
    for _jr in existing_j:
        if _jr.get("Signal_ID") and _jr.get("Signal_ID") not in _prev_sig_ts and _jr.get("Candle_Time_IST"):
            _prev_sig_ts[_jr["Signal_ID"]] = _jr.get("Candle_Time_IST")
    for _s in signals_5m:
        _sid = _s.get("Signal_ID")
        _lk = _prev_sig_ts.get(_sid) or _s.get("Timestamp_IST") or _s.get("Candle_IST")
        if _lk:
            _s["First_Seen_IST"] = _lk
            _s["Timestamp_IST"] = _lk
    build_ai_brain_and_score_signals(existing_j, signals_5m, signals_1h, cfg, apex_signals=apex_pulse_signals, oi_signals=oi_signals, vix_regime=vix_regime)
    journal_rows, tg_alerts = sync_trade_journal(existing_j, signals_5m, signals_1h, cfg, apex_signals=(list(apex_pulse_signals or []) + list(oi_signals or [])))
    ai_brain = build_ai_brain_and_score_signals(journal_rows, [], [], cfg, vix_regime=vix_regime)

    if tg_alerts:
        send_telegram_batches(tg_alerts, f"⚡ *MoneyFlow v{VERSION} Signal Update*", default_url=f"{PORTAL_URL}/?tab=active", default_btn_text="🚀 Open Live 5M Signals")

    nse_eod_dt, mcx_eod_dt = maybe_send_eod_summaries(journal_rows, sectors, bull_pct, cfg, prev_portal)
    maybe_run_admin_automation(cfg, tok_meta, token)
    health["duration_sec"] = round(time.time() - t0, 1)

    payload = {
        "version": VERSION, "ready": True, "updated_at_ist": fmt_ist_full(),
        "updated_ms": int(time.time() * 1000),
        "date_iso": today_iso, "sectors": sectors,
        "top_bullish_sectors": top_bull, "top_bearish_sectors": top_bear,
        "moneyflow_history": mf_hist, "sector_flow_history": sec_flow_hist,
        "fno_count": len(fno_symbols), "stock_flows": stock_flows, "top_rvol_movers": top_rvol_movers,
        "rvol_first_seen": rvol_first_seen, "movers3x_first_seen": movers3x_first_seen,
        "unmapped_others": unmapped_others, "dynamic_sector_map": dyn_sector_info.get("symbols") or {}, "signals_5m": signals_5m, "signals_1h": signals_1h,
        "apex_pulse_signals": apex_pulse_signals, "apex_pulse_meta": apex_pulse_meta, "oi_signals": oi_signals,
        "option_chain_bias": oc_bias, "instrument_keys": instrument_keys, "lot_sizes": lot_sizes, "sector_index_map": sector_index_map, "holiday_info": hol_info,
        "mcx_ticker_symbols": [d for d, _ in MCX_TARGETS], "mcx_history": mcx_history,
        "vix_regime": vix_regime,
        "ai_brain": ai_brain,
        "gemini_connected": bool(os.getenv("GEMINI_API_KEY", "").strip() or prev_portal.get("gemini_connected")),
        "eod_summary_sent_date": nse_eod_dt, "mcx_eod_sent_date": mcx_eod_dt,
        "token_status": token_status, "health": health,
    }
    try:
        health["archive_days"] = update_signals_archive(now_dt, cfg, hol_info, signals_5m, oi_signals, apex_pulse_signals, signals_1h, max_days=30)
    except Exception as _ae:
        print(f"[Archive] WARN: {_ae}")
    safe_save_json(PORTAL_DATA_FILE, payload)
    print(
        f"[MoneyFlow v{VERSION}] 5M Scan done in {health['duration_sec']}s | "
        f"NSE_Heavy={run_nse_heavy} | Stocks={len(stock_flows)} | "
        f"5M Sigs={len(signals_5m)} | ApexPulse={len(apex_pulse_signals)} | OI_Sigs={len(oi_signals)} | 1D Swing={len(signals_1h)} | "
        f"OC={len(oc_bias)} (MCX={health['mcx_oc_count']}) | MCX_Hist={len(mcx_history)} | "
        f"InstCache={health['inst_cache_hit']} | HistCache={health['hist_cache_hit']} | Fast1Call={health['intraday_only_hits']} | Cutoff={health['closed_candle_cutoff']}"
    )

if __name__ == "__main__":
    main()
