import dataclasses
import os

import pytest

# Tests use a fake model; this only keeps the module-level default graphs importable.
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-used")
# The Parastatal category file sets `answer_mode: draft`. The earlier tests describe strict mode, so the whole
# session runs strict through the ASICS_ANSWER_MODE override; a draft-mode test replaces the setting on its own
# settings object (dataclasses.replace(settings, answer_mode="draft")).
os.environ["ASICS_ANSWER_MODE"] = "strict"


_LOOPBACK = ("127.", "::1", "localhost")


@pytest.fixture(autouse=True, scope="session")
def _no_network_and_no_real_cache():
    """No test may reach the network or touch the real shared cache (outputs/_cache).

    Network: any socket connection or name lookup for a host that is not the local machine raises, so a test
    that forgot to stub a fetch fails at once instead of passing or failing with the weather. (A local
    web server on 127.0.0.1 is how the crawl tests work; Chromium runs in its own process and is only ever
    pointed at it.) Cache: the real outputs/_cache is compared before and after the session; a test must
    use its own tmp_path cache.
    """
    import socket
    from pathlib import Path

    real_cache = Path(__file__).resolve().parents[1] / "outputs" / "_cache"

    def state():
        if not real_cache.exists():
            return None
        files = [p for p in real_cache.rglob("*") if p.is_file()]
        return (len(files), max((p.stat().st_mtime_ns for p in files), default=0))

    before = state()
    connect, getaddrinfo = socket.socket.connect, socket.getaddrinfo

    def host_of(address):
        return str(address[0]) if isinstance(address, tuple) else str(address)

    def guarded_connect(self, address):
        if self.family != socket.AF_UNIX and not host_of(address).startswith(_LOOPBACK):
            raise RuntimeError(f"a test tried to reach the network: {host_of(address)}")
        return connect(self, address)

    def guarded_getaddrinfo(host, *args, **kwargs):
        if host and not str(host).startswith(_LOOPBACK):
            raise RuntimeError(f"a test tried a network name lookup: {host}")
        return getaddrinfo(host, *args, **kwargs)

    socket.socket.connect, socket.getaddrinfo = guarded_connect, guarded_getaddrinfo
    try:
        yield
    finally:
        socket.socket.connect, socket.getaddrinfo = connect, getaddrinfo
    after = state()
    assert after == before, (
        f"a test changed the real shared cache outputs/_cache: {before} -> {after}"
    )


@pytest.fixture
def services(tmp_path):
    """Practice services: scripted Claude, sample web pages, made-up cities, temp outputs."""
    from asics_agent.config import get_settings
    from asics_agent.practice import practice_services

    settings = dataclasses.replace(get_settings(), outputs_dir=tmp_path, outputs_root=tmp_path)
    return practice_services(settings)


@pytest.fixture
def run_steps(services):
    """Run Step 1 then (optionally) Step 2 for Sample City A, limited to UPD 1."""
    from asics_agent.agents.answers_master import build_answers_graph
    from asics_agent.agents.sources_master import build_sources_graph

    def run(step: str, **extra):
        inputs = {
            "city": "sample_city_a",
            "only_questions": ["UPD 1"],
            "auto_approve": True,
            **extra,
        }
        build = build_sources_graph if step == "sources" else build_answers_graph
        return build(services).invoke(inputs)

    return run


@pytest.fixture(scope="session")
def practice(tmp_path_factory):
    """A practice Step 1, 2 and 3 for the Parastatal category (sample cities, scripted AI).

    Returns (the practice scoring folder, the settings the run used, the run)."""
    import time

    from asics_agent.config import get_settings
    from asics_agent.plan import PlanRun
    from asics_agent.practice import practice_services

    tmp = tmp_path_factory.mktemp("step3")
    base = dataclasses.replace(
        get_settings(), outputs_dir=tmp, outputs_root=None, scoring_dir=tmp / "scoring"
    )
    plan = PlanRun(
        base,
        ["parastatal"],
        {"sample_city_a": "Sample City A"},
        [1, 2, 3],
        practice=True,
        services_for=lambda vs: practice_services(vs),
        review_parastatals=False,
        pause_after_sources=False,
    ).start()
    end = time.time() + 180
    while plan.status not in {"finished", "failed"} and time.time() < end:
        time.sleep(0.2)
    assert plan.status == "finished", plan.error
    return tmp / "scoring" / "practice", base, plan

