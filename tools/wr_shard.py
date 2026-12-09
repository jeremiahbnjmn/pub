"""Whole-race test, one shard: real CM19 races -> GlobalSim and Kachi, many seeds each -> summed scores.
The output holds only sums over races (no race ids, no per-race values), so it is safe to keep in a public repo.

Usage: python3 -I wr_shard.py <cm dir> <shard> <shards> <out.json> [options]
  --races N        0 = all races; else a fixed hash sample of about N races (of --total) for a trial run
  --seeds 50       seeds per race (the same seeds for both sims)
  --shape-seeds 10 first seeds that also count positions at the quarter marks (both sims, so the noise is equal)
  --unique-level 4 assumed level of each uma's own unique skill (levels are not in the data)
  --gs-bin, --gs-dir     GlobalSim engine and source folder (settings + skill table)
  --kachi-bin, --kachi-data  Kachi wholerace helper (scripts/kachi_wholerace.rs) and its data folder
Shard k takes replay files k, k+shards, k+2*shards, ... (sorted by name).
"""
import argparse, gzip, json, math, os, random, subprocess, sys, tempfile, time, zlib

try:
    import orjson
    loads = orjson.loads
except ImportError:
    loads = json.loads

ap = argparse.ArgumentParser()
ap.add_argument("cm"); ap.add_argument("shard", type=int); ap.add_argument("shards", type=int); ap.add_argument("out")
ap.add_argument("--races", type=int, default=0); ap.add_argument("--total", type=int, default=148925)
ap.add_argument("--seeds", type=int, default=50); ap.add_argument("--shape-seeds", type=int, default=10)
ap.add_argument("--unique-level", type=int, default=4)
ap.add_argument("--gs-bin", required=True); ap.add_argument("--gs-dir", required=True)
ap.add_argument("--kachi-bin", required=True); ap.add_argument("--kachi-data", required=True)
a = ap.parse_args()

COURSE, DISTANCE = 10808, 2200.0
GROUND = {"1": "Good", "2": "Yielding", "3": "Soft", "4": "Heavy"}
WEATHER = {"1": "Sunny", "2": "Cloudy", "3": "Rainy", "4": "Snowy"}
SEASON = {"1": "Spring", "2": "Summer", "3": "Autumn", "4": "Winter", "5": "Sakura"}
GS_STYLE = {1: "Nige", 2: "Senkou", 3: "Sasi", 4: "Oikomi", 5: "Oonige"}
APT = {8: "S", 7: "A", 6: "B", 5: "C", 4: "D", 3: "E", 2: "F", 1: "G"}
RACE_INSTANCE, TIME_DAYTIME, RACE_TYPE_CHAMPIONS = 800017, 2, 5  # see docs/base-test.md

settings = json.load(open(os.path.join(a.gs_dir, "examples/v77-settings.json")))
settings.pop("retainAllFrames", None); settings.pop("dataSignature", None)
skill_text = open(os.path.join(a.gs_dir, "data/v70-skill-data.json")).read().strip()
skill_ids = set(json.loads(skill_text))

def is_unique(sid): return str(sid).startswith("1") and len(str(sid)) == 6
def level(sid): return a.unique_level if is_unique(sid) else 1
def keep(rid): return a.races == 0 or zlib.crc32(rid.encode()) % 1_000_000 < a.races / a.total * 1_000_000

stats = {"races": 0, "skipped": {}, "errors": {}, "files": 0, "seconds": {}}
def skip(why): stats["skipped"][why] = stats["skipped"].get(why, 0) + 1

# ---------- 1. Build the races of this shard ----------
t0 = time.time()
rep_dir, team_dir = os.path.join(a.cm, "replays"), os.path.join(a.cm, "teams")
files = sorted(os.listdir(rep_dir))[a.shard::a.shards]
races = {}  # rid -> dict(gs=request text, truth=...)
kjobs = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
for fn in files:
    stats["files"] += 1
    reps = json.load(gzip.open(os.path.join(rep_dir, fn)))["races"]
    teams = json.load(gzip.open(os.path.join(team_dir, fn)))["races"]
    for rid in sorted(set(reps) | set(teams)):
        if not keep(rid): continue
        if rid not in reps or rid not in teams: skip("missing replay or team data"); continue
        r = reps[rid]; race = r["race"]; horses = r["replay"]["raceHorseDataArray"]
        th = {h["frameOrder"] + 1: h for t in teams[rid] for h in t["horses"]}  # team data counts gates from 0
        hs = sorted(horses, key=lambda h: h["frame_order"])
        if len(hs) != 9 or set(th) != {h["frame_order"] for h in hs}: skip("not 9 matched horses"); continue
        if any((h["speed"], h["chara_id"]) != (th[h["frame_order"]]["speed"], th[h["frame_order"]]["charaId"]) for h in hs):
            skip("replay and team data disagree"); continue
        if race["courseId"] != COURSE: skip("other course"); continue
        if any(th[h["frame_order"]]["strategy"] not in GS_STYLE for h in hs): skip("unknown strategy code"); continue  # 5 umas have code 6
        if sorted(th[h["frame_order"]]["finishOrder"] for h in hs) != list(range(1, 10)): skip("finish places not 1-9"); continue
        if any(str(s) not in skill_ids for h in hs for s in h["skill_array"]): skip("skill missing from GlobalSim table"); continue
        rng = random.Random(zlib.crc32(rid.encode()))
        seeds = [rng.randrange(-2**31, 2**31) for _ in range(a.seeds)]
        gs_h, k_h = [], []
        for h in hs:
            t = th[h["frame_order"]]
            gs_h.append({
                "speed": h["speed"], "stamina": h["stamina"], "power": h["pow"], "guts": h["guts"], "wisdom": h["wiz"],
                "strategy": GS_STYLE[t["strategy"]], "distanceAptitude": APT[h["apt_distance"]],
                "surfaceAptitude": APT[h["apt_ground"]], "strategyAptitude": APT[h["apt_style"]],
                "mood": h["motivation"] - 3, "gateIndex": h["frame_order"] - 1, "teamId": h["team_id"],
                "charaId": h["chara_id"], "careerWins": h["single_mode_win_count"],
                "skills": [{"skillId": str(s), "level": level(s), "isUnique": is_unique(s)} for s in h["skill_array"]]})
            k_h.append({
                "chara_id": h["chara_id"], "card_id": h["card_id"], "speed": h["speed"], "stamina": h["stamina"],
                "pow": h["pow"], "guts": h["guts"], "wiz": h["wiz"], "running_style": h["running_style"],
                "motivation": h["motivation"], "proper_distance": [h["apt_distance"]] * 4,
                "proper_running_style": [h["apt_style"]] * 4, "proper_ground": [h["apt_ground"]] * 2,
                "skills": [{"skill_id": s, "level": level(s)} for s in h["skill_array"]],
                "team_id": h["team_id"], "frame_order": h["frame_order"], "single_mode_win_count": h["single_mode_win_count"]})
        gs_req = dict(settings, seed=seeds[0], threads=0, courseId=COURSE, groundCondition=GROUND[race["groundCondition"]],
                      weather=WEATHER[race["weather"]], season=SEASON[race["season"]], horses=gs_h)
        races[rid] = {"seeds": seeds, "gs": json.dumps(gs_req, separators=(",", ":"))[:-1], "truth": {
            "place": [th[h["frame_order"]]["finishOrder"] for h in hs],
            "t": [th[h["frame_order"]]["finishTime"] for h in hs],
            "act": [set(th[h["frame_order"]]["activatedSkillIds"]) for h in hs],
            "learned": [list(dict.fromkeys(h["skill_array"])) for h in hs],
            "rank_score": [h["rank_score"] for h in hs]}}
        kjobs.write(json.dumps({"id": rid, "seeds": seeds, "shape_seeds": a.shape_seeds, "distance": DISTANCE, "scenario": r["replay"]["raceScenario"], "race": {
            "course_set_id": COURSE, "ground_condition": int(race["groundCondition"]), "weather": int(race["weather"]),
            "season": int(race["season"]), "time": TIME_DAYTIME, "race_type": RACE_TYPE_CHAMPIONS,
            "race_instance_id": RACE_INSTANCE, "horses": k_h}}, separators=(",", ":")) + "\n")
    del reps, teams
kjobs.close()
stats["seconds"]["prepare"] = round(time.time() - t0)

# ---------- 2. Scoring ----------
SIMS = ("globalsim", "kachi")
acc = {s: {} for s in SIMS}
acc["real_check"] = {}
pair = {}  # paired per-race differences, globalsim minus kachi
def add(d, k, v): d[k] = d.get(k, 0.0) + v
def addbin(d, k, p, y):  # calibration: 10 bins of predicted chance
    b = min(int(p * 10), 9); add(d, f"{k}_bin{b}_n", 1); add(d, f"{k}_bin{b}_p", p); add(d, f"{k}_bin{b}_y", y)

def ranks(x):
    o = sorted(range(len(x)), key=lambda i: x[i]); r = [0.0] * len(x); i = 0
    while i < len(o):
        k = i
        while k + 1 < len(o) and x[o[k + 1]] == x[o[i]]: k += 1
        for m in range(i, k + 1): r[o[m]] = (i + k) / 2
        i = k + 1
    return r
def spearman(x, y):
    rx, ry = ranks(x), ranks(y); mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    c = sum((p - mx) * (q - my) for p, q in zip(rx, ry))
    v = math.sqrt(sum((p - mx) ** 2 for p in rx) * sum((q - my) ** 2 for q in ry))
    return c / v if v else 0.0

def score(sim, agg, truth, realq):
    """agg: n, place[h][k], t_sum, t_sq, q_sum (over nq seeds), nq, sk[h] = {skill: seeds}. Returns per-race values."""
    d = acc[sim]; n = agg["n"]; H = 9; fl = 0.5 / n
    place, real = agg["place"], truth["place"]
    w = real.index(1)
    pw = [place[h][0] / n for h in range(H)]
    top = max(range(H), key=lambda h: pw[h])
    ep = [sum((k + 1) * place[h][k] for k in range(H)) / n for h in range(H)]
    v = {"win_ll": -math.log(max(pw[w], fl)),
         "place_ll": sum(-math.log(max(place[h][real[h] - 1] / n, fl)) for h in range(H)) / H}
    add(d, "races", 1); add(d, "win_hit", top == w); add(d, "win_p", pw[w]); add(d, "win_ll", v["win_ll"])
    add(d, "place_ll", v["place_ll"]); add(d, "place_mae", sum(abs(ep[h] - real[h]) for h in range(H)) / H)
    add(d, "place_rho", spearman(ep, real))
    sim3 = set(sorted(range(H), key=lambda h: ep[h])[:3]); add(d, "top3", len(sim3 & {h for h in range(H) if real[h] <= 3}) / 3)
    for h in range(H): addbin(d, "win", pw[h], real[h] == 1)
    # finish times (raw seconds)
    tm = [agg["t_sum"][h] / n for h in range(H)]
    sd = [math.sqrt(max(agg["t_sq"][h] / n - tm[h] ** 2, 0)) for h in range(H)]
    rt = truth["t"]
    v["time_mae"] = sum(abs(tm[h] - rt[h]) for h in range(H)) / H
    add(d, "time_bias", sum(tm[h] - rt[h] for h in range(H)) / H); add(d, "time_mae", v["time_mae"])
    add(d, "time_in_2sd", sum(abs(rt[h] - tm[h]) <= 2 * sd[h] for h in range(H)) / H)
    add(d, "time_sd", sum(sd) / H)
    add(d, "winner_time_err", tm[w] - rt[w])
    # skills: each learned skill of each uma, sim activation chance vs did it activate in the real race
    sb = 0.0; sn = 0
    for h in range(H):
        sk = agg["sk"][h]
        for s in truth["learned"][h]:
            p = sk.get(s, 0) / n; y = s in truth["act"][h]; pc = min(max(p, fl), 1 - fl)
            kind = "u" if is_unique(s) else "o"
            add(d, f"sk_{kind}_n", 1); add(d, f"sk_{kind}_brier", (p - y) ** 2)
            add(d, f"sk_{kind}_ll", -math.log(pc if y else 1 - pc)); add(d, f"sk_{kind}_p", p); add(d, f"sk_{kind}_y", y)
            add(d, f"sk_{kind}_wrongside", (p >= 0.5) != y)
            addbin(d, "sk", p, y); sb += (p - y) ** 2; sn += 1
        add(d, "sk_real_not_learned", len(truth["act"][h] - set(truth["learned"][h])))
    v["sk_brier"] = sb / max(sn, 1)
    # race shape: place in the field at 25/50/75 %
    if realq is not None and agg.get("nq"):
        qm = 0.0
        for m in range(3):
            eq = [agg["q_sum"][h][m] / agg["nq"] for h in range(H)]; rq = [realq[h][m] for h in range(H)]
            e = sum(abs(eq[h] - rq[h]) for h in range(H)) / H; qm += e / 3
            add(d, f"q{m + 1}_mae", e); add(d, f"q{m + 1}_rho", spearman(eq, rq))
        add(d, "q_races", 1); v["q_mae"] = qm
    return v

# ---------- 3. Kachi (also decodes the real replays) ----------
t0 = time.time()
kres = {}
p = subprocess.Popen([a.kachi_bin, a.kachi_data], stdin=open(kjobs.name), stdout=subprocess.PIPE, text=True, bufsize=1 << 20)
for line in p.stdout:
    j = loads(line); rid = j.get("id")
    if rid not in races: stats["errors"]["kachi bad reply"] = stats["errors"].get("kachi bad reply", 0) + 1; continue
    if "error" in j: stats["errors"]["kachi: " + j["error"][:80]] = stats["errors"].get("kachi: " + j["error"][:80], 0) + 1; continue
    sim, real = j["sim"], j["real"]
    sim["sk"] = [{s: c for s, c in hk} for hk in sim["sk"]]
    tr = races[rid]["truth"]; rc = acc["real_check"]; add(rc, "races", 1)
    realq = None
    if not real or "error" in real: add(rc, "decode_failed", 1)
    else:
        add(rc, "place_match", real["place"] == tr["place"])
        add(rc, "skills_match", all(set(real["sk"][h]) == tr["act"][h] for h in range(9)))
        add(rc, "time_match", all(abs(real["t"][h] - tr["t"][h]) < 0.002 for h in range(9)))
        realq = real["q"]
        tr["act"] = [set(x) for x in real["sk"]]  # the server replay is the primary record; team data misses a few activations
    races[rid]["realq"] = realq
    kres[rid] = score("kachi", sim, tr, realq)
p.wait(); os.unlink(kjobs.name)
if p.returncode: stats["errors"]["kachi exit code"] = p.returncode
stats["seconds"]["kachi"] = round(time.time() - t0)

# ---------- 4. GlobalSim ----------
t0 = time.time()
gs = subprocess.Popen([os.path.abspath(a.gs_bin)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1 << 20,
                      cwd=os.path.dirname(os.path.abspath(a.gs_bin)))
def gs_run(prefix, seeds, frames):
    gs.stdin.write(prefix + ',"seeds":' + json.dumps(seeds) + ',"omitFrames":' + ("false" if frames else "true") + ',"skillData":' + skill_text + "}\n")
    gs.stdin.flush()
    return [loads(gs.stdout.readline()) for _ in seeds]
for rid, R in races.items():
    if rid not in kres: continue  # score only races both sims ran
    seeds = R["seeds"]; k = min(a.shape_seeds, len(seeds))
    reps = gs_run(R["gs"], seeds[:k], True) + (gs_run(R["gs"], seeds[k:], False) if k < len(seeds) else [])
    bad = [x["error"] for x in reps if "error" in x]
    if bad: stats["errors"]["globalsim: " + bad[0][:80]] = stats["errors"].get("globalsim: " + bad[0][:80], 0) + 1; continue
    H = 9; agg = {"n": len(reps), "place": [[0] * H for _ in range(H)], "t_sum": [0.0] * H, "t_sq": [0.0] * H,
                  "q_sum": [[0, 0, 0] for _ in range(H)], "nq": 0, "sk": [{} for _ in range(H)]}
    for i, x in enumerate(reps):
        for h, r in enumerate(x["results"]):
            agg["place"][h][int(r["finishOrder"])] += 1; t = r["finishTimeRaw"]; agg["t_sum"][h] += t; agg["t_sq"][h] += t * t
        got = [set() for _ in range(H)]
        for e in x["skillEvents"]:
            if str(e["skillId"]).isdigit(): got[e["horseIndex"]].add(int(e["skillId"]))  # also holds e.g. 'kakari' (rushed)
        for h in range(H):
            for s in got[h]: agg["sk"][h][s] = agg["sk"][h].get(s, 0) + 1
        if i < k and x.get("frames"):
            m = 0
            for f in x["frames"]:
                d = [hh["pos"] for hh in f["horses"]]
                while m < 3 and max(d) >= DISTANCE * (m + 1) / 4:
                    for h in range(H): agg["q_sum"][h][m] += 1 + sum(1 for y in d if y > d[h])
                    m += 1
                if m == 3: break
            agg["nq"] += 1
    g = score("globalsim", agg, R["truth"], R.get("realq"))
    kv = kres[rid]; stats["races"] += 1
    for key in g:
        if key in kv:
            dd = g[key] - kv[key]; add(pair, key + "_n", 1); add(pair, key + "_d", dd); add(pair, key + "_d2", dd * dd)
    tr = R["truth"]
    add(acc["real_check"], "rank_score_hit", tr["place"][max(range(9), key=lambda h: tr["rank_score"][h])] == 1)
gs.stdin.close(); gs.wait()
if gs.returncode: stats["errors"]["globalsim exit code"] = gs.returncode
stats["seconds"]["globalsim"] = round(time.time() - t0)

json.dump({"stats": stats, "acc": acc, "pair": pair, "settings": {"seeds": a.seeds, "shape_seeds": a.shape_seeds,
           "unique_level": a.unique_level, "races_option": a.races}}, open(a.out, "w"))
print(json.dumps({"shard": a.shard, "races": stats["races"], "skipped": stats["skipped"], "errors": stats["errors"],
                  "seconds": stats["seconds"]}))
