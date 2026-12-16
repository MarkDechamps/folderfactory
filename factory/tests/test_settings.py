"""The person's settings: one table of defaults, shared by every reader of settings.json."""

import json

from factory import settings
from factory.overlap import wait_enabled
from factory.runrecord import Fs, RunRecord
from factory.testscope import TestScope
from factory.tracker import TicketPolicy
from tests.test_server import ask_flow


def test_a_missing_file_or_key_means_the_default(tmp_path):
    path = tmp_path / "settings.json"
    assert settings.load(path) == settings.DEFAULTS
    path.write_text(json.dumps({"autoMerge": 1}), "utf-8")
    got = settings.load(path)
    assert got["autoMerge"] is True and got["maxWorkers"] == 3 and got["runModuleTests"] is False


def test_an_unreadable_file_means_every_default(tmp_path):
    path = tmp_path / "settings.json"
    for text in ("{not json", "[1, 2]"):
        path.write_text(text, "utf-8")
        assert settings.load(path) == settings.DEFAULTS


def test_saved_settings_are_read_back_by_every_reader(tmp_path):
    data = tmp_path / "data"
    settings.save(data / "settings.json", {**settings.DEFAULTS, "waitOnOverlap": True, "updateTicketStatus": True, "runModuleTests": True})
    rec = RunRecord.create(data / "runs", ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    assert wait_enabled(rec) is True
    assert TicketPolicy(data / "settings.json").status and not TicketPolicy(data / "settings.json").comments
    assert TestScope(data / "settings.json").modules and not TestScope(data / "settings.json").full


def test_without_a_settings_file_the_tracker_and_tests_are_unrestricted():
    assert TicketPolicy().comments and TicketPolicy().status  # tests, the CLI: as before
    assert TestScope().full and TestScope().modules


def test_extra_repositories_keep_only_usable_entries(tmp_path):
    path = tmp_path / "settings.json"
    good = {"name": "billing", "url": "https://github.com/o/billing.git"}
    path.write_text(json.dumps({"extraRepos": [good, {"name": "billing", "url": "https://github.com/o/other.git"},
                                               {"name": "again", "url": "https://GitHub.com/o/billing/"},
                                               {"name": "../up", "url": "https://github.com/o/x.git"},
                                               {"name": "pw", "url": "https://me:secret@github.com/o/x.git"},
                                               {"name": "ssh", "url": "git@github.com:o/x.git"}, "junk"]}), "utf-8")
    assert settings.load(path)["extraRepos"] == [good]
    assert settings.load(tmp_path / "none.json")["extraRepos"] == [] and settings.DEFAULTS["extraRepos"] == []
