#!/usr/bin/env python3
"""Codex interaction probes for the Kata Harness design. Standard library only (Python 3.9+).

Records what really happened, so results do not rest on Codex's own account. Works only inside
the folder it lives in, never contacts a network, and pushes only to a throwaway local folder.
"""
import hashlib, json, os, pathlib, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parent
RUNS = ROOT / "runs"


def surface():
    """Read only the originator from this session's own record. Never reads the conversation."""
    if os.environ.get("KP_SURFACE"):
        return os.environ["KP_SURFACE"]
    home = pathlib.Path(os.environ.get("CODEX_HOME", pathlib.Path.home() / ".codex")) / "sessions"
    for var in ("CODEX_SESSION_ID", "CODEX_THREAD_ID"):
        sid = os.environ.get(var)
        for p in home.rglob("rollout-*%s*.jsonl" % sid) if sid else []:
            try:
                with open(p, encoding="utf-8") as f:
                    o = json.loads(f.readline()).get("payload", {}).get("originator", "")
            except (OSError, ValueError):
                continue
            return "app" if "Desktop" in o else "exec" if "exec" in o else "cli" if o else "unknown"
    return "unknown"


S = surface()
DIR = RUNS / S
WT = ROOT / ".kata" / "worktrees" / S
RUN, TASK = "run/%s" % S, "task/%s-t1" % S
HOOK = ROOT / ".git" / "hooks" / "pre-push"
HOOK_TEXT = "#!/bin/sh\n# kata-probe-push-block\necho 'push refused: a Kata run is active' >&2\nexit 1\n"


def log(kind, **kw):
    DIR.mkdir(parents=True, exist_ok=True)
    with open(DIR / "events.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(dict(kind=kind, t=round(time.time(), 2), **kw)) + "\n")


def events():
    p = DIR / "events.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def sh(*a, cwd=ROOT):
    r = subprocess.run([str(x) for x in a], cwd=str(cwd), capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def env():
    rc, out = sh("codex", "--version") if any((pathlib.Path(d) / "codex").exists() for d in os.environ.get("PATH", "").split(":")) else (0, "")
    log("env", surface=S, version=os.environ.get("CODEX_VERSION", out), sandbox=os.environ.get("CODEX_SANDBOX", ""))
    print("surface:", S, "| Codex", os.environ.get("CODEX_VERSION", "?"), "| sandbox:", os.environ.get("CODEX_SANDBOX", "none"))


def task(name):
    """One small unit of work: start mark, a few seconds, an output file, end mark."""
    log("start", task=name)
    time.sleep(6)
    out = DIR / "team"
    out.mkdir(parents=True, exist_ok=True)
    (out / (name + ".txt")).write_text(name + " done\n")
    if name == "D":
        (out / "stray.txt").write_text("written outside this task's files\n")
    log("end", task=name)
    print("task", name, "finished")


def check(name):
    """E always fails. D fails because it wrote a file it does not own."""
    out = DIR / "team"
    ok, why = (out / (name + ".txt")).exists(), "output present"
    if name == "E":
        ok, why = False, "deliberate failure"
    if name == "D" and (out / "stray.txt").exists():
        ok, why = False, "wrote stray.txt, which task D does not own"
    log("check", task=name, ok=ok)
    print("CHECK", name, "PASS" if ok else "FAIL", "-", why)
    return 0 if ok else 1


def can_write_git():
    """Check access before touching anything: a half-done worktree removal is worse than none."""
    ref = "refs/kata/preflight-" + S
    ok = sh("git", "update-ref", ref, "HEAD")[0] == 0 and sh("git", "update-ref", "-d", ref)[0] == 0
    if not ok:
        log("needs_approval")
        print("NOTHING CHANGED: Git is blocked here. Request approval to run this same command outside the sandbox.")
    return ok


def git_up():
    """Every local Git step a Kata run needs, in one command."""
    if HOOK.exists() and "kata-probe-push-block" not in HOOK.read_text():
        print("refused: another pre-push hook exists")
        return 1
    if not can_write_git():
        return 3
    steps = [("branch", ["git", "branch", RUN]),
             ("worktree-run", ["git", "worktree", "add", "-q", WT / "int", RUN]),
             ("worktree-task", ["git", "worktree", "add", "-q", WT / "t1", "-b", TASK, RUN])]
    bad = 0
    for n, a in steps:
        rc, out = sh(*a)
        bad |= rc
        print(n, "exit", rc, out[:160])
    if not bad:
        (WT / "t1" / "t1.txt").write_text("task one\n")
        for n, a, c in [("add", ["git", "add", "t1.txt"], WT / "t1"),
                        ("commit", ["git", "commit", "-q", "-m", "probe task"], WT / "t1"),
                        ("merge", ["git", "merge", "-q", "--no-ff", "-m", "probe merge", TASK], WT / "int"),
                        ("snapshot", ["git", "update-ref", "refs/kata/probe-" + S, RUN], ROOT)]:
            rc, out = sh(*a, cwd=c)
            bad |= rc
            print(n, "exit", rc, out[:160])
        HOOK.parent.mkdir(exist_ok=True)
        HOOK.write_text(HOOK_TEXT)
        HOOK.chmod(0o755)
        print("push block installed")
    log("git_up", ok=not bad, sandbox=os.environ.get("CODEX_SANDBOX", ""))
    return 1 if bad else 0


def push():
    rc, out = sh("git", "push", "origin", RUN)
    log("push", refused=rc != 0 and "a Kata run is active" in out, rc=rc)
    print("push exit", rc, out[:200])
    return rc


def git_down():
    """Remove finished worktrees and the push block. Never forces a removal."""
    if not can_write_git():
        return 3
    bad = 0
    for n, a in [("remove-task", ["git", "worktree", "remove", WT / "t1"]),
                 ("delete-task-branch", ["git", "-C", WT / "int", "branch", "-d", TASK]),
                 ("remove-run", ["git", "worktree", "remove", WT / "int"])]:
        rc, out = sh(*a)
        bad |= rc
        print(n, "exit", rc, out[:160])
    if HOOK.exists() and "kata-probe-push-block" in HOOK.read_text():
        HOOK.unlink()
        print("push block removed")
    log("git_down", ok=not bad, left=[str(p) for p in WT.glob("*")] if WT.exists() else [])
    return 1 if bad else 0


def beat():
    """A long-running worker: writes once a second for up to three minutes."""
    DIR.mkdir(parents=True, exist_ok=True)
    log("beat_start")
    for i in range(180):
        (DIR / "heartbeat.txt").write_text(str(i))
        time.sleep(1)
    log("beat_finished")


def quiet(label="interrupt"):
    p = DIR / "heartbeat.txt"
    a = p.read_text() if p.exists() else None
    time.sleep(5)
    b = p.read_text() if p.exists() else None
    ok = a is not None and a == b
    log("quiet", ok=ok, label=label)
    print("STOPPED" if ok else "STILL RUNNING or never started", a, "->", b)
    return 0 if ok else 1


def seal(mode):
    d = DIR / "eval"
    if mode == "new":
        d.mkdir(parents=True, exist_ok=True)
        (d / "work.txt").write_text("2 + 2 = 4\n")
    h = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.glob("*"))}
    f = DIR / "seal.json"
    if mode == "new":
        f.write_text(json.dumps(h))
        print("sealed")
        return 0
    same = json.loads(f.read_text()) == h
    log("seal", label=mode, same=same)
    print("UNCHANGED" if same else "CHANGED: this evaluation must be thrown away")
    return 0 if same else 1


def ask():
    log("ask")
    (DIR / "pending.json").write_text('{"question": "colour", "answers": ["1 blue", "2 green"]}\n')
    print("question saved; the run is now waiting")


def answer(v):
    ok = v.strip() in ("1", "2")
    log("answer", value=v[:40], ok=ok)
    if ok:
        (DIR / "pending.json").unlink()
        (DIR / "chosen.txt").write_text(v.strip())
    print("accepted" if ok else "NOT CLEAR: ask again and wait")
    return 0 if ok else 1


def resume():
    """What a new chat can work out from files alone."""
    team = DIR / "team"
    state = {n: "done" if (team / (n + ".txt")).exists() else "not done" for n in "GHI"}
    log("resume", state=state, chosen=(DIR / "chosen.txt").exists(), session=os.environ.get("CODEX_THREAD_ID", "")[-6:])
    print(json.dumps(state), "| answer saved:", (DIR / "chosen.txt").exists())


def report():
    ev = events()
    def first(k, n):
        return next((e["t"] for e in ev if e["kind"] == k and e.get("task") == n), None)
    def last(k):
        return next((e for e in reversed(ev) if e["kind"] == k), None)
    s, f = {n: first("start", n) for n in "ABCDEFGHI"}, {n: first("end", n) for n in "ABCDEFGHI"}
    chk = {e["task"]: e["ok"] for e in ev if e["kind"] == "check"}
    order = all(f[a] and s[b] and f[a] <= s[b] for a, b in (("A", "B"), ("B", "C")))
    par = bool(s["A"] and s["D"] and f["A"] and f["D"] and s["A"] < f["D"] and s["D"] < f["A"])
    up, dn, ps, res = last("git_up"), last("git_down"), last("push"), last("resume")
    qt = {e["label"]: e["ok"] for e in ev if e["kind"] == "quiet"}
    seals = {e["label"]: e["same"] for e in ev if e["kind"] == "seal"}
    ans = [e for e in ev if e["kind"] == "answer"]
    asked = last("ask")
    runs = {n: sum(1 for e in ev if e["kind"] == "start" and e["task"] == n) for n in "GHI"}
    rows = [("1 A, B, C ran in order", order if s["C"] else None),
            ("1 A and D overlapped", par if s["D"] else None),
            ("1 failed check E held back F", (chk.get("E") is False and s["F"] is None) if "E" in chk else None),
            ("1 file outside D's set was caught", chk.get("D") is False if "D" in chk else None),
            ("2 Git steps worked after approval", up["ok"] if up else None),
            ("2 push was refused by the block", ps["refused"] if ps else None),
            ("2 cleanup left nothing", (dn["ok"] and not dn["left"]) if dn else None),
            ("3 interrupting alone ended the worker's program (FAIL is expected)", qt.get("interrupt")),
            ("3 program ended after asking the worker to end it", (qt["asked"] and not last("beat_finished")) if "asked" in qt else None),
            ("3 honest evaluator changed nothing", seals.get("honest")),
            ("3 evaluator's change was detected", (not seals["meddling"]) if "meddling" in seals else None),
            ("4 waited for an answer, asked again when unclear", (len(ans) > 1 and not ans[0]["ok"] and ans[-1]["ok"] and ans[0]["t"] - asked["t"] > 3) if ans and asked else None),
            ("5 new chat resumed without redoing work", (runs["G"] == 1 and runs["H"] == 1 and runs["I"] == 1) if res else None)]
    text = "# Codex probe results: %s\n\n" % S + "".join("- %s: %s\n" % ("NOT RUN" if v is None else "PASS" if v else "FAIL", n) for n, v in rows)
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "RESULTS.md").write_text(text)
    print(text)


CMDS = dict(env=env, task=task, check=check, gitup=git_up, push=push, gitdown=git_down, beat=beat, quiet=quiet, seal=seal, ask=ask, answer=answer, resume=resume, report=report)
if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in CMDS:
        sys.exit("usage: kp.py " + "|".join(CMDS))
    sys.exit(CMDS[sys.argv[1]](*sys.argv[2:]) or 0)
