from streamlit.testing.v1 import AppTest


def test_app_runs_ticket_and_evals():
    at = AppTest.from_file("../app.py", default_timeout=60).run()
    assert not at.exception
    run_all = next(b for b in at.button if b.label.startswith("▶ Run the agent on every"))
    run_all.click().run()
    assert not at.exception
    assert len(at.session_state.runs) == 12


def test_evals_tab_runs():
    at = AppTest.from_file("../app.py", default_timeout=60).run()
    next(b for b in at.button if b.label.startswith("Run all")).click().run()
    assert not at.exception
    assert at.metric[0].value == "12/12"
