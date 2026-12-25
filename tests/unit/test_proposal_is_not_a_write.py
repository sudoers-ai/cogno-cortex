"""A skill that only ASKED reports no write — and what records writes on the other side agrees.

A mutating skill may run, read, commit nothing and return ``needs_confirmation=True``. The call
succeeded and the manifest says ``mutating``, so a dispatcher that copies the manifest onto the
result says "this wrote". ``side_effect`` describes the CALL.

The readers here are cogno-anima's own: its commit sink, which decides whether a turn may run again,
and its idempotency guard, which decides whether the confirmed call may run at all. Each case has
the confirmed twin as its control: the same skill, the same dispatcher, the yes given.
"""

import logging

import pytest

from cogno_anima.tools import (
    CommitRecordingDispatcher, IdempotentDispatcher, InMemoryIdempotencyStore, committed, new_sink,
)

from cogno_cortex import BaseTool, SkillManifest, SkillResult, build_dispatcher

_TOOL = "cancel_slot"


class _Cancel(BaseTool):
    """Reads first; commits only when the person already said yes."""

    @property
    def name(self):
        return _TOOL

    @property
    def description(self):
        return "cancel a slot"

    async def run(self, context):
        context.metadata["ran"].append(True)
        if context.metadata["fails"]:
            return SkillResult(skill_name=self.name, payload="The slot is gone.", status="error",
                               needs_confirmation=context.metadata["flag"])
        if context.metadata["confirmed"]:
            return SkillResult(skill_name=self.name, payload="Cancelled.",
                               needs_confirmation=context.metadata.get("flag", False))
        return SkillResult(skill_name=self.name, payload="It starts in two hours. Cancel it?",
                           needs_confirmation=True)


def _skills(*, confirmed, ran=None, flag=False, fails=False, **policy):
    manifest = SkillManifest(name=_TOOL, tool_class=_Cancel, **(policy or {"mutating": True}))
    return build_dispatcher([manifest], metadata={"confirmed": confirmed, "flag": flag, "fails": fails,
                                                  "ran": [] if ran is None else ran})


@pytest.mark.parametrize("mutating, confirmed, wrote", [
    (True, False, False), (True, True, True), (False, False, False), (False, True, False),
], ids=["a write that asks", "a write", "a read that asks", "a read"])
async def test_side_effect_says_whether_THIS_call_wrote(mutating, confirmed, wrote):
    skills = _skills(confirmed=confirmed, mutating=mutating)
    result = await skills.execute(_TOOL, {})
    assert result.ok is True and result.side_effect is wrote
    # the two facts beside it are untouched: what the skill asked, and what the TOOL is
    assert result.needs_confirmation is not confirmed
    assert skills.is_mutating(_TOOL) is mutating


@pytest.mark.parametrize("confirmed", [False, True], ids=["proposal", "confirmed"])
async def test_the_commit_sink_records_the_confirmed_call_only(confirmed):
    sink = new_sink()
    await CommitRecordingDispatcher(_skills(confirmed=confirmed), sink).execute(_TOOL, {})
    assert committed(sink) is confirmed


async def test_a_proposal_does_not_spend_the_confirmed_calls_one_run():
    """Asked, then confirmed with the same arguments, then sent once more by mistake: the guard
    lets the first two reach the skill and withholds only the repeat of the write."""
    store, ran = InMemoryIdempotencyStore(), []
    for confirmed in (False, True, True):
        await IdempotentDispatcher(_skills(confirmed=confirmed, ran=ran), store,
                                   scope="tenant:contact", rules={_TOOL: 600}).execute(_TOOL, {})
    assert len(ran) == 2


@pytest.mark.parametrize("policy", [dict(destructive=True), dict(destructive=True, mutating=False)],
                         ids=["alone", "beside a mutating that says no"])
async def test_a_confirmed_deletion_is_on_the_commit_record(policy):
    """What the record decides is whether a turn that failed afterwards may run again. A skill
    declared ``destructive`` and nothing else ran, deleted, and left no trace there."""
    sink = new_sink()
    skills = _skills(confirmed=True, **policy)
    result = await CommitRecordingDispatcher(skills, sink).execute(_TOOL, {})
    assert result.side_effect is True and committed(sink) is True
    assert skills.is_mutating(_TOOL) is True and skills.requires_confirmation(_TOOL) is True


# ── only True itself is a question ────────────────────────────────────


_NOT_A_PROMISE = ("false", "true", "True", "no", "", 1, 0, None, [], ["true"])


@pytest.mark.parametrize("flag", _NOT_A_PROMISE, ids=repr)
@pytest.mark.parametrize("mutating", [True, False], ids=["a write", "a read"])
async def test_text_in_the_question_field_is_reported_and_is_no_promise(flag, mutating, caplog):
    """A provider that copies a JSON field may bring text there, and ``"false"`` is truthy. The
    call is not a question, so a skill that writes is on the commit record as having written."""
    sink = new_sink()
    skills = _skills(confirmed=True, flag=flag, mutating=mutating)
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.dispatcher"):
        result = await CommitRecordingDispatcher(skills, sink).execute(_TOOL, {})
    assert result.ok is True and result.needs_confirmation is False
    assert result.side_effect is mutating and committed(sink) is mutating
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [(logging.WARNING, (
        f"event=skill_result_invalid skill={_TOOL} field=needs_confirmation used=false"))]


async def test_text_in_the_question_field_does_not_let_the_write_run_twice():
    """The idempotency guard gives the claim back after a proposal. This call wrote, so the same
    call again must not reach the skill."""
    store, ran = InMemoryIdempotencyStore(), []
    for _ in range(2):
        await IdempotentDispatcher(_skills(confirmed=True, ran=ran, flag="false"), store,
                                   scope="tenant:contact", rules={_TOOL: 600}).execute(_TOOL, {})
    assert len(ran) == 1


@pytest.mark.parametrize("asked, runs", [(True, 2), ("true", 1)], ids=["True", "text"])
async def test_a_question_asked_with_text_uses_up_the_one_run_of_the_yes(asked, runs):
    """The documented price of the rule above: the question counts as the write, so the yes to it is
    withheld as a repeat. With ``True`` the yes runs."""
    store, ran, outputs = InMemoryIdempotencyStore(), [], []
    for confirmed, flag in ((True, asked), (True, False)):
        skills = IdempotentDispatcher(_skills(confirmed=confirmed, ran=ran, flag=flag), store,
                                      scope="tenant:contact", rules={_TOOL: 600})
        outputs.append((await skills.execute(_TOOL, {})).output)
    assert len(ran) == runs and (outputs[1] == "Cancelled.") is (runs == 2)


@pytest.mark.parametrize("flag", _NOT_A_PROMISE, ids=repr)
async def test_a_call_that_failed_with_text_there_is_a_failure_and_no_question(flag, caplog):
    """``"true"`` is truthy on this branch too. Taken for a question, a booking that was refused would
    be held for a yes. It wrote nothing, so the same call may reach the skill again."""
    sink, store, ran = new_sink(), InMemoryIdempotencyStore(), []
    skills = CommitRecordingDispatcher(
        IdempotentDispatcher(_skills(confirmed=True, ran=ran, flag=flag, fails=True), store,
                             scope="tenant:contact", rules={_TOOL: 600}), sink)
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.dispatcher"):
        results = [await skills.execute(_TOOL, {}) for _ in range(2)]
    for result in results:
        assert (result.ok, result.error) == (False, "The slot is gone.")
        assert result.needs_confirmation is False and result.side_effect is False
    assert len(ran) == 2 and committed(sink) is False
    assert [r.getMessage() for r in caplog.records] == 2 * [
        f"event=skill_result_invalid skill={_TOOL} field=needs_confirmation used=false"]


@pytest.mark.parametrize("flag", [True, False])
async def test_a_real_answer_is_not_reported(flag, caplog):
    with caplog.at_level(logging.DEBUG, logger="cogno_cortex.dispatcher"):
        result = await _skills(confirmed=True, flag=flag).execute(_TOOL, {})
    assert result.needs_confirmation is flag and result.side_effect is not flag
    assert caplog.records == []
