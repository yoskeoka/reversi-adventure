"""Read-only table32 evidence reconstruction; never starts external processes."""
from __future__ import annotations

from pathlib import Path
import math

import table32_store as st


def load_shard(root, *, source_checkout=None):
    from table32 import load, source_hashes

    if source_checkout is None:
        return load(root)
    # Historical producers are checked against their complete recorded source
    # inventory. Only read-only shard replay may supply an alternate checkout.
    checkout = Path(source_checkout).resolve(strict=True)
    return load(root, _expected_sources=source_hashes(checkout))


def generation_shard(root, manifest=None, *, expected_specs=None, progress=None,
                     source_checkout=None):
    """Verify a complete shard and bind its journal to the exact inputs."""
    from table32 import Driver, generate_games

    root = Path(root).resolve(strict=True)
    checkout = None if source_checkout is None else Path(source_checkout).resolve(strict=True)
    loaded, _ = load_shard(root, source_checkout=checkout)
    st.require(manifest is None or loaded == manifest, "generation shard manifest changed")
    specs = loaded["generation_plan"]
    st.require(bool(specs) and (expected_specs is None or specs == expected_specs)
               and len({spec["shard_id"] for spec in specs}) == 1,
               "generation shard plan differs")
    verify_attempts(root, loaded)
    driver = Driver(root, loaded, execute=False, every=max(1, len(specs)), progress=progress)
    start, end = generate_games(driver, specs)
    driver.finish()
    st.require(start == 0 and end == len(specs), "generation shard receipts differ")
    reference = {"root": str(root), "manifest_digest": st.digest(loaded),
                 "generation_prefix_digest": driver.journal.previous, "games": end}
    if checkout is not None:
        reference["source_checkout"] = str(checkout)
    return reference


def shard_specs(reference):
    """Read the frozen shard plan without materializing any game receipts."""
    source, _ = load_shard(Path(reference["root"]), source_checkout=reference.get("source_checkout"))
    specs = source["generation_plan"]
    st.require(st.digest(source) == reference["manifest_digest"] and len(specs) == reference["games"],
               "generation shard manifest or game count changed")
    return specs


def check_shard_compatibility(source, manifest):
    # Each manifest verifies its original pins. Compatibility uses their
    # contents so an identical binary or baseline can live in another checkout.
    st.require(all(source[key]["sha256"] == manifest[key]["sha256"]
                   for key in ("baseline", "candidate_executable"))
               and all(source[key] == manifest[key] for key in
                       ("candidate_source_commit", "catalog_digest", "score_contract")),
               "generation shard runtime or model identity differs")
    old, current = source["settings"], manifest["settings"]
    st.require(all(old[key] == current[key] for key in ("time_limit_ms", "node_limit",
               "decision_timeout_seconds", "teacher_exact_solver_empty_squares"))
               and old["data_0058"]["reserved_keys"] == current["data_0058"]["reserved_keys"],
               "generation shard teacher policy differs")


def shard_games(reference, manifest):
    """Yield a pinned shard's games only after provenance and semantic replay."""
    from table32 import _events

    root = Path(reference["root"])
    checkout = reference.get("source_checkout")
    source, _ = load_shard(root, source_checkout=checkout)
    check_shard_compatibility(source, manifest)
    st.require(generation_shard(root, source, progress=lambda *_: None,
                                source_checkout=checkout) == reference,
               "generation shard reference changed")
    yield from _events(root, 0, reference["games"])


def verify_attempts(root,manifest):
    charged=0
    for index,path in enumerate(sorted((Path(root)/"attempts").glob("[0-9]*"))):
        st.require(path.name==f"{index:04d}","attempt sequence differs")
        provenance=st.read(path/"provenance.json")
        st.require(provenance["manifest_digest"]==st.digest(manifest)
            and provenance["execution_commit"]==manifest["producer_commit"]
            and provenance["effective_settings"]==manifest["settings"]
            and provenance["resource_limits"]==manifest["limits"]
            and provenance["prior_charged_seconds"]==charged,"attempt settings/chain differs")
        budget=st.read(path/"budget.json")["charged_seconds"]
        st.require(type(budget) in (int,float) and math.isfinite(budget) and budget>=0,
                   "attempt budget invalid")
        if "attempt_wall_seconds" in provenance:
            limit = provenance["attempt_wall_seconds"]
            st.require(type(limit) is int and limit >= 0 and (limit == 0 or budget <= limit),
                       "attempt wall budget invalid")
        else:
            st.require(charged + budget <= manifest["limits"]["wall_seconds"],
                       "cumulative execution budget exceeded")
        if "attempt_rss_limits" in provenance:
            limits = provenance["attempt_rss_limits"]
            st.require(isinstance(limits, dict) and set(limits) <= {"producer_rss_kib", "child_rss_kib"}
                       and all(type(value) is int and value > 0 for value in limits.values()),
                       "attempt RSS budget invalid")
        charged+=budget
        completion=path/"completion.json"
        if completion.exists():
            saved=st.read(completion)
            st.require(saved==st.seal(saved) and saved["charged_seconds"]==budget
                       and all(saved.get(k)==v for k,v in provenance.items()),"attempt completion differs")
        failure=path/"failure.json"
        if failure.exists():
            saved=st.read(failure)
            st.require(saved==st.seal(saved) and all(saved.get(k)==v for k,v in provenance.items()),
                       "attempt failure provenance differs")
            for relative,sha in saved["raw_log_digests"].items():
                target=(path/relative).resolve()
                st.require(path.resolve() in target.parents and st.pin(target)["sha256"]==sha,
                           "failure raw log changed")
    return charged


def verify(root, *, manifest=None, snapshot=None, progress=None, allow_unpublished=False):
    from table32 import Driver, MissingUnit, cycle, load
    root = Path(root)
    if manifest is None:
        manifest, snapshot = load(root)
    verify_attempts(root,manifest)
    # Extension permission is evidence, not an outcome inferred from20 points.
    extension = False
    scan = st.Journal(root,manifest)
    for entry in scan.entries():
        if entry["phase"] == "explicit-match200":
            extension = True
    driver = Driver(root,manifest,execute=False,progress=progress)
    try:
        report = cycle(driver,snapshot,extend=extension)
        driver.finish()
    except MissingUnit as missing:
        st.require(not (root/"report.json").exists(),"incomplete run has a final report")
        return {"status":"incomplete","outcome":"saved-prefix-verified",
                "completed_units":driver.journal.cursor,
                "prefix_digest":driver.journal.previous,
                "missing_unit":missing.unit,"resume_phase":missing.phase,
                "adopted_model_replaced":False,"acceptance_0018":False}
    target = "screening-report.json" if report["outcome"]=="awaiting-explicit-continue" else "report.json"
    if allow_unpublished and not (root / target).is_file():
        return {"status": "incomplete", "outcome": "saved-prefix-verified",
                "completed_units": driver.journal.cursor, "prefix_digest": driver.journal.previous,
                "resume_phase": "offline-verification", "missing_unit": target}
    st.require((root/target).is_file() and st.read(root/target)==report,
               "published table32 report differs from offline reconstruction")
    receipt=root/("screening-verification.receipt.json" if target=="screening-report.json"
                   else "offline-verification.receipt.json")
    if receipt.exists():
        st.require(st.read(receipt)==st.seal({"report_digest":st.digest(report),
            "manifest_digest":st.digest(manifest),"prefix_digest":driver.journal.previous}),
            "offline verification receipt differs")
    return report
