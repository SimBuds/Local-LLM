import json
import os
import subprocess
import sys
import tempfile

TMP = tempfile.mkdtemp(dir=".")


def write(name, text):
    path = os.path.join(TMP, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def run(config, inputs, fmt="json"):
    return subprocess.run(
        [sys.executable, "-m", "pipeline", "run", "--config", write("config.json", json.dumps(config)),
         "--input", *inputs, "--format", fmt, "--today", "2026-03-10"],
        capture_output=True, text=True, timeout=20)


def records(config, *inputs):
    proc = run(config, inputs)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return {r["id"]: r for r in json.loads(proc.stdout)}


def status(config, *inputs):
    return run(config, inputs).returncode


MAIN = write("main.csv", "id,title,company,salary,posted,tags,region\n"
             "A1,Data Engineer,Northwind,95000,2026-03-01,,  North \n"
             "A2,Data Engineer,Northwind,95000,2026-03-01,,south\n"
             "A3,Analyst,Tallis,70000,2026-02-01,,\n"
             "A4,Platform Lead,Orrin,130000,2026-03-05,,NORTH\n")
NEWER = write("newer.csv", "id,title,company,salary,posted,region\n"
              "A5,data engineer,NORTHWIND,95000,2026-03-08,north\n")
AREA = write("area.csv", "ref,role,employer,pay,date,Area\nB1,Clerk,Vale,61k,2026-01-05, West\n")
PLAIN = write("plain.csv", "id,title,company,salary,posted\nC1,Clerk,Hobb,61000,2026-01-05\n")
FEED = write("feed.jsonl",
             '{"job": {"ref": "J1", "role": "Nurse", "employer": "Tallis"}, "pay": {"annual": 70000},'
             ' "meta": {"posted": "2026-01-05", "region": " East "}}\n'
             '{"job": {"ref": "J2", "role": "Porter", "employer": "Tallis"}, "pay": {"annual": 70000},'
             ' "meta": {"posted": "2026-01-05"}}\n'
             '{"job": {"ref": "J3", "role": "Cook", "employer": "Tallis"}, "pay": {"annual": 70000},'
             ' "meta": {"posted": "2026-01-05", "region": null}}\n')

# Sources, and the region in the JSON output.
got = records({}, MAIN, AREA, PLAIN, FEED)
regions = {key: row["region"] for key, row in got.items()}
assert regions == {"A1": "north", "A2": "south", "A3": "unknown", "A4": "north", "B1": "west", "C1": "unknown", "J1": "east", "J2": "unknown", "J3": "unknown"}, regions

# Scores without any region setting are what they were.
scores = {key: row["score"] for key, row in got.items()}
assert scores["A1"] == 40 and scores["A3"] == 15 and scores["A4"] == 50 and scores["J1"] == 15, scores

# Duplicates: a region apart is two listings, the same region is still one.
assert sorted(records({}, MAIN, NEWER)) == ["A2", "A3", "A4", "A5"]

# exclude_regions.
assert sorted(records({"exclude_regions": [" NORTH"]}, MAIN)) == ["A2", "A3"]
assert sorted(records({"exclude_regions": ["unknown", "south"]}, MAIN, FEED)) == ["A1", "A4", "J1"]

# region_bonus, inside the 0 to 100 range.
scores = {key: row["score"] for key, row in records({"region_bonus": {" South": 7, "unknown": -5}}, MAIN).items()}
assert scores == {"A1": 40, "A2": 47, "A3": 10, "A4": 50}, scores
scores = {key: row["score"] for key, row in records({"region_bonus": {"north": 80, "unknown": -50}}, MAIN).items()}
assert scores == {"A1": 100, "A2": 40, "A3": 0, "A4": 100}, scores

# Wrong types are config errors.
assert status({"region_bonus": {"north": "5"}}, MAIN) == 2
assert status({"region_bonus": {"north": True}}, MAIN) == 2
assert status({"region_bonus": ["north"]}, MAIN) == 2
assert status({"exclude_regions": "north"}, MAIN) == 2
assert status({"exclude_regions": [1]}, MAIN) == 2
assert status({"regions": []}, MAIN) == 2

# Text report.
proc = run({}, [MAIN], fmt="text")
assert proc.returncode == 0, proc.stderr
lines = [line.rstrip() for line in proc.stdout.splitlines()]
assert [cell.strip() for cell in lines[0].split("|")] == ["ID", "Title", "Company", "Region", "Salary", "Score"], lines[0]
cells = {line.split("|")[0].strip(): [c.strip() for c in line.split("|")] for line in lines[1:5]}
assert cells["A2"] == ["A2", "Data Engineer", "Northwind", "south", "95000", "40"], cells
assert cells["A3"][3] == "unknown", cells
assert lines.index("By region:") == lines.index("Total: 4") + 1, lines
assert lines[lines.index("By region:") + 1:] == ["  north: 2", "  south: 1", "  unknown: 1"], lines

proc = run({}, [MAIN, FEED], fmt="text")
assert proc.returncode == 0, proc.stderr
lines = [line.rstrip() for line in proc.stdout.splitlines()]
assert lines[lines.index("By region:") + 1:] == ["  unknown: 3", "  north: 2", "  east: 1", "  south: 1"], lines

proc = run({"min_salary": 999999}, [MAIN], fmt="text")
assert proc.returncode == 0, proc.stderr
assert "Total: 0" in proc.stdout and "By region" not in proc.stdout, proc.stdout
