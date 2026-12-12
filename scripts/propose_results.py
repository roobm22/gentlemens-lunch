"""Open a pull request that proposes a result (docs/candidate-results.md#reviewing-a-proposal).

  python3 scripts/propose_results.py --dry-run   # what would be proposed; no network
  python3 scripts/propose_results.py             # in Actions, on main only

For each question of an open season whose candidate in event_status.json is valid and final, and
needs no person's judgment, one pull request on branch results/<season>/<question> puts a
"status": "proposed" entry into results.json. Proposed is never scored: nothing here certifies,
merges or writes to main. Each pull request it opens or updates asks the certifiers in
certifiers.json to review it, so GitHub notifies them. Everything else that has a candidate is left
for a person and listed (ops_status.py reports it). Picks are never read.
"""
from __future__ import annotations

import argparse
import base64
import difflib
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, NamedTuple

import certification
import event_status
import github_api
import glcore
import sources
import sports_results
from public_archive_lib import assert_public_payload_safe

BOT_BASE = "main"
BRANCH = re.compile(r"results/GL\d{2}/[a-z0-9_]+")
MARKER = re.compile(r"<!-- gl-proposal candidate=([0-9a-f]{64}) file=([0-9a-f]{64}) -->")
INTERPRETATIONS = "docs/open-rule-interpretations.md"
DOCS = "https://github.com/roobm22/gentlemens-lunch/blob/main/docs/candidate-results.md"
# The candidate fields that are the evidence. Check times are left out, so a re-read changes nothing.
EVIDENCE_FIELDS = ("winner", "runner_up", "answer", "value", "date", "score", "source", "source_url",
                   "provider", "evidence")
REQUIRED = {"winner_runnerup": ("winner", "runner_up"), "exact": ("answer",), "closest": ("value",)}
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")


class Proposal(NamedTuple):
    season: dict
    category: dict
    event_id: str
    event: dict
    candidate: dict


class Held(NamedTuple):
    season_id: str
    question_id: str
    reason: str


class ReviewNotRequested(RuntimeError):
    """The pull request exists but its certifiers were not asked to review it. Safe to publish."""


def certifier_logins(certifiers: dict[str, dict]) -> list[str]:
    """The GitHub accounts to notify: every certifier in certifiers.json with a well-formed login."""
    logins = {str(info.get("github") or "").strip() for info in certifiers.values()}
    return sorted(login for login in logins if LOGIN.fullmatch(login))


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def candidate_hash(candidate: dict) -> str:
    return sha256(json.dumps({f: candidate.get(f) for f in EVIDENCE_FIELDS}, sort_keys=True, ensure_ascii=False))


def branch_name(season_id: str, question_id: str) -> str:
    name = f"results/{season_id}/{question_id}"
    if not BRANCH.fullmatch(name):
        raise ValueError(f"no safe branch name for {season_id} {question_id}")
    return name


# ---------------------------------------------------------------- what may be proposed

def _hold_reason(registry: dict, season_id: str, cat: dict, eid: str, event: dict, entry: dict,
                 result: dict | None) -> str | None:
    """Why a question with something reported cannot be proposed automatically."""
    state, candidate = entry.get("state"), entry.get("candidate")
    if result and certification.status_of(result) != "proposed":
        return "results.json already has a hand-written entry"
    if state in ("disputed", "postponed", "cancelled"):
        return f"the sources report it as {state}"
    if event_status.usable_candidate(entry) is None:
        return "the report is not a valid final candidate"
    flags = {f.get("type") for f in entry.get("flags") or []}
    if candidate.get("requires_manual_review") or candidate.get("conflicts") or entry.get("notes") \
            or flags & {"manual_review", "disputed", "postponed", "cancelled"}:
        return "needs manual review"
    if "data_use" in ((registry.get("providers") or {}).get(candidate.get("provider")) or {"data_use": None}):
        return "its source is unknown or is a market"
    if (candidate.get("competition_id"), candidate.get("question_id"), candidate.get("event_id")) != \
            (season_id, cat["id"], event.get("event_id")):
        return "the candidate names another question or event"
    needed = REQUIRED.get(cat.get("type"))
    if not needed or any(candidate.get(f) in (None, "", []) for f in needed):
        return "the candidate lacks the answer this question needs"
    return None


def classify(registry: dict, season: dict, results: dict, status: dict) -> tuple[list[Proposal], list[Held]]:
    """(questions to propose, questions with a report that a person must handle)."""
    sid = season["id"]
    if not certification.needs_certification(sid) or season.get("status") == "final":
        return [], []
    categories = {c["id"]: c for c in season["categories"]}
    ready, held = [], []
    for eid, event in event_status.season_events(registry, sid).items():
        cat = categories.get(event["category_id"])
        entry = (status.get("events") or {}).get(eid) or {}
        if cat is None or not (entry.get("candidate") or entry.get("state") in ("disputed", "postponed", "cancelled")):
            continue
        result = (results or {}).get(cat["id"])
        if certification.is_final(result) or glcore.suspended_status(cat, result):
            continue  # the commissioner has ruled
        reason = _hold_reason(registry, sid, cat, eid, event, entry, result)
        if reason:
            held.append(Held(sid, cat["id"], reason))
        else:
            ready.append(Proposal(season, cat, eid, event, entry["candidate"]))
    return ready, held


def load_open(root: Path) -> tuple[dict, list[tuple[dict, dict, dict]]]:
    """(registry, [(season, results, event status)]) for the open seasons."""
    registry = sources.load_registry(root / sources.REGISTRY_NAME)
    found = []
    for sid, season_dir, season in sports_results.open_seasons(registry, root):
        results = glcore.load_json(season_dir / "results.json", {}) or {}
        certification.require_certified(sid, results)
        found.append((season, results, event_status.load(season_dir, sid, registry)))
    return registry, found


# ---------------------------------------------------------------- the change and its description

def proposed_entry(proposal: Proposal) -> dict:
    candidate = proposal.candidate
    entry = {"status": "proposed"}
    for field in ("winner", "runner_up", "answer", "value", "date", "score", "source", "source_url",
                  "observed_at", "retrieved_at", "evidence"):
        if candidate.get(field) not in (None, "", []):
            entry[field] = candidate[field]
    entry["proposal"] = {"event_id": proposal.event_id, "provider": candidate["provider"],
                         "validation": candidate["validation"]["status"],
                         "candidate_sha256": candidate_hash(candidate)}
    return entry


def results_text(before: str | None, question_id: str, entry: dict) -> str:
    data = json.loads(before) if before else {}
    current = data.get(question_id)
    if current is not None and certification.status_of(current) != "proposed":
        raise ValueError("only a missing or proposed entry may be written")
    if entry.get("status") != "proposed":
        raise ValueError("this job writes proposals only")
    data[question_id] = entry
    return glcore.json_text(data)


def diff_text(path: str, before: str | None, after: str) -> str:
    return "".join(difflib.unified_diff((before or "").splitlines(True), after.splitlines(True),
                                        f"a/{path}" if before else "/dev/null", f"b/{path}"))


def _code(value: Any) -> str:
    """Third-party text as inline code: no markup and nobody mentioned."""
    text = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    return "`" + " ".join(text.replace("`", "'").split()) + "`"


def _link(url: Any) -> str:
    if isinstance(url, str) and re.fullmatch(r"https://[A-Za-z0-9._~:/?#!$&'()*+,;=%-]+", url):
        return f"<{url}>"
    return _code(url) if url else "none recorded"


def interpretations_for(document: str, question_id: str) -> list[str]:
    """The numbered items of docs/open-rule-interpretations.md that name the question."""
    return [re.sub(r"^\d+\.\s+", "", line).strip() for line in document.splitlines()
            if re.match(r"^\d+\.\s", line) and f"`{question_id}`" in line]


def pr_title(proposal: Proposal) -> str:
    return f"Proposed result: {proposal.season['id']} {proposal.category['id']} (Robert certifies)"


def pr_body(proposal: Proposal, diff: str, file_text: str, interpretations: str = "",
            attribution: str = "") -> str:
    """The pull request description. Built from public season, registry and candidate data only."""
    season, cat, event, candidate = proposal.season, proposal.category, proposal.event, proposal.candidate
    sid, qid = season["id"], cat["id"]
    labels = {"winner": "Winner", "runner_up": "Runner-up", "answer": "Answer", "value": "Value", "score": "Score"}
    answer = [f"  - {label}: {_code(candidate[f])}" for f, label in labels.items()
              if candidate.get(f) not in (None, "", [])]
    rule = [f"- Points: {_code(cat.get('points'))}"]
    for label, text in (("season.json `sheet_settles`", cat.get("sheet_settles")),
                        ("season.json `settles`", cat.get("settles")),
                        (f"season.json `settlement.{cat.get('group')}`",
                         (season.get("settlement") or {}).get(cat.get("group")))):
        rule += [f"- {label}:", "", f"  > {text}" if text else "  > (none)", ""]
    open_items = [f"- {_code(a)}" for a in candidate.get("ambiguities") or []]
    open_items += [f"- Registry: {_code(a)}" for a in event.get("unresolved") or []
                   if a not in (candidate.get("ambiguities") or [])]
    open_items += [f"- Awaiting Robert: {item}" for item in interpretations_for(interpretations, qid)]
    if not open_items:
        open_items = ["- None recorded for this question."]
    problems = (candidate.get("validation") or {}).get("problems") or []
    attribution_line = [f"- Source attribution: {_code(attribution)}"] if attribution else []
    body = [
        f"**For Robert:** check the answer below against {_link(event.get('official_result_url'))}, then "
        f"[certify it]({DOCS}#how-robert-certifies). Nothing scores until you do.",
        "",
        "**Merging this pull request does not certify the result.** It records a proposal "
        '(`"status": "proposed"`), which scores nothing and is not shown as a result. '
        f"Robert certifies it: [exact steps]({DOCS}#how-robert-certifies).",
        "",
        f"- Competition: {sid} ({season.get('title', sid)})",
        f"- Question: `{qid}` — {cat.get('question') or cat.get('name', qid)}",
        "- Proposed official answer:", *answer,
        f"- Event date: {_code(candidate.get('date') or 'not reported')}",
        f"- Authoritative source (check this): {_link(event.get('official_result_url'))}",
        f"- Supporting source (third party): {_code(candidate.get('source'))} {_link(candidate.get('source_url'))}",
        *attribution_line,
        f"- Observed at: {_code(candidate.get('observed_at') or 'the source gave no time')}",
        f"- Retrieved at: {_code(candidate.get('retrieved_at'))}",
        "",
        "## Scoring rule", "", *rule,
        "## Evidence and validation", "",
        f"- Evidence: {_code(candidate.get('evidence') or 'none recorded')}",
        f"- Validation: {_code((candidate.get('validation') or {}).get('status'))}"
        + (f" ({_code(problems)})" if problems else ""),
        "- Conflicting reports: none (a conflict is never proposed)",
        "- No official source was read automatically.",
        "",
        "## Known ambiguities and outstanding rule interpretations", "", *open_items,
        f"- General cases (cancellations, postponements) are in `{INTERPRETATIONS}`.",
        "",
        "## Proposed change", "", "````diff", diff.replace("`", "'").rstrip("\n"), "````",
        "",
        "Checks do not start by themselves on a pull request opened by GitHub Actions.",
        "",
        f"<!-- gl-proposal candidate={candidate_hash(candidate)} file={sha256(file_text)} -->",
    ]
    text = "\n".join(body) + "\n"
    assert_public_payload_safe({"title": pr_title(proposal), "body": text}, f"proposal:{sid}:{qid}")
    return text


# ---------------------------------------------------------------- GitHub

class Repository:
    """The few operations a proposal needs. Writes go to results/<season>/<question> branches
    and their pull requests only."""

    ALLOWED = (("GET", r"/git/ref/heads/[A-Za-z0-9_./-]+"), ("POST", r"/git/refs"),
               ("GET", r"/contents/seasons/GL\d{2}/results\.json"),
               ("PUT", r"/contents/seasons/GL\d{2}/results\.json"),
               ("GET", r"/pulls"), ("POST", r"/pulls"), ("PATCH", r"/pulls/\d+"),
               ("POST", r"/pulls/\d+/requested_reviewers"))

    def __init__(self, repository: str, token: str, **kwargs):
        self.owner = repository.split("/")[0]
        self.api = github_api.Client(repository, token, self.ALLOWED, **kwargs)

    @staticmethod
    def _proposal_branch(branch: str) -> str:
        if not BRANCH.fullmatch(branch):
            raise github_api.Refused(f"not a proposal branch: {branch}")
        return branch

    def head(self, branch: str) -> str | None:
        found = self.api.find(f"/git/ref/heads/{branch}")
        return found["object"]["sha"] if isinstance(found, dict) else None

    def create_branch(self, branch: str, sha: str) -> None:
        self.api.request("POST", "/git/refs",
                         {"ref": f"refs/heads/{self._proposal_branch(branch)}", "sha": sha})

    def read(self, path: str, ref: str) -> tuple[str | None, str | None]:
        """(text, blob sha), or (None, None) when the file does not exist."""
        found = self.api.find(f"/contents/{path}", ref=ref)
        if found is None:
            return None, None
        return base64.b64decode(found["content"]).decode("utf-8"), found["sha"]

    def write(self, path: str, branch: str, text: str, blob: str | None, message: str) -> None:
        body = {"message": message, "branch": self._proposal_branch(branch),
                "content": base64.b64encode(text.encode("utf-8")).decode("ascii")}
        if blob:
            body["sha"] = blob
        self.api.request("PUT", f"/contents/{path}", body)

    def pulls(self, branch: str) -> list[dict]:
        return self.api.get("/pulls", head=f"{self.owner}:{branch}", base=BOT_BASE, state="all", per_page=100)

    def open_pull(self, branch: str, title: str, body: str) -> int:
        return self.api.request("POST", "/pulls", {"head": self._proposal_branch(branch), "base": BOT_BASE,
                                                   "title": title, "body": body})["number"]

    def edit_pull(self, number: int, title: str, body: str, state: str | None = None) -> None:
        payload = {"title": title, "body": body, **({"state": state} if state else {})}
        self.api.request("PATCH", f"/pulls/{number}", payload)

    def request_review(self, number: int, logins: list[str]) -> None:
        """GitHub notifies each requested reviewer (on the web, by email and in GitHub Mobile, as
        their own settings allow). Requesting again after a change notifies them again."""
        self.api.request("POST", f"/pulls/{number}/requested_reviewers", {"reviewers": list(logins)})


# ---------------------------------------------------------------- one proposal

def _ask(repo, number: int, reviewers: list[str], outcome: str) -> str:
    if not reviewers:
        return outcome
    try:
        repo.request_review(number, reviewers)
    except Exception as e:  # noqa: BLE001 (reported, without the response, as a failed run)
        raise ReviewNotRequested(f"{outcome}, but the review request to {', '.join(reviewers)} failed "
                                 f"({sports_results.describe(e)}); request it by hand") from e
    return f"{outcome}; review requested from {', '.join(reviewers)}"


def propose(repo, proposal: Proposal, interpretations: str = "", attribution: str = "",
            reviewers: list[str] | None = None) -> str:
    """Create or update the one pull request of a question and ask the reviewers to review it.
    Returns what happened."""
    reviewers = list(reviewers or [])
    sid, qid = proposal.season["id"], proposal.category["id"]
    branch, path = branch_name(sid, qid), f"seasons/{sid}/results.json"
    entry = proposed_entry(proposal)
    assert_public_payload_safe(entry, f"proposal:{sid}:{qid}")
    evidence = entry["proposal"]["candidate_sha256"]

    base = repo.head(BOT_BASE)
    merged_text, merged_blob = repo.read(path, base)
    current = (json.loads(merged_text) if merged_text else {}).get(qid)
    if current is not None and certification.status_of(current) != "proposed":
        return "nothing to do: main already has a ruling or a hand-written entry"
    if current is not None and (current.get("proposal") or {}).get("candidate_sha256") == evidence:
        return "nothing to do: already proposed on main and awaiting certification"

    after = results_text(merged_text, qid, entry)
    body = pr_body(proposal, diff_text(path, merged_text, after), after, interpretations, attribution=attribution)
    message = f"Propose the {sid} {qid} result (not certified)"
    pulls = repo.pulls(branch)
    open_pull = next((p for p in pulls if p.get("state") == "open"), None)
    tip = repo.head(branch)

    if open_pull:
        marker = MARKER.search(open_pull.get("body") or "")
        if marker and marker.group(1) == evidence:
            return f"unchanged: pull request #{open_pull['number']} already has this evidence"
        text, blob = repo.read(path, branch)
        # Only a file this job wrote is replaced: an edit by a person is never overwritten.
        if text != after and not (marker and text is not None and sha256(text) == marker.group(2)):
            return f"left alone: a person changed pull request #{open_pull['number']}; update it by hand"
        if text != after:
            repo.write(path, branch, after, blob, message)
        repo.edit_pull(open_pull["number"], pr_title(proposal), body)
        return _ask(repo, open_pull["number"], reviewers,
                    f"updated pull request #{open_pull['number']} with new evidence")

    if any((m := MARKER.search(p.get("body") or "")) and m.group(1) == evidence for p in pulls):
        return "nothing to do: a pull request with this evidence was closed (reopen it to bring it back)"
    if tip is None:
        repo.create_branch(branch, base)
        repo.write(path, branch, after, merged_blob, message)
    else:
        text, blob = repo.read(path, branch)
        if text != after:
            if tip != base:  # left over from an earlier pull request: never reset or overwritten
                return f"needs a person: delete the old branch {branch}, then run again"
            repo.write(path, branch, after, blob, message)
    number = repo.open_pull(branch, pr_title(proposal), body)
    return _ask(repo, number, reviewers, f"opened pull request #{number}")


def supersede_held(repo, held: Held, entry: dict | None = None) -> str | None:
    """Close an unmodified open bot proposal PR when its candidate becomes corrected, disputed or held."""
    branch = branch_name(held.season_id, held.question_id)
    open_pull = next((p for p in repo.pulls(branch) if p.get("state") == "open"), None)
    if not open_pull:
        return None
    path = f"seasons/{held.season_id}/results.json"
    marker = MARKER.search(open_pull.get("body") or "")
    text, _ = repo.read(path, branch)
    if not (marker and text is not None and sha256(text) == marker.group(2)):
        return (f"open pull request #{open_pull['number']} was edited by a person — "
                f"verify against updated report ({held.reason})")
    state = (entry or {}).get("state") or "held"
    title = open_pull.get("title") or f"{held.season_id} {held.question_id}"
    if not title.startswith("[HOLD — SUPERSEDED] "):
        title = f"[HOLD — SUPERSEDED] {title}"
    notice = "\n".join([
        "**HOLD — SUPERSEDED. Do not certify this earlier proposal.**",
        "",
        f"- Competition / question: `{held.season_id}` `{held.question_id}`",
        f"- Current event state: {_code(state)}",
        f"- Reason held: {_code(held.reason)}",
        "- Action: check the official source directly before certifying on a fresh branch.",
        "",
        marker.group(0),
        "",
    ])
    assert_public_payload_safe({"title": title, "body": notice}, f"supersede:{held.season_id}:{held.question_id}")
    repo.edit_pull(open_pull["number"], title, notice, state="closed")
    return f"closed superseded pull request #{open_pull['number']} ({held.reason})"


def run(root: Path, repo=None, log=print) -> int:
    """Propose everything that qualifies; with no repo, only say what would be. 1 on any failure."""
    registry, seasons = load_open(root)
    document = root / INTERPRETATIONS
    interpretations = document.read_text(encoding="utf-8") if document.exists() else ""
    providers = registry.get("providers") or {}
    reviewers = certifier_logins(certification.load_certifiers(root / "certifiers.json"))
    lines, failed = ["## Result proposals", ""], False
    for season, results, status in seasons:
        ready, held = classify(registry, season, results, status)
        events_by_q = {ev["category_id"]: (status.get("events") or {}).get(eid)
                       for eid, ev in event_status.season_events(registry, season["id"]).items()}
        for proposal in ready:
            where = f"{season['id']} {proposal.category['id']}"
            attribution = (providers.get(proposal.candidate.get("provider")) or {}).get("attribution") or ""
            try:
                outcome = ("would propose" if repo is None
                           else propose(repo, proposal, interpretations, attribution=attribution,
                                        reviewers=reviewers))
            except ReviewNotRequested as e:
                failed = True
                outcome = f"failed: {e}"
            except Exception as e:  # noqa: BLE001 (one failure must not stop the other questions)
                failed = True
                outcome = f"failed: {sports_results.describe(e)}"
            lines.append(f"- {where}: {outcome}")
        for h in held:
            suffix = ""
            if repo is not None:
                try:
                    superseded = supersede_held(repo, h, events_by_q.get(h.question_id))
                    if superseded:
                        suffix = f"; {superseded}"
                except Exception as e:  # noqa: BLE001
                    failed = True
                    suffix = f"; failed to check open pull request: {sports_results.describe(e)}"
            lines.append(f"- {h.season_id} {h.question_id}: for a person, not proposed: {h.reason}{suffix}")
    if len(lines) == 2:
        lines.append("Nothing to propose.")
    text = "\n".join(lines) + "\n"
    log(text)
    if os.environ.get("GITHUB_STEP_SUMMARY") and repo is not None:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="list what would be proposed; no network")
    ap.add_argument("--root", type=Path, default=glcore.ROOT)
    args = ap.parse_args(argv)
    if args.dry_run:
        return run(args.root)
    if os.environ.get("GITHUB_REF") != f"refs/heads/{BOT_BASE}":
        print(f"ERROR proposals are made from {BOT_BASE} only; use --dry-run elsewhere", file=sys.stderr)
        return 1
    token, repository = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repository:
        print("ERROR GITHUB_TOKEN and GITHUB_REPOSITORY are required", file=sys.stderr)
        return 1
    return run(args.root, Repository(repository, token))


if __name__ == "__main__":
    sys.exit(main())
