"""
Operating the colab engine (spec 0026, PR3): scripts/engines.py colab-import,
colab-config, colab-status and colab-login-check; the period metrics and the admin
view; the cost_divergence alert of `colab usage` (§4.6).
"""

import importlib.util
import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

import shared.database
from shared.engines import alerts, budget, colab, colab_stats, store
from shared.models import AdminAudit, Engine, EngineUsage
from tests.test_colab_engine import COLAB, CREDS, FakeTransport, add_item, cw, open_session, tick  # noqa: F401
from tests.test_remote_vision import world  # noqa: F401  (fixture)
from workers.engines import colab_session

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "engines.py"


@pytest.fixture
def cli(world, monkeypatch):  # noqa: F811
    spec = importlib.util.spec_from_file_location("engines_cli_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(shared.database, "SessionLocal", world.Session)
    return module


def adc_file(tmp_path, **override):
    path = tmp_path / "adc.json"
    path.write_text(json.dumps({"type": "authorized_user", **CREDS, **override}))
    return str(path)


def test_colab_import_plans_then_creates_a_paused_engine_with_sealed_credentials(cli, world, tmp_path, capsys):  # noqa: F811
    path = adc_file(tmp_path)
    assert cli.main(["colab-import", "--slug", "colab_9", "--adc-file", path, "--monthly-cu", "150"]) == 0
    out = capsys.readouterr().out
    assert "create" in out and "Plan only" in out and CREDS["refresh_token"] not in out
    with world.Session() as db:
        assert db.query(Engine).filter_by(slug="colab_9").first() is None

    assert cli.main(["colab-import", "--slug", "colab_9", "--adc-file", path, "--monthly-cu", "150",
                     "--apply"]) == 0
    out = capsys.readouterr().out
    assert CREDS["refresh_token"] not in out and CREDS["client_secret"] not in out
    with world.Session() as db:
        engine = db.query(Engine).filter_by(slug="colab_9").one()
        assert engine.adapter_type == "colab" and engine.status == "paused"
        assert engine.config["features"]["vision"] == {"gpu_type": "T4", "workers": 1, "executions_per_worker": 1}
        assert engine.limit_usd == Decimal("15.000000") and engine.min_remaining_usd == 0  # 150 CU x US$ 0.10
        assert engine.credentials_sealed and CREDS["refresh_token"].encode() not in engine.credentials_sealed
        assert set(engine.credentials_masked) >= {"client_id", "client_secret", "refresh_token"}
        actions = {a for a, in db.query(AdminAudit.action).filter(AdminAudit.target_id == engine.id)}
        assert {"engine.created", "engine.set_credentials", "engine.colab_config", "engine.set_budget"} <= actions


def test_colab_import_refuses_a_file_that_is_not_an_authorized_user(cli, world, tmp_path, capsys):  # noqa: F811
    assert cli.main(["colab-import", "--slug", "c", "--adc-file", adc_file(tmp_path, type="service_account"),
                     "--apply"]) == 1
    assert cli.main(["colab-import", "--slug", "c", "--adc-file", adc_file(tmp_path, refresh_token=""),
                     "--apply"]) == 1
    assert "refresh_token" in capsys.readouterr().out


def test_colab_config_changes_settings_and_keeps_limit_usd_in_step(cli, cw, capsys):  # noqa: F811
    assert cli.main(["colab-config", "--engine", "colab_1", "monthly_cu=50", "start_min_items=10"]) == 0
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        assert engine.config["colab"]["start_min_items"] == 10
        assert colab.settings(engine.config).monthly_cu == Decimal("50")
        assert engine.limit_usd == Decimal("5.000000")
    assert cli.main(["colab-config", "--engine", "colab_1", "bogus=1"]) == 1
    assert cli.main(["colab-config", "--engine", "colab_1", "block_max_items=0"]) == 1
    assert cli.main(["colab-config", "--engine", "colab_1", "--show"]) == 0
    assert '"start_min_items": 10' in capsys.readouterr().out


def test_colab_login_check_reads_the_account_without_a_session(cli, world, tmp_path, monkeypatch, capsys):  # noqa: F811
    transport = FakeTransport(None)
    from workers.engines.adapters import colab as adapter_module
    monkeypatch.setattr(adapter_module, "KernelTransport", lambda creds: transport)
    assert cli.main(["colab-login-check", "--adc-file", adc_file(tmp_path)]) == 0
    assert "500.0 CU" in capsys.readouterr().out and transport.named("assign") == []
    transport.balance = 0
    assert cli.main(["colab-login-check", "--adc-file", adc_file(tmp_path)]) == 1


def test_the_period_metrics_and_the_admin_view(cli, cw, capsys):  # noqa: F811
    open_session(cw, n=4)
    tick(cw)
    cw.manager.cycle()
    cw.clock2.advance(121)
    cw.manager.cycle()  # stopped: one idle_tail
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        stats = colab_stats.period_stats(db, engine, cw.clock2.utcnow())
        assert stats["sessions"] == 1 and stats["items"] == {"succeeded": 4}
        assert stats["block_seconds"] == pytest.approx(4.0, abs=0.1)
        assert 0 < stats["utilization"] < 1
        assert Decimal(stats["spent_usd"]) == Decimal(stats["items_usd"]) + Decimal(stats["idle_tail_usd"])
        view = store.engine_view(db, engine, alive_by_feature={})
        assert view["colab"]["period"]["sessions"] == 1 and view["colab"]["session"] is None
        assert view["colab"]["settings"]["block_max_items"] == 4
    assert cli.main(["colab-status", "--engine", "colab_1"]) == 0
    assert '"sessions": 1' in capsys.readouterr().out


def test_a_divergence_between_ledger_and_balance_alerts_once_per_period(cw, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(alerts, "alert", lambda event, engine, message, details=None, now=None: sent.append(
        (event, engine, details)))
    now = cw.clock2.utcnow()
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        db.add(EngineUsage(kind="idle_tail", engine_id=COLAB, feature="vision", status="settled", outcome="succeeded",
                           period_start=budget.period_start(engine, now), actual_usd=Decimal("0.10"),
                           container_id="ingestify-colab_1-x", segment_start=now, created_at=now))
        db.commit()
    record = colab_session.record_usage
    record(COLAB, 500.0, 1.32, 1, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session, now=now)
    record(COLAB, 499.0, 1.32, 1, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session, now=now)
    assert sent == []  # booked US$ 0.10, the balance dropped 1 CU = US$ 0.10: no divergence
    record(COLAB, 497.0, 1.32, 1, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session,
           now=now + timedelta(minutes=10))  # 3 CU = US$ 0.30 against US$ 0.10
    record(COLAB, 496.0, 1.32, 1, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session,
           now=now + timedelta(minutes=20))
    assert len(sent) == 1, sent
    [(event, slug, details)] = sent
    assert event == alerts.COST_DIVERGENCE and slug == "colab_1"
    assert details["ledger_usd"] == "0.100000" and details["reported_usd"] == "0.300000"


def test_no_divergence_alert_while_a_session_runs(cw, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(alerts, "alert", lambda *a, **k: sent.append(a))
    now = cw.clock2.utcnow()
    record = colab_session.record_usage
    record(COLAB, 500.0, 1.32, 1, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session, now=now, live=True)
    record(COLAB, 497.0, 1.32, 1, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session, now=now, live=True)
    assert sent == []  # its opening and idle time are not booked yet
    record(COLAB, 497.0, 0.0, 0, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session, now=now)
    assert len(sent) == 1  # once it stopped, nothing booked at all against 3 CU: an alert


def test_colab_import_pauses_an_active_engine_before_new_credentials(cli, cw, tmp_path, capsys):  # noqa: F811
    assert cli.main(["colab-import", "--slug", "colab_1", "--adc-file", adc_file(tmp_path), "--apply"]) == 0
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        assert engine.status == "paused" and "last_test" not in (engine.config or {})
    assert "paused" in capsys.readouterr().out


def test_colab_config_validates_against_the_stored_settings(cli, cw):  # noqa: F811
    """block_max_items=4 is stored: a 30-min session fits a block of 4, whatever the default block is"""
    assert cli.main(["colab-config", "--engine", "colab_1", "max_session_seconds=1800"]) == 0
    with cw.Session() as db:
        assert db.get(Engine, COLAB).config["colab"]["max_session_seconds"] == 1800


def test_the_divergence_is_checked_when_a_paused_engines_session_stops(cw, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(alerts, "alert", lambda *a, **k: sent.append(a))
    open_session(cw)  # baseline 500 CU at the opening
    cw.transport.balance = 495.0  # 5 CU gone while it ran; the session books far less
    with cw.Session() as db:
        db.get(Engine, COLAB).status = "paused"
        db.commit()
    cw.manager.cycle()  # paused: stopped, boundary read while live, then the check after the idle_tail
    assert cw.manager.handle is None
    assert [a[0] for a in sent] == [alerts.COST_DIVERGENCE]


def test_no_divergence_alert_while_an_orphaned_session_awaits_recovery(cw, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(alerts, "alert", lambda *a, **k: sent.append(a))
    cw.manager.cycle()  # first reading
    colab.write_owned(cw.redis.client, COLAB, "ingestify-colab_1-20261214090000-abcd",
                      {"nbh": "x", "endpoint": "ep-old", "started_at": cw.clock2.utcnow().isoformat()})
    cw.transport.assigned = lambda: (_ for _ in ()).throw(RuntimeError("list failed"))  # recovery cannot run
    cw.transport.balance = 490.0
    cw.manager._session_since_reading = True
    cw.clock2.advance(3601)
    cw.manager.cycle()
    assert sent == []


def test_the_runbooks_activation_sequence_end_to_end(cli, world, tmp_path, monkeypatch, capsys):  # noqa: F811
    """
    docs/runbooks/colab-flex.md, as the owner runs it: colab-import from standard input, the
    connection test, activate, the vision route with a flex-only colab step, then the session
    manager and the dispatcher - every call through the real code paths
    """
    import io
    import json as _json

    from shared.config import get_settings
    from shared.engines import dispatch
    from tests.test_colab_engine import FakeTransport, add_item as add_flex_item
    from workers.engines import remote, remote_tasks
    from workers.engines.adapters.colab import ColabAdapter

    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", True)
    monkeypatch.setattr("sys.stdin", io.StringIO(_json.dumps({"type": "authorized_user", **CREDS})))
    assert cli.main(["colab-import", "--slug", "colab_1", "--adc-file", "-", "--apply"]) == 0
    assert CREDS["refresh_token"] not in capsys.readouterr().out
    with world.Session() as db:
        engine = db.query(Engine).filter_by(slug="colab_1").one()
        engine_id = engine.id

    transport = FakeTransport(None)

    def factory(engine, creds):
        adapter = ColabAdapter(remote.snapshot(engine), creds)
        adapter.transport = transport
        return adapter
    monkeypatch.setattr(remote, "adapter_factory", factory)
    report = remote_tasks.test_engine_now("colab_1", session_factory=world.Session)
    assert report["ok"] is True and transport.named("assign") == []

    assert cli.main(["activate", "colab_1"]) == 0, capsys.readouterr().out
    remote_tasks.publish_heartbeat("worker-remote-test", client=world.redis.client)
    assert cli.main(["routes", "set", "vision", "--step", "local",
                     "--step", "colab_1 tiers=flex min_backlog=1"]) == 0, capsys.readouterr().out
    # The flex-only rule holds through the CLI as well (CA3)
    assert cli.main(["routes", "set", "vision", "--step", "local", "--step", "colab_1"]) == 1
    dispatch.reset_caches()

    # A flex backlog: the manager opens a session, the dispatcher fills a block, the block runs
    from tests.test_colab_engine import Clock
    clock = Clock(world.now)
    transport.clock = clock
    world.clock2 = clock
    items = [add_flex_item(world) for _ in range(3)]
    manager = colab_session.Manager(engine_id, session_factory=world.Session, redis_client=world.redis,
                                    celery=world.celery, adapter_factory=factory, clock=clock.time,
                                    utcnow=clock.utcnow, monotonic=clock.mono, holder="test-holder")
    clock.advance(901)  # start_min_items is 50 by default: the oldest item's wait opens the session
    manager.cycle()
    assert transport.named("assign") and colab.warm(colab.read_session(world.redis.client, engine_id))
    world.tick(at=clock.utcnow())
    manager.cycle()
    for item, job_id in items:
        assert world.item(item).state == "done"


def test_no_divergence_recheck_after_a_failed_boundary_reading(cw, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(alerts, "alert", lambda *a, **k: sent.append(a))
    open_session(cw)
    cw.transport.balance = 495.0
    cw.transport.usage = lambda: (_ for _ in ()).throw(RuntimeError("ccu-info down"))
    with cw.Session() as db:
        db.get(Engine, COLAB).status = "paused"
        db.commit()
    cw.manager.cycle()  # stopped; its boundary reading failed: nothing to compare with
    assert cw.manager.handle is None and sent == []


def test_a_pending_recovery_never_teaches_another_projects_rate(cw):  # noqa: F811
    colab.write_owned(cw.redis.client, COLAB, "ingestify-colab_1-20261214090000-abcd",
                      {"nbh": "x", "endpoint": "ep-gone", "started_at": cw.clock2.utcnow().isoformat()})
    cw.transport.assigned = lambda: (_ for _ in ()).throw(RuntimeError("list failed"))
    cw.transport.rate, cw.transport.count = 4.0, 1  # the one assignment is another project's
    cw.manager.cycle()
    with cw.Session() as db:
        assert colab.cu_per_hour(db.get(Engine, COLAB).config) == Decimal("1.32")
