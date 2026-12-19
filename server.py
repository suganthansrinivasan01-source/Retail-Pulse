#!/usr/bin/env python3
"""BDM beat tool. Zero dependencies: Python 3.9+ standard library only.

    python3 server.py            -> http://localhost:8000
    python3 server.py --demo     -> same, plus ~3 weeks of simulated visits so the manager view has data
"""
import csv, json, math, os, random, re, sqlite3, sys, time
from collections import defaultdict
from datetime import datetime, timedelta, date
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
DB = os.path.join(ROOT, "visits.db")

# ---------------------------------------------------------------- cleaning
TOWN = {"madras": "Chennai", "chennai": "Chennai", "cbe": "Coimbatore", "coimbatore": "Coimbatore",
        "mdu": "Madurai", "madurai": "Madurai", "nellai": "Tirunelveli", "tirunelveli": "Tirunelveli",
        "tanjore": "Thanjavur", "thanjavur": "Thanjavur", "trichy": "Trichy", "tiruchirappalli": "Trichy",
        "tirupur": "Tiruppur", "tiruppur": "Tiruppur", "salem": "Salem", "erode": "Erode",
        "vellore": "Vellore", "karur": "Karur", "dindigul": "Dindigul"}
DATE_FMTS = ("%d/%m/%Y", "%Y-%m-%d", "%d-%b-%y")


def hav(a, b, c, d):
    p = math.pi / 180
    x = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742000 * math.asin(math.sqrt(x))


def parse_date(s):
    for f in DATE_FMTS:
        try:
            return datetime.strptime(s.strip(), f).date().isoformat()
        except Exception:
            pass
    return None


def clean_phone(s):
    d = re.sub(r"\D", "", s or "")
    if len(d) == 12 and d.startswith("91"):
        d = d[2:]
    return d if len(d) == 10 else None


def clean_name(s):
    s = re.sub(r"\s+-\s*branch$", "", (s or "").strip(), flags=re.I)
    return s.title() if s.isupper() else s


def credit(s):
    s = (s or "").strip().lower()
    if s == "cod":
        return 0
    m = re.match(r"\d+", s)
    return int(m.group()) if m else None


def load():
    outlets = list(csv.DictReader(open(os.path.join(DATA, "outlets.csv"), encoding="utf-8-sig")))
    bill = list(csv.DictReader(open(os.path.join(DATA, "billing-monthly.csv"), encoding="utf-8-sig")))
    months = sorted({r["Month"] for r in bill})
    rows, issues = {}, defaultdict(int)
    for r in outlets:
        t = TOWN.get(r["Town"].strip().lower())
        name = clean_name(r["Outlet Name"])
        if not name:
            issues["missing_name"] += 1
            name = f"(unnamed) {r['Owner Name'].strip()}'s shop"
        lat = float(r["Latitude"]) if r["Latitude"] else None
        lng = float(r["Longitude"]) if r["Longitude"] else None
        rows[r["Outlet Code"]] = dict(
            code=r["Outlet Code"], name=name, type=r["Type"], town=t, owner=r["Owner Name"].strip(),
            phone=clean_phone(r["Phone"]), onboarded=parse_date(r["Onboarded"]), credit_days=credit(r["Credit Days"]),
            lat=lat, lng=lng, status_raw=(r["Status"] or "").strip().lower() or None, dup_of=None)
    # GPS outliers: >40 km from town median is a data error, not a location
    by_town = defaultdict(list)
    for o in rows.values():
        if o["lat"] is not None:
            by_town[o["town"]].append(o)
    for t, L in by_town.items():
        la = sorted(o["lat"] for o in L)[len(L) // 2]; ln = sorted(o["lng"] for o in L)[len(L) // 2]
        for o in L:
            if hav(la, ln, o["lat"], o["lng"]) > 40000:
                o["lat"] = o["lng"] = None; issues["gps_outlier_dropped"] += 1
    # duplicates: same owner + onboarding date + town (the OA0798+ block re-keys existing shops)
    seen = {}
    for code in sorted(rows):
        o = rows[code]
        k = (o["owner"].lower(), o["onboarded"], o["town"])
        if k in seen:
            o["dup_of"] = seen[k]; issues["duplicate_codes_merged"] += 1
        else:
            seen[k] = code
    # monthly series, merging duplicate codes into the canonical outlet
    series = defaultdict(lambda: {m: [0, 0] for m in months})
    for r in bill:
        c = r["Outlet Code"]; c = rows[c]["dup_of"] or c
        series[c][r["Month"]][0] += int(r["Units"]); series[c][r["Month"]][1] += int(r["Value"])
    issues["no_gps"] = sum(1 for o in rows.values() if o["lat"] is None and not o["dup_of"])
    issues["no_phone"] = sum(1 for o in rows.values() if not o["phone"] and not o["dup_of"])
    issues["status_blank"] = sum(1 for o in rows.values() if not o["status_raw"])
    return rows, series, months, dict(issues)


OUTLETS, SERIES, MONTHS, ISSUES = load()
ASOF = MONTHS[-1]  # "this month" = latest month in the billing file


def mlabel(m):
    return datetime.strptime(m, "%Y-%m").strftime("%b")


def money(v):
    return f"₹{v/1e5:.1f}L" if v >= 1e5 else f"₹{round(v/1e3)}k"


def enrich():
    for code, o in OUTLETS.items():
        if o["dup_of"]:
            continue
        s = SERIES.get(code) or {m: [0, 0] for m in MONTHS}
        v = [s[m][1] for m in MONTHS]; u = [s[m][0] for m in MONTHS]
        billed = [x for x, n in zip(v, u) if n > 0]
        base = sum(billed) / len(billed) if billed else 0
        last, prev = v[-1], v[-2]
        a3 = sum(v[-4:-1]) / 3
        if u[-1] > 0: state = "Billing"
        elif sum(u[-4:-1]) > 0: state = "Slipping"
        elif sum(u) > 0: state = "Lapsed"
        else: state = "Never"
        lastm = next((MONTHS[i] for i in range(len(MONTHS) - 1, -1, -1) if u[i] > 0), None)
        w, why = 1.0, ""
        if state == "Billing":
            ch = (last - a3) / a3 if a3 else 0
            if a3 and ch <= -0.3: w, why = 1.4, f"Down {abs(round(ch*100))}% vs 3-month average"
            elif a3 and ch >= 0.3: w, why = 1.1, f"Up {round(ch*100)}% vs 3-month average. Push the range"
            elif base < 2e5 and max(u) <= 2: w, why = 0.4, "Tiny account. Quick visit, check stock"
            else: why = "Steady. Hold the relationship, ask for more"
        elif state == "Slipping": w, why = 1.6, f"Did not bill in {mlabel(ASOF)}. Was {money(base)}/month"
        elif state == "Lapsed":
            w = 1.2 if base > 2e5 else 0.5
            why = f"Last billed {mlabel(lastm)}. Was {money(base)}/month. Win back"
        else: base, w, why = 30000, 1.0, "Never billed. Find out why, open the account"
        o.update(state=state, base=base, last=last, prev=prev, w=w, why=why, series=[[m, u[i], v[i]] for i, m in enumerate(MONTHS)])
    ranked = sorted((o for o in OUTLETS.values() if not o["dup_of"] and o["base"]), key=lambda o: -o["base"])
    for i, o in enumerate(ranked):
        o["tier"] = "A" if i < len(ranked) * .2 else "B" if i < len(ranked) * .5 else "C"
    for o in OUTLETS.values():
        if not o["dup_of"] and "tier" not in o: o["tier"] = "C"


enrich()
CANON = {c: o for c, o in OUTLETS.items() if not o["dup_of"]}
TOWNS = sorted({o["town"] for o in CANON.values()})
BDM_NAMES = ["Arun Prakash", "Balaji Raman", "Chandru Selvan", "Dhanush Kumar", "Elango Murthy", "Faizal Ahmed",
             "Ganesan Pillai", "Harish Babu", "Imran Khan", "Jegan Nathan", "Karthikeyan S", "Lakshmanan V"]


def load_bdms():
    # bdms.csv was not in the pack I received, so: use it if present, else one BDM per town (12 towns = 12 BDMs).
    p = os.path.join(DATA, "bdms.csv")
    out = []
    if os.path.exists(p):
        for i, r in enumerate(csv.DictReader(open(p, encoding="utf-8-sig"))):
            low = {k.strip().lower(): v for k, v in r.items()}
            name = next((v for k, v in low.items() if "name" in k), f"BDM {i+1}")
            terr = " ".join(v for k, v in low.items() if "territ" in k or "town" in k or "area" in k)
            towns = [t for t in TOWNS if any(TOWN.get(w.strip().lower()) == t for w in re.split(r"[,/;|&]| and ", terr)) or t.lower() in terr.lower()]
            out.append(dict(id=i + 1, name=name, towns=towns, code=next((v for k, v in low.items() if "code" in k), "")))
        if out and all(b["towns"] for b in out):
            return out
        out = []
    return [dict(id=i + 1, name=BDM_NAMES[i], towns=[t], code=f"BDM{i+1:03d}") for i, t in enumerate(TOWNS)]


BDMS = load_bdms()
BDM = {b["id"]: b for b in BDMS}
NO_TALK = ("shop closed", "owner not available")  # logged as a visit, but no conversation happened


def load_log():
    p = os.path.join(DATA, "visit-log.csv")
    if not os.path.exists(p): return []
    rows = []
    for r in csv.DictReader(open(p, encoding="utf-8-sig")):
        d = parse_date(r["Visit Date"])
        if d and r["Outlet Code"] in OUTLETS:
            rows.append(dict(bdm=r["BDM Code"], outlet=OUTLETS[r["Outlet Code"]]["dup_of"] or r["Outlet Code"], date=d, time=r["Check In"],
                             dur=int(r["Duration (mins)"]) if r["Duration (mins)"].strip().isdigit() else None,
                             remark=r["Remarks"].strip().lower(), purpose=r["Purpose"].strip().lower(), raw=r["Outlet Code"]))
    return rows


LOG = load_log()
HIST = defaultdict(list)  # outlet -> dates of old-log visits where a conversation could have happened
for _r in LOG:
    if _r["remark"] not in NO_TALK: HIST[_r["outlet"]].append(_r["date"])


def audit_log():
    if not LOG: return None
    n = len(LOG); code2town = {b["code"]: b["towns"] for b in BDMS}
    pct = lambda x: round(100 * x / n)
    tier = {t: [o for o in CANON.values() if o["tier"] == t] for t in "ABC"}
    cnt = defaultdict(int)
    for r in LOG: cnt[r["outlet"]] += 1
    avg = {t: round(sum(cnt[o["code"]] for o in L) / len(L), 1) for t, L in tier.items()}
    never = sum(1 for r in LOG if CANON[r["outlet"]]["state"] == "Never")
    a_share = sum(1 for r in LOG if CANON[r["outlet"]]["tier"] == "A")
    tot = sum(o["base"] for o in CANON.values() if o["state"] != "Never"); a_bill = sum(o["base"] for o in tier["A"])
    outside = sum(1 for r in LOG if code2town.get(r["bdm"]) and CANON[r["outlet"]]["town"] not in code2town[r["bdm"]])
    perday = defaultdict(int); seen = defaultdict(int)
    for r in LOG: perday[(r["bdm"], r["date"])] += 1; seen[(r["bdm"], r["raw"], r["date"])] += 1
    per_bdm = []
    for b in BDMS:
        L = [r for r in LOG if r["bdm"] == b["code"]]
        if not L: continue
        days = {r["date"] for r in L}
        per_bdm.append(dict(name=b["name"], visits=len(L), per_day=round(len(L) / len(days), 1),
                            no_talk=round(100 * sum(1 for r in L if r["remark"] in NO_TALK) / len(L)),
                            never=round(100 * sum(1 for r in L if CANON[r["outlet"]]["state"] == "Never") / len(L)),
                            sunday=sum(1 for r in L if datetime.fromisoformat(r["date"]).weekday() == 6),
                            max_day=max(perday[(b["code"], d)] for d in days)))
    return dict(visits=n, first=min(r["date"] for r in LOG), last=max(r["date"] for r in LOG),
                never_billed_pct=pct(never), a_visit_pct=pct(a_share), a_billing_pct=round(100 * a_bill / tot), avg_visits=avg,
                no_talk_pct=pct(sum(1 for r in LOG if r["remark"] in NO_TALK)), no_duration_pct=pct(sum(1 for r in LOG if r["dur"] is None)),
                sunday=sum(1 for r in LOG if datetime.fromisoformat(r["date"]).weekday() == 6), outside_pct=pct(outside),
                dup_code=sum(1 for r in LOG if r["raw"] != r["outlet"]), same_day_repeat=sum(1 for v in seen.values() if v > 1),
                heavy_days=sum(1 for v in perday.values() if v > 12), odd_hours=sum(1 for r in LOG if r["time"][:2] in ("00", "01", "02", "03", "04", "23")),
                never_outlets=sum(1 for o in CANON.values() if o["state"] == "Never"), per_bdm=per_bdm)

AUDIT = audit_log()

# ---------------------------------------------------------------- checklists (never more than five)
BLOCKERS = ["Stock not available", "Price / margin", "Cash flow / payment pressure", "Customer demand weak",
            "Competitor scheme", "Slow-moving stock", "Credit limit / terms", "Delivery / service issue", "Nothing, healthy"]
HELP = ["Fix delivery / allocation", "Pass margin or scheme query to office", "Credit review request", "Display / POS material",
        "Return or swap slow stock", "Demo / training for staff", "Follow-up call from me", "Nothing needed"]
CHECKLIST = {
    "General Trade": ["Walk through this month vs last month with the owner", "Ask what is holding them back",
                      "Agree one thing we will do", "Collect what is owed", "Get the next order"],
    "Mobile Specialist": ["Walk through this month vs last month, model by model", "Ask what is not selling and why",
                          "Agree one thing we will do (stock, scheme, swap)", "Collect what is owed", "Get the next order"],
    "Premium Reseller": ["Review this month vs last month and the latest launches", "Ask what stops a bigger premium share",
                         "Agree one thing we will do (allocation, display, finance)", "Collect what is owed", "Get the next order, including new launches"],
    "Multi-Yard": ["Review this month vs last month across all counters", "Ask which counter or branch is weak and why",
                   "Agree one thing we will do", "Collect what is owed and check credit exposure", "Get the next order per counter"],
}

# ---------------------------------------------------------------- db
def db():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row; return c


def init_db():
    c = db()
    c.executescript("""create table if not exists visits(
      id integer primary key, bdm integer, outlet text, started text, ended text,
      lat real, lng real, acc real, gps_source text, dist_m real, candidates text, pin_status text,
      planned integer, blocker text, help text, steps text, collected real, order_units integer, order_reason text,
      next_visit text, notes text, flags text);
      create index if not exists v_bdm on visits(bdm, started);""")
    c.commit(); c.close()


def now(): return datetime.now().replace(microsecond=0)


def week_start(d): return d - timedelta(days=d.weekday())

# ---------------------------------------------------------------- planning
def last_visit_before(c, outlet, before):
    r = c.execute("select max(started) s from visits where outlet=? and started<?", (outlet, before)).fetchone()
    h = max((d for d in HIST.get(outlet, []) if d < before[:10]), default=None)
    return max(x for x in (r["s"], h) if x) if (r["s"] or h) else None


def plan_week(c, bdm, wk):
    """Top 42 outlets (6 days x 7) by value at stake, grouped geographically into days, nearest-neighbour ordered."""
    towns = BDM[bdm]["towns"]
    pool = [o for o in CANON.values() if o["town"] in towns and o["state"] != "Never" or (o["town"] in towns and o["status_raw"] == "active")]
    scored = []
    for o in pool:
        lv = last_visit_before(c, o["code"], wk.isoformat())
        age = (wk - datetime.fromisoformat(lv).date()).days if lv else 999
        bonus = 0.3 if age == 999 else min(age / 28, 1) * 0.3
        scored.append((o["base"] * (o["w"] + bonus), o))
    top = [o for _, o in sorted(scored, key=lambda x: -x[0])[:42]]
    geo = [o for o in top if o["lat"] is not None]; nogeo = [o for o in top if o["lat"] is None]
    days = [[] for _ in range(6)]
    if geo:
        cla = sum(o["lat"] for o in geo) / len(geo); clo = sum(o["lng"] for o in geo) / len(geo)
        geo.sort(key=lambda o: math.atan2(o["lat"] - cla, o["lng"] - clo))
        n = len(geo)
        for i, o in enumerate(geo): days[min(i * 6 // n, 5)].append(o)
    for o in nogeo: min(days, key=len).append(o)
    out = []
    for d in days:
        rest = [o for o in d if o["lat"] is not None]; tail = [o for o in d if o["lat"] is None]
        route = []
        if rest:
            cur = rest.pop(0); route.append(cur)
            while rest:
                cur = min(rest, key=lambda o: hav(cur["lat"], cur["lng"], o["lat"], o["lng"])); rest.remove(cur); route.append(cur)
        out.append(route + tail)
    return out


def card(o, extra=None):
    d = dict(code=o["code"], name=o["name"], type=o["type"], town=o["town"], owner=o["owner"], tier=o["tier"], state=o["state"],
             why=o["why"], last=o["last"], prev=o["prev"], base=o["base"], has_gps=o["lat"] is not None, credit_days=o["credit_days"],
             status_raw=o["status_raw"], last_label=money(o["last"]), prev_label=money(o["prev"]), base_label=money(o["base"]))
    if extra: d.update(extra)
    return d

# ---------------------------------------------------------------- visit trust flags
def near_outlets(lat, lng, radius):
    return sorted(((hav(lat, lng, o["lat"], o["lng"]), o) for o in CANON.values() if o["lat"] is not None
                   and abs(o["lat"] - lat) < .004 and abs(o["lng"] - lng) < .004 and hav(lat, lng, o["lat"], o["lng"]) <= radius),
                  key=lambda x: x[0])


def checkin(c, body):
    bdm, code = int(body["bdm"]), body["outlet"]
    o = CANON[code]
    lat, lng, acc = body.get("lat"), body.get("lng"), body.get("acc") or 0
    src = body.get("source", "device")
    flags, cands, dist = [], [], None
    if lat is None:
        flags.append("no_gps")
    else:
        cands = [dict(code=x["code"], name=x["name"], dist=round(dd)) for dd, x in near_outlets(lat, lng, 120)]
        if o["lat"] is not None:
            dist = hav(lat, lng, o["lat"], o["lng"])
            if dist > 200: flags.append("far_from_outlet")
        else:
            flags.append("master_gps_missing")
        if acc > 100: flags.append("poor_gps_accuracy")
        if src == "demo": flags.append("simulated_gps")
    ambiguous = len([x for x in cands if x["code"] != code]) > 0
    pin_status = "n/a"
    # shared-wall defence: when other outlets are within 120 m of the phone, ask for the last 4 digits of the owner's phone
    if ambiguous or lat is None:
        if not o["phone"]: pin_status = "unverifiable"; flags.append("unverified_outlet")
        elif body.get("pin") == o["phone"][-4:]: pin_status = "ok"
        elif body.get("skip_pin") or body.get("pin"): pin_status = "failed" if body.get("pin") else "skipped"; flags.append("unverified_outlet")
        else:
            return dict(need_pin=True, candidates=cands, outlet=card(o))
    prev = c.execute("select started, lat, lng from visits where bdm=? order by started desc limit 1", (bdm,)).fetchone()
    t = now()
    if prev and prev["lat"] is not None and lat is not None:
        mins = (t - datetime.fromisoformat(prev["started"])).total_seconds() / 60
        km = hav(prev["lat"], prev["lng"], lat, lng) / 1000
        if mins < 5 and km > 2: flags.append("impossible_travel")
    open_v = c.execute("select id from visits where bdm=? and ended is null and outlet=?", (bdm, code)).fetchone()
    if open_v: return dict(visit_id=open_v["id"], resumed=True)
    wk = week_start(t.date()); plan = plan_week(c, bdm, wk)
    planned = int(any(x["code"] == code for d in plan for x in d))
    cur = c.execute("insert into visits(bdm,outlet,started,lat,lng,acc,gps_source,dist_m,candidates,pin_status,planned,flags) values(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (bdm, code, t.isoformat(), lat, lng, acc, src, dist, json.dumps(cands), pin_status, planned, json.dumps(flags)))
    # first verified visit to an outlet with no master GPS fixes the master data
    if o["lat"] is None and lat is not None and pin_status in ("ok", "n/a") and src != "demo":
        o["lat"], o["lng"] = lat, lng
    c.commit()
    return dict(visit_id=cur.lastrowid, flags=flags, dist=None if dist is None else round(dist), pin_status=pin_status)


def finish(c, vid, body):
    v = c.execute("select * from visits where id=?", (vid,)).fetchone()
    flags = json.loads(v["flags"]); t = now()
    steps = body.get("steps", {})
    done = sum(1 for k in "12345" if steps.get(k))
    if (t - datetime.fromisoformat(v["started"])).total_seconds() < 180: flags.append("short_visit")
    if done < 3: flags.append("checklist_incomplete")
    c.execute("update visits set ended=?, blocker=?, help=?, steps=?, collected=?, order_units=?, order_reason=?, next_visit=?, notes=?, flags=? where id=?",
              (t.isoformat(), body.get("blocker"), body.get("help"), json.dumps(steps), body.get("collected"), body.get("order_units"),
               body.get("order_reason"), body.get("next_visit"), body.get("notes"), json.dumps(flags), vid))
    c.commit()
    return dict(ok=True, done=done, flags=flags)

# ---------------------------------------------------------------- manager view
FLAG_TEXT = {"far_from_outlet": "GPS more than 200 m from the shop", "unverified_outlet": "Could not confirm which shop (shared wall / no owner check)",
             "short_visit": "Under 3 minutes", "checklist_incomplete": "Fewer than 3 of 5 steps done", "impossible_travel": "Too far from the previous visit, too fast",
             "no_gps": "No GPS", "poor_gps_accuracy": "Weak GPS signal", "simulated_gps": "Simulated GPS (demo)", "master_gps_missing": "Shop had no location on file"}


def manager(c, days):
    since = (now() - timedelta(days=days)).isoformat()
    vs = [dict(r) for r in c.execute("select * from visits where started>=? and ended is not null", (since,))]
    allv = defaultdict(list)
    for v in vs: allv[v["bdm"]].append(v)
    rows = []
    for b in BDMS:
        L = allv[b["id"]]
        mine = [o for o in CANON.values() if o["town"] in b["towns"]]
        top = [o for o in mine if o["tier"] == "A"]
        visited = {v["outlet"] for v in L}
        mins = [(datetime.fromisoformat(v["ended"]) - datetime.fromisoformat(v["started"])).total_seconds() / 60 for v in L]
        tot = sum(mins) or 1
        ta = sum(m for m, v in zip(mins, L) if CANON[v["outlet"]]["tier"] == "A")
        fl = [json.loads(v["flags"]) for v in L]
        bad = sum(1 for f in fl if set(f) & {"far_from_outlet", "unverified_outlet", "impossible_travel", "short_visit"})
        rev_risk = sum(o["base"] for o in mine if o["state"] in ("Slipping", "Lapsed") and o["code"] not in visited and o["base"] > 2e5)
        rows.append(dict(bdm=b["id"], name=b["name"], towns=b["towns"], visits=len(L), outlets=len(visited), territory=len(mine),
                         a_total=len(top), a_visited=len([o for o in top if o["code"] in visited]),
                         avg_min=round(sum(mins) / len(mins), 1) if mins else 0, time_on_a=round(100 * ta / tot),
                         steps_done=round(sum(sum(1 for k in "12345" if json.loads(v["steps"] or "{}").get(k)) for v in L) / (5 * len(L)) * 100) if L else 0,
                         verified=round(100 * (len(L) - bad) / len(L)) if L else 0,
                         collected=sum(v["collected"] or 0 for v in L), orders=sum(v["order_units"] or 0 for v in L),
                         off_plan=round(100 * sum(1 for v in L if not v["planned"]) / len(L)) if L else 0,
                         at_risk=money(rev_risk), at_risk_val=rev_risk))
    bl = defaultdict(int)
    for v in vs:
        if v["blocker"]: bl[v["blocker"]] += 1
    flagged = []
    for v in sorted(vs, key=lambda v: v["started"], reverse=True):
        f = [x for x in json.loads(v["flags"]) if x not in ("simulated_gps",)]
        if f:
            o = CANON[v["outlet"]]
            flagged.append(dict(when=v["started"], bdm=BDM[v["bdm"]]["name"], outlet=o["name"], town=o["town"], flags=[FLAG_TEXT.get(x, x) for x in f],
                                dist=None if v["dist_m"] is None else round(v["dist_m"])))
    return dict(days=days, bdms=rows, blockers=sorted(bl.items(), key=lambda x: -x[1]), flagged=flagged[:60], total_visits=len(vs),
                data_issues=ISSUES, asof=mlabel(ASOF), baseline=AUDIT)

# ---------------------------------------------------------------- demo seeding
def seed_demo():
    c = db()
    if c.execute("select count(*) from visits").fetchone()[0]: c.close(); return
    random.seed(7); t0 = now()
    profile = {b["id"]: ("good" if i % 3 != 2 else "cherry" if i % 6 == 2 else "gaming") for i, b in enumerate(BDMS)}
    for b in BDMS:
        p = profile[b["id"]]
        for back in range(21, 0, -1):
            d = (t0 - timedelta(days=back)).date()
            if d.weekday() == 6: continue
            plan = plan_week(c, b["id"], week_start(d))[d.weekday()]
            if p == "cherry": plan = [o for o in plan if o["tier"] != "C"] + [o for o in plan if o["tier"] == "C"][:1]
            if p == "gaming": plan = plan[:3] + random.sample([o for o in CANON.values() if o["town"] in b["towns"]], 4)
            ts = datetime(d.year, d.month, d.day, 9, random.randint(0, 40))
            for o in plan[: random.randint(4, 7)]:
                dur = random.randint(14, 40) if p == "good" else random.randint(8, 25) if p == "cherry" else random.randint(1, 4)
                lat = lng = dist = None; fl = []
                if o["lat"] is not None:
                    far = p == "gaming" and random.random() < .5
                    dist = random.uniform(300, 1500) if far else random.uniform(5, 70)
                    ang = random.random() * 6.28
                    lat = o["lat"] + dist * math.cos(ang) / 111000; lng = o["lng"] + dist * math.sin(ang) / 111000
                    if far: fl.append("far_from_outlet")
                if dur < 3: fl.append("short_visit")
                full = p == "good" or random.random() < .6
                steps = {k: (True if full or random.random() < .5 else False) for k in "12345"}
                if sum(steps.values()) < 3: fl.append("checklist_incomplete")
                typ = CHECKLIST[o["type"]]
                bl = random.choice(BLOCKERS) if steps["2"] else None
                c.execute("insert into visits(bdm,outlet,started,ended,lat,lng,acc,gps_source,dist_m,candidates,pin_status,planned,blocker,help,steps,collected,order_units,next_visit,flags) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (b["id"], o["code"], ts.isoformat(), (ts + timedelta(minutes=dur)).isoformat(), lat, lng, 12, "demo-seed", dist, "[]", "n/a", 1,
                           bl, random.choice(HELP) if steps["3"] else None, json.dumps(steps),
                           random.choice([0, 0, 25000, 60000, 120000]) if steps["4"] else None, random.randint(0, 6) if steps["5"] else None, None, json.dumps(fl)))
                ts += timedelta(minutes=dur + random.randint(15, 45))
    c.commit(); c.close()

# ---------------------------------------------------------------- http
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def static(self, p):
        f = os.path.join(ROOT, "static", "index.html" if p in ("/", "") else p.lstrip("/"))
        if not os.path.abspath(f).startswith(os.path.join(ROOT, "static")) or not os.path.isfile(f):
            return self.send({"error": "not found"}, 404)
        b = open(f, "rb").read()
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8" if f.endswith(".html") else "text/plain"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}; p = u.path
        if not p.startswith("/api/"): return self.static(p)
        c = db()
        try:
            if p == "/api/bdms": return self.send([dict(id=b["id"], name=b["name"], towns=b["towns"]) for b in BDMS])
            if p == "/api/today":
                bdm = int(q["bdm"]); t = now(); wd = min(t.weekday(), 5) if t.weekday() != 6 else 0
                wk = week_start(t.date() if t.weekday() != 6 else t.date() + timedelta(days=1))
                plan = plan_week(c, bdm, wk)
                done = {r["outlet"]: r["id"] for r in c.execute("select outlet,id from visits where bdm=? and started>=? and ended is not null", (bdm, wk.isoformat()))}
                openv = c.execute("select id, outlet from visits where bdm=? and ended is null", (bdm,)).fetchone()
                return self.send(dict(day=wd, day_name=["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][wd], asof=mlabel(ASOF), open_visit=dict(openv) if openv else None,
                                      week=[dict(day=i, n=len(d), done=sum(1 for o in d if o["code"] in done)) for i, d in enumerate(plan)],
                                      stops=[card(o, dict(visited=o["code"] in done)) for o in plan[wd]]))
            if p == "/api/search":
                towns = BDM[int(q["bdm"])]["towns"]; s = q.get("q", "").lower().strip()
                res = [o for o in CANON.values() if o["town"] in towns and (s in o["name"].lower() or s in o["owner"].lower() or s in o["code"].lower())]
                return self.send([card(o) for o in sorted(res, key=lambda o: -o["base"])[:30]])
            if p.startswith("/api/outlet/"):
                o = CANON[p.rsplit("/", 1)[1]]
                lv = c.execute("select * from visits where outlet=? and ended is not null order by started desc limit 3", (o["code"],)).fetchall()
                return self.send(dict(card(o), series=[dict(m=mlabel(m), units=u, value=v) for m, u, v in o["series"]], checklist=CHECKLIST[o["type"]],
                                      blockers=BLOCKERS, help=HELP, phone_hint=bool(o["phone"]), onboarded=o["onboarded"],
                                      history=[dict(when=r["started"][:10], blocker=r["blocker"], help=r["help"], collected=r["collected"], units=r["order_units"], bdm=BDM[r["bdm"]]["name"]) for r in lv]))
            if p == "/api/locate":  # demo only: lets a laptop pretend to stand at a shop (jittered ~25 m)
                o = CANON[q["code"]]
                if o["lat"] is None: return self.send(dict(lat=None, lng=None))
                return self.send(dict(lat=o["lat"] + random.uniform(-.0002, .0002), lng=o["lng"] + random.uniform(-.0002, .0002)))
            if p == "/api/manager": return self.send(manager(c, int(q.get("days", 7))))
        except Exception as e:
            return self.send({"error": str(e)}, 400)
        finally: c.close()
        self.send({"error": "not found"}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}"); c = db(); p = urlparse(self.path).path
        try:
            if p == "/api/checkin": return self.send(checkin(c, body))
            m = re.match(r"/api/visit/(\d+)/finish", p)
            if m: return self.send(finish(c, int(m.group(1)), body))
        except Exception as e:
            return self.send({"error": str(e)}, 400)
        finally: c.close()
        self.send({"error": "not found"}, 404)


if __name__ == "__main__":
    init_db()
    if "--demo" in sys.argv: seed_demo()
    port = int(os.environ.get("PORT", 8000))
    print(f"{len(CANON)} outlets (merged {ISSUES.get('duplicate_codes_merged',0)} duplicate codes), {len(BDMS)} BDMs. http://localhost:{port}   manager view: /manager.html")
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
