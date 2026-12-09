//! umalyfetor test helper (not upstream): whole-race test for Kachi's uma-race-simulator.
//! Runs one race under many seeds and returns per-horse sums over the seeds; also decodes the real
//! server replay (Hakuraku's `raceScenario`) when the job carries it.
//! stdin: one JSON per line {"id":..,"seeds":[..],"distance":2200,"scenario":"<base64>"(optional),"race":{RaceInput fields}}.
//! stdout: one JSON per line {"id":..,"sim":AGG,"real":REAL} or {"id":..,"error":..}.
//!   AGG: n, place[h][k] = seeds where horse h finished place k+1, t_sum/t_sq (raw finish time, as in the team
//!        data's finishTime), q_sum[h][m] (place in the field at quarter mark m: 25/50/75 %),
//!        nq = seeds counted in q_sum (job field shape_seeds, default all), sk[h] = [[skill id, seeds it activated in]].
//!   REAL: place, t (raw finish time), q, sk (skill ids that activated), from the decoded replay.
//! Usage: wholerace <data_dir>   (threads: RUNSEEDS_THREADS, default all cores). Horses are indexed in input order.
use std::collections::BTreeMap;
use std::io::Write;
use std::path::PathBuf;

use serde::Deserialize;
use serde_json::{json, Value};
use uma_race_sim::api::{event_kind, Event, HorseInput, RaceInput, SkillInput};
use uma_race_sim::data::{DataEra, GameData};

#[derive(Deserialize)]
struct Skill { skill_id: i32, level: i32 }

#[derive(Deserialize)]
struct Horse {
    chara_id: i32, card_id: i32, speed: i32, stamina: i32, pow: i32, guts: i32, wiz: i32,
    running_style: i32, motivation: i32, proper_distance: [i32; 4], proper_running_style: [i32; 4],
    proper_ground: [i32; 2], skills: Vec<Skill>, team_id: i32, frame_order: i32,
    #[serde(default)] single_mode_win_count: i32,
}

#[derive(Deserialize)]
struct Race {
    course_set_id: i32, ground_condition: i32, weather: i32, season: i32, time: i32, race_type: i32,
    race_instance_id: i32, horses: Vec<Horse>,
}

#[derive(Deserialize)]
struct Job {
    id: String, seeds: Vec<i32>, race: Race, distance: f32, #[serde(default)] scenario: Option<String>,
    /// Seeds (the first ones) that also count positions at the quarter marks; default all.
    #[serde(default)] shape_seeds: Option<usize>,
}

fn input(r: &Race, seed: i32) -> RaceInput {
    RaceInput {
        random_seed: seed, course_set_id: r.course_set_id, ground_condition: r.ground_condition, weather: r.weather,
        season: r.season, time: r.time, race_type: r.race_type, race_instance_id: r.race_instance_id,
        horses: r.horses.iter().map(|h| HorseInput {
            chara_id: h.chara_id, card_id: h.card_id, speed: h.speed, stamina: h.stamina, pow: h.pow, guts: h.guts,
            wiz: h.wiz, running_style: h.running_style, motivation: h.motivation, proper_distance: h.proper_distance,
            proper_running_style: h.proper_running_style, proper_ground: h.proper_ground,
            skills: h.skills.iter().map(|s| SkillInput { skill_id: s.skill_id, level: s.level }).collect(),
            team_id: h.team_id, frame_order: h.frame_order, viewer_id: 1, single_mode_win_count: h.single_mode_win_count,
            ..Default::default()
        }).collect(),
    }
}

/// Place in the field (1 = ahead) of each horse at the first frame where the leader has passed 25, 50 and 75 %.
fn quarter_places(frames: impl Iterator<Item = Vec<f32>>, n: usize, distance: f32) -> Vec<[u8; 3]> {
    let mut out = vec![[0u8; 3]; n];
    let mut m = 0;
    for d in frames {
        while m < 3 && d.iter().cloned().fold(f32::MIN, f32::max) >= distance * (m as f32 + 1.0) / 4.0 {
            for h in 0..n { out[h][m] = 1 + d.iter().filter(|&&x| x > d[h]).count() as u8; }
            m += 1;
        }
        if m == 3 { break; }
    }
    out
}

fn activated(events: &[Event], n: usize) -> Vec<Vec<i32>> {
    let mut sk = vec![Vec::new(); n];
    for e in events.iter().filter(|e| e.kind == event_kind::SKILL && e.params.len() >= 2) {
        let (h, id) = (e.params[0] as usize, e.params[1]);
        if h < n && !sk[h].contains(&id) { sk[h].push(id); }
    }
    sk
}

fn run(job: &Job, data: &GameData) -> Result<Value, String> {
    let n = job.race.horses.len();
    let mut place = vec![vec![0u32; n]; n];
    let (mut t_sum, mut t_sq) = (vec![0f64; n], vec![0f64; n]);
    let mut q_sum = vec![[0u32; 3]; n];
    let mut sk: Vec<BTreeMap<i32, u32>> = vec![BTreeMap::new(); n];
    let nq = job.shape_seeds.unwrap_or(job.seeds.len()).min(job.seeds.len());
    for (i, &s) in job.seeds.iter().enumerate() {
        let inp = input(&job.race, s);
        let o = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| uma_race_sim::sim::simulate(&inp, data)))
            .map_err(|p| format!("panic: {}", p.downcast_ref::<String>().cloned()
                .or(p.downcast_ref::<&str>().map(|s| s.to_string())).unwrap_or_default()))?;
        for (h, r) in o.results.iter().enumerate() {
            place[h][r.finish_order as usize] += 1;
            let t = r.finish_time_raw as f64;
            t_sum[h] += t; t_sq[h] += t * t;
        }
        if i < nq {
        let q = quarter_places(o.frames.iter().map(|f| f.horses.iter().map(|x| x.distance).collect()), n, job.distance);
        for h in 0..n { for m in 0..3 { q_sum[h][m] += q[h][m] as u32; } }
        }
        for (h, ids) in activated(&o.events, n).into_iter().enumerate() {
            for id in ids { *sk[h].entry(id).or_insert(0) += 1; }
        }
    }
    let sim = json!({"n": job.seeds.len(), "place": place, "t_sum": t_sum, "t_sq": t_sq, "nq": nq,
        "q_sum": q_sum, "sk": sk.iter().map(|m| m.iter().map(|(k, v)| [*k as i64, *v as i64]).collect::<Vec<_>>()).collect::<Vec<_>>()});
    let real = match &job.scenario {
        None => Value::Null,
        Some(b64) => match uma_race_sim::replay::decode_base64(b64) {
            Err(e) => json!({"error": e}),
            Ok(r) => {
                let rn = r.results.len();
                json!({
                    "place": r.results.iter().map(|x| x.finish_order + 1).collect::<Vec<_>>(),
                    "t": r.results.iter().map(|x| x.finish_time_raw).collect::<Vec<_>>(),
                    "q": quarter_places(r.frames.iter().map(|f| f.horses.iter().map(|x| x.distance).collect()), rn, job.distance),
                    "sk": activated(&r.events, rn),
                })
            }
        },
    };
    Ok(json!({"id": job.id, "sim": sim, "real": real}))
}

fn main() {
    let data_dir = PathBuf::from(std::env::args().nth(1).expect("usage: wholerace <data_dir>"));
    let threads = std::env::var("RUNSEEDS_THREADS").ok().and_then(|t| t.parse().ok())
        .unwrap_or_else(|| std::thread::available_parallelism().map_or(1, |n| n.get()));
    let out = std::sync::Mutex::new(std::io::stdout());
    std::thread::scope(|sc| {
        for _ in 0..threads {
            sc.spawn(|| {
                let data = GameData::load(&data_dir, DataEra::current()).expect("load data");
                loop {
                    let mut line = String::new();
                    if std::io::stdin().read_line(&mut line).unwrap_or(0) == 0 { break; }
                    if line.trim().is_empty() { continue; }
                    let reply = match serde_json::from_str::<Job>(&line) {
                        Err(e) => json!({"id": null, "error": e.to_string()}),
                        Ok(job) => run(&job, &data).unwrap_or_else(|e| json!({"id": job.id, "error": e})),
                    };
                    let mut o = out.lock().unwrap();
                    writeln!(o, "{reply}").unwrap();
                    o.flush().unwrap();
                }
            });
        }
    });
}
