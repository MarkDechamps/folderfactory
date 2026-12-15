import pytest

from factory.github import GitHub, GitHubError

from fake_github import FakeGitHub


@pytest.fixture
def gh():
    fake = FakeGitHub()
    client = GitHub("o/r", token="tok-123", api=fake.url, retries=2, backoff=0.0)
    yield client, fake
    fake.stop()


def test_token_is_sent_as_bearer(gh):
    client, fake = gh
    fake.add_issue(1)
    client.get_issue(1)
    assert fake.requests[0][3] == "Bearer tok-123"


def test_list_ready_issues_by_label_and_pagination(gh):
    client, fake = gh
    for n in range(1, 8):
        fake.add_issue(n, labels=["factory:ready"] if n % 2 else [])
    got = client.list_issues("factory:ready", per_page=2)
    assert [i["number"] for i in got] == [1, 3, 5, 7]


def test_claim_swaps_labels_idempotently(gh):
    client, fake = gh
    fake.add_issue(5, labels=["factory:ready"])
    client.claim(5)
    client.claim(5)
    names = [l["name"] for l in fake.issues[5]["labels"]]
    assert names == ["factory:claimed"]


def test_evidence_comment_is_created_once_and_updated_in_place(gh):
    client, fake = gh
    fake.add_issue(9)
    body1 = "<!-- factory:evidence run=run-7 -->\nfirst"
    cid1 = client.upsert_marker_comment(9, "run-7", body1)
    body2 = "<!-- factory:evidence run=run-7 -->\nsecond"
    cid2 = client.upsert_marker_comment(9, "run-7", body2)
    assert cid1 == cid2 and len(fake.issues[9]["comments"]) == 1
    assert fake.issues[9]["comments"][0]["body"] == body2
    client.upsert_marker_comment(9, "run-8", "<!-- factory:evidence run=run-8 -->\nother run")
    assert len(fake.issues[9]["comments"]) == 2  # a different Run gets its own comment


def test_marker_found_beyond_the_first_page_of_comments(gh):
    client, fake = gh
    fake.add_issue(3)
    for i in range(130):
        fake.issues[3]["comments"].append({"id": 1 + i, "body": f"noise {i}"})
    fake.issues[3]["comments"].append({"id": 9999, "body": "<!-- factory:evidence run=r -->\nold"})
    assert client.upsert_marker_comment(3, "r", "<!-- factory:evidence run=r -->\nnew") == 9999
    assert len(fake.issues[3]["comments"]) == 131


def test_open_pr_is_idempotent_for_the_same_branch(gh):
    client, fake = gh
    a = client.open_pr(head="factory/gh-1-x", base="main", title="T", body="B")
    b = client.open_pr(head="factory/gh-1-x", base="main", title="T2", body="B2")
    assert a["number"] == b["number"] and len(fake.prs) == 1
    assert fake.prs[1]["body"] == "B2"  # refreshed, not duplicated


def test_checks_summary(gh):
    client, fake = gh
    pr = client.open_pr(head="b", base="main", title="T", body="B")
    fake.checks[pr["head"]["sha"]] = [
        {"name": "build", "status": "completed", "conclusion": "success"},
        {"name": "lint", "status": "in_progress", "conclusion": None},
    ]
    s = client.checks(pr["number"])
    assert s["state"] == "pending" and s["total"] == 2
    fake.checks[pr["head"]["sha"]][1].update(status="completed", conclusion="failure")
    s = client.checks(pr["number"])
    assert s["state"] == "failure" and s["failed"] == ["lint"]
    fake.checks[pr["head"]["sha"]][1].update(conclusion="success")
    assert client.checks(pr["number"])["state"] == "success"


def test_a_failed_check_says_which_tests_failed_and_why(gh):
    client, fake = gh
    pr = client.open_pr(head="b", base="main", title="T", body="B")
    fake.checks[pr["head"]["sha"]] = [
        {"name": "Scan, build, test", "status": "completed", "conclusion": "failure", "id": 1, "output": {"annotations_count": 0}},
        {"name": "Test results", "status": "completed", "conclusion": "failure", "id": 2,
         "output": {"title": "1 failed, 40 passed", "summary": "| Result | Test |", "annotations_count": 1}},
    ]
    fake.annotations[2] = [{"path": "src/test/java/be/x/OrderTest.java", "start_line": 31, "title": "OrderTest.rejectsZero",
                            "message": "expected: <400> but was: <500>"}]
    s = client.checks(pr["number"])
    assert s["failed"] == ["Scan, build, test", "Test results"]
    assert "Check 'Test results': failure (1 failed, 40 passed)" in s["details"] and "| Result | Test |" in s["details"]
    assert "- src/test/java/be/x/OrderTest.java:31 OrderTest.rejectsZero: expected: <400> but was: <500>" in s["details"]


def test_transient_server_errors_are_retried(gh):
    client, fake = gh
    fake.add_issue(1)
    fake.fail_next = [502, 503]
    assert client.get_issue(1)["number"] == 1


def test_permission_or_missing_is_a_clear_error(gh):
    client, fake = gh
    with pytest.raises(GitHubError, match="404"):
        client.get_issue(404)


def test_preflight_reports_missing_access(gh):
    client, fake = gh
    fake.add_issue(1)
    ok = client.preflight(1)
    assert ok == {"read": True, "comment": None}  # comment right unverified until first write
    bad = GitHub("o/r", token="t", api=fake.url, retries=0, backoff=0.0).preflight(999)
    assert bad["read"] is False and bad["comment"] is None


def test_merge_is_pinned_to_the_approved_head(gh):
    client, fake = gh
    pr = client.open_pr(head="b", base="main", title="T", body="B")
    with pytest.raises(GitHubError, match="head moved"):
        client.merge_pr(pr["number"], "stale-sha")
    assert fake.prs[pr["number"]].get("merged") is not True
    assert client.merge_pr(pr["number"], pr["head"]["sha"]) is True
    assert fake.prs[pr["number"]]["merged"] is True


def test_pr_approval_counts_each_reviewers_latest_decision(gh):
    client, fake = gh
    fake.reviews[3] = []
    assert client.pr_approval(3) == {"state": "waiting", "approvedBy": [], "approvedAt": None, "changesBy": []}
    fake.reviews[3] = [{"id": 1, "state": "COMMENTED", "user": {"login": "bob"}},
                       {"id": 2, "state": "CHANGES_REQUESTED", "user": {"login": "ann"}}]
    assert client.pr_approval(3)["state"] == "changes_requested" and client.pr_approval(3)["changesBy"] == ["ann"]
    fake.reviews[3].append({"id": 3, "state": "APPROVED", "user": {"login": "ann"}, "submitted_at": "2026-12-15T09:00:00Z"})  # ann changed her mind
    fake.reviews[3].append({"id": 4, "state": "COMMENTED", "user": {"login": "ann"}, "submitted_at": "2026-12-15T10:00:00Z"})  # a later comment is no decision
    assert client.pr_approval(3) == {"state": "approved", "approvedBy": ["ann"], "approvedAt": "2026-12-15T09:00:00Z", "changesBy": []}


def test_pr_approval_says_when_the_latest_standing_approval_was_given(gh):
    client, fake = gh
    fake.reviews[3] = [{"id": 1, "state": "APPROVED", "user": {"login": "ann"}, "submitted_at": "2026-12-15T09:00:00Z"},
                       {"id": 2, "state": "APPROVED", "user": {"login": "bob"}, "submitted_at": "2026-12-15T11:00:00Z"},
                       {"id": 3, "state": "DISMISSED", "user": {"login": "bob"}, "submitted_at": "2026-12-15T12:00:00Z"}]
    assert client.pr_approval(3)["approvedAt"] == "2026-12-15T09:00:00Z"  # bob's approval was dismissed: ann's is the one that counts


def test_a_failed_actions_job_brings_the_error_lines_of_its_log(gh):
    from test_cilog import CONTAINER_LOG

    client, fake = gh
    pr = client.open_pr(head="b", base="main", title="T", body="B")
    fake.checks[pr["head"]["sha"]] = [
        {"name": "Scan, build, test", "status": "completed", "conclusion": "failure", "id": 77,
         "details_url": "https://github.com/o/r/actions/runs/5/job/77", "output": {"annotations_count": 2}}]
    fake.annotations[77] = [{"path": ".github", "start_line": 3605, "annotation_level": "notice", "message": "{\"manifests\": {}}"},
                            {"path": ".github", "start_line": 4373, "annotation_level": "failure", "message": "Process completed with exit code 1."}]
    fake.job_logs[77] = CONTAINER_LOG
    s = client.checks(pr["number"])
    assert "Container startup failed for image apache/kafka-native:4.2.2" in s["details"] and "manifests" not in s["details"]
    assert "Process completed with exit code 1." in s["details"]
    assert s["infra"] == {"Scan, build, test": "a test container did not start"} and s["jobs"] == {"Scan, build, test": 77}
    assert s["sha"] == pr["head"]["sha"]
    assert fake.blob_auth == [None]  # the redirect to the log's storage is followed without the token


def test_a_job_log_that_cannot_be_read_leaves_the_annotations(gh):
    client, fake = gh
    pr = client.open_pr(head="b", base="main", title="T", body="B")
    fake.checks[pr["head"]["sha"]] = [{"name": "ci", "status": "completed", "conclusion": "failure", "id": 8,
                                       "details_url": "https://github.com/o/r/actions/runs/5/job/8", "output": {"annotations_count": 0}}]
    s = client.checks(pr["number"])  # no log: 404, as without the "Actions: read" permission
    assert s["infra"] == {} and s["jobs"] == {"ci": 8} and s["details"] == "Check 'ci': failure"
