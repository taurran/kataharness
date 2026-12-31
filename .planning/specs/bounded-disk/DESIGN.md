# DESIGN: bounded disk use

Status: approved by the operator on 2026-12-31 ("Both steps: I stop the growth first, then build the fixed set of reusable folders").
It amends L19, L20 and L23 of `.planning/specs/codex-host-parity/DESIGN.md` (AM-115 there).

## 1. What went wrong

Measured, not guessed:

| Fact | Where |
|---|---|
| 540 worktrees of one repository, 350 with a Rust `target` folder | a real project, run with the Kata from before `krun`. A session judged 437 of them finished, without looking at each: of 291 that it deleted, 89 were dirty or unpushed |
| 22 full checkouts for a run of 5 tasks: 1 integration, 7 task, 14 check worktrees | the record of a real run with `krun` |
| 6 mutation proofs wrote 1,200 MB for a project with 200 MB of build output and 5 lines of source | an experiment |
| 191 MB stayed behind after one killed proof | the same experiment |
| `target`, `obj`, `.gradle` and `.godot` keep a finished worktree, because they are not on the list of L20 | `krun_env.is_rebuildable` |
| Nothing in Kata looks at free space | the whole of `tools/` |

## 2. What must hold afterwards

- **G1.** The number of folders depends on how many tasks run at the same time, never on how long the run is or how often a task is tried again.
- **G2.** Finished work leaves nothing behind but its branch.
- **G3.** Nothing is copied, built or deleted twice where once is enough.
- **G4.** Kata stops, with a plain sentence and a way on, before a drive is full.
- **G5.** No work is ever lost for this. What Kata deletes is in a branch, in the run's record, or can be built again from the commit.
- **G6.** The evidence is as strong as before. On Codex every check at the integration level or above builds from nothing.
- **G7.** A drive that is full already gets a way back.

Windows comes first: it refuses to delete open files, it cannot be asked who uses a folder, it is slow with many small files, and it is where this happened.

## 3. Decisions

Two reviewers attacked the first version with experiments. Section 6 says what they found and what became of it.

**B1. What can be built again.** `target`, `obj`, `bin`, `build`, `.gradle` and `.godot` are rebuildable when Git ignores them and the project file of their tool lies
beside them (`Cargo.toml` or `pom.xml`, a .NET project file, a Gradle file, `project.godot`). No plan has to declare them. Each entry directly in them is judged by itself: what the tool made goes,
which its name shows or, for Cargo's folders of other profiles and platforms, the `.fingerprint` in it. A script in `bin/` or a note in `target/` was put there by somebody. It is treated like every other ignored file
that nobody knows, and does not keep the output beside it. A `CACHEDIR.TAG` counts for nothing.

**B2. Finished worktrees go at once.** The check that moves a task to `merged-and-checked` saves its result and then removes the worktree: `integration-check` on
Codex, `record-check --level integration` on Claude Code. `task-start` and `integrate` do the same for what was left, so
`--also-remove-finished` is gone. A kept worktree is named with its reason. An error while removing is such a reason and never loses the result of the check.
- *Ignored files that nobody knows* (`.DS_Store`, `.coverage`, a log) no longer keep a worktree whose work is merged and checked. Up to 10 MB of them are copied to
  `<run>/diffs/worktree-<id>/` first. One that equals the same file in `<main>` needs no copy. More than that keeps the worktree, as before.
- *The operator's rule for removing* holds everywhere: Git's status is looked at first, what is dirty is skipped and listed, `git worktree remove` is never forced, and the worktrees of
  other active sessions are not touched. Commits that are on no remote keep a worktree too. The operator made one exception: in its own run, Kata may remove a clean task worktree
  whose commits are in the run's branch and whose integration check passed, the check folders that it made, and at `close` the clean integration worktree, because Kata never pushes during a run. The branches stay.
- *What Git does not say:* a commit that only the worktree's own history knows, a worktree that has another name now, and an ignored file that changed after it was saved each keep it.
- *A replaced attempt* with a commit of its own therefore stays, as L19 says. Kata deletes no branch.
- *Windows:* the folder is renamed and renamed back first. That fails while any file in it is open, and then nothing has been touched and the next request tries again.

**B3. One mutation copy per worker, not per proof.** `prove_many` keeps a copy and restores it between proofs: new files go, changed and
missing ones are copied again **and get the present time**, because Cargo would otherwise keep the mutant and the next proof could pass wrongly. Cargo's `target` is
not copied from the project, but stays in the copy, so that the next proof builds only what changed. After a timeout or an error the copy is thrown away, because a program may
still write in it. When the test is red before the mutation in a copy that was used before, the proof is made again in a new copy. Python writes no compiled files there. A red test while the drive is almost full proves nothing and stops with `disk-low`. The skills name `prove_many` only.

**B4. Copies of dead processes go.** Each copy holds a file that its process keeps locked (`flock`, not `lockf`, which would let a process take its own copy for a dead one).
Every start of proofs, `begin` and `sweep` delete the copies whose lock is free. One without a lock file is from an older Kata and goes when it is older than a day.

**B5. Free space.** Before Kata makes a worktree it asks whether the drive has room for it, for what the running tasks will still build, and for a reserve.
- With more than 250 GB free nothing is measured. Otherwise the size to expect is the largest worktree of this run so far, also of a running one, or the source and the build output that lies in `<main>` now. Each running task on the same drive and the new one count twice: its worktree and its mutation copy.
- The reserve is 5% of the drive, at most 20 GB, and at most 2 GB and three times the expected size. `min_free_gb` in `kata.config` replaces it; 0 turns the whole check off.
- When there is too little, Kata first removes finished worktrees and shrinks stopped ones (B6). Then it refuses with `disk-low`, the numbers and the ways on: wait for a running task, `krun sweep`,
  `krun reclaim`, or `min_free_gb` with `krun choice --kind accept-inputs`. A task that waits for room is no failure.
- A mutation copy looks at the free space while it is made. If it stops, `krun` answers `disk-low`: no result is stored and older evidence stays.

**B6. What must stay gets small.** A worktree that is kept loses the folders of B1, and only these: never `node_modules`, an environment, or anything that needs a network.
`sweep` and B5 do it only where no worker is running and its stop is settled, `close` and `close-old` for every kept attempt, `close --incomplete` for none. Only folders that Git lists as ignored
count, and none is touched in a worktree with uncommitted or untracked files, with a nested repository, on a wrong branch, or that cannot be read.

**B7. A way back for a full drive.** `krun reclaim` lists every worktree of the repository that no open run owns, with its size and what can go, and changes nothing. With `--operator-confirms "<answer>"` it
- removes a worktree with a plain `git worktree remove` when its status is empty and each of its commits is on a remote, by what this repository last fetched; both are looked at again right before;
- skips and lists every other one, with its reason and size, and touches nothing in it, not even build output;
- counts a worktree as active when nobody can tell, and touches nothing that is locked, in use, or not where Git says it is, and never the main checkout.

On a drive without any free space `krun` first deletes the build output of attempts at rest, which needs no room, and `krun reclaim` works although Git cannot be written.

**B8. Closeout leaves a balance.** `sweep` and `close` say in one line how much they freed, what is left, how large it is and why. After `close`, a run
that finished all its work has left no worktree and no copy.

**B9. Say what is there.** `preflight` gives the free space and the number of worktrees that no open run owns, and names `krun reclaim` when there are any. It names open runs of other sessions and how to close them.

**B10. Cheaper builds and deletions.** Checks in a throwaway worktree set `CARGO_INCREMENTAL=0`: they build once from nothing, and that halves the output. Folders are deleted with one walk instead of one look at
every level for each file (measured: 100,000 files in 2.9 s instead of 11.0 s). On Windows deletion, size and copy use the long form of a path.

**B11. Instructions.** `kata-orchestrate` stops recommending one `CARGO_TARGET_DIR` per worker, `kata-tdd` names `prove_many` only, and `kata-gitops` says that its worktree by hand is for work outside a run and when it goes.

**B12. A closed run is small.** The files that a later run, an evaluator or a person reads by name stay as they are (`record.json`, `actions.jsonl`, `sweep.json`, `RESULT.json`, the reports, `inputs/`,
`evidence/`, `fingerprints/`, `results/*.json`). Everything bulky (`results/*.log`, `messages/`, `hooks/`, `diffs/`) goes into one `archive.tar.xz`, which is read back and compared before a file is deleted.
There is no second list of runs: each `record.json` is the history of its run, and `CLOSEOUT.md` in the repository is the part for people.

## 4. Two separate problems

Folders that pile up (B2, B4, B7, B8) hurt every project, whatever its language. Build output (B1, B3, B5, B6, B10) multiplies each of those folders
by its own size, most of all with Rust. Either one alone can fill a drive, so neither fix counts for the other, and each is measured by itself.

## 5. Not done, on purpose

- **Handing build output from one worktree to the next.** It was in the first version and both kinds failed in experiments. A check that gets the output of an earlier check can pass wrongly, because a
  test can change what is in it. A task that gets the output of an earlier task can fail wrongly, because some crates write absolute paths into it.
- **One fixed folder for all checks.** A program that a test left running could write into the folder of the evaluation.
- **One build cache shared by all worktrees.** Cargo locks it, so parallel tasks would wait for each other, and a check would use a folder that workers can write to.
- **Saving unfinished files as a commit and then removing their worktree.** It would keep the work in little space, but the operator wants dirty worktrees skipped and listed.
- **Deleting merged task branches.** They take almost no space, they are the points to roll back to, and the older design says that they stay.
- **Later:** old installed versions, benchmark clones (opt-in) and run records also grow, slowly. None of them is a copy per task.

## 6. What the reviews changed

| Found | How | Now |
|---|---|---|
| A leftover program writes into the evaluation's worktree when all checks share one path | experiment | dropped; every check has a new number |
| A check passes wrongly with the build output of an earlier one | experiment | dropped |
| A correct task fails with the build output of an earlier one | experiment | dropped |
| Shrinking takes `node_modules` from a task that goes on later, or deletes a nested repository | experiment and code | B6 has limits |
| A full drive looks like a failed proof | experiment | B5, `disk-low` |
| A tag hides files from fingerprints | experiment | B1, only when Git ignores the folder |
| A mutant stays compiled when a file is restored with its old time | experiment | B3 requires the present time |
| The result of a check is lost when the removal after it is interrupted | code | B2 saves first |
| Six parallel tasks still fill a 512 GB drive, because each is admitted before anything is built | calculation | B5 counts running tasks |
| `disk-low` could be the end of a run, or stop a drive that is fine | calculation | B5 shrinks first, has a smaller reserve, and names the ways on |
| One unknown ignored file keeps 27,000 others | experiment | B2 saves it |
| Attempts that are tried again pile up | code | one with commits stays by the operator's rule; a clean one loses its build output (B6) |
| A drive that is full already gets no help | design | B7 |
| Workers are told to prove one line at a time, with one copy each | text | B3, B11 |
| Deleting looks at every level for every file | measured | B10 |
| Paths over 260 characters on Windows | calculation | B10; to be tried on Windows |

Two more reviewers attacked the finished code. All of this was seen in experiments on macOS, and each has a test now:

| Found | Now |
|---|---|
| A script in an ignored `bin/`, or a file beside a `CACHEDIR.TAG`, was deleted as build output | B1 looks at each entry of the folder |
| A commit made on no branch, a moved worktree and a file written during the removal were lost or taken for removed | B2 |
| Python ran the compiled old file, so a good proof looked empty; a mutant's leftovers made the next proof red | B3 |
| A build that found no room made an empty proof look good | B3 |
| `disk-low` stayed after the operator had made room, and counted tasks on another drive, but not a running worktree that had grown | B5 |
| On a drive with 0 bytes free `sweep` and `reclaim` could not begin | B7 |
| One locked file kept a whole copy, and its lock file went first, so nobody took it for dead for a day | the others go, and the lock file goes last |
| A stop between the two renames on Windows left a worktree under a hidden name | the next request gives it its name again |
| Each request measured every kept worktree again | only what goes is measured |
| In the first real run with Rust a worker had put two small files into `target`, and 28 MB of output stayed because of them | B1 judges each entry by itself |

Known and accepted: a program that a test started and left running can still write into a copy that the next proof uses. A red baseline is caught; a change that stays green is not.

## 7. Measured in real runs

macOS, `codex exec`, unattended, one message each, three projects of four tasks with up to three at once. A program listed all folders of the runs every three seconds.

| | Rust, first build | Python | Rust, after the fix for stray files |
|---|---|---|---|
| Most folders at once (tasks, integration and checks) | 4 | 3 | 4 |
| Most bytes in them | 110 MB | 0.1 MB | 38 MB |
| Checks in a folder of their own, never two at once | 8 | 15 | 8 |
| Worktrees, check folders and copies after `krun close` | 1 worktree, 28 MB | none | none |
| Record of the run | 688 KB | 272 KB | 620 KB |

The folders of the first three tasks were gone before the fourth one began. Not measured: a project with gigabytes of build output, and Windows.
