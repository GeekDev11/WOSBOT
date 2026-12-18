"""Publisher must start at 2.3.0.0 and reject stale workflow runs."""
from scripts.publish_approved_release import next_version, eligible_run


def test_version_sequence():
    assert next_version(None) == (2, 3, 0, 0)
    assert next_version({"tag_name": "v2.3.0.0"}) == (2, 3, 0, 1)
    assert next_version({"tag_name": "v2.3.0.12"}) == (2, 3, 0, 13)


def test_only_successful_matching_push_qualifies():
    sha = "b" * 40
    run = {"head_sha": sha, "event": "push", "head_branch": "modified",
           "status": "completed", "conclusion": "success"}
    assert eligible_run([run], sha)
    assert not eligible_run([run], "a" * 40)
    assert not eligible_run([{**run, "conclusion": "failure"}], sha)
    assert not eligible_run([{**run, "event": "pull_request"}], sha)


def test_requested_next_series():
    import pytest
    previous = {"tag_name": "v2.3.0.14"}
    assert next_version(previous, (2, 3, 1, 0)) == (2, 3, 1, 0)
    assert next_version({"tag_name": "v2.3.1.0"}) == (2, 3, 1, 1)
    for invalid in ((2, 3, 0, 14), (2, 3, 1, 1), (2, 3, 2, 0), (2, 4, 0, 0)):
        with pytest.raises(ValueError):
            next_version(previous, invalid)


def test_minor_fixes_note_requires_explicit_marker():
    from scripts.publish_approved_release import release_body
    notes = ["Automated stable release", "- Fix player stats"]
    assert release_body(notes, "Minor fixes [publish-approved] [release-notes:minor-fixes]") == "Minor fixes"
    assert release_body(notes, "Normal update [publish-approved]") == "\n".join(notes)
