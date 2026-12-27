"""
workers.media_download (spec 0029, 4.5): the media of a transcription asked by URL.
SQLite with the real models, fakeredis, a fake MinIO on disk and a server of one's own.
"""

import shutil
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from celery.exceptions import Retry
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

pytest.importorskip("av")

from api import routes  # noqa: E402
from shared.auth import create_access_token  # noqa: E402
from shared.config import get_settings  # noqa: E402
from shared.database import Base, get_db  # noqa: E402
from shared.media_url import load_media_url, save_media_url  # noqa: E402
from shared.models import Job, JobDispatch, JobStatus, User  # noqa: E402
from tests.test_media_file import record  # noqa: E402
from workers import media_download, media_turn, public_http  # noqa: E402
from workers.celery_app import celery_app  # noqa: E402

JOB, USER = "11111111-2222-4333-8444-555555555555", "user-alice"
ORIGINAL = f"audio/{JOB}/source.mp3"
OPTIONS = {"language": "pt", "media_kind": "audio", "is_audio": True, "purge_source": False}


class FakeMinio:
    bucket_audio = "ingestify-audio"
    bucket_uploads = "ingestify-uploads"
    bucket_pages = "ingestify-pages"
    bucket_results = "ingestify-results"

    def __init__(self, root):
        self.root, self.down, self.after_upload = root, False, None

    def names(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*") if p.is_file())

    def _check(self):
        if self.down:
            raise ConnectionError("minio down")

    def upload_file(self, bucket_name, object_name, file_path, content_type):
        self._check()
        (self.root / object_name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file_path, self.root / object_name)
        if self.after_upload:
            self.after_upload()

    def download_file(self, bucket_name, object_name, file_path):
        self._check()
        shutil.copyfile(self.root / object_name, file_path)

    def delete_file(self, bucket_name, object_name):
        self._check()
        (self.root / object_name).unlink(missing_ok=True)
        return True

    def delete_folder(self, bucket_name, folder_prefix):
        self._check()
        shutil.rmtree(self.root / folder_prefix, ignore_errors=True)
        return True


@pytest.fixture
def server(tmp_path, monkeypatch):
    tone = record(tmp_path / "tone.mp3").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            route = self.path.partition("?")[0]
            self.server.seen.append(route)
            self.server.encodings.add(self.headers.get("Accept-Encoding"))
            if route == "/moved":
                self.send_response(302)
                self.send_header("Location", "/status/404?sig=SECRET")
                self.end_headers()
                return
            status = int(route.rpartition("/")[2]) if route.startswith("/status/") else 200
            body = b"<p>Sign in to continue</p>" * 15_000 if route.startswith("/page") else tone
            self.send_response(status)
            self.send_header("Content-Type", {"/page": "text/html", "/untyped.mp3": "application/octet-stream"}.get(
                route, "audio/mpeg"))
            self.send_header("Content-Length", str(len(body)))
            if route == "/packed.mp3":
                self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    monkeypatch.setattr(public_http, "is_public_ip", lambda ip: ip.is_loopback)
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads, http.seen, http.encodings = True, [], set()
    http.base = f"http://127.0.0.1:{http.server_port}"
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield http
    http.shutdown()
    http.server_close()


@pytest.fixture
def engine():
    return create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@pytest.fixture
def world(tmp_path, monkeypatch, fake_redis, server, engine):
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        db.add_all([User(id=u, email=f"{u}@example.com", username=u, hashed_password="x") for u in (USER, "user-bob")])
        db.commit()
    temp, objects = tmp_path / "temp", tmp_path / "minio"
    objects.mkdir()
    minio, sent, retries = FakeMinio(objects), [], []
    monkeypatch.setattr(get_settings(), "temp_storage_path", str(temp))
    monkeypatch.setattr(media_download, "SessionLocal", Session)
    monkeypatch.setattr(media_turn, "SessionLocal", Session)
    monkeypatch.setattr(media_download, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(media_download, "get_minio_client", lambda: minio)
    monkeypatch.setattr(media_download.media_file, "disk_has_room", lambda downloads: True)
    monkeypatch.setattr(media_download.engine_dispatch.routing, "get_route", lambda *a, **k: None, raising=False)

    def send_task(name, args=None, kwargs=None, queue=None, **rest):
        if world.broker_down:
            raise ConnectionError("broker down")
        sent.append(SimpleNamespace(name=name, kwargs=kwargs, queue=queue))

    def retry(args, kwargs, countdown):
        assert args == ()
        if world.broker_down:
            raise ConnectionError("broker down")
        retries.append(SimpleNamespace(kwargs=kwargs, countdown=countdown))
        raise Retry()

    monkeypatch.setattr(celery_app, "send_task", send_task)
    monkeypatch.setattr(media_download.download_media, "retry", retry)

    def add(job_id=JOB, path="/talk.mp3?sig=SECRET", user=USER, url=True, **values):
        fields = {"status": JobStatus.PENDING, "created_at": datetime.utcnow(), "service_tier": "standard", **values}
        with Session() as db:
            db.add(Job(id=job_id, user_id=user, filename="talk.mp3", name="talk.mp3", job_type="MAIN",
                       source_type="audio", source_url=f"{server.base}/talk.mp3", **fields))
            db.commit()
        if url:
            save_media_url(fake_redis, job_id, server.base + path)

    def run(**kwargs):
        """One delivery: the result, or None when it asked for another one"""
        try:
            return media_download.download_media.run(**{"job_id": JOB, "options": dict(OPTIONS), **kwargs})["status"]
        except Retry:
            return None

    def job(job_id=JOB):
        with Session() as db:
            return db.get(Job, job_id)

    def change(work):
        with Session() as db:
            work(db)
            db.commit()

    world = SimpleNamespace(
        add=add, run=run, job=job, change=change, Session=Session, minio=minio, sent=sent, retries=retries,
        redis=fake_redis, server=server, folder=temp / "audio" / JOB, broker_down=False,
        url=lambda: load_media_url(fake_redis, JOB),
        files=lambda: sorted(p.name for p in (temp / "audio" / JOB).glob("*")),
        mirror=lambda: fake_redis.get_job_status(JOB) or {})
    return world


def clean(world):
    return world.minio.names() == [] and not world.folder.exists() and world.url() is None


def keep_original(world):
    (world.minio.root / ORIGINAL).parent.mkdir(parents=True)
    shutil.copyfile(world.folder.parents[2] / "tone.mp3", world.minio.root / ORIGINAL)


def test_a_url_becomes_a_transcription_as_an_upload_does(world):
    world.add()
    assert world.run() == "done"
    job, [message] = world.job(), world.sent
    assert (job.status, job.started_at, job.minio_upload_path) == (JobStatus.PENDING, None, ORIGINAL)
    assert job.file_size_bytes > 0 and len(job.file_checksum) == 64 and job.mime_type == "audio/mpeg"
    assert (job.name, job.filename) == ("talk.mp3", "talk.mp3")
    assert message.name == "workers.tasks.process_conversion"
    assert message.queue == get_settings().transcription_queue
    source = message.kwargs.pop("source")
    assert message.kwargs == {"job_id": JOB, "source_type": "file", "options": OPTIONS}
    assert Path(source) == world.folder / "source.mp3" and Path(source).is_file()
    assert world.files() == ["source.mp3"] and world.minio.names() == [ORIGINAL] and world.url() is None
    assert world.mirror()["status"] == "queued" and world.server.encodings == {"identity"}


def test_with_a_route_it_goes_to_the_backlog_with_what_the_job_says(world, monkeypatch):
    asked = {}
    monkeypatch.setattr(media_download.engine_dispatch, "submit", lambda **values: asked.update(values) or "queued")
    world.add(service_tier="flex")
    assert world.run() == "done"
    assert (asked["feature"], asked["job_id"], asked["user_id"], asked["service_tier"]) == (
        "transcription", JOB, USER, "flex")
    assert asked["media_bytes"] == world.job().file_size_bytes and world.sent == []
    assert asked["payload"]["today_queue"] == get_settings().transcription_queue
    assert asked["payload"]["kwargs"]["source"] == str(world.folder / "source.mp3")


# --- delivered again ----------------------------------------------------------------------

def test_a_second_delivery_after_the_hand_over_does_nothing(world):
    world.add()
    world.run()
    for status in (JobStatus.PENDING, JobStatus.PROCESSING, JobStatus.COMPLETED, JobStatus.CANCELLED):
        world.change(lambda db: setattr(db.get(Job, JOB), "status", status))
        assert world.run() == "done" and world.job().status == status
    assert len(world.sent) == 1 and world.server.seen == ["/talk.mp3"] and world.minio.names() == [ORIGINAL]


def test_a_transcription_that_started_is_not_taken_back(world):
    # Handed over, but the URL outlived it
    world.add(status=JobStatus.PROCESSING, started_at=datetime.utcnow(), minio_upload_path=ORIGINAL)
    assert world.run() == "done"
    assert world.job().status == JobStatus.PROCESSING and world.sent == [] and world.server.seen == []


def test_a_job_in_the_backlog_is_not_handed_over_twice(world):
    world.add(minio_upload_path=ORIGINAL)
    world.change(lambda db: db.add(JobDispatch(feature="transcription", subject_type="job", subject_id=JOB,
                                               job_id=JOB, payload={}, exclude_engines=[])))
    assert world.run() == "done" and world.sent == []


def test_a_worker_that_died_before_the_hand_over_is_resumed_from_the_original(world):
    world.add(minio_upload_path=ORIGINAL, mime_type="video/mp4")
    keep_original(world)
    assert world.run() == "done"
    assert world.server.seen == [] and world.files() == ["source.mp3"] and world.url() is None
    assert world.sent[0].kwargs["options"]["media_kind"] == "video"


def test_a_worker_that_died_while_downloading_downloads_again(world):
    world.add(status=JobStatus.PROCESSING, started_at=datetime.utcnow() - timedelta(seconds=661))
    world.folder.mkdir(parents=True)
    (world.folder / "source.download").write_bytes(b"half")
    assert world.run() is None and world.retries[-1].kwargs["attempt"] == 2 and world.server.seen == []
    assert world.run(attempt=2) == "done" and world.files() == ["source.mp3"] and len(world.sent) == 1


@pytest.mark.parametrize("status", [None, JobStatus.CANCELLED, JobStatus.FAILED])
def test_a_job_gone_or_settled_before_the_download_leaves_nothing(world, status):
    if status:
        world.add(status=status)
    save_media_url(world.redis, JOB, world.server.base + "/talk.mp3")
    keep_original_left_behind(world)
    assert world.run() == "done"
    assert clean(world) and world.server.seen == [] and world.sent == []


def keep_original_left_behind(world):
    world.folder.mkdir(parents=True)
    (world.folder / "source.download").write_bytes(b"half")
    keep_original(world)


@pytest.mark.parametrize("change", [
    lambda db: db.delete(db.get(Job, JOB)),
    lambda db: setattr(db.get(Job, JOB), "status", JobStatus.CANCELLED),
])
def test_a_job_deleted_or_cancelled_while_storing_leaves_nothing(world, change):
    world.add()
    world.minio.after_upload = lambda: world.change(change)
    assert world.run() == "done" and clean(world) and world.sent == []


@pytest.fixture
def delete_route(world, monkeypatch):
    """DELETE /jobs/{id} as the owner, on the same database, MinIO and Redis as the task"""
    monkeypatch.setattr(routes, "get_redis_client", lambda: world.redis)
    monkeypatch.setattr(routes, "get_minio_client", lambda: world.minio)
    monkeypatch.setattr("shared.minio_client.get_minio_client", lambda: world.minio)
    monkeypatch.setattr(routes, "get_es_client", lambda: (_ for _ in ()).throw(RuntimeError("no es")))

    def db():
        with world.Session() as session:
            yield session

    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_db] = db
    headers = {"Authorization": f"Bearer {create_access_token({'sub': USER})}"}
    client = TestClient(app)

    def delete():
        answer = client.delete(f"/jobs/{JOB}", headers=headers)
        assert answer.status_code == 200, answer.text

    return delete


@pytest.mark.parametrize("moment", ["fetch_to_file", "_store", "_hand_over", "after_upload"])
def test_deleting_the_job_at_any_moment_leaves_nothing(world, delete_route, monkeypatch, moment):
    world.add()
    if moment == "after_upload":
        world.minio.after_upload = delete_route
    else:
        step = getattr(media_download, moment)

        def deleted_first(*args, **kwargs):
            delete_route()
            return step(*args, **kwargs)

        monkeypatch.setattr(media_download, moment, deleted_first)
    assert world.run() == "done"
    assert world.job() is None and clean(world) and world.sent == []


def test_a_job_deleted_while_an_attempt_fails_is_not_tried_again(world, delete_route, monkeypatch):
    world.add(path="/status/503")
    fetch = media_download.fetch_to_file

    async def deleted_first(*args, **kwargs):
        delete_route()
        return await fetch(*args, **kwargs)

    monkeypatch.setattr(media_download, "fetch_to_file", deleted_first)
    assert world.run() == "done"
    assert clean(world) and world.retries == [] and world.mirror() == {}


def test_a_job_deleted_while_it_is_handed_over_leaves_no_file(world, monkeypatch):
    """The delete removed the local files first; the hand over brings one back before the row goes"""
    world.add()
    store = media_download._store

    def store_then_files_go(*args):
        kept = store(*args)
        shutil.rmtree(world.folder)
        return kept

    def submit(**values):
        assert world.files() == ["source.mp3"]  # brought back from MinIO
        world.change(lambda db: db.delete(db.get(Job, JOB)))
        return "queued"

    monkeypatch.setattr(media_download, "_store", store_then_files_go)
    monkeypatch.setattr(media_download.engine_dispatch, "submit", submit)
    assert world.run() == "done" and clean(world) and world.mirror() == {}


def test_a_job_deleted_right_before_the_hand_over_leaves_nothing(world, monkeypatch):
    world.add()
    store = media_download._store
    monkeypatch.setattr(media_download, "_store", lambda *a: store(*a) and (
        world.change(lambda db: db.delete(db.get(Job, JOB))) or True))
    assert world.run() == "done" and clean(world) and world.sent == []
