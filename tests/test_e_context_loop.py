"""Exercise E's auditor against A/B's actual loop with fake API and environment."""
from eval.context_audit import audit
from agent.loop import EpisodeConfig, run_episode
from test_loop import FakeEnv, SAMPLE_GAME, cand_json, make_client, word_counter


def test_actual_m3_loop_preserves_pre_and_post_summary_and_cost_calls(tmp_path):
    llm, _ = make_client(tmp_path, cand_json("look"), "Holding mug.",
        cand_json("inventory"), "Holding mug, searched table.")
    result = run_episode(FakeEnv(winning_command=None), llm, SAMPLE_GAME,
        EpisodeConfig(group="M3", max_steps=2), token_counter=word_counter)
    report, view = audit(result.rows, counter=word_counter)
    assert report["context_complete"], report
    assert view[0]["summary_in_prompt"] == "(none)"
    assert view[1]["summary_in_prompt"] == view[0]["summary_text"]
    assert report["groups"][0]["summary_failure_rate"] == 0
    assert report["groups"][0]["summary_update_attempted_steps"] == 1
    assert result.summary["llm_calls"] == 3  # terminal step skips the unused summary update
    assert view[1]["summary_text"] == view[0]["summary_text"]
