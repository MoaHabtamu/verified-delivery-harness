"""Tickets that arrive in the middle of a change-over get a finished answer, which names the version that gave it."""

import pytest

from tools.switch_drill import drill


@pytest.mark.asyncio
async def test_tickets_sent_during_the_switch_are_finished_by_the_new_version(tmp_path):
    record = await drill(tmp_path)
    assert record["version_serving_when_the_requests_were_sent"] == "v1"  # the switch had begun and was not over
    acknowledged = next(t["at_s"] for t in record["timeline"] if "acknowledged" in t["what"])
    assert record["release_recorded_at_s"] >= acknowledged  # the release is dated when v2 began to serve
    requests = {r["name"]: r for r in record["requests"]}
    assert len(requests) == 3
    for r in requests.values():
        assert r["sent_at_s"] < acknowledged < r["answered_at_s"]
        assert (r["answer"]["status"], r["answer"]["served_by_version"]) == ("handled", "v2")
    assert requests["new ticket"]["answer"] == requests["the same request again, at the same time"]["answer"]
    assert record["refunds_for_the_new_ticket"] == [43.43]  # asked twice, paid once
    assert {(d["status"], d["served_by_version"]) for d in record["delivery_rows"]} == {("handled", "v2")}
