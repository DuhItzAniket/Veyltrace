"""Config profiles (ADR 20261204-ak-live-profile, #685): the live profile reaches live runs only.

The decision's promise is that the benchmark path stays byte-identical: every dataset but `live`
resolves the base files alone, so its config.lock.json (and config_sha256, and every run id) is the
lock recorded before profiles existed. A live run merges `config/profiles/live/<section>.yaml` over
the base files, before the overrides, and its lock holds the merged values and `core.profile`, so
replay needs no profile file.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from veyltrace_core.alert import LIVE_DATASET
from veyltrace_core.config import (
    LIVE_PROFILE,
    PROFILE_KEY,
    PROFILES_DIRNAME,
    ResolvedConfig,
    config_sha256,
    load_config,
    profile_for,
    resolve_config,
)
from veyltrace_core.errors import ConfigError
from veyltrace_core.ids import AIMode

REPO = Path(__file__).resolve().parents[3]
REPO_CONFIG = REPO / "config"
#: The synth golden's lock, recorded before the live profile existed (packages/core/fixtures).
GOLDEN_LOCK = REPO / "packages" / "core" / "fixtures" / "synth-01" / "config.lock.json"
#: The datasets of the benchmark path (and no dataset at all): none has a profile.
NON_LIVE = (None, "synth", "re1-ob", "re1-ss", "re1-tt", "re2-ob", "re2-ss", "re2-tt", "nezha-ob", "nezha-tt")


@pytest.fixture
def cfg_dir(tmp_path: Path) -> Path:
    """A copy of the repo's config/*.yaml without the profiles folder."""
    target = tmp_path / "config"
    target.mkdir()
    for path in sorted(REPO_CONFIG.glob("*.yaml")):
        shutil.copyfile(path, target / path.name)
    return target


def write_profile(cfg_dir: Path, section: str, text: str, profile: str = LIVE_PROFILE) -> Path:
    folder = cfg_dir / PROFILES_DIRNAME / profile
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{section}.yaml"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def resolve(cfg_dir: Path, overrides: Mapping[str, object] | None = None, **kw: Any) -> ResolvedConfig:
    kw.setdefault("ai_mode", "off")
    return resolve_config(overrides or {}, config_dir=cfg_dir, **kw)


def sections(resolved: ResolvedConfig) -> dict[str, Any]:
    return json.loads(resolved.lock_bytes())["sections"]


# ---------------------------------------------------------------------------------------------
# The repo's config: every non-live lock is the one recorded before profiles existed


@pytest.mark.parametrize("dataset", NON_LIVE)
@pytest.mark.parametrize("ai_mode", ["off", "record"])
def test_a_non_live_lock_is_byte_identical_to_before(dataset: str | None, ai_mode: AIMode) -> None:
    """The benchmark path's lock is the golden recorded before profiles existed, byte for byte."""
    resolved = resolve_config(config_dir=REPO_CONFIG, dataset=dataset, ai_mode=ai_mode)
    assert resolved.lock_bytes() == GOLDEN_LOCK.read_bytes()
    assert PROFILE_KEY not in resolved.sections["core"]
    assert profile_for(dataset) is None


def test_profile_for_names_only_the_live_dataset() -> None:
    assert LIVE_DATASET == LIVE_PROFILE == "live"
    assert profile_for(LIVE_DATASET) == LIVE_PROFILE
    assert [profile_for(d) for d in NON_LIVE] == [None] * len(NON_LIVE)


#: The keys the repo's live profile sets (config/profiles/live/*.yaml), as (section, dotted key, value).
LIVE_KEYS = (("anomara", "grid.min_metric_step_s", 1), ("anomara", "grid.max_steps", 10000))


def test_the_repo_live_profile_is_locked_by_live_runs() -> None:
    """Not vacuous: the repo has a live profile, and a live run's lock is the golden lock plus
    exactly the profile's keys and core.profile (with the gateway's protocol override)."""
    assert (REPO_CONFIG / PROFILES_DIRNAME / LIVE_PROFILE / "anomara.yaml").is_file()
    overrides = {"core.alert.protocol": "live"}  # what the gateway queues live runs with (06 §3.4)
    live = resolve_config(overrides, config_dir=REPO_CONFIG, dataset=LIVE_DATASET, ai_mode="off")
    locked = sections(live)
    assert locked["core"].pop(PROFILE_KEY) == LIVE_PROFILE
    for section, dotted, value in LIVE_KEYS:
        *parents, leaf = dotted.split(".")
        node = locked[section]
        for part in parents:
            node = node[part]
        assert node.pop(leaf) == value
    base = json.loads(GOLDEN_LOCK.read_bytes())["sections"]
    base["core"]["alert"]["protocol"] = "live"
    assert locked == base


# ---------------------------------------------------------------------------------------------
# Merge rules, recording and replay, on a copy of the config


def test_no_profile_folder_gives_the_base_lock(cfg_dir: Path) -> None:
    base = resolve(cfg_dir)
    assert resolve(cfg_dir, dataset=LIVE_DATASET).lock_bytes() == base.lock_bytes()
    (cfg_dir / PROFILES_DIRNAME / LIVE_PROFILE).mkdir(parents=True)  # an empty folder: nothing to merge
    assert resolve(cfg_dir, dataset=LIVE_DATASET).lock_bytes() == base.lock_bytes()


def test_maps_merge_key_by_key_and_other_values_replace(cfg_dir: Path) -> None:
    write_profile(
        cfg_dir,
        "anomara",
        "robust_z:\n  threshold: 4\n  epsilon:\n    cpu: {cores: 0.5}\n"
        "silence:\n  zero_signals: [rps]\n"
        "grid:\n  min_metric_step_s: 2\n",
    )
    write_profile(cfg_dir, "core", "windows:\n  incident_s: [-60, 240]\n")
    base, live = sections(resolve(cfg_dir)), sections(resolve(cfg_dir, dataset=LIVE_DATASET))
    rz, base_rz = live["anomara"]["robust_z"], base["anomara"]["robust_z"]
    assert rz["threshold"] == 4.0 and isinstance(rz["threshold"], float)  # an int widens, as an override
    assert rz["epsilon"]["cpu"] == {"cores": 0.5, "*": base_rz["epsilon"]["cpu"]["*"]}  # sibling key kept
    assert rz["persist_steps"] == base_rz["persist_steps"]  # untouched keys stay
    assert live["anomara"]["silence"]["zero_signals"] == ["rps"]  # a list is replaced whole
    assert live["anomara"]["grid"] == {"bucket_s": 10, "min_metric_step_s": 2}  # a new key is added
    assert live["core"]["windows"] == {"baseline_s": [-1200, -120], "incident_s": [-60, 240]}
    assert live["core"][PROFILE_KEY] == LIVE_PROFILE
    for name in base:
        if name not in ("anomara", "core"):
            assert live[name] == base[name]


def test_the_lock_records_the_profile_and_replays_without_it(cfg_dir: Path, tmp_path: Path) -> None:
    write_profile(cfg_dir, "anomara", "grid:\n  max_steps: 500\n")
    live = resolve(cfg_dir, {"core.alert.protocol": "live"}, dataset=LIVE_DATASET)
    assert config_sha256(live) != config_sha256(resolve(cfg_dir, {"core.alert.protocol": "live"}))
    shutil.rmtree(cfg_dir / PROFILES_DIRNAME)  # replay reads the lock, never config/
    path = tmp_path / "config.lock.json"
    path.write_bytes(live.lock_bytes())
    replayed = ResolvedConfig.from_lock(path)
    assert replayed.lock_bytes() == live.lock_bytes()
    assert replayed.sections["core"][PROFILE_KEY] == LIVE_PROFILE
    assert replayed.engine("causalith").section("anomara")["grid"]["max_steps"] == 500
    tuned = replayed.with_overrides({"anomara.grid.max_steps": 600})
    assert tuned.sections["core"][PROFILE_KEY] == LIVE_PROFILE


def test_overrides_apply_over_the_profile(cfg_dir: Path) -> None:
    write_profile(cfg_dir, "anomara", "nsigma:\n  threshold: 4.0\ngrid:\n  max_steps: 500\n")
    live = sections(resolve(cfg_dir, {"anomara.nsigma.threshold": 5.0}, dataset=LIVE_DATASET))
    assert live["anomara"]["nsigma"]["threshold"] == 5.0
    tuned = sections(resolve(cfg_dir, {"anomara.grid.max_steps": 50}, dataset=LIVE_DATASET))
    assert tuned["anomara"]["grid"]["max_steps"] == 50  # a key only the profile has can be tuned live
    with pytest.raises(ConfigError, match="unknown key"):  # the base file has no such key
        resolve(cfg_dir, {"anomara.grid.max_steps": 50}, dataset="synth")
    with pytest.raises(ConfigError, match="records the dataset's profile"):
        resolve(cfg_dir, {"core.profile": "x"}, dataset=LIVE_DATASET)


def test_load_config_sees_the_profile_for_live(cfg_dir: Path) -> None:
    """The gateway's alert watcher loads Anomara's section with dataset live (06 §3.4)."""
    write_profile(cfg_dir, "anomara", "grid:\n  max_steps: 500\n")
    assert load_config("anomara", config_dir=cfg_dir, dataset=LIVE_DATASET)["grid"]["max_steps"] == 500
    assert "max_steps" not in load_config("anomara", config_dir=cfg_dir, dataset="synth")["grid"]


def test_a_mode_gated_subtree_set_by_a_profile_stays_gated(cfg_dir: Path) -> None:
    write_profile(cfg_dir, "relentra", "investigate:\n  budget:\n    max_turns: 3\n")
    brief = resolve(cfg_dir, dataset=LIVE_DATASET)
    assert "investigate" not in sections(brief)["relentra"]
    assert brief.environment["relentra.investigate"]["budget"]["max_turns"] == 3


@pytest.mark.parametrize(
    ("section", "text", "match"),
    [
        ("anomara", "grid:\n  bucket_s: ten\n", "expected int"),
        ("anomara", "grid: 10\n", "expected map"),
        ("anomara", "- a list\n", "top level must be a mapping"),
        ("core", "paths:\n  runs: elsewhere\n", r"core\.paths is environment"),
        ("infralume", "sources:\n  fetch:\n    mirror: x\n", r"infralume\.sources\.fetch is environment"),
        ("causivra", "signing:\n  enabled: true\n", r"causivra\.signing is environment"),
        ("core", "profile: other\n", "set by the resolver"),
        ("anomara", "a: 1\na: 2\n", "duplicate"),
    ],
)
def test_bad_profile_files_are_config_errors(cfg_dir: Path, section: str, text: str, match: str) -> None:
    write_profile(cfg_dir, section, text)
    with pytest.raises(ConfigError, match=match):
        resolve(cfg_dir, dataset=LIVE_DATASET)
    resolve(cfg_dir, dataset="synth")  # other datasets never read the profile


@pytest.mark.parametrize("name", ["gateway", "anomra"])
def test_a_profile_file_that_is_not_a_section_is_an_error(cfg_dir: Path, name: str) -> None:
    write_profile(cfg_dir, name, "x: 1\n")
    with pytest.raises(ConfigError, match=rf"profiles/live: {name}\.yaml is not a config section file"):
        resolve(cfg_dir, dataset=LIVE_DATASET)


@pytest.mark.parametrize(
    ("name", "rename"),
    [
        ("causalith.yml", "causalith.yaml"),  # the guide's own Collector file ends in .yml
        ("anomara.yml", "anomara.yaml"),
        ("Anomara.yaml", "anomara.yaml"),  # refused on case-insensitive file systems too
        ("anomara.yaml.txt", "anomara.yaml"),  # an editor's extra suffix, hidden by Windows Explorer
        ("notes.txt", None),
    ],
)
def test_a_profile_entry_with_another_name_is_refused_with_the_expected_file(
    cfg_dir: Path, name: str, rename: str | None
) -> None:
    """#685 review: a `.yml` profile file used to be skipped without a word, so its entry hint or a
    misspelt key never applied. Every entry but a hidden one must be a `<section>.yaml` file."""
    folder = cfg_dir / PROFILES_DIRNAME / LIVE_PROFILE
    folder.mkdir(parents=True)
    (folder / name).write_text("entry:\n  hints:\n    other: [api]\n", encoding="utf-8", newline="\n")
    with pytest.raises(
        ConfigError, match=rf"profiles/live: {re.escape(name)} is not a config section file"
    ) as err:
        resolve(cfg_dir, dataset=LIVE_DATASET)
    hint = f"rename {name} to {rename}"
    assert (hint in str(err.value)) if rename is not None else ("rename" not in str(err.value))
    resolve(cfg_dir, dataset="synth")  # other datasets never read the profile


def test_hidden_profile_entries_are_skipped_and_folders_refused(cfg_dir: Path) -> None:
    """A hidden file (Finder's .DS_Store, an editor's swap file) is not a profile entry; a folder is
    one, and it is not a section file."""
    path = write_profile(cfg_dir, "anomara", "nsigma:\n  threshold: 9.0\n")
    expected = resolve(cfg_dir, dataset=LIVE_DATASET).lock_bytes()
    (path.parent / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    (path.parent / ".anomara.yaml.swp").write_bytes(b"b0VIM 9.1")
    assert resolve(cfg_dir, dataset=LIVE_DATASET).lock_bytes() == expected
    (path.parent / "old").mkdir()
    (path.parent / "causync.yml").write_text("x: 1\n", encoding="utf-8", newline="\n")
    with pytest.raises(ConfigError, match=r"profiles/live: causync\.yml, old are not config section files"):
        resolve(cfg_dir, dataset=LIVE_DATASET)


def test_core_profile_is_reserved_in_the_base_files(cfg_dir: Path) -> None:
    core = cfg_dir / "core.yaml"
    core.write_text(core.read_text(encoding="utf-8") + "profile: live\n", encoding="utf-8", newline="\n")
    with pytest.raises(ConfigError, match=r"core\.profile is reserved"):
        resolve(cfg_dir, dataset="synth")


def test_profiles_belong_to_their_dataset_only(cfg_dir: Path) -> None:
    """A folder named after another dataset is not a profile: only `live` has one."""
    write_profile(cfg_dir, "anomara", "nsigma:\n  threshold: 9.0\n", profile="re2-ob")
    assert resolve(cfg_dir, dataset="re2-ob").lock_bytes() == resolve(cfg_dir).lock_bytes()
