"""Whole-race test: add up the shard files from wr_shard.py and write the summary.
Usage: python3 -I wr_merge.py <out.md> <shard.json> [<shard.json> ...]   (also writes <out>.json)
Holds only sums and means over all races: no race data.
"""
import json, math, sys

out, paths = sys.argv[1], sys.argv[2:]
acc, pair, stats, settings = {}, {}, {"races": 0, "skipped": {}, "errors": {}, "files": 0, "shards": 0, "seconds_max": {}}, None
def addd(dst, src):
    for k, v in src.items(): dst[k] = dst.get(k, 0) + v
for p in paths:
    j = json.load(open(p)); settings = j["settings"]; stats["shards"] += 1
    for s, d in j["acc"].items(): addd(acc.setdefault(s, {}), d)
    addd(pair, j["pair"])
    st = j["stats"]; stats["races"] += st["races"]; stats["files"] += st["files"]
    addd(stats["skipped"], st["skipped"]); addd(stats["errors"], st["errors"])
    for k, v in st["seconds"].items(): stats["seconds_max"][k] = max(stats["seconds_max"].get(k, 0), v)

SIMS = ("globalsim", "kachi")
def mean(s, k):
    d = acc[s]
    if k.startswith("sk_"): base = d.get(k[:5] + "n", 0)
    elif k.startswith("q"): base = d.get("q_races", 0)
    else: base = d.get("races", 0)
    return d.get(k, 0) / base if base else float("nan")

ROWS = [  # key, label, better
    ("win_hit", "Sim's favourite = real winner", "higher"),
    ("win_p", "Win chance the sim gave the real winner (mean)", "higher"),
    ("win_ll", "Winner log-loss (random = 2.197)", "lower"),
    ("place_ll", "Place log-loss per uma (random = 2.197)", "lower"),
    ("place_mae", "Mean sim place vs real place, average miss (places)", "lower"),
    ("place_rho", "Rank correlation, mean sim place vs real place", "higher"),
    ("top3", "Real top 3 found in sim's top 3 (share)", "higher"),
    ("time_bias", "Finish time: sim mean minus real (s)", "near 0"),
    ("time_mae", "Finish time: average miss (s)", "lower"),
    ("time_in_2sd", "Real time within sim mean +/- 2 SD (share; ~0.95 if spread is right)", "near 0.95"),
    ("time_sd", "Sim's spread of finish time across seeds (s)", "-"),
    ("winner_time_err", "Real winner's time: sim mean minus real (s)", "near 0"),
    ("sk_u_brier", "Unique skills: Brier score (activation chance vs real)", "lower"),
    ("sk_u_ll", "Unique skills: log-loss", "lower"),
    ("sk_u_p", "Unique skills: mean sim activation chance", "-"),
    ("sk_u_y", "Unique skills: real activation share", "-"),
    ("sk_u_wrongside", "Unique skills: sim on the wrong side of 50%", "lower"),
    ("sk_o_brier", "Other skills: Brier score", "lower"),
    ("sk_o_ll", "Other skills: log-loss", "lower"),
    ("sk_o_p", "Other skills: mean sim activation chance", "-"),
    ("sk_o_y", "Other skills: real activation share", "-"),
    ("sk_o_wrongside", "Other skills: sim on the wrong side of 50%", "lower"),
    ("q1_mae", "Position at 25%: average miss (places)", "lower"),
    ("q2_mae", "Position at 50%: average miss (places)", "lower"),
    ("q3_mae", "Position at 75%: average miss (places)", "lower"),
    ("q1_rho", "Position at 25%: rank correlation", "higher"),
    ("q2_rho", "Position at 50%: rank correlation", "higher"),
    ("q3_rho", "Position at 75%: rank correlation", "higher"),
]
res = {"settings": settings, "stats": stats, "metrics": {}, "paired": {}, "calibration": {}, "real_check": {}}
for k, label, better in ROWS:
    res["metrics"][k] = {"label": label, "better": better, **{s: mean(s, k) for s in SIMS}}
for k in sorted({k[:-2] for k in pair if k.endswith("_n")}):
    n = pair[k + "_n"]; m = pair[k + "_d"] / n; sd = math.sqrt(max(pair[k + "_d2"] / n - m * m, 0))
    se = sd / math.sqrt(n) if n > 1 else float("nan")
    res["paired"][k] = {"races": n, "globalsim_minus_kachi": m, "se": se, "z": m / se if se else float("nan")}
for s in SIMS:
    for kind in ("win", "sk"):
        rows = []
        for b in range(10):
            n = acc[s].get(f"{kind}_bin{b}_n", 0)
            if n: rows.append({"bin": f"{b * 10}-{b * 10 + 10}%", "n": n, "predicted": acc[s][f"{kind}_bin{b}_p"] / n, "real": acc[s][f"{kind}_bin{b}_y"] / n})
        res["calibration"][f"{s}_{kind}"] = rows
rc = acc.get("real_check", {}); n = rc.get("races", 0)
res["real_check"] = {k: (v / n if n and k != "races" else v) for k, v in rc.items()}
json.dump(res, open(out.rsplit(".", 1)[0] + ".json", "w"), indent=1)

f = lambda x: "n/a" if x != x else (f"{x:.3f}" if abs(x) < 100 else f"{x:.0f}")
L = [f"# Whole-race test results", "",
     f"Races scored: {stats['races']} (files {stats['files']}, shards {stats['shards']}). Seeds per race: {settings['seeds']} "
     f"(positions from the first {settings['shape_seeds']}, both sims). Unique skill level assumed: {settings['unique_level']}.", "",
     f"Skipped: {json.dumps(stats['skipped'])}. Errors: {json.dumps(stats['errors'])}. Slowest shard seconds: {json.dumps(stats['seconds_max'])}.", "",
     "| Measure | GlobalSim | Kachi | Better |", "|---|---|---|---|"]
for k, v in res["metrics"].items(): L.append(f"| {v['label']} | {f(v['globalsim'])} | {f(v['kachi'])} | {v['better']} |")
L += ["", "Paired per-race differences (GlobalSim minus Kachi; |z| above about 3 is a real difference):", "",
      "| Measure | Difference | SE | z |", "|---|---|---|---|"]
for k, v in res["paired"].items(): L.append(f"| {k} | {f(v['globalsim_minus_kachi'])} | {f(v['se'])} | {f(v['z'])} |")
L += ["", "Calibration (predicted chance vs how often it really happened):", ""]
for k, rows in res["calibration"].items():
    L.append(f"- {k}: " + "; ".join(f"{r['bin']}: {f(r['predicted'])} vs {f(r['real'])} (n {r['n']:.0f})" for r in rows))
L += ["", f"Data checks (share of races): {json.dumps({k: round(v, 4) for k, v in res['real_check'].items()})}", ""]
open(out, "w").write("\n".join(L))
print("\n".join(L))
